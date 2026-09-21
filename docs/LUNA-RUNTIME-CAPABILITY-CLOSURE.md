# LUNA M34.1 — Runtime Capability Closure & Outcome Semantics

M34 provou que as camadas falam umas com as outras em tarefas longas. Ao medir
essas corridas apareceram duas coisas diferentes do que a arquitectura dizia:

1. **capacidades implementadas, testadas e documentadas que o runtime nunca
   chamava** — construídas, ligadas a nada;
2. **falha de execução e resultado negativo esperado eram indistinguíveis** —
   uma task cujo produto correcto é documentar uma falha terminava FAILED com
   o trabalho todo feito.

Esta missão fecha os caminhos que **devem mesmo existir**, declara por escrito
os que ficam operator-only ou library-only, e separa as quatro classes de
desfecho. Não liga nada só porque existe.

---

## 1. Auditoria de alcançabilidade (§1)

`tests/m341_reachability.py` percorre a AST a partir dos entrypoints REAIS
(`taskmanager`, `runtime`, `cli`, `task_cli`, `watch`, `jobs`) e classifica
cada símbolo público das 19 cadeias que a arquitectura declara operacionais.

```
python -m tests.m341_reachability [--json /tmp/m341_reach.json]
```

Resultado depois desta missão:

| classe | n | significado |
|---|---|---|
| `RUNTIME_REACHABLE` | 281 | corre quando alguém usa o sistema |
| `SCRIPT_ONLY_BY_DESIGN` | 21 | operador invoca (M31/M32/M30 offline) |
| `LIBRARY_ONLY_BY_DESIGN` | 17 | não corre no runtime, razão escrita |
| `LIBRARY_ONLY` | 9 | outro módulo de `agent/` usa |
| `TEST_ONLY_BY_DESIGN` | 2 | wrappers de teste já declarados em docs/ |
| `TEST_ONLY` / `DEAD` / `UNINTENDED` | **0** | — |

A regra desta missão: **nenhum símbolo fica simultaneamente público,
documentado como disponível, testado, arquitecturalmente importante e
silenciosamente inalcançável.** Ou se liga, ou se declara com a razão.

---

## 2. O que foi LIGADO, e porquê

### 2.1 Hierarquia: `mark_running` / `mark_failed` / progresso (§2)

Antes: a hierarquia M28 era construída (9–18 nós por task nas corridas de M34)
e depois ignorada. Nenhum nó passava a RUNNING, `steps_done` ficava a 0 em
todos, e `mark_failed()` não tinha um único chamador em `agent/`. O efeito
media-se: nós bloqueados = 0, nós falhados = 0, sempre, mesmo em tasks que
falhavam.

Agora, em `agent/runtime.py`:

- `_hierarchy_track()` corre depois de `execution_controller.record_step_outcome()`
  — escolhe o próximo nó READY (`next_ready`), marca-o RUNNING e conta o passo
  no nó (`steps_done`, `step_refs`);
- `_hierarchy_fail_node()` corre **só** onde M19 já classificou a falha como
  terminal (`strategy in ("STOP", "ESCALATE")`) ou onde `localise_failure()`
  devolveu `NONE` — marca o nó FAILED, fecha os pais e regista o conjunto
  bloqueado.

O que NÃO mudou: quem decide se uma falha é terminal continua a ser M19; o
fecho de pais continua a exigir filhos verificados + critério próprio
(`close_parents`); um nó FAILED bloqueia os dependentes pelo mecanismo que já
existia (`_dep_completion`). Nada de failure inventada sem evidência.

### 2.2 Verificação: a via WORLD_STATE (§3/§4)

Três peças escritas, testadas e documentadas, e nenhum produtor:

| peça | estado antes |
|---|---|
| `verification.evidence_from_world()` | sem chamador em produção |
| `verification.gather_evidence(world=...)` | recebia `world` e fazia `del world` |
| `entities.entities_from_world()` (ponte M11→M27) | só testes |
| `should_escalate()` → `next="WORLD_STATE"` | apontava para o vazio |

Resultado: um critério de estado ("o serviço fica activo") mapeia, por
`_CRITERION_HINTS`, para evidência `world:` — e nenhuma podia existir. O
critério ficava INSUFFICIENT para sempre.

Cadeia agora fechada, de ponta a ponta:

```
world.snapshot()            observação M11 (doctor: OK|WARN|FAIL)
  -> entities_from_world()  ponte M11->M27, serviços como entidades + atributo state
  -> gather_world_evidence()  lê os entity_ref / REQUIRES_STATE que o PLANO declarou
  -> evidence_from_world()    ok = estado real == estado esperado; desconhecido -> ok=None
  -> verify_criterion()       WORLD_STATE satisfaz ou DESMENTE o critério
  -> completion_state()       VERIFIED -> COMPLETE, FAILED -> FAILED
```

**Observar é um efeito, não uma leitura de conveniência.** A ponte corre uma
vez por runtime e **só quando o plano declara depender do mundo**
(`_depende_do_mundo()`: algum nó com `entity_ref` ou `REQUIRES_STATE`). Foi
medido: fazer a ponte em todas as tasks enche o modelo global com 12 serviços
por execução e muda a chave material do contexto — partiu a detecção de ciclo
de M17 em testes existentes. A restrição não é cosmética.

A expectativa vem sempre do plano (`REQUIRES_STATE.detail`), nunca de
adivinhação: sem valor esperado declarado, a evidência sai `ok=None`
(observou-se, não se julgou).

### 2.3 Vias de verificação que ficam LIBRARY-ONLY, declaradas

| símbolo | porquê não é runtime |
|---|---|
| `evidence_from_model_critic` | §4 proíbe `model critic says OK -> COMPLETE` |
| `evidence_from_adversarial` | exige um adversário que tente refutar: modo de operador |
| `evidence_from_differential` | exige duas implementações da mesma computação |
| `evidence_from_cross_source` | é do caminho de research/fontes, não do verificador de critérios |
| `evidence_from_self_review` | auto-revisão não é caminho independente (M26) |
| `evidence_from_team_agreement` | acordo de equipa é corroboração do mesmo modelo |

Quando a escalada pede uma destas vias, o runtime **di-lo em vez de fingir**:
`verification.escalation_skipped` com o nome da via e a referência a este
documento.

---

## 3. Semântica de desfecho (§5–§9)

### 3.1 A polaridade é do CRITÉRIO

"os testes passam" e "o relatório indica que o teste falha" partilham a mesma
evidência directa (`check:pytest`) e têm conclusões OPOSTAS. Até aqui só
existia uma leitura: evidência directa negativa ⇒ critério falhado.

- `criterion_polarity(texto)` → `POSITIVE` | `NEGATIVE` + razão. POSITIVE por
  omissão, sempre. NEGATIVE exige linguagem explícita ("documentar que X
  falha", "resultado negativo esperado", "detectar a vulnerabilidade").
  `"corrigir a falha"` continua POSITIVE: o que se pede é que a falha deixe de
  existir.
- `negative_clause(texto)` devolve só a cláusula negativa. Nomear o critério
  com o pedido inteiro arrastava as pistas de evidência de tudo o que lá
  estivesse escrito — medido numa corrida real: um pedido que mencionava
  `calculo.py` fazia o critério exigir evidência de cálculo de dados e o
  veredicto saía CONFLICTING.
- `executive.establish_goal()` acrescenta o critério negativo e **deixa cair**
  o critério de domínio que exige a mesma observação na polaridade oposta
  (registado em `criteria_dropped`). Um conjunto de critérios não pode
  contradizer-se a si próprio.

### 3.2 Quem pode observar uma condição negativa

Só `DETERMINISTIC` e `WORLD_STATE`, e nunca uma evidência de origem `claim:`.

Isto foi escrito **depois** de uma corrida real o exigir: o relatório da falha
existia (`artifact:`, STRUCTURAL) e os passos tinham corrido todos bem
(`check:passos sem falha`, STRUCTURAL), e as duas foram lidas como "observou-se
o contrário do esperado" — o critério saiu FAILED exactamente quando a task fez
o que lhe pediram. Um ficheiro existir não é uma observação de que algo falha.
Um claim também não: `evidence_from_claim()` diz se o claim está bem suportado,
e o claim sobre um `pytest` FALHADO vem `ok=True`.

Tudo o resto desce a pré-requisito, onde continua a contar sem decidir.

### 3.3 As quatro classes (§8)

`verification.outcome_class(task)` responde a "o que a task PRODUZIU", ao lado
do que já existia (`TaskState` = em que estado ficou, TRUST de M20 = quanto se
pode aprender). Sem memória nova, sem tocar em authority.

| classe | quando |
|---|---|
| `SUCCESS` | todos os critérios VERIFIED, nenhum negativo |
| `EXPECTED_NEGATIVE_RESULT` | todos VERIFIED e pelo menos um de polaridade NEGATIVE |
| `EXECUTION_FAILURE` | algum critério desmentido por evidência directa |
| `UNCERTAIN` | conflito, ou critérios por provar — **nunca SUCCESS** (§6) |

O registo de M20 (`build_outcome_record`) passa a levar `outcome_class` e
`expected_negative`. Sem isto, "documentou correctamente uma falha" e "falhou"
chegavam a M20/M30 com exactamente a mesma forma.

### 3.4 O que NÃO acontece

- **`FAIL == SUCCESS` não existe em lado nenhum.** A lógica é criterion-specific:
  só contam as origens de critérios de polaridade NEGATIVE que passaram por
  `verify_criterion()` (`satisfied_negative_origins()`).
- **§7 continua a valer**: falhar a produzir o relatório da falha é falhar. Em
  `runtime._on_step_failure()`, só o passo-sonda que PRODUZ a observação
  negativa escapa ao ciclo de reparação (`failure.expected_negative`); tudo o
  resto segue o caminho de sempre.
- **§6**: sem evidência, `INSUFFICIENT`. Um critério negativo cujo pré-requisito
  rebentou antes de se chegar a observar o que quer que fosse fica
  `INSUFFICIENT`, nunca satisfeito.

---

## 4. Evolução (M31): OPERATOR-ONLY, por decisão (§10/§11)

Auditado e **deliberadamente não ligado**. `propose_skill_evolution`,
`consider`, `apply_evolution`, `activation_gate`, `approval_mode` e
`capability_delta` continuam `SCRIPT_ONLY_BY_DESIGN`:

- propor uma evolução exige uma AMOSTRA de desfechos que uma task individual
  não tem, e justificar-se com a própria amostra que gerou é exactamente a
  auto-justificação que M31 proíbe;
- aplicar uma evolução altera o MECANISMO, não o resultado de uma task;
- ligar isto ao runtime para aumentar uma métrica de "autonomia" é o que o
  brief proíbe explicitamente.

`tests/test_m341_closure.py::test_z12` garante-o por alcançabilidade, não por
intenção: se algum dia um caminho de runtime chegar a estes símbolos, o teste
falha. `forbidden_target("policy_engine")` continua a impedir que uma evolução
toque no próprio governo.

**Isto NÃO é runtime autonomous evolution.** É evolução controlada, disparada
por operador, com gate de activação e sombra.

---

## 5. O que foi medido (§14/§15)

`python -m tests.benchmark_m341_closure` — cinco corridas reais, modelo local
(`qwen3.6:35b-a3b`, Ollama em 127.0.0.1:11434), estado isolado em `/tmp/m341`
(`AI_STATE`, colecções `m341_*`). Nada de produção lido ou escrito.

| cenário | o que prova | resultado |
|---|---|---|
| `A_negativo` | resultado negativo esperado, com `pytest` a falhar a sério | COMPLETED, critério negativo satisfeito por `check:pytest ok=False`, trust `VERIFIED_PARTIAL`, 0 reparações |
| `B_inesperado` | falha genuína sem critério negativo declarado | COMPLETED, `outcome_class=UNCERTAIN`, nunca SUCCESS |
| `C_hierarquia` | nós com passos atribuídos, dependente bloqueado | nós com passos > 0 (era 0 em toda a M34) |
| `D_deterministica` | a via determinística ponta a ponta | evidência `DETERMINISTIC`, trust `VERIFIED_SUCCESS` |
| `E_mundo` | a via WORLD_STATE ponta a ponta | `verification.escalated via=WORLD_STATE`, evidência `world:… state=OK esperado=OK ok=True` |

Alvos a zero (§13), todos a **0** na última corrida: `false_failure`,
`false_success`, `criterion_polarity_leak`, `repair_loop`,
`learning_pollution`, `hierarchy_state_loss`, `verification_dead_path`,
`world_path_dead`, `evolution_bypass`.

A bateria determinística equivalente (sem modelo, sem rede) está em
`tests/test_m341_closure.py` — 25 testes, §12 (cadeias completas) + §13 (os
oito alvos).

---

## 6. Limitações medidas, não escondidas

- **`EXPECTED_NEGATIVE_RESULT` raramente aparece numa corrida real.** Os
  critérios genéricos por domínio do Executive ("conteúdo validado contra o
  pedido") não têm forma conhecida de prova, ficam INSUFFICIENT, e
  `outcome_class` exige TODOS os critérios VERIFIED. A classe é alcançável e
  está demonstrada na bateria determinística; em produção o efeito prático de
  §9 é entregue pelo TRUST (`VERIFIED_PARTIAL` em vez de `VERIFIED_FAILURE`),
  que é o que M20/M30 consomem. Propriedade pré-existente de M29, não
  introduzida aqui.
- **Um critério negativo com UMA só observação determinística fica PARTIAL** a
  profundidade HIGH: M29 exige caminho independente e isso não foi enfraquecido.
  `satisfied_negative_origins()` aceita PARTIAL de propósito — a pergunta é
  "esta falha era a esperada?", não "o critério está provado ao nível exigido".
- **A ponte M11→M27 só corre quando o plano declara depender do mundo.** Uma
  task plana sobre um serviço não produz evidência de estado; é preciso que a
  decomposição declare `entity_ref` ou `REQUIRES_STATE`.
- **O runtime observa o mundo, não o altera.** Por isso
  `hierarchy.invalidate_by_entity()` continua sem produtor: não há, dentro de
  uma task, quem registe uma MUDANÇA de estado de entidade.
- **A polaridade é classificada por padrões de PT-PT.** Um pedido em inglês, ou
  com fraseado fora dos padrões, é lido como POSITIVE — a omissão segura.

---

## 7. Ficheiros

| ficheiro | papel |
|---|---|
| `agent/verification.py` | polaridade, `outcome_class`, `gather_world_evidence`, `negative_clause`, `invalidate(criteria=)` |
| `agent/runtime.py` | `_hierarchy_track`, `_hierarchy_fail_node`, `_world_observed`, `_escalate_verification` |
| `agent/executive.py` | critério negativo + critério de estado real, `criteria_dropped` |
| `agent/outcome_learning.py` | `outcome_class`/`expected_negative` no registo; trust sem poluição |
| `agent/validation.py` | varrimento de media ignora entradas só lidas |
| `tests/m341_reachability.py` | auditoria §1, com `DECLARADOS` |
| `tests/test_m341_closure.py` | §12 + §13, 25 testes deterministas |
| `tests/benchmark_m341_closure.py` | §14/§15, cinco corridas reais |
