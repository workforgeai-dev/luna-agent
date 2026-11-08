# Suite results

## Resultado desta missão

**BLOCKED / NOT RUN.** AICO continua ativa e o Ollama tem
`qwen3.8:27b-opencode` residente. A suite canónica exige um ambiente sem
concorrência; não foi executada.

Não é apresentado um resultado novo de suite. O resultado histórico anterior
(`11 failed, 8768 passed, 96 skipped, 3473 subtests, exit 1`) permanece
histórico e não é prova desta missão.

## Testes focados executados

```
python -m pytest -q tests/test_team.py -k 'not RealMultiAgent'
98 passed, 1 deselected

python -m pytest -q tests/test_team.py::TestPlannerFailureObservability
4 passed

python -m pytest -q tests/test_agent.py tests/test_runtime_exec.py \
  tests/test_m28_hierarchy.py tests/test_m29_verification.py
259 passed
```

## O que falta

Executar:

```
AI_KNOWLEDGE_PLANE=0 python3 -m pytest -q
```

num ambiente sem AICO, sem modelo residente incompatível e com as dependências
BGE/Qdrant/fastembed isoladas. Só exit 0 permite `VERIFIED PASS`.
