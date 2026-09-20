# LUNA Long-Horizon Execution & Closed-Loop Autonomy (missão M17)

## O que é

Um controlador de execução (`agent/execution_controller.py`) e um
replaneamento REAL (`agent/adaptive_planner.py::replan()`) que fecham o
ciclo OBSERVE → ACT → VERIFY já implícito em `AgentRuntime._execute()`
desde a M8: agora esse loop sabe reconhecer quando deixou de progredir,
decidir entre continuar/replanear/terminar honestamente, e revalidar
suposições que podem ter ficado obsoletas entre uma pausa e um resume.

Não é um segundo scheduler, um segundo sistema de persistência ou uma nova
máquina de estados por cima da existente: `TaskState` (agent/contracts.py)
mantém-se inalterado (nenhum estado novo foi adicionado — ver LIMITAÇÕES),
`TaskStore.save(task)` continua a ser a ÚNICA checkpoint real (chamada a
cada passo desde a M8), e `Step` (agent/contracts.py) continua a ser a
ÚNICA unidade de execução. A M17 acrescenta o que faltava para tornar esse
loop já existente *responsável*: contadores de progresso, detecção de
estagnação, orçamentos de replaneamento, protecção contra ciclos, e
revalidação de estado ao retomar.

## Porque é que isto é preciso

Duas suspeitas do preflight desta missão confirmaram-se ao ler o código,
não ao adivinhar:

1. **REPLAN nunca era real.** `agent/executive.py::record_replan()` (M10) e
   `agent/adaptive_planner.py::record_plan_version()` (M16) só registavam
   uma entrada de histórico e incrementavam `plan_version` —
   INCONDICIONALMENTE, a cada chamada, nunca recomputando
   `decide_strategy()`. Um "replaneamento" nunca tinha, de facto,
   reconsiderado nada.
2. **`agent/context_compiler.py` (M10) nunca alimentava o prompt real.**
   `ctx["knowledge_block"]` (consumido por `make_plan()`/`_executor_context()`)
   era construído por `ContextProvider.gather()` de forma totalmente
   independente de `compile_context()` — o Context Compiler era só
   observabilidade (`task.context["executive"]["context_budget"]`) desde
   que foi introduzido.

Ambas foram corrigidas nesta missão (ver ARQUITECTURA e CONTEXTO abaixo,
com prova end-to-end contra LLM real). Adicionalmente, `AgentRuntime.run()`
recomputava `decide_strategy()` do ZERO sempre que era invocado — incluindo
em cada `resume()` — sobrescrevendo `task.context["planning"]` inteiro e
perdendo `plan_version`/`history` acumulados. Isto violava directamente o
princípio "nunca reiniciar silenciosamente" e foi corrigido como parte
desta mesma missão (ver REPLANEAMENTO).

## Arquitectura — composição, nunca substituição

```
AgentRuntime.run()
 -> route()/decide()/establish_goal()         já existiam (M1-M11)
 -> decide_strategy() OU replan()             M16 na 1ª vez; M17 reusa o
    [adaptive_planner.py]                     MESMO caminho material em
                                               qualquer invocação seguinte
                                               de run() (resume inclusive)
 -> [team_mode?] TeamCoordinator.run()        já existia, inalterado
 -> senão: _plan() [runtime.py]               já existia; agora
                                               knowledge_block = compile_context()
                                               quando há evidência WARM/COLD
    -> _execute() [runtime.py]                já existia; NOVO: topo do loop
                                               consulta execution_controller
                                               antes de cada acção
         a cada passo: record_step_outcome()  M17 — contadores de
                        + record_checkpoint()     progresso/estagnação,
                        [execution_controller]    evento execution.checkpoint
         detect_stagnation()?                 M17 — 3 falhas CONSECUTIVAS
                                               com a MESMA assinatura
                                               tool+erro
           -> budget_exhausted()?             M17 — orçamento de replans
           -> AgentRuntime._replan()          M17 — chama adaptive_planner
                                               .replan(); SÓ regenera
                                               task.plan (_plan() outra vez)
                                               quando o resultado é
                                               materialmente diferente
           -> loop_detected (mesma chave já   M17 — mesmo um replan
              vista no histórico)?                "material" não desbloqueia
                                               um ciclo já visto
           -> nenhum dos dois desbloqueia?    TaskState.FAILED honesto,
                                               evento execution.escalated
 -> _validate()/_self_review()                já existiam (M1/§12); M16
                                               continua dona da ronda de
                                               reparação simples (retryable
                                               outcomes) — nunca substituída

TaskManager.resume()
 -> fingerprint de confirmação pendente       já existia (M?) — stale
                                               força re-confirmação
 -> execution_controller.revalidate_          M17 — ficheiro de um passo
    before_resume()                           DONE desapareceu? capability
                                               já exigida deixou de ter
                                               provider? SÓ detecta, nunca
                                               corrige sozinho
 -> run() de novo                             a razão da staleness (se
                                               houver) alimenta o reason do
                                               replan trigger="resume"
```

## Ownership (nunca cruzado)

| Módulo | Dono de | Nunca decide |
|---|---|---|
| `executive.py` | goal/success_criteria/uncertainty | estratégia, execução |
| `adaptive_planner.py` | estratégia/skill/team_mode; QUANDO um replaneamento é material | autorização, correcção, execução real |
| `execution_controller.py` | progresso/estagnação/checkpoints/orçamentos/revalidação ao resumir | goal, estratégia, autorização, correcção |
| `runtime.py` (`_execute`) | execução real dos `Step`, OBSERVE→ACT→VERIFY | estratégia (só invoca `_replan()`) |
| `policy.py` | autorização de CADA tool call, sempre a partir de tool+args reais | nunca a partir de texto de plano/thought |
| `validation.py` | correcção do resultado | estratégia, autorização |
| `memory_governance.py`/`skill_governance.py` | o que é promovido/reforçado no fim | autorização, execução |

## Estado (task.context)

`task.context["execution"]` (novo, `execution_controller.state()`):
`consecutive_failures`, `last_failure_signature`, `total_failures`,
`total_retries`, `replans`, `checkpoints`, `started_at`, `last_updated`.
Mesma convenção de `task.context["executive"]`/`["team"]`/`["planning"]` —
desaparece com o lifecycle da Task, nunca persiste fora dela.

`task.context["planning"]["history"]` (M16, estendido pela M17): cada
entrada de `replan()` agora inclui `material_key` (a tupla de
`strategy/complexity/skill_id/skill_action/team_mode/evidence_requirement`
ANTES da recomputação) e `material` (bool) — é essa chave que permite
detectar ciclos sem comparar strings de estratégia directamente.

## OBSERVE → ACT → VERIFY

O loop já existia (`_execute()`, M8): ACT é `spec.run(args, tctx)`; OBSERVE
é `step.output`/`step.error`; VERIFY é `_validate()` no fim da task. A M17
acrescenta um OBSERVE intermédio, por passo, que nenhum módulo anterior
fazia: `execution_controller.record_step_outcome(task, step)` classifica o
resultado (sucesso reseta a assinatura de falha; falha acumula-a) — sem
isto, "estagnação" não tinha um sinal objectivo para se basear.

## Checkpoints

A persistência real nunca mudou: `self.store.save(task)` continua a
correr depois de CADA passo (DENY/SKIPPED/tool desconhecida/passo real),
exactamente como desde a M8. O que a M17 acrescenta é OBSERVABILIDADE
estruturada numa fronteira significativa (passo real executado, não
DENY/SKIPPED triviais): `execution_controller.checkpoint_summary()` produz
um resumo LIMITADO (task_id/plan_version/current_step/steps_done/
steps_failed/uncertainty/pending_confirmation/replans/consecutive_failures
— nunca output/erro em bruto, nunca segredos) emitido como evento
`execution.checkpoint`.

## Resume + revalidação de estado obsoleto

`TaskManager.resume()` (agent/taskmanager.py) já revalidava a confirmação
pendente por fingerprint (staleness pré-M17). A M17 acrescenta
`execution_controller.revalidate_before_resume()`, puramente de leitura:

1. para cada `Step` `DONE` com `tool == "write_file"`, confirma que
   `Path(...).exists()` continua verdadeiro (nunca conteúdo/hash — isso
   reinventaria idempotência que a tool nunca garantiu);
2. se a task já tinha `routed` (capabilities exigidas), confirma
   `capability_readiness()` (World Model, já existente) continua "tudo
   pronto".

Se algo estiver obsoleto, o motivo (`reasons`, nomes de ficheiro já
redigidos porque vêm de `step.args` já seguro) é logado
(`execution.stale_state`) e alimenta o `reason` do replaneamento que
`AgentRuntime.run()` já faz sempre que é invocado com um
`task.context["planning"]` pré-existente — NUNCA corrige nada sozinho
(sem rollback automático, sem reescrever o ficheiro apagado, sem repetir a
tool). É o chamador (o próprio ciclo de replaneamento) que decide se a
mudança é material.

## Falhas -> resposta

| Classe (observável neste ponto do pipeline) | Resposta |
|---|---|
| falha de tool isolada (nunca repetida) | nenhuma acção especial — o loop de `next_action()` decide o próximo passo |
| N falhas consecutivas, MESMA assinatura (estagnação) | `_replan()` — se material, novo plano; senão, FAILED honesto |
| orçamento de replans esgotado (`max_replans`) | FAILED honesto, sem tentar replanear |
| ciclo de replaneamento (chave material já vista) | FAILED honesto, mesmo que o replan mais recente fosse "material" |
| `Decision.DENY`/`CONFIRM` recusado | `StepStatus.BLOCKED`/`SKIPPED` — nunca conta como candidato a retry automático fora do mecanismo de estagnação já existente |
| infra/modelo (excepção não apanhada) | `TaskState.FAILED` imediato (protecção pré-M17, `run()`) — nunca chega ao execution_controller |

## Replaneamento

`agent/adaptive_planner.py::replan()` recomputa `decide_strategy()` com os
sinais ACTUAIS e só avança `plan_version`/substitui a decisão quando pelo
menos uma das `_MATERIAL_KEYS` (`strategy/complexity/skill_id/
skill_action/team_mode/evidence_requirement`) mudou — nunca por
`rationale`/`signals`/latência, que variam sempre. `AgentRuntime._replan()`
(agent/runtime.py) é o único chamador que decide o que fazer com o
resultado: reseta os contadores de estagnação e chama `_plan()` outra vez
(gerando um `task.plan` novo, `task.steps` nunca tocado) quando
`replanned=True`; caso contrário não faz nada além de registar.

Dois pontos de entrada:
1. **Estagnação** (`trigger="stagnation"`, dentro de `_execute()`).
2. **Resume/segunda passagem por `run()`** (`trigger="resume"`) — nunca
   mais um `decide_strategy()` do zero quando já existe uma decisão
   anterior (o bug de "silent reset" descrito em PORQUE É QUE ISTO É
   PRECISO).

`task.context["team_mode"]` (que ramo de execução corre — single-agent vs
`TeamCoordinator`) é **deliberadamente nunca alterado** por um
replaneamento, mesmo quando a nova decisão sugere `team_mode=True`: trocar
de single-agent para equipa a meio de uma task já iniciada exigiria
TeamCoordinator entender `task.steps` já preenchidos por um caminho que ele
não geriu — fora do âmbito desta missão, e verificado por teste
(`test_team_mode_signal_in_a_replan_never_switches_the_running_task`).

## Protecção de ciclo (loop de replaneamento)

`replan()` computa `loop_detected`: a nova chave material já apareceu no
histórico desta task? Devolve o sinal ao chamador, nunca decide sozinho —
`_execute()` trata `loop_detected=True` exactamente como `replanned=False`
(escalar para FAILED), mesmo quando o replaneamento mais recente É
material. Sem isto, um controlador podia alternar para sempre entre 2-3
estratégias (`v1 DIRECT -> v2 TEAM -> v3 DIRECT -> ...`), cada ronda
"material" o suficiente para nunca esgotar `max_replans` por
não-materialidade.

## Orçamentos

Dois campos novos em `AgentConfig` (agent/config.py), mesma convenção de
`max_steps`/`AI_MAX_STEPS`: `max_replans` (env `AI_MAX_REPLANS`, default
3) e `max_consecutive_failures` (env `AI_MAX_CONSECUTIVE_FAILURES`, default
3). Nunca um segundo `max_steps` — orçamentos COMPLEMENTARES, verificados
por `execution_controller.budget_exhausted()`/`detect_stagnation()`.

## Contexto (Preflight B, fechado nesta missão)

`_plan()` (agent/runtime.py) passa a usar `compile_context()` como o
`knowledge_block` REAL — mas só quando há evidência WARM/COLD genuína além
do bloco HOT obrigatório (`len(compiled.blocks) > 1`), preservando o
comportamento exacto de "nada retrieved" para as tasks que não têm
memória/RAG/documentos/skill a acompanhar. Provado contra Ollama+Qdrant
reais em `tests/context_compiler_workloads.py`: um facto guardado só em
memória chega a `make_plan()` via `compile_context()` — os 4 checks
estruturais (`knowledge_block` não vazio, bloco HOT presente, evidência
WARM presente, `est_tokens>0`) passam sempre. O 5º check ("o modelo usou o
facto na resposta final") depende do próprio LLM local reproduzir o facto
em prosa livre — não determinístico (achado do `verifier` adversarial:
falhou numa de duas execuções seguidas), por isso NÃO é tratado como prova
de encaminhamento (essa é o achado estrutural, sempre estável), só como
indício adicional quando passa.

## Observabilidade

Eventos novos (`agent.logging.EventLog`), sempre com campos estruturados
limitados (enumerados curtos, contagens, booleanos — nunca
request/procedure/conteúdo de memória em bruto):

- `execution.checkpoint` — `checkpoint_summary()` a cada passo real executado.
- `execution.replan` — `trigger/replanned/material/loop_detected/strategy/previous_strategy`.
- `execution.escalated` — `reason/consecutive_failures/budget_exhausted/loop_detected`.
- `execution.stale_state` — `reasons` (nomes de ficheiro/capabilities já redigidos).

## Segurança — invariantes verificados (tests/test_m17_security.py)

- **skill != permissão**: uma skill "adoptada" via replaneamento nunca faz
  o passo seguinte saltar `PolicyEngine` — o mesmo `CONFIRM`/`DENY` de
  sempre.
- **memória/plano != autoridade/autorização**: risco e decisão de UMA tool
  vêm sempre de `tool+args` reais (`agent/policy.py`), nunca do texto
  livre do `thought`/plano — mesmo com uma instrução de prompt injection
  explícita embutida no `thought`.
- **checkpoint != estado externo confiável**: `revalidate_before_resume()`
  é puramente de leitura — nenhum teste encontrou escrita/remoção como
  efeito colateral.
- **resume != permissão automática para repetir efeitos secundários**: um
  ficheiro apagado entre pausa e resume fica detectado e logado, nunca
  recriado sozinho.
- **replaneamento nunca contorna confirmação**: `Decision.CONFIRM` é
  resolvido SINCRONAMENTE dentro do próprio passo (`self.confirm()`) —
  nunca passa pelo checkpoint de estagnação do topo do loop; recusar um
  comando destrutivo 3x seguidas escala para FAILED honesto, o comando
  nunca corre.

## Benchmark (`tests/benchmark_long_horizon.py`)

Parte A (determinística, 12/12 categorias A-L: estagnação detectada/ainda
não/nunca por falhas distintas, orçamento dentro/esgotado, replan
material/não-material, ciclo detectado, checkpoint limitado sem fugas,
staleness de ficheiro/capability/nada). Parte B (real, Ollama local, n=3):
workload "recovery" (aponta a um ficheiro inexistente) terminou sempre
honestamente (`COMPLETED`, sem `escalated`); o número de replans
observado variou entre execuções (0 numa repetição, 1 noutra) porque
depende do LLM local insistir ou não no mesmo `read_file` — variância do
modelo, não do mecanismo (o mecanismo em si tem cobertura determinística
100% na Parte A e em `tests/test_m17_execution.py`). O valor real desta
parte é confirmar que o loop nunca fica preso nem falha silenciosamente
com um LLM real, não medir a frequência de replans em produção (amostra
pequena demais para isso — ver LIMITAÇÕES).

## Regressão

`python -m pytest`: **936 passed, 0 failed** (896 base M16 + 40 novos
testes M17: `test_execution_controller.py` 20, `test_m17_execution.py` 8,
`test_m17_security.py` 7, `test_adaptive_planner.py::TestReplan` 5). Nenhum
teste pré-existente mudou de comportamento.

**Achado do `verifier` adversarial (subagente, antes deste commit) e
correcção aplicada:** um replaneamento material disparado por estagnação
chama `self._plan()` (que marca `task.status = TaskState.PLANNING`) mas
nada repunha `RUNNING` depois — a task ficava presa em `PLANNING` pelo
resto da execução, apesar de continuar a correr `Step`s reais. Impacto
real: `TaskManager.pause()`/`cancel()` tratam `PLANNING` como "sem loop
activo" e escrevem `PAUSED`/`CANCELLED` directamente no store por um
atalho — um pedido de pause/cancel de outro processo durante um
replaneamento por estagnação produzia um evento falso/prematuro,
divergente do que a task continuava mesmo a fazer. Corrigido repondo
`TaskState.RUNNING`/fase `EXECUTING` logo a seguir ao replaneamento bem
sucedido (`agent/runtime.py`, bloco de estagnação em `_execute()`). Coberto
por `test_status_never_stuck_in_planning_after_a_material_replan`,
confirmado a falhar sem a correcção antes de a reaplicar. `ai doctor` — plataforma
saudável.

## Limitações (só as demonstradas pela implementação/testes)

1. **Nenhum `TaskState` novo foi criado** (ex.: `ESCALATED`). Estagnação
   irrecuperável resolve-se em `TaskState.FAILED` (com `execution.escalated`
   e a razão em `task.errors`), reusando o estado terminal já consumido em
   toda a plataforma (CLI/JobManager/memory_governance/skill_governance) —
   decisão deliberada: o brief exige que todo estado novo tenha um
   consumidor real, e nenhum foi encontrado que `FAILED` já não cobrisse
   honestamente.
2. **`team_mode` nunca muda a meio de uma task.** Um replaneamento que
   sugira equipa numa task que começou single-agent fica só registado em
   `task.context["planning"]["team_mode"]` (observabilidade) — o ramo de
   execução real nunca troca. Ver ARQUITECTURA/REPLANEAMENTO.
3. **`detect_stagnation()` só olha à ASSINATURA tool+erro truncada (120
   caracteres).** Duas falhas com a mesma tool e um erro que difere só
   depois do caractere 120 são tratadas como a mesma assinatura — decisão
   deliberada (erros longos tendem a repetir o essencial no início;
   comparar strings inteiras penalizaria timestamps/paths variáveis dentro
   do próprio erro).
4. **`revalidate_before_resume()` só cobre `write_file` e capabilities.**
   Não deteta, por exemplo, um `run_command` cujo efeito no sistema (não
   um ficheiro) tenha sido revertido externamente — não há um sinal
   genérico de "efeito de comando ainda válido" na plataforma para
   reusar; inventar um seria um novo mecanismo de verificação, fora do
   âmbito de "revalidar SÓ o que já é observável".
5. **Benchmark Parte B tem amostra pequena (n=3), como a M16.** Suficiente
   para demonstrar que o replaneamento real acontece fora de testes
   mockados, longe de suficiente para uma afirmação estatística sobre a
   frequência de estagnação em produção.
6. **`max_replans` conta TODAS as entradas de `history`**, incluindo as de
   `_self_review()` (M16, sempre "material" por construção) — não separa
   "tentativas de replaneamento M17" de "rondas de reparação M16". Um
   `_self_review()` que já usou 2 das 3 rondas de orçamento deixa só 1
   replaneamento de estagnação disponível. Decisão deliberada: um único
   orçamento de "quantas vezes esta task já foi reconsiderada", sem
   duplicar contadores por origem.

## O que a M17 NÃO é

Não é um scheduler de jobs (isso continua em `agent/jobs.py`, sem
alterações), não é uma segunda persistência, não introduz rollback
automático nem correcção autónoma de estado externo, não decide
autorização (isso é sempre `PolicyEngine`), e não substitui o julgamento
humano nas confirmações de risco elevado — só garante que o loop de
execução sabe, a qualquer momento, responder com factos (nunca inventados)
a "qual é o objectivo, o que já está verificado, o que falta, qual é o
plano actual, porque é que a próxima acção se justifica, que evidência a
suporta, o que acontece se falhar, e quando é que isto pára".
