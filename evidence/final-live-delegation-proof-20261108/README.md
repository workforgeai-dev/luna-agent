# Final live delegation proof — 2026-11-08

Modelo: `qwen3.6:35b-a3b`, digest
`096fdbd02fe620fc10cbeb6537e080f8041aece851e5d696aed024d4f70f2e47`,
Q4_K_M. Ollama real; sem mocks; sem alteração de thresholds, budgets ou scope.

## Tarefa submetida

Criar três relatórios independentes, cada um numa única `write_file`, sem
leitura nem shell/Python:

- `report_a.md` = `alpha=11`
- `report_b.md` = `beta=22`
- `report_c.md` = `gamma=33`

Depois de os três existirem, criar `summary.md` com `total=66` e
`proof=independent`, referindo os três relatórios.

O pedido está integral em `run-*/task.json`; o harness está em
`tools/run_live_proof.sh`.

## Resultados

| Run | Task | Decisão | Folhas | Resultado |
|---|---|---|---|---|
| 1 | `c43a7f21211d` | delegar | 4 | 4 COMPLETED/verificadas; parent INCOMPLETE por `files=...` ambíguo; 14 ações |
| 2 | `762fe1fc622e` | delegar | 4 | 3 COMPLETED/verificadas; t4 PENDING; parent INCOMPLETE; 10 ações |

### Run 1

- `delegation.decided`: `independent_branches`, paralelo `t1,t2,t3`.
- `sub-t1..sub-t4`: COMPLETED e verificadas.
- O oráculo independente aprovou os quatro ficheiros.
- O parent ficou INCOMPLETE porque o requisito textual `files=...` foi
  classificado como ambíguo e o conteúdo derivado não tinha prova mecânica.
- Cada subtarefa fez mais de uma ação; o modelo reescreveu ficheiros de outras
  subtarefas.

### Run 2

- `delegation.decided`: `independent_branches`, paralelo `t1,t2,t3`.
- `sub-t1..sub-t3`: COMPLETED e verificadas.
- `summary.md` foi criado pelos próprios workers, mas `t4` ficou PENDING.
- O `SUBGOAL` agregador `sg1` ficou BLOCKED: os seus critérios de conteúdo
  ("ficheiros existem e conteúdo exato") não foram fechados pelo gate, apesar
  de os três artefactos existirem.
- `sg2` dependia de `sg1`; `t4` herdou essa dependência e nunca ficou READY.
- Cada folha continuou a fazer ações redundantes fora do seu objetivo.

## Oráculo

`tools/verify_variant_1.py` e `tools/verify_variant_2.py` verificam
deterministicamente conteúdo, nomes, total e referências. Ambos devolveram
`ok: true` para os ficheiros do workspace. O oráculo não usa estados do runtime.

## Classificação

- Delegação real: **VERIFIED** (decisão, subtarefas, execução, verificação
  individual parcial).
- Agregação parent completa: **PARTIALLY VERIFIED**.
- Uma ação por folha: **FAILED**.
- Três execuções completas: **NOT VERIFIED**; apenas duas tentativas, ambas
  com parent INCOMPLETE.
- Não foram feitos retries cegos nem alterações para forçar PASS.

## Causa raiz demonstrada

1. O planner cria um `SUBGOAL` agregador com critérios de conteúdo que o gate
   não consegue fechar a partir de evidência de artefacto; o filho `t4` fica
   bloqueado pela dependência herdada.
2. O contexto entregue ao `next_action` de cada subtarefa continua a expor o
   pedido global; o modelo repete trabalho de outras folhas, excedendo o
   requisito de uma ação por folha.
3. Na run 1, a exigência `files=...` acrescentou uma ambiguidade de conclusão
   independente dos artefactos.

## Limitações

- Não foi executada uma terceira repetição porque a primeira e a segunda não
  satisfizeram o critério de agregação.
- A suite integral não foi reexecutada nesta missão; os testes focados da
  missão anterior permanecem os relevantes para este diff, que é apenas
  evidência/documentação.
- Revisão independente por subagente: **NOT VERIFIED** por limite de saldo do
  provider.
- `scope_id` ficou vazio por não ter sido usado `--authorize`; as operações
  foram `SAFE_WRITE` no workspace temporário.
