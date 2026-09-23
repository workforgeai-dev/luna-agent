# LUNA — Fecho final de engenharia (M36.1 → M36.3c)

Data de fecho: 2026-09-23. HEAD no fecho: `1f4408c`.

Este documento é o relatório final e o runbook operacional do ciclo M36. Serve
para duas coisas: saber o que ficou fechado e com que prova, e saber como pôr a
LUNA a correr e diagnosticá-la sem reabrir trabalho já decidido.

## 1. O que significa "fechado"

**Fechado significa que o âmbito de engenharia e de testes está concluído, com
limitações conhecidas e escritas.** Não significa que todas as dependências
externas estejam online. Em particular, o Qdrant (`localhost:6333`) e o túnel
para o worker UM790 são opcionais: quando não estão disponíveis, o `ai doctor`
reporta WARN e o RAG degrada de forma controlada (resultados vazios ou só
densos) sem falhar a execução. O LLM local funciona sem eles.

As limitações da secção 7 são fronteiras conhecidas da propriedade garantida,
não defeitos por descobrir. Nenhuma produz falso DONE, duplicação automática de
efeito ou reexecução cega.

## 2. Resumo do fecho de arquitectura

O ciclo M36 fechou a semântica de conclusão e de recuperação do runtime:

- **M36.1, semântica de conclusão.** Uma task só fecha COMPLETED quando os
  requisitos do objectivo estão provados pelo completion gate
  (`completion_gaps()` / `gate_completion()`); requisitos sem via de prova ficam
  UNPROVABLE/UNPROVEN, nunca VERIFIED por omissão.
- **M36.2, prova determinística de conteúdo.** Requisitos `kind=content` passam
  a ter via de prova sem LLM para `min_lines:N`, `min_sections:N` e
  `has_section:<slug>` (secções só em markdown). A regra tem de cobrir a
  cláusula inteira; obrigações compostas vão por ordem canónica; `min_lines` é
  tri-estado; fonte ilegível gera limitação, não refutação;
  `invalidate_changed_content` compara sha, não tempo.
- **M36.3a, recuperação consistente com crash.** Write-ahead: o Step entra em
  `task.steps` como RUNNING e é persistido antes de `spec.run()`, tanto em
  `_execute()` como em `TeamCoordinator._run_role`. `_reconcile_inflight()`
  fecha qualquer RUNNING persistido em FAILED com veredicto de efeito em
  `step.recovery` (via `simulation.classify_inflight_effect()`), sem
  reexecutar. `_rebuild_history()` reconstrói DONE + FAILED + BLOCKED + SKIPPED
  com truncagem explícita (`_HISTORY_MAX_NAO_DONE = 5`).
- **M36.3b, inteligência de recuperação.** RESEARCH deixou de ser no-op: só é
  escolhido se `available_investigations()` não for vazio (hoje apenas
  `path_exists`) e corre dentro de `after_step_failure()`. stdout nunca
  reclassifica causa. Acções vazias, ambíguas (`done` + `tool`) ou não
  parseáveis do planeador são planner contract violations, sem Step, com
  orçamento local por unidade de deliberação (`max_planner_violations`,
  default 3).
- **M36.3c, contabilidade de replaneamento e obsolescência.** `plan_version`
  (epoch do plano executável), `material_replans()` (população autoritativa que
  `max_replans`, `checkpoint_summary`, `planning.outcome`, `outcome_learning` e
  `execution.replans` contam) e rondas de revisão (`material: False`) são
  conceitos separados. Um evento material = uma entrada = um incremento. O
  portão de orçamento (`_replan_refused`) corre antes de qualquer mutação,
  incluindo replans de nó.

O detalhe dos invariantes está em `.claude/NOTAS.md`, que continua a ser a fonte
autoritativa do raciocínio por trás de cada decisão.

## 3. Marcos fechados

| Marco | Commit | Mensagem | Testes focados |
|---|---|---|---|
| M36.1 | `8130546` | feat: close M36.1 completion semantics | `tests/test_m36_completion_contract.py` |
| M36.2 | `778a5cc` | fix: enforce multi-obligation content proof semantics | `tests/test_m36_2_content_proof.py` |
| M36.3a | `4b057de` | fix: make recovery crash-consistent | `tests/test_m36_3a_recovery.py` |
| M36.3b | `7e71ddb` | fix: harden recovery intelligence | `tests/test_m36_3b_recovery_intelligence.py` |
| M36.3c | `1f4408c` | fix: align replan accounting and staleness | `tests/test_m36_3c_replan.py` |

## 4. Evidência de verificação

Resultados verificados no fecho (2026-09-23):

- **Suite completa** (`tests/e2e` excluído): **2992 passed, 20 skipped,
  200 subtests**.
- **Testes focados de M36.3c**: **78 passed**. Regressões dos marcos anteriores
  (M36.1, M36.2, M36.3a, M36.3b) todas verdes.
- **Smoke reais** (todos com exit code 0):
  - `ai` geral, «2+2»: devolveu `4`.
  - `ai --cap security`: rota SECURITY / DEEP / LOCAL / agentes=1 /
    `cy4k:latest`; completou uma explicação de SHA-256.
  - `bin/hack`: rota SECURITY / DEEP / LOCAL / agentes=1 / `cy4k:latest`;
    completou uma explicação de TCP vs UDP.
- **`ai doctor`**:
  - OK: LLM, models, embed, state, tasks, sectools, MCP, artifacts.
  - WARN: QDRANT e túnel UM790, porque `localhost:6333` não estava disponível.
    Degradação controlada para RAG vazio/só denso.

Não foram corridos benchmarks neste fecho.

## 5. Pré-requisitos operacionais

| Componente | Obrigatório | Efeito se indisponível |
|---|---|---|
| LLM local (modelos, embed) | Sim | O `ai` não responde; `ai doctor` falha em LLM/models |
| Directório de estado (`AI_STATE`, default `~/ai/state`) | Sim | Tasks e checkpoints não persistem |
| Qdrant em `localhost:6333` | Não | `ai doctor` WARN; RAG vazio/só denso |
| Túnel UM790 | Não | `ai doctor` WARN; sem worker remoto, execução local |

`bin/ai` exporta `AI_STATE` e `PYTHONPATH=$HOME/ai` e faz `exec python3 -m
agent.cli`. `bin/hack` reutiliza o mesmo backend com a capability SECURITY
forçada; a policy (CONFIRM para privileged/destructive/external) nunca é
relaxada por essa superfície.

## 6. Comandos seguros

Correr a partir de `~/ai`. Nenhum destes comandos altera código nem corre
benchmarks.

```fish
cd ~/ai

# Ajuda e diagnóstico
ai --help
ai doctor

# Suite completa, sem e2e
pytest tests/ -q --ignore=tests/e2e

# Smoke: rota geral
ai "quanto é 2+2?"

# Smoke: capability de segurança (espera SECURITY/DEEP/LOCAL/agentes=1/cy4k:latest)
ai --cap security "explica o que é SHA-256"

# Smoke: superfície hack (mesma rota de segurança)
bin/hack "explica a diferença entre TCP e UDP"
```

Os três smoke checks devem terminar com exit code 0 (`echo $status` em fish).
Um WARN de QDRANT/UM790 no `ai doctor` é esperado quando esses serviços não
estão levantados e não bloqueia os smoke checks.

## 7. Notas de recuperação

- **Um RUNNING persistido nunca é um DONE nem uma reexecução.** No arranque,
  `_reconcile_inflight()` fecha-o em FAILED; o veredicto de efeito (APPLIED /
  NOT_APPLIED / UNKNOWN) fica em `step.recovery`. Na dúvida o veredicto é
  APPLIED ou UNKNOWN, nunca NOT_APPLIED.
- **Ordem no arranque**, igual em single-agent e em equipa: reconcile, rebuild
  de history, trabalho novo.
- **A reconciliação não conta como falha**: não chama `record_step_outcome()`
  nem `_on_step_failure()`; ser morto pelo SO não é estagnação.
- **O history reconstruído é contexto, não prova.** Só `next_action()` o
  consome; não entra em `gather_evidence` nem no completion gate.
- **Orçamentos após resume:** o orçamento de planner violations é local e não
  é herdado; `max_replans` conta só replans materiais (ver limitação M36.3c-1).
- **Para inspeccionar uma task retomada**, olhar para `step.recovery` dos
  passos FAILED, para a entrada sintética `n=0` do history (quantas não-DONE
  foram omitidas) e para `task.context['planning']` (`history` com
  `material`).

## 8. Limitações conhecidas

Todas documentadas em `.claude/NOTAS.md`. Nenhuma é blocker.

### M36.3a: recuperação (CE-1 a CE-5)

- **CE-1, corrida last-writer no mesmo ficheiro.** Dois papéis a escrever o
  mesmo ficheiro em paralelo envenenam o `previous_content_hash` um do outro: A
  prepara (h0), B escreve (h1), o processo morre antes de A executar, e a
  reconciliação vê h1≠h0 com pós-condição OK e dá APPLIED a um passo que nunca
  correu. A escrita de A perde-se em silêncio. Não há falso DONE nem duplicação
  cega; a corrida de conteúdo já existiria por last-writer-wins. O teste de dois
  workers usa alvos distintos e não a cobre.
- **CE-2, APPLIED conservador em `write_file` grande/binário pré-existente.**
  Sem hash anterior guardado (> `COMPENSATION_MAX_CHARS` ou não-texto), cai na
  pós-condição de existência e dá APPLIED mesmo sem escrita. É a política
  conservadora declarada.
- **CE-3, revalidate observa RUNNING antes do reconcile.**
  `revalidate_before_resume()` e `_replan()` correm antes do reconcile e vêem
  passos ainda RUNNING. Sem efeito externo; paridade exacta entre equipa e
  single-agent.
- **CE-4, corrigido.** `persistence.save()` faz flush + `fsync` do tmp antes
  de `os.replace` e `fsync` do directório depois: durável contra falha de
  energia em POSIX com fsync de directório. Erros reais de fsync propagam; um
  FS que recuse fsync de directório (EINVAL/ENOTSUP) degrada para
  durabilidade de processo com aviso `DurabilityUnavailable` e
  `TaskStore.dir_durable = False`. Testes: `tests/test_ce4_durable_save.py`.
- **CE-5, corrigido.** O caminho de equipa emite agora
  `transaction.verification_failed` quando `mark_committed()` deixa
  `verification.ok=False` numa tool que devolveu ok: um evento por passo, com
  `n`, `tool` e `detail` redigido e limitado a 200, paridade exacta com o
  single-agent. Estado da task, rollback, política e conclusão inalterados.
  Testes: `tests/test_ce5_team_verification_event.py`.

Também fora do âmbito de M36.3a: `simulation.py::rollback_transaction` executa
a compensação (`comp_spec.run()`) sem Step próprio, fora do ledger.

### M36.3c: replaneamento

1. **Resume com `max_replans` esgotado** já não recomputa a estratégia; é
   emitida a recusa.
2. **Registos de outcome históricos** têm `replans` com o significado antigo
   (contavam revisões); os novos contam só replans materiais. A mistura afecta
   `decision_policy` até o histórico rodar.
3. **`hierarchical_replans` é campo observacional** e perde-se quando um
   replan de estratégia material substitui `planning` (comportamento
   pré-existente).

### M36.1: avisos da auditoria (W1 a W6)

- **W1, critérios acima do limite. RESOLVIDO.** `_MAX_CRITERIA = 12` deixava
  critérios para além do 12.º sem resultado e `total` a contar só a amostra
  (prova total dava PARTIAL; o gate B2 já impedia COMPLETED). O corte foi
  removido: `verify_goal` avalia todos os critérios sanitizados, com a mesma
  sanitização e cache por critério. Testes em `tests/test_m36_1_w1_w6.py`.
- **W2, cópia rasa em `Task.from_dict`.** A cópia do dict é rasa, e
  `refresh_requirement_coverage` pode mutar o contexto/estrutura do chamador.
- **W3, `covered` decorativo.** O campo `covered` dos requisitos declarados é
  derivado e deixou de ser lido pela produção desde que a cobertura passou a ser
  recomputada.
- **W4, confiança por omissão em `kind`/`target`.** Em `declared_requirements`,
  `kind` e `target` continuam em trust-by-omission desde M35.2; `gap_class`,
  `covered` e `criterion` não são confiados.
- **W5, `worker_lost` → FAILED.** Em `jobs.py`, a transição continua
  epistemicamente questionável; fora do âmbito.
- **W6, `node_failed` sem teste directo. RESOLVIDO.** Testes directos do
  produtor `_hierarchy_fail_node`/`mark_failed` em `tests/test_m36_1_w1_w6.py`:
  nó activo FAILED com razão, evento emitido uma vez, dependente BLOCKED, pai
  FAILED, nós terminais intocados, falta de verificação nunca vira FAILED.
  Nenhum bug exposto; semântica inalterada.

### M36.2: limitações de prova determinística de conteúdo

Independentes dos avisos W1 a W6. Três classes de requisito de conteúdo
continuam UNPROVABLE por desenho:

- cardinalidade distributiva («uma linha por ficheiro»);
- formato nomeado («no formato CSV»);
- secções em ficheiros não-markdown.

## 9. Estado Git no fecho

```
HEAD: 1f4408c fix: align replan accounting and staleness (branch main)

1f4408c fix: align replan accounting and staleness
7e71ddb fix: harden recovery intelligence
4b057de fix: make recovery crash-consistent
778a5cc fix: enforce multi-obligation content proof semantics
8130546 feat: close M36.1 completion semantics
```

Caminhos não rastreados **permanentemente fora do âmbito**, que não devem ser
adicionados, alterados nem apagados como parte deste trabalho:

```
.claude/test-cmd
docs/STACK-ROUTING.md
docs/architecture/
experiments/media-worker-um790/artifacts/2165947bfa4eca8a.png
remote_workers/
```

Este documento (`docs/LUNA-FINAL-CLOSEOUT.md`) é a única adição do fecho e não
tem commit.

## 10. Não reabrir, salvo mudança de âmbito

Os pontos seguintes estão decididos. Reabri-los exige uma mudança de âmbito
explícita, não um bug report:

- Write-ahead de Step RUNNING e reconciliação para FAILED + `step.recovery`,
  sem reexecução, em `_execute()` e no Team.
- Política conservadora do veredicto de efeito (APPLIED/UNKNOWN na dúvida,
  nunca NOT_APPLIED), incluindo CE-2.
- A reconciliação não conta como falha nem como estagnação.
- History reconstruído como contexto, fora da evidência e do completion gate.
- stdout não é fonte de causa; `stdout_scan` foi removido de propósito.
- RESEARCH só com investigação disponível; `research_by_cause` limita a uma
  investigação por causa; `attempts_by_cause` conta só reparações executadas.
- Contrato mínimo do planeador (`{"done": true}` ou `{"tool": ...}`),
  precedência PARSE_ERROR > AMBIGUOUS_ACTION > EMPTY_ACTION, orçamento local.
- Separação `plan_version` / `material_replans()` / rondas de revisão, e o
  portão de orçamento antes de qualquer mutação.
- Via de prova de conteúdo limitada a `min_lines`, `min_sections`,
  `has_section`; as três classes UNPROVABLE da secção 8 continuam UNPROVABLE.
- CE-1, CE-2, CE-3 e as limitações de M36.3c como fronteiras aceites;
  CE-4 (fsync) e CE-5 (evento de verificação em equipa) fechados depois do ciclo. Resolver CE-1 (lock por ficheiro) é
  trabalho novo, não correcção deste ciclo.
- Qdrant e UM790 opcionais, com degradação controlada do RAG.
