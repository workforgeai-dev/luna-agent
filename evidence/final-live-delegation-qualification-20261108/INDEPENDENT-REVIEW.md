# Revisão independente

## Execução

Subagente `review` separado, read-only, sem alterações de ficheiros e sem
execução de Ollama/modelos reais. Analisou o HEAD `3d981d1`, o caminho
`TeamCoordinator`, o teste E2E, `AgentRuntime`, `TaskManager`, `_env.py`, o log
histórico e o relatório anterior.

## Veredicto independente

**BLOCKED** para a qualificação live; E2E **NOT VERIFIED**.

A revisão confirma que o gate live deve permanecer fechado com AICO ativa e o
modelo residente diferente do modelo da prova.

## Findings

### MEDIUM: teste E2E contraditório

`tests/test_team.py` aceita `FAILED`/`INCOMPLETE` e depois exige mensagens,
`FINDING/STATUS`, `DECISION` e resultado. Uma falha do planner antes do primeiro
`_publish` produz exatamente esses terminais sem mensagens.

Cadeia factual:

- `agent/team.py::_round_planner`: `state["agents"] = team` antes de `_plan`;
- `_plan` corre antes do primeiro `_publish`;
- uma exceção em `_plan` deixa `agents` preenchido e `messages` vazio;
- os handlers de `AgentRuntime.run` convertem a exceção em `FAILED`/`INCOMPLETE`.

O teste precisa de distinguir “equipa correu até publicar” de “planner falhou
antes de publicar”. Correção mínima sugerida: condicionar as asserções de
mensagens a `COMPLETED`, ou exigir erros não vazios nos terminais anteriores à
publicação. Não foi aplicada nesta missão.

### LOW: filtro de erros do teste

O filtro de `llm_errors` só apanha duas formas textuais; erros de
infraestrutura podem escapar e o sintoma aparece como `messages=[]`.

### LOW: sonda de ambiente

`reachable(OLLAMA_TAGS)` confirma apenas que o endpoint responde, não que o
modelo pedido está disponível ou que há GPU livre.

### INFORMATIONAL

Não foi encontrado defeito de transporte/agregação. `_publish` e o teste usam o
mesmo dicionário.

## Limitações da revisão

A revisão não executou o E2E, a prova live 3/3, a suite canónica ou qualquer
teste que carregue modelos. A causa concreta da exceção do planner continua
**NOT VERIFIED**; o log histórico não contém `done.errors` nem o event log da
task.
