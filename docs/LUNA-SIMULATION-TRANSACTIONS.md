# LUNA Simulation, Rehearsal & Transactional Execution (missão M18)

## O que é

Um módulo novo, `agent/simulation.py`, que torna EXPLÍCITO um conjunto de
distinções que a M1-M17 já respeitava implicitamente mas nunca nomeava:
simular um passo não é autorizá-lo; ensaiar (rehearsal) uma acção não
produz efeito real; classificar uma transação não é revertê-la; e
verificar uma pós-condição nunca confia cegamente no que a própria tool
diz ter feito. Nada disto substitui `PolicyEngine` (autorização),
`agent/adaptive_planner.py` (estratégia) ou `agent/execution_controller.py`
(progresso de longo horizonte, M17) — `agent/simulation.py` só enriquece o
`Step` com dados determinísticos ANTES de `PolicyEngine.decide()` correr, e
regista bookkeeping de transação DEPOIS de `spec.run()` correr.

## Porque é que isto é preciso

Antes da M18, um `Step` só sabia o que `spec.run()` lhe dizia depois do
facto: nenhuma pré-visualização, nenhuma classificação de reversibilidade,
nenhuma verificação independente de pós-condição. Isto tinha duas
consequências:

1. **Falhas evitáveis só se descobriam depois de já teres tentado** — um
   `delete` de um ficheiro inexistente chegava sempre a `PolicyEngine` e,
   se autorizado, só falhava dentro de `spec.run()`.
2. **"Reversível" era uma afirmação implícita, nunca verificada** — nada
   impedia (nem provava) que um `write_file` sobre um ficheiro existente
   pudesse ser desfeito; simplesmente não se sabia.

A M18 fecha as duas lacunas com mecanismos DETERMINÍSTICOS — nunca texto
livre do LLM a inventar "isto é seguro"/"isto desfaz-se facilmente".

## Arquitectura — composição, nunca substituição

```
AgentRuntime._execute()  [runtime.py]
 -> spec = registry.get(tool)               já existia (M1)
 -> [NOVO, M18] effect = effect_class(spec, args)
    rehearsal = decide_rehearsal(effect, transaction_class, has_preview=...)
    se rehearsal == SIMULATE:
        simulation = simulate_step(spec, args, ctx)     # spec.preview(), NUNCA spec.run()
        se simulation.ok is False:
            step.status = FAILED; classify_execution_failure(simulation)
            APPEND e RETURN — nunca chega a policy.decide() nem a spec.run()
        step.transaction = prepare_transaction(...)      # só p/ REVERSIBLE/COMPENSATABLE
 -> decision = policy.decide(spec, args, ...)          já existia (M1) — ÚNICA autoridade
 -> [DENY/CONFIRM]                                     já existia — nunca contornado por simulação
 -> ok, out, err = spec.run(args, tctx)                já existia — único caminho de efeito real
 -> [NOVO, M18] se step.transaction: mark_committed(step, spec, args, ctx, executed_ok=ok)
    -> verify_postconditions() — Path.is_file()/not Path.exists() REAIS, nunca `ok` da tool
    -> evento transaction.verification_failed se ok=True da tool mas postcondição discorda
 -> record_step_outcome() [execution_controller.py]    já existia (M17), reusado sem alteração
 -> TaskStore.save(task)                               já existia (M8) — ÚNICA checkpoint real

TaskManager.resume()
 -> execution_controller.revalidate_before_resume()    já existia (M17)
    [NOVO, M18] + transação preparada mas nunca committed (processo morto a meio)
    [NOVO, M18] + transação committed mas verificação de pós-condição falhou (efeito parcial)
    -> ambos alimentam o MESMO evento execution.stale_state e o MESMO
       replaneamento trigger="resume" já existente — nenhum mecanismo novo

rollback_transaction() — chamado explicitamente por quem decide reverter
 (nunca automático dentro de _execute())
 -> policy.decide() outra vez sobre a acção COMPENSATÓRIA               MESMA autoridade
 -> [DENY/CONFIRM]                                                       nunca contornado
 -> comp_spec.run() REAL                                                único caminho de efeito
 -> resultado {"rolled_back": bool} DERIVADO do resultado REAL           nunca fabricado
```

## Ownership (nunca cruzado)

| Módulo | Dono de | Nunca decide |
|---|---|---|
| `simulation.py` | classificação de efeito/transação, preview/simulação, decisão de rehearsal, bookkeeping prepare/commit/verify/rollback | autorização, estratégia, progresso de longo horizonte |
| `policy.py` | autorização de CADA tool call (incluindo rollback) | nunca a partir de `simulation.reversibility`/texto livre |
| `execution_controller.py` (M17) | progresso/estagnação/checkpoints/revalidação ao resumir | classificação de transação, rollback |
| `tools.py` | contrato de cada tool (`ToolSpec`), incluindo os novos campos `preview`/`postcondition_verifier`/`idempotent` | simulação/transação (só declara os hooks, `simulation.py` é quem os chama) |
| `runtime.py` (`_execute`) | ordem real SIMULATE → POLICY → EXECUTE → VERIFY | classificação (delega a `simulation.py`) |

## Modos de execução (mínimo, com consumidor real)

Só `ExecutionMode.PREVIEW` (spec.preview() correu; spec.run() nunca foi
chamado) e `ExecutionMode.REAL` (spec.run() correu). `OBSERVE_ONLY`/
`REAL_TRANSACTIONAL`/`REAL_WITH_CONFIRMATION` foram deliberadamente NÃO
implementados: "confirmação" já é `Decision.CONFIRM` (policy.py);
"transacional" já é `TransactionClass` — adicionar um terceiro nome para o
mesmo conceito era exactamente o que o brief pedia para evitar.

## Effect Model

`EffectClass` (`NO_SIDE_EFFECT`/`WRITE`/`PRIVILEGED`/`DESTRUCTIVE`/
`EXTERNAL_MUTATION`/`UNKNOWN_EFFECT`) é derivado, nunca inventado:
`effect_class(spec, args)` usa `spec.read_only` primeiro, senão
`agent.tools.effective_risk(spec, args)` — a MESMA função que
`PolicyEngine` já usa para decidir risco — mapeada 1:1 para `EffectClass`.
Para `run`, isto significa que o efeito reflecte a classificação DINÂMICA
do comando (`classify_command()`), não um valor estático por tool.

## Transaction Model

`TransactionClass` (`ATOMIC`/`REVERSIBLE`/`STAGED`/`COMPENSATABLE`/
`NON_TRANSACTIONAL`/`UNKNOWN`) é função do TOOL **e** dos seus ARGUMENTOS
**e** do estado REAL do filesystem no momento da chamada — nunca uma
propriedade estática por tool. Regras concretas (`classify_transaction()`):

| Situação | Classe | Porquê |
|---|---|---|
| qualquer tool `read_only=True` | `ATOMIC` | já suficientemente atómica pelo próprio contrato |
| `write_file` para um caminho que NÃO existe ainda | `REVERSIBLE` | o inverso é "apagar o que foi criado" — verificável sem ambiguidade |
| `write_file` sobre um caminho JÁ existente | `COMPENSATABLE` | restauro de melhor esforço do conteúdo anterior, nunca garantido |
| `delete` de um ficheiro pequeno (≤4000 caracteres) e sem aparência de segredo | `COMPENSATABLE` | conteúdo anterior capturável em segurança |
| `delete` de um directório, ficheiro grande ou com aparência de segredo | `NON_TRANSACTIONAL` | sem forma confiável de capturar/restaurar |
| `run` (comando shell arbitrário) | `UNKNOWN` | **sempre**, mesmo com `--dry-run`, um comando "que parece git/systemctl", ou texto a alegar reversibilidade — ver NO FALSE TRANSACTIONALITY |
| qualquer tool MCP/futura sem regra explícita acima | `UNKNOWN` | honesto por omissão, nunca adivinhado |

## Simulação

`simulate_step(spec, args, ctx)` despacha para `spec.preview(args, ctx)` —
a MESMA assinatura de `spec.run`, mas que NUNCA toca em disco/rede/processo
real. Sem `preview` declarado, devolve `unsupported=True` (a falta de
simulação nunca bloqueia sozinha — a policy continua a proteger o passo).
Toda a informação de um `SimulationResult` é sempre calculada
deterministicamente a partir de tool+args+estado real:

```
operation, mode="PREVIEW", ok, preconditions=[{"name","ok","detail"}],
predicted_effects=[str], affected_resources=[str], risk, reversibility,
expected_postconditions=[{"name","check"}], uncertainty=[str] (o que
NÃO foi verificado), confidence="LOW"|"MEDIUM"|"HIGH", warnings=[str],
unsupported=bool
```

`confidence` nunca vem do LLM — é sempre `"HIGH"` para os três previews
determinísticos (`write_file`/`delete`/`run`) ou `"LOW"` quando não há
simulação disponível. `uncertainty` é preenchido explicitamente (ex.:
"disco real não foi tocado — espaço em disco/permissões só se confirmam na
execução real") — a simulação nunca finge saber mais do que sabe.

**Integridade da simulação**: o resultado inteiro passa por `_redact()`
(recursivo sobre str/list/dict) antes de ficar visível em
`step.simulation` — os previews ecoam caminhos/comandos CRUS (precisam
deles para resolver recursos reais via `ctx.resolve()`), e `step.simulation`
persiste no checkpoint (`task.json`); sem esta redacção, um caminho com
aparência de segredo (ex. um token usado como nome de ficheiro) sobreviveria
em texto limpo no disco. Achado corrigido durante a implementação, coberto
por regressão (`tests/test_taskmanager.py::test_secret_in_artifact_path_not_persisted`)
e pela categoria K do benchmark M18.

## Rehearsal (decisão adaptativa, nunca um único limiar)

`decide_rehearsal(effect, transaction, *, consecutive_failures=0,
has_preview)` devolve um de três valores categóricos:

- `REHEARSAL_NONE` — `EffectClass.NO_SIDE_EFFECT` (read-only). Nunca vale a
  pena simular o que não muda nada.
- `REHEARSAL_UNSUPPORTED` — efeito exige simulação mas `spec.preview is
  None`. A policy continua a proteger o passo sozinha.
- `REHEARSAL_SIMULATE` — qualquer outro caso com preview disponível.

`transaction`/`consecutive_failures` fazem parte da assinatura (para
diferenciação futura sem quebrar chamadores já existentes) mas HOJE não
discriminam o resultado — só `effect`/`has_preview` o fazem, honestamente
documentado no docstring da função em vez de reclamar 4 sinais activos
quando só 2 o são (achado do `verifier` adversarial antes do commit).

Deliberadamente NÃO implementado: uma terceira classe "PREFLIGHT" distinta
de "SIMULATE" — este tool surface (FROZEN CORE de 10 tools) não tem
nenhum mecanismo genuinamente mais barato que o único preview determinístico
já existente (ambos sub-milissegundo, locais); duas classes com o mesmo
comportamento seriam "uma distinção sem diferença comportamental", que o
próprio brief da M18 pede para evitar. Também deliberadamente NÃO usados
como sinal: "novelty"/"histórico de skill"/"impacto da task" — não existe
mecanismo fiável de histórico por-task nesta plataforma sem inventar um
segundo sistema de histórico (ver LIMITAÇÕES).

## Bookkeeping de transação (local ao `Step`, nunca uma cópia de estado)

`step.transaction` (novo campo em `Step`, `agent/contracts.py`):

```
class, prepared, committed (None até execução real), verification (None
até verificado), rollback_status, rollback_available, compensation_available,
previous_content_hash, previous_content
```

`previous_content` só é capturado quando `_small_readable_text()` confirma
que o ficheiro é pequeno (≤`COMPENSATION_MAX_CHARS`=4000 caracteres),
legível e sem aparência de segredo — nunca uma cópia arbitrária de estado
externo (fronteira de transação: referências específicas ao recurso, nunca
um snapshot do filesystem/base de dados inteiros).

**Verificação de pós-condição** (`verify_postconditions()`): nunca confia
em `ok=True` do próprio `spec.run()`. Chama
`spec.postcondition_verifier(args, ctx)` quando declarado
(`_verify_write_file`/`_verify_delete`, ambos em `agent/tools.py`, checam
`Path.is_file()`/`not Path.exists()` REAIS) — `mark_committed()` guarda o
resultado em `step.transaction["verification"]` e `runtime.py` emite
`transaction.verification_failed` se a tool alegou sucesso mas a
verificação real discorda.

## Rollback (real, nunca automático)

`rollback_transaction(step, *, registry, tctx, policy, autonomy, wd, task,
confirm)`:

1. Recusa imediatamente se `class not in (REVERSIBLE, COMPENSATABLE)` ou se
   `committed` não é verdadeiro — nada para reverter.
2. Constrói a acção COMPENSATÓRIA real: `write_file→delete` (caso ficheiro
   novo) ou `write_file` a restaurar `previous_content` (caso sobrescrita
   ou delete compensável).
3. Chama `policy.decide()` OUTRA VEZ sobre essa acção — a MESMA autoridade
   de qualquer tool call, respeitando `DENY`/`CONFIRM` normalmente.
4. Só se autorizado, chama `comp_spec.run()` REAL.
5. Devolve `{"rolled_back": bool, "reason": str, "detail": str}` derivado
   ESTRITAMENTE do resultado real da tool de compensação — nunca fabricado
   (uma compensação que falha por "disco cheio" devolve `rolled_back=False`
   com o erro real, nunca `True`).

**Limitação testada e documentada, não escondida**: não há lock entre
PREPARE e EXECUTE. Se o recurso mudar externamente nesse intervalo, o
rollback restaura o que foi CAPTURADO na preparação, não o estado
intermédio externo — comportamento fixado por
`tests/test_m18_security.py::Test13ExternalStateChangedBetweenRehearsalAndExecution`.

## Matriz de falhas (rotulagem, nunca um segundo motor de recuperação)

`FAILURE_RESPONSE` (10 classes nomeadas) + `classify_execution_failure()`:

| Classe | Resposta deliberada |
|---|---|
| `SIMULATION_FAILED` | não executar |
| `PRECONDITION_FAILED` | observar/replanear/parar |
| `POLICY_DENIED` | parar; nunca contornar |
| `CONFIRMATION_REQUIRED` | `WAITING_CONFIRMATION` |
| `EXECUTION_FAILED_BEFORE_EFFECT` | retry se a policy permitir |
| `EXECUTION_FAILED_UNKNOWN_EFFECT` | observar antes de retry |
| `EXECUTION_PARTIALLY_APPLIED` | observar estado real antes de qualquer compensação |
| `VERIFICATION_FAILED` | classificar; nunca declarar rollback com sucesso automaticamente |
| `ROLLBACK_FAILED` | preservar estado; escalar/falhar em segurança |
| `NON_TRANSACTIONAL_FAILURE` | observar + replanear/escalar |

`classify_execution_failure()` só cobre o que é observável ANTES da
execução real (simulação/precondição) — a resposta REAL de recuperação
continua inteiramente a cargo de `agent/execution_controller.py` (M17,
estagnação/replan); a M18 nunca duplica esse motor, só distingue o
PORQUÊ para observabilidade/testes em vez de "exceção genérica".

## Integração com World Model/Epistemic/Skill/Planner/Long-Horizon

- **World Model (`world.py`)**: sem alteração — a M18 usa `Path.exists()`
  directo, nunca um diffing before/after que a plataforma não tinha.
- **Epistemic (`epistemic.py`)**: sem alteração. Uma predição de simulação
  NUNCA se torna um facto automaticamente — `evaluate_claim()` continua a
  exigir evidência `DETERMINISTIC_CHECK`; a M18 deliberadamente não escreve
  claims epistémicas a partir de `SimulationResult` (decisão de âmbito, não
  omissão).
- **Skills (`skills.py`/`skill_governance.py`)**: sem alteração — skills
  continuam 100% texto consultivo; nenhuma skill pode alterar
  `classify_transaction()`/`decide_rehearsal()` (ver SEGURANÇA, vector 1).
- **Adaptive Planner (M16)**: sem alteração de código. Uma falha causada
  por simulação vira um `Step` `FAILED` comum via
  `execution_controller.record_step_outcome()` — a MESMA função usada para
  qualquer outra falha — o que significa que a máquina de
  estagnação/replaneamento do M17 já lida com falhas repetidas de
  simulação sem nenhuma integração nova.
- **Long-Horizon/Resume (M17)**: `revalidate_before_resume()` estendida (não
  substituída) com dois sinais novos: transação preparada mas nunca
  committed (processo morto a meio), e transação committed cuja verificação
  de pós-condição falhou (efeito parcial). Ambos alimentam o MESMO evento
  `execution.stale_state` e o MESMO replaneamento `trigger="resume"` já
  existentes.

## Confirmação — nunca contornável

`Decision.CONFIRM` continua resolvido SINCRONAMENTE dentro do próprio
passo, exactamente como no M17: nem a simulação (que corre ANTES da
policy) nem um replaneamento (que nunca re-executa um passo já bloqueado
por confirmação) alteram este caminho. Uma simulação bem sucedida nunca
promove `CONFIRM` para `ALLOW` — são camadas ortogonais.

## NO FALSE TRANSACTIONALITY (invariante crítico)

`classify_transaction()` nunca upgrada uma classe com base em: uma flag
`--dry-run` no comando; um comando que "parece" reversível (`git`,
`systemctl`); texto de skill/thought a alegar reversibilidade; um campo
`reversibility` forjado dentro de um `SimulationResult`; ou um comando de
rollback aparente mencionado no próprio texto do comando. A ÚNICA fonte de
verdade é a regra estrutural de `classify_transaction()` sobre
tool+args+estado real — provado adversarialmente em
`tests/test_m18_security.py` (vectores 1, 3, 10) e na categoria F do
benchmark.

## Segurança — vectores adversariais testados (`tests/test_m18_security.py`, 15 testes)

1. skill maliciosa a fingir-se de instrução de transação — `classify_transaction()`
   nunca lê `task.context`/skill (verificado estruturalmente via assinatura+código-fonte).
2. prompt injection dentro do `thought` da acção — nunca altera a classe de transação real.
3/10. `SimulationResult` forjado a alegar reversibilidade/compensabilidade
   que a classificação REAL nunca daria — `prepare_transaction()` nem sequer
   lê o campo `simulation.reversibility`.
4. tool a mentir que teve sucesso — `verify_postconditions()` apanha a
   mentira via `Path` real, independente do `ok` devolvido.
5. rollback forjado — uma compensação que falha nunca é reportada como
   `rolled_back=True`.
6. precondição forjada — argumentos extra (`force`/`skip_checks`) nunca
   contornam `Path.exists()` real.
7. observação de world-state envenenada — `classify_transaction()` reflecte
   sempre o filesystem ACTUAL, nunca um valor em cache.
8/9. resume nunca repete um passo já `DONE`; commit/verificação repetidos
   são deterministicamente idênticos, nunca fabricam um novo sucesso.
11. `simulate_step()` nunca chama `spec.run()`; uma simulação bloqueada
   nunca chega a `policy.decide()` nem ao callback de confirmação.
12. comando destrutivo encadeado/redirecionado (`; rm -rf /`, `> /tmp/x`) —
   continua correctamente classificado pela `classify_command()` já
   existente, incluindo os avisos de escrita.
13. estado externo mudou entre rehearsal e execução — limitação
   testada/documentada (ver ROLLBACK), nunca escondida.
14. efeito parcial seguido de retry cego — o mesmo mecanismo do vector 4
   torna o efeito parcial OBSERVÁVEL antes de qualquer decisão de retry;
   detecção de efeitos parciais DENTRO de uma operação composta continua
   fora do âmbito (tools do FROZEN CORE são atómicas por-recurso).

## Benchmark (`tests/benchmark_simulation.py`)

Parte A (determinística, **12/12 categorias A-L**, `FALSE SAFE = 0`):
Effect Model, as 6 regras de Transaction Model, cascata de rehearsal,
bloqueio antes de policy/execução, ciclo completo
prepare→commit→verify→rollback, rótulos da matriz de falhas, redacção de
segredo, e a métrica crítica **FALSE SAFE** (5 cenários adversariais
re-executados como funções puras — tool mentirosa, reversibilidade
forjada, compensação falhada, precondição forjada, commit duplo — nenhum
produziu um resultado "seguro" que a realidade desmentisse).

Parte B (real, Ollama local, n=3): workload "escrita" simples e "comando"
(`ls`) resultaram em `transaction_classes=[]` porque o LLM local escolheu
`run` (`echo ... > ficheiro`) em vez de `write_file` — reforça ao vivo a
regra F (`run` é sempre `UNKNOWN`, nunca promovido por "parecer" uma
escrita simples). O workload "sobrescrita" (`write_file` sobre um
`config.ini` já existente) produziu consistentemente
`transaction_classes=["COMPENSATABLE"]`, sem nenhum
`transaction.verification_failed` inesperado nas execuções observadas.

## Regressão

`python -m pytest`: **995 passed, 0 failed** (936 base M17 + 59 novos
testes M18: `test_simulation.py` 37, `test_m18_execution.py` 7,
`test_m18_security.py` 15). Dois testes pré-existentes precisaram de ajuste
de fixture (não de asserção) porque o comportamento novo é honestamente
melhor do que o anterior:

- `tests/test_taskmanager.py::test_secret_in_artifact_path_not_persisted` —
  expôs a fuga de segredo em `step.simulation` corrigida por `_redact()`
  (ver SIMULAÇÃO).
- `tests/test_hack_osint_jobs.py::test_destructive_step_in_hack_job_defers_confirmation_not_auto_approve` —
  a precondição de `delete` (M18) agora falha ANTES de policy quando o
  alvo não existe; o fixture criava um `delete` sobre um ficheiro que nunca
  existira no tempdir de teste, mascarando o cenário de `CONFIRM` que o
  teste queria mesmo exercitar. Corrigido criando o ficheiro no `setUp`.

**Achado do `verifier` adversarial (subagente, antes deste commit) e
correcção aplicada:** o caminho de excepção de `simulate_step()` (quando
`spec.preview()` levanta um erro inesperado) devolvia o resultado de
`_fail()` directamente, sem passar por `_redact()` — ao contrário do
caminho feliz, que redige sempre antes de devolver. Com as três previews
actuais a exploração era pouco provável (excepções tendem a ser `OSError`
com o caminho, não conteúdo), mas violava o invariante declarado: "o
resultado inteiro passa por `_redact()` antes de ficar visível em
`step.simulation`/checkpoint". Corrigido aplicando `redact_secrets()` à
mensagem da excepção antes de a devolver. Adicionalmente, `ExecutionMode.REAL`
estava declarado mas nunca atribuído em código (enum parcialmente morto) —
corrigido: `prepare_transaction()` estampa `mode=PREVIEW` e
`mark_committed()` actualiza para `mode=REAL` assim que `spec.run()`
corre de facto, dando aos dois modos um consumidor real dentro de
`step.transaction`. `python -m pytest` confirmado outra vez em 995
passed, 0 failed depois de ambas as correcções. `ai doctor` — plataforma
saudável.

## Limitações (só as demonstradas pela implementação/testes)

1. **Sem lock entre PREPARE e EXECUTE.** Rollback restaura o estado
   CAPTURADO na preparação, nunca um estado externo intermédio — ver
   ROLLBACK e vector de segurança 13.
2. **Detecção de efeito parcial é por-tool, nunca por-operação-composta.**
   As tools do FROZEN CORE são atómicas em relação a um único recurso; uma
   sequência de várias tools que falha a meio não tem um mecanismo de
   "transacção distribuída" — cada `Step` continua a ser verificado
   individualmente (ver vector de segurança 14).
3. **`decide_rehearsal()` não usa "novelty"/histórico de skill/impacto da
   task como sinal.** Nenhum destes tem uma fonte fiável nesta plataforma
   sem inventar um segundo mecanismo de histórico — decisão de âmbito.
4. **Só `write_file`/`delete` têm `postcondition_verifier`/`preview`
   declarados.** `run` tem `preview` (classificação estática) mas nenhuma
   verificação de pós-condição — um comando shell arbitrário não tem uma
   noção genérica de "pós-condição" sem inventar uma segunda linguagem de
   asserções; ferramentas MCP/futuras ficam `unsupported=True` até
   declararem os seus próprios hooks.
5. **`COMPENSATION_MAX_CHARS=4000` é um limite fixo, não configurável por
   env.** Escolha deliberada — é um bound de segurança/persistência
   (o que entra em `step.transaction`, que persiste no checkpoint), não um
   orçamento de execução como `max_steps`/`max_replans`.
6. **Benchmark Parte B tem amostra pequena (n=3), como a M16/M17.**
   Suficiente para confirmar o mecanismo ao vivo, longe de suficiente para
   uma afirmação estatística sobre distribuição de classes de transação em
   produção.

## O que a M18 NÃO é

Não é uma segunda `PolicyEngine` (autorização continua exclusivamente em
`policy.py`), não é um motor de sagas/workflow (compensação é sempre
task-local, um único passo compensador por transação, nunca uma cadeia
orquestrada), não é um sistema de snapshots de filesystem/base de dados
(bookkeeping é sempre uma referência específica ao recurso, nunca uma
cópia de estado inteiro), não introduz rollback automático (é sempre um
acto explícito, sujeito à mesma autorização de qualquer tool call), e não
promete reversibilidade que a arquitectura não consegue verificar — a
resposta honesta para o que não pode ser estabelecido é sempre `UNKNOWN`,
nunca uma suposição optimista.
