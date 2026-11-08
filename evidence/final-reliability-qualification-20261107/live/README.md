# Live delegation evidence

Modelo: `qwen3.6:35b-a3b` (digest `096fdbd...`), workspace sintético com
`a.txt`, `b.txt`, `c.txt`, tarefa em `--deep`, `AI_DELEGATION=1`, sem `--team`.

| Run | Task | Decisão | Resultado |
|---|---|---|---|
| 1 | `2b01f9b24598` | delegar (`independent_branches`) | 4 subtarefas INCOMPLETE (`action_budget`), task FAILED |
| 2 | `7d39cb1d6c79` | não delegar (`no_hierarchy`) | task INCOMPLETE; `summary.md` ausente |
| 3 | `0cfff5f26bfe` | delegar (`independent_branches`) | sub-t2 COMPLETED/verificada; sub-t1 WAITING_CONFIRMATION; sub-t3/t4 PENDING |

A run 1 expôs a folha `t4` a executar antes dos pré-requisitos do subgoal.
A run 3, depois da correção, mostra `t4` com `DEPENDENCY` para
`sub-t1`, `sub-t2` e `sub-t3`.

Cada diretório `run-N/` contém `stdout.log`, `events.jsonl`, `task.json` e
`task.head` da execução. Não inclui `.checkpoint.key`, locks ou segredos.

`workspace-after-run3/` é uma fotografia do workspace no fim da run 3. Contém
`report_a.md` possivelmente anterior e não deve ser usado como prova de
qualidade de uma execução isolada. A qualidade live não foi validada por
oráculo independente.
