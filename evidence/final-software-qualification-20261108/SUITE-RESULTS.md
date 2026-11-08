# Suite results

## Resultado atual

**BLOCKED / NOT RUN.**

A suite canónica exige ambiente sem concorrência e dependências preparadas. AICO
está ativa e o Ollama tem `qwen3.8:27b-opencode` residente; Qdrant está
indisponível. Executar agora produziria uma medição contaminada.

O resultado histórico anterior (`11 failed, 8768 passed, 96 skipped, 3473
subtests, exit 1`) não é reapresentado como prova desta missão.

## Testes focados executados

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

## Critério

A suite só pode ser `VERIFIED PASS` com exit code 0 na execução completa
canónica. O estado atual é `BLOCKED`.
