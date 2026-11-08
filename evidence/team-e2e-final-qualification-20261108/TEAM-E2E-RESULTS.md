# Team E2E results

## Determinístico

```
python -m pytest -q tests/test_team.py -k 'not RealMultiAgent'
98 passed, 1 deselected in 2.69 s
```

```
python -m pytest -q tests/test_team.py::TestPlannerFailureObservability
4 passed in 0.37 s
```

```
python -m pytest -q tests/test_agent.py tests/test_runtime_exec.py \
  tests/test_m28_hierarchy.py tests/test_m29_verification.py
259 passed in 1.23 s
```

Logs:

- `logs/team-focused.log`
- `logs/team-planner-observability.log`
- `logs/runtime-focused.log`

## E2E real

**BLOCKED / NOT RUN.** AICO continua ativa e o Ollama tem
`qwen3.8:27b-opencode` residente. O teste real exige um modelo livre; executá-lo
agora violaria o gate e poderia afetar AICO.

Não existe Task ID, Run ID, lista de mensagens real ou resultado de síntese
para apresentar como prova atual. O teste E2E histórico não é reutilizado como
evidência nova.

## Critérios positivos por cumprir

- planeamento real;
- seleção/execução real da equipa;
- mensagens reais associadas aos agentes;
- agregação coerente;
- resultado final completo;
- estado terminal `COMPLETED`;
- ausência de erro de modelo oculto.

## Critérios negativos já cobertos deterministicamente

- planner timeout -> `FAILED` com `[model]`;
- planner truncado -> `INCOMPLETE`;
- falha de publicação -> `FAILED` com `[infrastructure]`;
- falha de síntese -> `FAILED` sem apagar mensagens publicadas.

A execução real continua a ser necessária para validar o transporte e a
agregação fim-a-fim.
