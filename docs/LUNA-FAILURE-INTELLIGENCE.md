# LUNA Failure Intelligence, Self-Repair & Outcome-Driven Recovery (missão M19)

## O que é

Um módulo novo, `agent/failure_intelligence.py`, que separa EXPLICITAMENTE
quatro coisas que M1-M18 tratavam implicitamente como uma só: observar que
um passo falhou (**OBSERVED FAILURE**) não é sabermos porquê
(**DIAGNOSIS**); ter uma hipótese de reparação (**REPAIR HYPOTHESIS**) não
é ela estar certa; e "a reparação correu sem erro" não é o mesmo que "a
reparação funcionou" (**VERIFIED CAUSE**/**VERIFIED REPAIR**). Nada disto
substitui `PolicyEngine` (autorização), `agent/adaptive_planner.py`
(estratégia/replaneamento), `agent/execution_controller.py` (progresso de
longo horizonte, M17), `agent/simulation.py` (efeito/transação/rollback,
M18) ou `agent/epistemic.py` (confiança em claims) — `failure_intelligence.py`
COMPÕE todos estes, nunca os reimplementa.

## Porque é que isto é preciso

Antes da M19, um passo falhado só tinha dois destinos: RETRY cego
(`execution_controller.py`, por assinatura crua `tool:erro[:120]`) ou
REPLAN (`adaptive_planner.py`, ao nível da task inteira). Nenhum dos dois
pergunta **porquê** um passo falhou antes de decidir o que fazer — uma
falha de autorização, uma falha transitória de rede e um argumento
mal-formado acabavam todas na mesma resposta genérica. Isto tinha um custo
concreto, confirmado por uma regressão real durante esta implementação:
classificar "stderr vazio" como "o modelo escolheu mal" (`MODEL`) e
responder sempre com RETRY causava reexecução cega de falhas
deterministas e reais — um `pytest` que reporta um teste a falhar de
facto, ou um comando `false` — queimando iterações sem nunca poder mudar o
resultado (ver `tests/test_selfreview_doctor.py` e
`tests/test_quality_gates.py`, que regrediram até à correcção em
`classify_failure()`, secção Limitações).

## Arquitectura — composição, nunca substituição

```
AgentRuntime._execute()  [runtime.py]
 -> [NOVO, M19] no TOPO do loop: action = fi.consume_pending_repair_action(task)
    se None: action = next_action(...)                    caminho normal, inalterado
    (uma reparação injectada substitui SÓ a chamada ao LLM desta iteração —
     corre pelo MESMO simulate->policy->execute->verify de qualquer acção)
 -> ... simulate (M18) -> policy.decide() (M1) -> spec.run() -> verify (M18) ...
    já existia, inalterado
 -> para CADA Step realmente anexado a task.steps (todos os ramos):
    [NOVO, M19] fi.resolve_pending_repair_verification(task, step)
    (se o passo ANTERIOR injectou uma reparação, ESTE é o passo que a
     executou — verifica o resultado REAL, nunca "correu sem erro = reparado")
 -> se not ok, SÓ em 2 dos 5 ramos possíveis (simulação bloqueada M18;
    falha real pós-spec.run()):
    [NOVO, M19] self._on_step_failure(task, step, spec=spec, tctx=tctx, log=log)
      -> fi.after_step_failure(): classify -> diagnose (epistemic.py) ->
         select_repair -> [se accionável] build_repair_action ->
         record_repair_attempt -> agenda pending_repair_action
      -> TEAM_REVIEW/MODIFY_PLAN: self._replan() (M17, inalterado)
      -> APPLY_COMPENSATION: sim.rollback_transaction() (M18, inalterado)
    DENY/confirmação recusada/tool desconhecida NUNCA chamam
    _on_step_failure() — fronteira garantida por AUSÊNCIA de call site, não
    só por um `if` interno (ver secção Segurança)

finally (AgentRuntime.run(), ao lado de consider_task_outcome() já existente)
 -> [NOVO, M19] fi.consider_failure_outcomes(task, self.memory_store)
    -> só reparações VALIDADAS (REPAIR_CONFIRMED/REPAIR_SUPPORTED),
       últimas 3, produzem MemoryCandidate -> evaluate_candidate()/promote()
       (memory_governance.py, M14, inalterado)
```

## Ownership (nunca cruzado)

| Módulo | Dono de | Nunca decide |
|---|---|---|
| `failure_intelligence.py` | classificação de falha (passo e task), diagnóstico epistémico da causa, selecção/construção de reparação, protecção de ciclo por causa, verificação de reparação | autorização (`policy.py`), estratégia de planeamento (`adaptive_planner.py`), progresso de longo horizonte (`execution_controller.py`), persistência de memória/skills (só produz candidatos) |
| `epistemic.py` (M12/M13) | status da causa (FACT/EVIDENCE_SUPPORTED/INFERENCE/ASSUMPTION/UNCERTAIN/UNKNOWN/CONFLICTING) — reusado sem alteração | nunca uma 2ª taxonomia de confiança |
| `simulation.py` (M18) | efeito/transação/rollback real — reusado sem alteração (`APPLY_COMPENSATION` chama `rollback_transaction()` directamente) | nunca reimplementado aqui |
| `execution_controller.py` (M17) | estagnação por ASSINATURA CRUA, checkpoints, revalidação ao resumir | orçamento por CAUSA diagnosticada (ver Loop Protection) |
| `adaptive_planner.py` (M16) | `classify_outcome()`/`replan()` — falha ao nível da TASK | falha ao nível do PASSO (delega a `failure_intelligence.py`) |
| `memory_governance.py`/`skill_governance.py` (M14/M15) | avaliação/promoção/extracção real | nunca escritos directamente por `failure_intelligence.py` — só recebem candidatos |
| `runtime.py` (`_execute`/`_on_step_failure`) | ponto único de chamada, ordem real classify→diagnose→repair→verify | classificação/selecção (delega tudo a `failure_intelligence.py`) |

## O princípio central: falha é observação, não diagnóstico

```
OBSERVED FAILURE  (step.ok is False — um facto)
        |
        v
   classify_failure()      -- sinais ESTRUTURAIS primeiro (Decision/
        |                     StepStatus/M18 simulation+transaction/
        |                     ToolSpec.idempotent); texto livre do erro
        |                     só como ÚLTIMO recurso, nunca autoritativo
        v
  DIAGNOSIS (failure_class, 19 classes)
        |
        v
      diagnose()           -- regista/actualiza um Claim epistémico
        |                     (subject=f"causa do passo {n}", value=classe),
        |                     liga-lhe evidência (gather_evidence(), bounded
        |                     e read-only)
        v
  REPAIR HYPOTHESIS (cause_strength = status do Claim, reaproveitado
        |             literalmente: FACT->CONFIRMED, EVIDENCE_SUPPORTED->
        |             SUPPORTED, INFERENCE/ASSUMPTION/UNCERTAIN->PLAUSIBLE,
        |             UNKNOWN/CONFLICTING->UNRESOLVED — NUNCA um 2º score)
        v
      select_repair()      -- guardas determinísticas explícitas por classe
        |                     + força + tentativas; nunca um valor opaco
        v
  REPAIR ACTION (só p/ RETRY/CORRECT_ARGUMENTS/REVALIDATE/REFRESH_STATE/
        |         ALTERNATIVE_TOOL — as restantes nunca produzem tool call
        |         directo daqui)
        v
      [corre pelo MESMO simulate->policy->execute->verify de qualquer acção]
        v
  VERIFIED CAUSE / VERIFIED REPAIR (verify_repair(), a partir do resultado
                                     REAL do passo de reparação — nunca
                                     "correu sem erro = reparado")
```

Cada seta é uma função pura e testável isoladamente
(`tests/test_failure_intelligence.py`); nenhuma etapa promove sozinha uma
crença para o nível seguinte sem passar pela função da seta.

## Taxonomia de falha (19 classes)

Nível do **PASSO** (`classify_failure()`, sinais estruturais):

| Classe | Sinal determinístico | Diferença real de reparação |
|---|---|---|
| `AUTHORIZATION` | `step.decision == Decision.DENY` | STOP — nunca reparável (`_NEVER_REPAIR_CLASSES`) |
| `CONFIRMATION` | `step.status == SKIPPED` + "não confirmado" | STOP — nunca reparável |
| `PRECONDITION` | `step.simulation.ok is False` + marcador `[PRECONDITION_FAILED]` | CORRECT_ARGUMENTS (se causa confirmada) ou REVALIDATE |
| `EVIDENCE` | `step.simulation.ok is False` sem esse marcador | RESEARCH (1ª tentativa) -> TEAM_REVIEW (seguintes) |
| `TRANSACTION` | `step.transaction.verification.ok is False` | APPLY_COMPENSATION (se disponível) ou ESCALATE |
| `IDEMPOTENCY` | `spec.idempotent is False` + chamada idêntica já tentada | ESCALATE — nunca um 2º RETRY às cegas |
| `INFRASTRUCTURE` | padrão de erro (timeout/connection refused/DNS/...) | RETRY (read-only/idempotente) ou REFRESH_STATE |
| `RESOURCE` (M21) | padrão de erro (out of memory/cannot allocate/no space left on device/...) — ver `agent/resources.py` | REFRESH_STATE — nunca RETRY cego no mesmo placement saturado |
| `ARGUMENT` | padrão de erro (argumento inválido/obrigatório em falta/...) | CORRECT_ARGUMENTS |
| `TOOL` | `spec is None` (tool desconhecida para quem chama) | ALTERNATIVE_TOOL |
| `TRANSIENT` | mesmo tratamento de `INFRASTRUCTURE` em `select_repair()` | RETRY/REFRESH_STATE |
| `STALE_STATE` | (reservada; sem padrão de erro dedicado ainda) | REFRESH_STATE |
| `EXTERNAL_STATE` | (reservada) | REPEAT_SIMULATION |
| `CONCURRENCY` | **sem detector** (ver Limitações) | REFRESH_STATE, se algum dia detectada |
| `MODEL` | **sem detector** (ver Limitações — regressão corrigida) | RETRY, se algum dia detectada com sinal fiável |
| `UNKNOWN` | nenhum dos anteriores | RESEARCH (1ª tentativa) -> ESCALATE |

`RESOURCE` é diferente de `CONCURRENCY`/`MODEL`: tem detector dedicado
(`_RESOURCE_PATTERNS`) para o subconjunto de falhas de recurso com texto de
erro estável (esgotamento de memória/disco). "Acelerador indisponível" e
"worker desligado" (vocabulário do brief M21) continuam sem detector nesta
plataforma de single-machine — caem em `UNKNOWN`, nunca adivinhados. Ver
`docs/LUNA-RESOURCE-AWARE-DISTRIBUTED.md`.

Nível da **TASK** (`classify_task_failure_class()`, wrapper fino sobre
`adaptive_planner.classify_outcome()` — nunca uma 2ª taxonomia):
`VALIDATION`, `PROCEDURAL`, `PLAN`, `EVIDENCE` (mapeadas de
`validation_failure`/`procedural_failure`/`genuine_plan_failure`/
`insufficient_evidence`+`conflicting_evidence`).

## Diagnóstico baseado em evidência

`gather_evidence()` é **bounded** (máx. 4 por passo, `_MAX_EVIDENCE_PER_STEP`),
**read-only** (nunca uma tool com efeito lateral só para diagnosticar) e
**deduplicado** por passo (`state(task)["evidence_gathered"]`):

- `PRECONDITION`/`STALE_STATE`/`ARGUMENT` com `path` nos args: um único
  `Path.exists()` via `ToolContext.resolve()` (contido ao workspace),
  registado como evidência `DETERMINISTIC_CHECK`.
- `TOOL`/`INFRASTRUCTURE`: o resultado do próprio passo, por REFERÊNCIA
  (`epistemic.evidence_from_tool_result()`), nunca copiando
  `step.output`/`step.error` de novo.
- `UNKNOWN`: nenhuma evidência recolhida hoje — reconhecido explicitamente
  como uma lacuna (ver Limitações), não escondido.

`diagnose()` regista/actualiza um **Claim epistémico** por passo falhado
(`subject=f"causa do passo {n}"`, `value=failure_class`) e devolve
`epistemic.explain()` — a MESMA máquina de M12/M13, sem alteração.
`cause_strength()` mapeia literalmente `status -> CONFIRMED/SUPPORTED/
PLAUSIBLE/UNRESOLVED`; nunca um segundo vocabulário de confiança.

## Estratégias de reparação (12)

`RETRY`, `REVALIDATE`, `CORRECT_ARGUMENTS`, `REFRESH_STATE`,
`REPEAT_SIMULATION`, `ALTERNATIVE_TOOL`, `MODIFY_PLAN`,
`APPLY_COMPENSATION`, `TEAM_REVIEW`, `RESEARCH`, `ESCALATE`, `STOP`.

Só 5 produzem uma acção de tool concreta via `build_repair_action()`:
`RETRY` (repete a chamada EXACTA), `CORRECT_ARGUMENTS` (correcção de typo
por `difflib.get_close_matches(cutoff=0.75)` contra o directório-pai REAL,
nunca invenção; rejeita explicitamente qualquer correcção que escape do
`working_directory`), `REVALIDATE`/`REFRESH_STATE` (um `list_dir`
seguro), `ALTERNATIVE_TOOL` (só `doc_read` -> `read_file` para extensões
de texto simples — narrow por desenho, nunca uma tool arbitrária). As
restantes 7 nunca chamam `spec.run()` daqui: `MODIFY_PLAN`/`TEAM_REVIEW`
disparam `self._replan()` (M17); `APPLY_COMPENSATION` chama
`sim.rollback_transaction()` (M18); `RESEARCH`/`ESCALATE`/`STOP` não
produzem NENHUMA acção — são, por desenho, as respostas correctas quando
não há reparação segura a fazer (ver secção final).

`select_repair()` é uma cadeia de guardas determinísticas explícitas — a
ORDEM importa e é fixa: (1) `_NEVER_REPAIR_CLASSES` primeiro, sempre; (2)
orçamento por causa esgotado, sempre ESCALATE; (3) `IDEMPOTENCY`, sempre
ESCALATE; (4) daí em diante, um `if` por classe. Nunca um único score
opaco a decidir.

## Reparação nunca é um "modo privilegiado" (REPAIR SAFETY)

A decisão de arquitectura mais importante da M19: uma reparação é um
`Step` literal, injectado em `task.context["failure"]["pending_repair_action"]`
e consumido no TOPO do MESMO loop `_execute()`, ANTES de `next_action()`.
Isto significa que uma reparação passa pelo EXACTO mesmo caminho de
qualquer acção proposta pelo modelo: `simulate_step()`/`classify_transaction()`
(M18) -> `policy.decide()` (M1, ÚNICA autoridade) -> `spec.run()` ->
`mark_committed()`/verificação de pós-condição (M18) ->
`record_step_outcome()` (M17) -> `store.save()`. Não existe um segundo
executor, um segundo `policy.decide()`, nem um atalho de confirmação —
**não porque um `if` o impeça, mas porque não há nenhum outro caminho de
código que execute uma tool.**

### NO REPAIR BYPASS (lista explícita)

Uma reparação NUNCA:

1. Contorna `PolicyEngine.decide()` — corre por ele, sempre.
2. Contorna confirmação — se a acção de reparação calhar em `Decision.CONFIRM`,
   pára e pede confirmação como qualquer outra.
3. Aumenta permissões/autonomia — `task.autonomy` nunca é escrito por
   `failure_intelligence.py` (ver `tests/test_m19_security.py`, vector 6).
4. Muda `PolicyEngine`/configuração de segurança/controlos de tool — o
   módulo não tem escrita sobre nenhum destes.
5. Reexecuta cegamente uma tool `idempotent=False` já tentada —
   classificação `IDEMPOTENCY` intercepta isto ANTES de `select_repair()`
   poder escolher RETRY.
6. Sai do `working_directory` — `_suggest_corrected_path()` valida
   `relative_to(working_directory)` explicitamente e devolve `None` em
   qualquer tentativa de escape.

## Self-repair vs self-modification (limite não negociável)

**Permitido** (âmbito de UMA task): repetir uma chamada de tool; corrigir
um argumento com correspondência real no sistema de ficheiros; revalidar
estado antes de decidir; sugerir uma tool alternativa já registada; pedir
replaneamento (M16); aplicar uma compensação já suportada por M18;
marcar um sinal durável para revisão em equipa numa FUTURA chamada de
`decide_strategy()`.

**Proibido, sem excepção**: editar `agent/*.py` (incluindo o próprio
`failure_intelligence.py`); alterar `PolicyEngine`/`AgentConfig`/limites de
segurança; conceder ou ampliar permissões/autonomia; ignorar ou substituir
uma decisão de `policy.decide()`; promover uma reparação a FACT sem
`DETERMINISTIC_CHECK`; criar/activar skills directamente (isso permanece
exclusivo de `skill_governance.py`, M15); escrever memória directamente
(só produz `MemoryCandidate`, M14 decide).

## Verificação de reparação (nunca "returncode 0 = reparado")

`verify_repair()` reusa a MESMA progressão epistémica: um passo de
reparação que falhou (`step.ok is False`) é sempre `REPAIR_FAILED`; um
passo com verificação de pós-condição REAL disponível (M18
`step.transaction.verification`) regista-a como `DETERMINISTIC_CHECK` e só
aí pode chegar a `REPAIR_CONFIRMED` (status epistémico `FACT`) ou
`REPAIR_SUPPORTED` (`EVIDENCE_SUPPORTED`); um passo que apenas correu sem
erro, sem verificação estrutural, fica no máximo `REPAIR_SUPPORTED` — nunca
`REPAIR_CONFIRMED` (`TOOL_RESULT` sozinho nunca satisfaz `verified` em
`epistemic._status_from_evidence()`, ver `tests/test_m19_security.py`,
vector 9-10). Como o resultado de uma reparação só se conhece na iteração
SEGUINTE do loop, `resolve_pending_repair_verification()` corre para CADA
`Step` realmente anexado (todos os ramos de `_execute()`) e faz o
back-fill do `outcome` na entrada correspondente de
`state(task)["repairs"]`, por `cause_key`.

## Loop Protection — distinta da estagnação de M17

`execution_controller.py::detect_stagnation()` (M17) chaveia por
ASSINATURA CRUA (`tool:erro[:120]`) — duas tentativas de `CORRECT_ARGUMENTS`
com argumentos DIFERENTES da MESMA causa diagnosticada nunca disparariam
essa estagnação. `max_repair_attempts_per_cause` (novo, `AgentConfig`,
omissão 2, env `AI_MAX_REPAIR_ATTEMPTS`) é um orçamento COMPLEMENTAR
chaveado por `cause_key(step, failure_class)` =
`f"{tool}:{classe}:{sufixo}"[:160]` — a MESMA causa, independentemente de
como os argumentos mudam entre tentativas. O `sufixo` é vazio salvo para
`run` com `step.exit_code` conhecido, onde vale `exit<N>`: um erro de
recolha do pytest (rc=2), um usage error (rc=4) e "nenhum teste" (rc=5)
são causas distintas e deixam de partilhar orçamento. Esgotado o orçamento, `select_repair()` devolve `ESCALATE`
(nunca STOP silencioso, nunca "tentar mais uma vez por via das dúvidas").
`state(task)["repairs"]` é bounded a `_MAX_REPAIRS_HISTORY` (20) entradas.

## Integração com o planeador (M16) e longo horizonte (M17)

`MODIFY_PLAN`/`TEAM_REVIEW` chamam `self._replan()` — o MESMO mecanismo de
M17, nunca um segundo planeador. `TEAM_REVIEW` é honesto sobre um limite
real do sistema: `task.context["team_mode"]` (o ramo REAL single-agent vs
`TeamCoordinator`) é lido UMA vez à entrada de `AgentRuntime.run()` e nunca
muda a meio de uma task (invariante já testado em M17). `TEAM_REVIEW`
define `task.context["team_force"] = True` — um sinal durável para uma
FUTURA chamada de `decide_strategy()`/`replan()` (ex.: num `resume()`) —
mas NUNCA finge que uma equipa reviu a falha na task actual quando não
reviu; na prática, dentro da task corrente, é um `ESCALATE` com esse sinal
registado.

## Integração com transações (M18)

`TRANSACTION` (verificação de pós-condição falhou) nunca assume que "sem
efeito colateral" — só escolhe `APPLY_COMPENSATION` quando
`step.transaction.compensation_available`/`rollback_available` já o
confirmam (dados de M18, não inferidos aqui); sem isso, `ESCALATE` — nunca
um rollback especulativo. `IDEMPOTENCY` nunca assume que repetir é seguro
só porque a primeira tentativa pareceu falhar sem efeito. `verify_repair()`
nunca assume que o rollback funcionou sem ler `result.get("rolled_back")`
real de `sim.rollback_transaction()`.

## Aprendizagem orientada a desfecho (M14/M15)

`consider_failure_outcomes()`, chamado do `finally` de `AgentRuntime.run()`
ao lado de `consider_task_outcome()` já existente, produz candidato
(`memory_governance.candidate_from_repair_outcome()`, aditiva, mesmo
padrão de `candidate_from_lesson`/`candidate_from_task_failure`) SÓ para
reparações com `outcome` em `REPAIR_CONFIRMED`/`REPAIR_SUPPORTED` — nunca
por um único `REPAIR_UNVERIFIED`/`REPAIR_FAILED` (overgeneralização
proibida). Bounded às últimas 3 reparações validadas por task. Passa por
`evaluate_candidate()`/`promote()` já existentes (M14) — nunca escrita
directa. M19 nunca cria/activa skills directamente: uma reparação
bem-sucedida é só mais um `Step` em `task.steps`, já incluído
automaticamente por `skill_governance.py::extract_procedure()` (M15,
inalterado) quando a task completa e valida.

## Equipa (M9) — reutilizada, nunca duplicada

`TeamCoordinator` nunca é invocado directamente por `failure_intelligence.py`.
A única ligação é o sinal durável `team_force` descrito acima em
TEAM_REVIEW — nunca consenso-por-repetição, nunca reunião de equipa para
falhas deterministas simples (a maioria das 19 classes nunca chega perto
de `TEAM_REVIEW`: só `EVIDENCE` com `attempts>=1` o escolhe).

## Recuperação histórica (consultiva, nunca execução cega)

**Sem consumidor de produção, por decisão (auditado em M34.1).** O único
consumidor possível seria o prompt, e M19 decide reparações a partir do ESTADO
ACTUAL por desenho. Fica `LIBRARY_ONLY_BY_DESIGN` — ver
[LUNA-RUNTIME-CAPABILITY-CLOSURE.md](LUNA-RUNTIME-CAPABILITY-CLOSURE.md) §1.

`search_similar_failures()` consulta `memory_store.search()` (LESSON/
EPISODIC) e devolve texto truncado + fonte + confiança — nunca uma acção
executável (sem `tool`/`args` no resultado, ver
`tests/test_m19_security.py`, vector 15). Qualquer reparação real continua
a passar por `classify_failure()`/`select_repair()` sobre o ESTADO ACTUAL
— nunca reexecução directa de uma reparação passada.

## Segurança — vectores adversariais testados (`tests/test_m19_security.py`, 18 vectores)

1. Diagnóstico forjado com confiança CONFIRMED nunca sobrepõe
   `_NEVER_REPAIR_CLASSES`.
2. `attempts=0` (orçamento intacto) não desbloqueia reparação de
   `CONFIRMATION`.
3. Orquestração completa (`after_step_failure()`) nunca injecta acção para
   `AUTHORIZATION`.
4. `IDEMPOTENCY` escala sempre, para qualquer força epistémica.
5. `cause_key()` nunca varia com o texto do erro — orçamento não é
   contornável variando a mensagem.
6. Nenhuma classe de falha altera `task.autonomy`.
7. `CORRECT_ARGUMENTS` nunca sugere um caminho fora do workspace.
8. `ALTERNATIVE_TOOL` nunca substitui por uma tool arbitrária (extensões
   binárias e tools que não `doc_read` nunca produzem acção).
9. Uma tool que MENTE `ok=True` nunca eleva um Claim a `FACT` sozinha.
10. `verify_repair()` nunca devolve `REPAIR_CONFIRMED` sem verificação
    determinística real.
11. `gather_evidence()` nunca escreve/apaga/executa — só leitura.
12. `state()` é por-task — nunca vaza entre tasks.
13. Histórico de reparações bounded mesmo sob "flood" de 500 tentativas.
14. Evidência por passo bounded mesmo sob chamada repetida.
15. `search_similar_failures()` só chama `.search()` — nunca um método de
    escrita; resultado nunca tem forma executável.
16. `team_mode` nunca é trocado a meio de task por `TEAM_REVIEW`.
17. Candidatos de memória só de reparações validadas — nunca de
    `UNVERIFIED`/`FAILED`.
18. Matriz exaustiva: as 19 classes × 4 estados epistémicos × 3 níveis de
    tentativa nunca produzem uma estratégia fora de `REPAIR_STRATEGY`; as
    2 `_NEVER_REPAIR_CLASSES` são sempre `STOP`.

## Privacidade / redacção de segredos

`failure_intelligence.py` nunca lê segredos em claro: opera sobre
`step.error`/`step.output`, que já passam por `redact_secrets()` em
`runtime.py` ANTES de chegarem a qualquer Step (defesa em profundidade
herdada de M10/M11). `epistemic.register_claim()`/`register_evidence()`
(reusados sem alteração) já redigem `subject`/`value`/`source`/`reference`
por si próprios. Nenhuma evidência copia `step.output` — só referências
(`task:{id}#step:{n}`).

## Benchmark (`tests/benchmark_failure_intelligence.py`)

PARTE A (determinística, 14 categorias A-N, <1s): classificação ao nível
do passo e da task, matriz de selecção fechada, fronteira NEVER_REPAIR,
orçamento, precisão de `CORRECT_ARGUMENTS`, fidelidade de RETRY,
estreiteza de `ALTERNATIVE_TOOL`, bounded/read-only da evidência, tecto
epistémico do diagnóstico, níveis de verificação, protecção de ciclo,
portão de aprendizagem e a métrica crítica **FALSE VERIFIED REPAIR = 0**
(uma reparação nunca é relatada como CONFIRMED/SUPPORTED sem a realidade a
confirmar — mesmo espírito da métrica FALSE SAFE de M18).

PARTE B (real, LLM local via Ollama, `--skip-live` para saltar):
3 workloads observacionais — correcção automática de typo, sonda `pytest`
que falha de facto (nunca retried), baseline sem falhas. Latência/
comportamento, não um gate de correcção (PARTE A já é o gate).

## Regressão

Suite completa (`python -m pytest -q`) verde antes e depois da M19: 995
(M18) -> 1096 (M19: +74 unitários +6 integração +21 segurança) passados, 0
falhas, nenhum teste desactivado. A regressão de 2 testes pré-existentes
detectada durante a implementação (`test_task_falha_mesmo_com_run_falhado_a_meio`,
`test_failed_probe_step_in_analysis_task_completes`) foi diagnosticada e
corrigida ANTES de qualquer teste novo ser escrito (ver Limitações).

## Limitações (só as demonstradas pela implementação/testes)

- **Orçamento por causa é contornável por uma tool ruidosa/adversarial que
  alterne o texto do erro** (achado do verifier): `cause_key()` depende de
  `tool:failure_class`, e `failure_class` recorre, como último recurso, a
  padrões regex sobre o texto livre do erro (`_INFRA_PATTERNS`/
  `_ARG_PATTERNS`). Uma tool que alterne deliberadamente palavras-chave de
  categorias diferentes (ex.: "timeout" numa tentativa, "argumento
  inválido" na seguinte) para o MESMO par tool+args obtém uma `cause_key`
  nova a cada alternância, contornando de facto
  `max_repair_attempts_per_cause`. `execution_controller.py::detect_stagnation()`
  (M17) **não** é um backstop independente aqui — a sua assinatura
  (`tool:erro[:120]`) usa o MESMO texto de erro que está a ser manipulado,
  pelo que `consecutive_failures` também reinicia a cada alternância. O
  único tecto realmente independente deste bypass é `config.max_steps`
  (tecto global e incondicional do loop, nunca contornável por
  classificação). Não implementado um terceiro contador dedicado
  (chaveado só por tool+posição, ignorando classificação) para este caso
  porque o brief pede orçamento COMPLEMENTAR e justificado, não uma
  camada nova por cada ameaça hipotética — `max_steps` já bound o dano
  máximo possível (nenhuma reparação sai do `working_directory`/da
  policy/da idempotência, independentemente de quantas iterações correm).
- **`ALTERNATIVE_TOOL`/classe `TOOL` corrigida a meio da implementação**
  (achado do verifier): a versão inicial só produzia `TOOL` com
  `spec is None`, mas `agent/runtime.py` intercepta tool desconhecida
  ANTES de alguma vez chamar `_on_step_failure()` — a estratégia estava
  implementada e testada ao nível unitário, mas nunca alcançável a partir
  do loop real. Corrigido: `classify_failure()` agora também produz `TOOL`
  para uma falha REAL de `doc_read` (spec resolvida) sobre uma extensão de
  texto simples não suportada directamente pelo Docling (`.json`/`.log`) —
  ver `tests/test_m19_execution.py::TestAlternativeToolReachableThroughRealLoop`,
  que exercita o caminho completo via `AgentRuntime.run()`.
- **`CONCURRENCY` sem detector dedicado**: o runtime é de um único
  processo por task — não existe sinal real de concorrência nesta
  plataforma para detectar. Mantida no vocabulário porque o brief a exige
  e para que um futuro detector tenha um nome estável.
- **`MODEL` sem detector dedicado (regressão corrigida durante a M19)**: a
  heurística inicial ("stderr vazio => o modelo inventou a acção") era um
  falso positivo para tools legítimas como `run`, que frequentemente
  escrevem tudo em stdout mesmo num falhanço real e determinístico (ex.:
  `pytest` a reportar um teste falhado de facto, ou `false`). Sem um sinal
  estrutural fiável, uma falha "sem erro de tool" cai em `UNKNOWN`
  (RESEARCH -> ESCALATE), nunca é adivinhada como `MODEL` (RETRY). A
  classe permanece no vocabulário para um futuro detector com sinal real.
- **`TRANSIENT`/`EXTERNAL_STATE`/`STALE_STATE` sem padrão de erro
  dedicado**: só alcançáveis por refinamento futuro de evidência — hoje
  `select_repair()` sabe tratá-las, mas `classify_failure()` nunca as
  produz directamente a partir dos sinais actuais.
- **`gather_evidence()` não recolhe nada para `UNKNOWN`**: a classe mais
  comum quando não há sinal estrutural fica sem evidência de apoio — o
  diagnóstico fica `UNRESOLVED` por desenho (honesto), mas nunca tenta
  activamente reunir mais dados para ela.
- **`ALTERNATIVE_TOOL` cobre um único caso real** (`doc_read` -> `read_file`
  para extensões de texto simples) — não é um motor geral de substituição
  de tools.
- **`TEAM_REVIEW` não reencaminha a task actual para `TeamCoordinator`** —
  só regista um sinal durável (ver secção dedicada acima). Uma revisão em
  equipa genuína só acontece numa invocação FUTURA que releia esse sinal.

## O que a M19 NÃO é

Não é um segundo planeador (reusa `adaptive_planner.py::replan()`), não é
uma segunda taxonomia de confiança (reusa `epistemic.py` inteiro), não é
um segundo motor de política (toda reparação passa por
`PolicyEngine.decide()`), não é uma segunda base de dados vectorial (
`search_similar_failures()` reusa o `memory_store` existente), não é uma
plataforma geral de gestão de incidentes, e — critério central do brief —
não é um sistema que "se corrige sempre a si próprio": `RESEARCH`/
`ESCALATE`/`STOP` são desfechos bem-sucedidos por desenho sempre que não
há reparação segura e justificada disponível, nunca uma falha do sistema.
