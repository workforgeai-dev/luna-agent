# Team E2E test analysis

## Contrato do teste

`tests/test_team.py::TestRealMultiAgentEndToEnd` é um teste de **sucesso
E2E**: tarefa real -> coordenador -> pelo menos dois agentes -> mensagens
publicadas -> verificação -> síntese.

O teste antigo aceitava `COMPLETED`, `FAILED` e `INCOMPLETE` e depois exigia
`messages`, `FINDING/STATUS`, `DECISION` e resultado. Uma falha do planner antes
do primeiro `_publish` deixa agentes no estado e `messages == []`; nesse caso o
teste aceitava o estado terminal e falhava nas asserções seguintes. O oráculo
era contraditório.

## Alteração aplicada

- O caminho de sucesso exige agora `TaskState.COMPLETED`.
- Não exige `done.errors == []`, porque o runtime regista falhas de
  pós-processamento `[infrastructure]` (por exemplo memória/Qdrant) sem
  transformar uma task `COMPLETED` em falha. O estado de sucesso continua a ser
  `COMPLETED`; os erros ficam disponíveis para diagnóstico.
- As asserções de mensagens, agentes, tipos de mensagem e resultado ficam
  intactas.

A primeira versão da correção exigia `done.errors == []`; a revisão
independente demonstrou que isso contradiz o contrato M34 e podia produzir um
falso negativo com Qdrant em baixo. A asserção foi removida no commit
`8033aeb`.

## Testes determinísticos adicionados

`TestPlannerFailureObservability` cobre:

1. `LLMError(timeout)` no planner -> `FAILED`, erro `[model]`, agentes
   presentes, `messages` vazio.
2. `LLMError(truncated)` no planner -> `INCOMPLETE`, erro `[model]`, sem
   resultado.
3. Falha de `_publish` -> `FAILED`, erro `[infrastructure]`, nunca COMPLETED.
4. Falha de síntese -> `FAILED`, erro `[model]`, mensagens já publicadas
   preservadas.

Resultados:

```
python -m pytest -q tests/test_team.py::TestPlannerFailureObservability
4 passed
```

Testes de sucesso/falha existentes continuam válidos; a alteração não substitui
o E2E real.
