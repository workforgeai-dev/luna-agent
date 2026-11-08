# Planner and worker failure diagnosis

## Planner before first publish

`agent/team.py::_round_planner`:

1. preenche `state["agents"] = team`;
2. chama `self.rt._plan(task, log)`;
3. só depois publica o primeiro `STATUS`.

Uma exceção em `_plan` deixa agentes e nenhuma mensagem. Isto explica o padrão
histórico `messages=[]`; a exceção concreta do run antigo continua não
recuperável porque o `TemporaryDirectory` foi apagado e o log não continha
`done.errors`.

## Defeito real encontrado na revisão

`_round_workers` e `_round_deliberation` apanhavam qualquer `Exception` de um
future e convertiam-na em `([], False, False)`. Uma `LLMError` de um worker era
assim engolida: não entrava em `done.errors` e a task podia fechar `COMPLETED`
sem trabalho real do worker.

### Reprodução antes da correção

`test_worker_llm_error_is_not_swallowed_as_completed` falhou com:

```
TaskState.COMPLETED != TaskState.FAILED
errors=[]
```

### Correção

Em `agent/team.py`, `LLMError` é apanhada separadamente, registada em
`team.role_failed` e relançada. O runtime converte-a em `FAILED` ou
`INCOMPLETE` e regista `[model]`. Falhas de infraestrutura continuam no caminho
genérico.

Commit: `4ef6c9c`.

## Resultados após a correção

```
TestPlannerFailureObservability
5 passed
```

Cenários cobertos:

- planner timeout -> `FAILED` + `[model]`;
- planner truncado -> `INCOMPLETE` + `[model]`;
- falha de publicação -> `FAILED` + `[infrastructure]`;
- falha de síntese -> `FAILED` + `[model]`, mensagens anteriores preservadas;
- falha de worker -> `FAILED` + `[model]`.

## Limitação

A causa concreta do `messages=[]` histórico não foi recuperada. O mecanismo e
os caminhos de falha são verificados; a execução real continua bloqueada.
