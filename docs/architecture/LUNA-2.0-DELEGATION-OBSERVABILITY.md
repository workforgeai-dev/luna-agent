# LUNA 2.0 — Delegação observável

**Data:** 2026-11-07
**Âmbito:** observabilidade da decisão de delegação e da hierarquia M28.
**Invariantes:** não altera decisão, thresholds, autorização, scope, budget,
tools ou efeitos de execução.

## 1. Fluxo observado

`AgentRuntime.run` (task não-team, sem passos)
→ `_decompose`
→ `hierarchy.build`
→ `delegation.decide`
→ `TeamCoordinator.run_delegated`, quando a decisão é positiva.

`TeamCoordinator.run` (`--team`) é um caminho diferente e **não** é
delegação de subtarefas.

## 2. Eventos

Todos os eventos são JSONL em `<state>/logs/<task_id>.jsonl`, com `ts`, `event`
e correlação por `task_id`/`subtask`/`node`. A decisão negativa é registada
exatamente como a positiva.

### `delegation.decided`

Emitido antes de criar estado de delegação, para toda a decisão tomada no
caminho não-team.

Campos: `task_id`, `delegate`, `reason`, `leaves`, `parallel` (node IDs),
`unsafe` (node IDs), `plan_steps`, `complexity`, `hierarchy_nodes`,
`hierarchy_leaves`.

Razões possíveis incluem `disabled`, `no_hierarchy`, `skill_procedure`,
`single_leaf` e `no_independent_branches`. O evento não contém o pedido, o
plano completo, prompts ou respostas.

### Hierarquia

- `hierarchy.skipped`: `reason` (`complexity` ou `plan_too_short`),
  `complexity`, `plan_steps`.
- `hierarchy.proposal_empty`: proposta vazia do modelo/skill, sem instalação.
- `hierarchy.proposal_failed`: falha ao obter proposta; erro redigido.
- `hierarchy.proposed`: proposta antes da validação, com até 50 nós e apenas
  ids, tipo, parent, objectivo truncado/redigido e dependências.
- `hierarchy.decided`: `installed`, `nodes`, `proposed_nodes`, `reason`,
  `source`, `flattened` e `flattened_reasons` (até 20, redigidos).
- `hierarchy.installed`: contagens e `detail` com até 50 nós.
- `hierarchy.flattened`: razões de achatamento.

`detail` contém apenas `node_id`, `type`, `parent`, `objective` truncado a
120 caracteres e redigido por `redact_secrets`, `depends_on` (`kind`, `ref`) e
`status`. Nunca contém prompts, respostas, argumentos de tools ou conteúdo de
ficheiros.

### Execução delegada

- `delegation.created`: `parent_task_id`, `subtask`, `node`, `relation`,
  `capability`, `depends_on`, `budget`, `scope_parent`.
- `delegation.started`: `parent_task_id`, `subtask`, `node`, `slot`, `model`,
  `concurrency`, `limited_by`, `budget`, `scope_id`, `scope_fingerprint`.
- `delegation.completed` / `failed` / `cancelled` / `unknown`: `status`,
  `verified`, `stop`, `steps`, `evidence` (contagem).
- `delegation.conflict`: conflitos de recursos mutáveis.
- `delegation.aggregated`: `task_id`, `counts`, `gaps`, `conflicts`.

## 3. Redação e limites

- Objetivos são truncados e passam por `redact_secrets`.
- Nenhum evento de delegação inclui o texto integral do pedido, `MARK` de
  teste, respostas do modelo, argumentos de ferramentas ou conteúdo lido.
- O log é append-only e tem o limite existente de 2 MiB por task, com uma
  rotação `.old`; não foi criado um segundo store.
- A observabilidade é *best effort*: uma falha de escrita do log não deve
  alterar a decisão nem os efeitos; o teste atual não força falha de disco.
- Não existe trace distribuído entre hosts nesta fase; a correlação é
  `task_id` + `subtask` + `node`.

## 4. Testes

`tests/test_l5_delegation.py::Observabilidade` cobre:

- decisão negativa com `no_hierarchy` e razão;
- decisão positiva com ramos `t1`/`t2`;
- gates de complexidade e plano curto;
- proposta vazia;
- proposta registada antes da validação;
- hierarquia instalada com nós, parent e redação de segredo;
- `parent_task_id`, budget, scope e evidência do contrato;
- dependência de SUBGOAL herdada por folha;
- dependência de SUBGOAL mapeada para subtarefas de folhas reais;
- ausência de conteúdo sensível nos eventos de delegação.

Regressões executadas: `test_l5_delegation.py`, `test_m28_hierarchy.py`,
`test_ce5_team_verification_event.py`, `test_team.py`,
`test_m36_3b/3c/3d`.

## 5. Limitações

- O evento prova a decisão do runtime; não prova, por si, execução live.
- A classificação de independência continua a ser a de
  `hierarchy.parallel_candidates`, pessimista e baseada em recursos mutáveis
  detetáveis.
- A decisão `--team` não emite `delegation.decided`; é outro caminho.
- O `detail` é uma fotografia limitada, não o estado inteiro da task; o estado
  completo continua em `task.context["hierarchy"]` e no TaskStore.
- A dependência de um `SUBGOAL` é herdada pela folha e expandida para as
  folhas reais ao criar o contrato de subtarefa; sem isso, uma folha como
  `t4` podia ser tratada como READY antes dos pré-requisitos.
- A execução live pode continuar a falhar por orçamento de acções, confirmação
  humana ou qualidade do planner; esses casos não são convertidos em sucesso.
