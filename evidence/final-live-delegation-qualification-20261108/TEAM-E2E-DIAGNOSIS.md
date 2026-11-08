# Team E2E: diagnóstico de `messages=[]`

## Estado

**NOT VERIFIED.** O teste real não foi executado nesta missão porque exige
Ollama/modelo real e o ambiente está ocupado por AICO.

O diagnóstico abaixo é estático, por leitura de código e do log histórico. Não
substitui uma execução real.

## Cadeia de código

`TeamCoordinator.run()` chama primeiro `_round_planner()`.

Em `agent/team.py`:

1. `_round_planner` obtém `state = self._team_state(task)`.
2. Atribui `state["agents"] = team` antes de qualquer chamada ao modelo.
3. Se `task.plan` estiver vazio, chama `self.rt._plan(task, log)`.
4. Só depois publica a primeira mensagem `STATUS` com `_publish(...)`.

`_publish` faz `team["messages"].append(...)` no mesmo dicionário que o teste lê
em `done.context["team"]["messages"]`. Não há cópia, fila intermédia ou
transporte separado.

Consequência factual: `agents` preenchido e `messages == []` só é possível se a
execução terminou entre a atribuição de `agents` e o primeiro `_publish`, isto
é, se `_plan()` lançou uma exceção. Se o planeamento e a síntese tivessem
corrido até ao fim, existiria pelo menos `STATUS` do planner e `DECISION` do
synthesizer.

A exceção propaga para os handlers de `AgentRuntime.run()`, que registam
`FAILED` ou `INCOMPLETE`. A causa concreta (timeout, indisponibilidade do
modelo, erro de transporte ou output inválido) não está no log histórico; o
`TemporaryDirectory` do teste foi apagado. A coincidência com AICO a ocupar o
modelo é uma hipótese, não um facto.

## Contradição do teste

`tests/test_team.py::TestRealMultiAgentEndToEnd`:

- aceita `COMPLETED`, `FAILED` e `INCOMPLETE` como estados terminais;
- depois exige `messages` não vazio, pelo menos um `FINDING`/`STATUS`, uma
  `DECISION` e `result.strip()`.

O comentário do teste justifica `FAILED`/`INCOMPLETE` para falhas de worker
depois de mensagens publicadas, mas não cobre a falha do planner antes do
primeiro `_publish`. O teste aceita um estado e depois exige propriedades que
esse estado não pode ter.

Classificação: **MEDIUM no teste**, não no núcleo de delegação. A correção
mínima é condicionar as asserções de mensagens a `COMPLETED`, ou exigir
`done.errors` não vazio quando o terminal é `FAILED`/`INCOMPLETE` por falha
anterior à publicação. Esta correção **não foi aplicada** nesta missão porque
não houve reprodução live e porque alterar o teste sem essa reprodução poderia
mascarar o comportamento real.

## Findings adicionais

- **LOW:** o filtro de `llm_errors` no teste só reconhece `"LLM indisponível"`
  ou `"LLM"` + `"timeout"`. Erros de infraestrutura registados por
  `record_error("infrastructure", ...)` podem passar e o sintoma aparece como
  `messages=[]`.
- **LOW:** `reachable(OLLAMA_TAGS)` prova que o endpoint HTTP responde, não que
  o modelo pedido está disponível ou que há GPU livre.
- **INFORMATIONAL:** não foi encontrado defeito de transporte ou agregação. O
  caminho `_publish` e a leitura do teste apontam para o mesmo objeto.

## O que falta

Executar o teste isoladamente sem AICO, com `qwen3.6:35b-a3b`, capturando
`done.errors`, o event log e o estado terminal. Sem isso, o E2E continua
`NOT VERIFIED`.
