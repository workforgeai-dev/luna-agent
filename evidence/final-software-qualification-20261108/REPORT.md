# Final software qualification — LUNA 2.0

## A. Veredicto executivo

**BLOCKED.**

A correção determinística do teste E2E e um defeito real de propagação de erro
de worker foram concluídos e revistos. Não existe, porém, prova live do E2E,
3/3 STRICT ou suite canónica limpa: AICO está ativa e o Ollama tem
`qwen3.8:27b-opencode` residente. O harness recusou com exit 2.

## B. Resultados por dimensão

| Dimensão | Estado | Evidência |
|---|---|---|
| E2E contrato | **VERIFIED deterministicamente** | `COMPLETED`; `FINDING` e `STATUS`; 99 testes |
| Planner | **VERIFIED deterministicamente** | 5 testes de falha |
| Mensagens | **VERIFIED deterministicamente** | preservadas em falha parcial; vazias antes de publish no planner |
| Delegação STRICT live | **BLOCKED** | sem runs live |
| Integridade | **VERIFIED no diff e testes estáticos** | 12 testes STRICT; sem alteração de gates |
| Segurança | **VERIFIED no diff** | sem findings abertos; worker error corrigido |
| Suite canónica | **BLOCKED** | não executada em ambiente limpo |
| Revisão independente | **VERIFIED no diff** | sem CRITICAL/HIGH/MEDIUM abertos |
| Evidências | **VERIFIED após commit** | manifesto a validar |
| Git | **VERIFIED** | worktree limpo após commit de evidência |

## C. Causas raiz

### Teste E2E contraditório

O teste aceitava `FAILED`/`INCOMPLETE` e depois exigia mensagens que só existem
se o planner chegou a publicar. Correção: sucesso exige `COMPLETED`; falhas têm
testes próprios. A exigência inicial `done.errors == []` foi removida por ser
incorreta: o runtime regista `[infrastructure]` benigno em `COMPLETED`.

### Worker engolia erro de modelo

`_round_workers`/`_round_deliberation` apanhavam `LLMError` no `except
Exception` genérico e a task podia fechar `COMPLETED` sem erro `[model]`.

Reprodução determinística antes da correção: `COMPLETED`, `errors=[]`.
Correção `4ef6c9c`: `LLMError` é registada e relançada; o runtime marca
`FAILED`/`INCOMPLETE`. Regressão adicionada.

### Planner antes de publish

`_round_planner` regista agentes, chama `_plan`, e só depois publica. Uma
exceção em `_plan` deixa agentes e `messages=[]`. O mecanismo está verificado;
a exceção concreta histórica não foi recuperada.

## D. Execuções live

Nenhuma execução live válida.

- Modelo pretendido: `qwen3.6:35b-a3b`
- Digest: `096fdbd02fe620fc10cbeb6537e080f8041aece851e5d696aed024d4f70f2e47`
- Residente incompatível: `qwen3.8:27b-opencode`
- Digest: `2aaaba0e05f5e691ac074c810676d5e1a1bb065a5a206dd90e0f4a2987df3dc0`

O harness recusou:

```
REFUSE: outro modelo carregado: "name":"qwen3.8:27b-opencode"
exit=2
```

Não há Task IDs, Run IDs, artefactos ou oráculos live novos.

## E. Testes

```
python -m pytest -q tests/test_team.py -k 'not RealMultiAgent'
99 passed, 1 deselected

python -m pytest -q tests/test_team.py::TestPlannerFailureObservability
5 passed

python -m pytest -q tests/test_agent.py tests/test_runtime_exec.py \
  tests/test_m28_hierarchy.py tests/test_m29_verification.py
259 passed

python -m pytest -q tests/test_strict_independent_evidence.py
12 passed

python -m pytest -q tests/test_l3_authorization.py tests/test_yes_human_only.py \
  tests/test_l6_hardening.py tests/test_m37_2_inflight_concurrency.py \
  tests/test_m37_3_confirm_lock.py tests/test_extended_qualification_regressions.py
116 passed, 16 subtests
```

A suite canónica e o E2E real não foram executados de forma válida. A tentativa
de E2E real falhou por `NO_FALLBACK_AVAILABLE`/Qdrant e não é contabilizada
como prova.

## F. Revisão independente

Subagente read-only separado. Findings:

- HIGH inicial `done.errors == []`: corrigido;
- MEDIUM pré-existente de worker: corrigido em `4ef6c9c`;
- LOW de `FINDING/STATUS`: corrigido;
- sem CRITICAL/HIGH/MEDIUM abertos no diff;
- E2E/live não validados.

## G. Segurança

- Gates de autorização, scope, budgets, STRICT e conclusão inalterados.
- Nenhum cross-write introduzido.
- Nenhuma coleção persistente, AICO, D17, `/mnt/cofre` ou
  `AI_KNOWLEDGE_PLANE` alterada.
- O harness não foi contornado.
- Risco residual: prova live e suite limpa por executar; oráculo externo sem
  Task ID; causa histórica do planner desconhecida.

## H. Git

- Branch: `evolution/luna2-final-reliability`
- Base: `6cc409e170782364954003411824b9d89eb0849b`
- HEAD inicial: `32243d7cde456df6215c2262112a710cd8475652`
- Commits desta missão:
  - `4ef6c9c` fix(luna2): propagate worker model errors in team execution
  - `docs` de evidência final, indicado na resposta
- Ficheiros alterados: `agent/team.py`, `tests/test_team.py`, nova evidência.
- Worktree final limpo.

## I. Evidências

Diretoria:

`/home/elromeu/ai-worktrees/luna2-final-reliability/evidence/final-software-qualification-20261108/`

- `REPORT.md`
- `EXECUTIVE-SUMMARY.md`
- `ENVIRONMENT.md`
- `INITIAL-STATE.md`
- `TEAM-E2E-RESULTS.md`
- `PLANNER-DIAGNOSIS.md`
- `LIVE-DELEGATION-3-OF-3.md`
- `STRICT-NEGATIVE-TESTS.md`
- `SECURITY-REVIEW.md`
- `INDEPENDENT-REVIEW.md`
- `SUITE-RESULTS.md`
- `LIMITATIONS.md`
- `logs/`
- `SHA256SUMS`

## J. Limitações

- Sem E2E real válido.
- Sem prova live 3/3.
- Sem suite canónica limpa.
- Sem causa histórica concreta da exceção do planner.
- Revisão independente apenas estática/determinística.
- A correção do teste não substitui a integração real.

## K. Próximo passo

Quando AICO terminar e `qwen3.8` deixar de estar residente, executar o E2E real
com `qwen3.6:35b-a3b`, capturar `done.errors`/event log, depois a prova STRICT
3/3 e só no fim a suite canónica limpa.
