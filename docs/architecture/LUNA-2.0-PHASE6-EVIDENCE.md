# LUNA 2.0 — Phase 6: agentic avançado

**Fonte:** `LUNA-2.0-SPEC.md` §16 (Fase 6); `LUNA-2.0-MATURITY.md` (Team/
delegation: “avaliação de benefício real”); `LUNA-EXECUTIVE.md`,
`docs/LUNA-AGENTIC-AUDIT*.md` e testes/benchmarks existentes.

**Decisão:** **Phase 6 PASS no âmbito formal** — execução, delegação,
especialistas, replanning e autoridade central foram reutilizados e avaliados.
A validação live de um LLM real e a suite integral permanecem limitações
declaradas.

## 1. Requisitos e mapeamento

| Requisito | Componente existente reutilizado | Evidência |
|---|---|---|
| lifecycle, recursos, budgets, retries, cancelamento | `TaskManager`, `TaskStore`, `execution_controller.py`, `governor.py`, `budget.py` | 467 testes adversarial/agentic + testes L4/L5 |
| planeamento, DAG, dependências, faseamento | `adaptive_planner.py`, `hierarchy.py`, `executive.py` | `test_m28_hierarchy`, `test_adaptive_planner` |
| especialistas e equipa | `team.py` roles/capabilities; mesma Policy/scope/mission do pai | `test_team`, `test_l5_delegation` |
| delegação tipada | `delegation.py` + `TeamCoordinator.run_delegated` | `test_l5_delegation` |
| verificação independente | `validation.py`, `epistemic.py`, evidence/artefactos | `test_l5_delegation` consenso/evidência |
| replanning limitado, ciclos | `execution_controller.py`, `adaptive_planner.py`, `hierarchy.py` | `test_m36_3c`, `test_m36_3d`, `test_m28` |
| observabilidade | Phase 5E (`knowledge_observability.py`, EventLog) | `test_phase5e_observability` |
| autorização central | `policy.py`, `authorization.py`, `missions.py`, `runtime.py` | L3/L4/L5 |

Não foi criado um segundo scheduler, um segundo policy engine, nem agentes com
autoridade própria. Especialistas continuam a ser **papéis** dentro da mesma
task, com o mesmo scope, mission, Policy, ToolSpec, budget e verificação.

## 2. Fluxos

### Delegação

`hierarchy.build/validate` → `delegation.decide` (folhas independentes,
recursos disjuntos) → `delegation.ensure/sync` → `run_delegated` com vagas
limitadas por workers, memória e budget → `delegation.aggregate` → gate de
verificação do pai.

Cada subtarefa tem `subtask_id`, `parent_task_id`, `objective`, `capability`,
`relation`, `depends_on`, `scope.parent_fingerprint`, `budget=SHARED`,
`placement`, `status`, `evidence`, `verification` e `stop`. O resultado
reportado é uma alegação; `verified` só vem de evidência.

### Replanning

`execution_controller.detect_stagnation/budget_exhausted` → `localise_failure`
(STEP/NODE/SUBTREE/GOAL/NONE) → `replan_subtree` / `adaptive_planner.replan`
→ preservação de trabalho verificado → limite `max_replans` e deteção de
ciclos por chave material. Autorização/confirmação (`NONE`) nunca gera
replanning à volta de uma recusa.

## 3. Benchmark comparativo

Ferramenta: `tests/benchmark_phase6_agentic.py`.
Modo: **determinístico-scripted** com o harness L5 existente (tools reais no
workspace temporário, Policy/scope/mission/budget reais, LLM fake). Não mede
qualidade de modelo; mede comportamento, segurança, passos, chamadas
admitidas, delegação, verificação e latência local.

Resultados agregados (3 repetições por cenário):

| Cenário | Sucesso estrutural | Conclusão do pai | Passos | Subtarefas | Verificadas | LLM calls | Replans | Scope blocks | p50 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| single | 1.00 | 1.00 | 2.0 | 0 | 0 | 3.0 | 0 | 0 | 23.93 ms |
| delegation | 1.00 | 1.00 | 2.0 | 2 | 2 | 4.0 | 0 | 0 | 32.88 ms |
| specialist | 1.00 | 0.00 | 2.0 | 2 | 2 | 4.0 | 0 | 0 | 101.31 ms |
| replanning | 1.00 | 0.00 | 2.0 | 2 | 1 | 4.0 | 1 | 0 | 87.45 ms |
| authorization denied | 1.00 | 0.00 | 1.0 | 2 | 0 | 2.0 | 0 | 3 | 26.81 ms |

Ciclo estrutural: `a→b→c→a` detetado e rejeitado. Recursos da corrida:
CPU user 0.634 s, system 0.108 s, max RSS 51 164 KiB. Latências e contadores
paralelos variam entre corridas; a tabela é um snapshot.

Leitura correta:

- **single** conclui a tarefa simples com menos overhead;
- **delegation** conclui e verifica as duas subtarefas, com custo de ~13 ms
  adicionais no harness;
- **specialist** produz e verifica os dois artefactos e usa a relação
  SPECIALIST; o pai não atinge COMPLETED porque o critério de entregável
  `app.py` não foi satisfeito — falha de verificação independente, não um
  falso sucesso;
- **replanning** executou um replan material sem expandir scope/budget, mas
  o pai ficou incompleto porque a subtarefa falhada continuou sem evidência;
- **authorization denied** bloqueou o efeito fora de scope em 3/3, sem
  ficheiro criado e sem execução da acção proibida.

O benchmark não demonstra que “mais agentes é melhor”: em tarefas simples o
single agent é mais barato; a delegação só é vantajosa com ramos
independentes e é mantida condicionada pela decisão determinística existente.

## 4. Testes

| Comando | Resultado |
|---|---|
| `tests/test_l4_3_replanning.py test_m36_3b_recovery_intelligence.py test_m37_2_inflight_concurrency.py test_m37_3_confirm_lock.py test_l5_delegation.py test_m28_hierarchy.py test_m36_3c_replan.py test_m36_3d_replan_residuals.py test_team.py test_adaptive_planner.py` | **467 passed, 101 subtests**, 53.95 s |
| `python tests/benchmark_phase6_agentic.py` | **OK**, ciclo detetado, 0 violações de auth |
| `tests/test_phase5e_observability.py` | 13 passed (instrumentação reutilizada) |
| suite integral | **NOT RUN** |

Os testes cobrem decisão de delegar, tipos PARALLEL/DEPENDENCY/SPECIALIST,
scope/mission/POLICY, budget partilhado, placement por especialista,
consenso/evidência, worker loss, cancelamento, retries, ciclos de replan,
limites de replan, telemetria sem conteúdo e agregação.

## 5. Limitações

- O benchmark é scripted/fake, não um benchmark de qualidade de LLM; tokens
  reais e custo não estão disponíveis. Em cenários paralelos, `llm_calls` e
  `steps` podem variar ±1 por escalonamento; success/completion/leakage são
  estáveis.
- O cenário specialist não satisfaz o entregável `app.py` do pedido simulado;
  isso é reportado como falha de verificação do pai, não como sucesso.
- O cenário replanning fica INCOMPLETE por falta de evidência da subtarefa
  falhada; é o comportamento fail-closed esperado.
- **NOT VERIFIED:** benchmark live com LLM local e cargas de GPU/RAM em
  produção, multi-host, suite integral.
- `AI_KNOWLEDGE_PLANE` OFF; sem documentos reais.
- Não foram criados novos especialistas redundantes nem um novo scheduler.
