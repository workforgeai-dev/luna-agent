# Planner failure diagnosis

## Cadeia confirmada por leitura

`agent/team.py::_round_planner`:

1. Obtém `state = self._team_state(task)`.
2. Atribui `state["agents"] = team`.
3. Se `task.plan` estiver vazio, chama `self.rt._plan(task, log)`.
4. Só depois chama o primeiro `_publish(...)` com o `STATUS` do planner.

`_publish` faz `team["messages"].append(msg.to_dict())` no mesmo dicionário que
o teste lê.

Assim, `agents` preenchido com `messages == []` só é possível se o fluxo parar
entre a atribuição dos agentes e a primeira publicação. O caminho compatível é
uma exceção em `_plan()`.

## Captura da exceção

O runtime já trata a falha:

- `LLMError(kind="truncated")` -> `INCOMPLETE` e `[model] ...`;
- outras `LLMError` -> `FAILED` e `[model] ...`;
- exceção não-LLM -> `FAILED` e `[infrastructure] ...`;
- o traceback e o tipo ficam no event log e em `task.error_records`.

Não foi necessária alteração de produção para preservar a exceção. A correção
foi no teste, que antes aceitava o estado terminal e depois exigia mensagens
impossíveis nesse caminho.

## Testes determinísticos

Resultados reais desta missão:

| Cenário | Estado | Erro observado |
|---|---|---|
| Planner `LLMError(timeout)` | `FAILED` | `[model] planner timeout` |
| Planner `LLMError(truncated)` | `INCOMPLETE` | `[model] planner truncado` |
| Falha em `_publish` | `FAILED` | `[infrastructure] publish failed` |
| Falha na síntese | `FAILED` | `[model] synthesis timeout`; mensagens anteriores preservadas |

Log: `logs/team-planner-observability.log`.

## Causa concreta de `messages=[]`

O mecanismo é **VERIFIED**: falha antes do primeiro `_publish` deixa agentes e
nenhuma mensagem. A exceção concreta do run histórico continua **NOT
VERIFIED**: o teste E2E apaga o `TemporaryDirectory` e o log antigo não contém
`done.errors`. A hipótese de indisponibilidade/timeout do modelo não é
apresentada como facto.

## O que falta

Executar o E2E real com ambiente livre e capturar `done.errors` e o event log
antes da limpeza do diretório temporário. Sem isso, a causa concreta permanece
uma limitação demonstrada.
