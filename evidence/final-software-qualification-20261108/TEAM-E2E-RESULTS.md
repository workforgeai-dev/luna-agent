# Team E2E results

## Contrato corrigido

`TestRealMultiAgentEndToEnd` é uma prova de sucesso. O caminho positivo exige:

- `TaskState.COMPLETED`;
- mensagens publicadas;
- `STATUS` do planner;
- pelo menos um `FINDING` de um especialista;
- `DECISION` do synthesizer;
- resultado não vazio;
- agentes `PLANNER` e `SYNTHESIZER`.

`FAILED` e `INCOMPLETE` não são aceites como sucesso. Os erros de
pós-processamento `[infrastructure]` podem existir num `COMPLETED` e ficam
disponíveis para diagnóstico; não são tratados como falha de modelo.

## Resultados determinísticos

```
python -m pytest -q tests/test_team.py -k 'not RealMultiAgent'
99 passed, 1 deselected in 3.74 s

python -m pytest -q tests/test_team.py::TestPlannerFailureObservability
5 passed in 0.85 s

python -m pytest -q tests/test_agent.py tests/test_runtime_exec.py \
  tests/test_m28_hierarchy.py tests/test_m29_verification.py
259 passed in 2.60 s
```

Cobrem planner timeout, planner truncado, falha de publicação, falha de síntese
e falha de modelo num worker. A falha de worker era anteriormente engolida e
podia produzir `COMPLETED`; a correção propaga `LLMError`.

## E2E real

**BLOCKED / NOT VERIFIED.** Não foi produzida uma execução real válida no
ambiente atual.

O teste real exige o modelo live e um ambiente sem AICO. O Ollama responde, mas
o modelo residente é `qwen3.8:27b-opencode`; o harness recusa.

Logs: `logs/live-harness-refusal.log`, `logs/team-focused.log`,
`logs/team-planner.log`, `logs/runtime-focused.log`.
