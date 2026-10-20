# Fase 5F — filtro_csv: contrato, evidência e conclusão verificável (2026-10-20)

## A. Estado Git

- Branch: `wip/fase5-filtro-csv`, worktree `/tmp/luna-f5f/wt`, derivada de `wip/fase5-ops-disk-oracle` @ `1bc8d02` (Fase 5E). Ancestralidade confirmada (`git merge-base --is-ancestor 1bc8d02 HEAD`: SIM); 5B/5C/5D/5E na cadeia.
- Commits criados: funcional (filter_qa + wiring), testes, evidência+relatório (hashes na secção I).
- Intactas: `main`, `wip/fase4-baseline`, `wip/fase4-bottleneck1`, `wip/fase5-ff-insufficient`, `wip/fase5-compara-txt`, `wip/fase5-oracle-isolation`, `wip/fase5-ops-disk-plan`, `wip/fase5-ops-disk-oracle`, `wip/sec-sqli-r4m`. Sem merge, rebase, cherry-pick nem push. `agent/sqli_qa.py` e a política SQLi não foram tocados. `RELATORIO_IMPLEMENTACAO_PC_2026-10-18.md` e `mcp/registry.json.tmp` vivem no checkout principal, preservados por isolamento.

## B. Reprodução do falso-negativo (FF/INSUFFICIENT)

`filtro_csv` (`bench.py:311`): «aplica um filtro às linhas de vendas.csv e guarda só as de valor acima de 100 em filtradas.csv», sobre `vendas.csv = item,valor / a,50 / b,150 / c,300 / d,99`, oráculo `_filtradas_ok` compara o corpo com `[(b,150),(c,300)]`.

O defeito tinha **duas camadas**, ambas confirmadas no artefacto real `evidence/bench-fase5f-live-1.jsonl` (registo INCOMPLETE às 11:27:50, pré-correção):

1. **Sem obrigação de filtragem.** `data_obligations` não gerava nenhuma obrigação para o filtro; a validação só corria `check:entregavel:filtradas.csv` (existência). O critério DATA «cálculo/validação de dados confirmado» ficava INSUFFICIENT com evidência vazia.
2. **Gate de conteúdo derivado (B1/§42).** Mesmo depois de 1 resolvido, `filtradas.csv` é um artefacto DERIVADO de `vendas.csv` (`validation.derived_artifacts`). `_derivado_sem_prova` exige prova de conteúdo OU que o alvo seja o destino do valor pedido (`proven_data_destination` via `data_destinations`). O destino do filtro não estava em `data_destinations`, logo a sua existência não contava como prova: `conteúdo derivado não verificado mecanicamente: filtradas.csv (de vendas.csv)` → UNCERTAIN → INCOMPLETE, com `real_ok=True` (false_failure, VERIFICATION_GAP).

Os testes escritos contra a implementação anterior falhavam nos positivos (sem obrigação, sem check, gate a bloquear) e rejeitavam os negativos.

## C. Correção (3 ficheiros, na camada responsável)

Padrão dos verificadores tipados existentes (`disk_qa`/`file_qa`/`ports_qa`), sem tocar em `validate()`, `gate_completion`, C4b, a semântica de `None`/INSUFFICIENT nem os outros oráculos.

1. **`agent/filter_qa.py` (novo).** Obrigação de dados de uma TRANSFORMAÇÃO. `filter_obligations(texto)` extrai `{source, op:"filtro", column, comparador, limiar, destino}` só quando o pedido declara, inequivocamente, um filtro de linhas de um CSV nomeado para um CSV de destino nomeado (sinal de filtro + destino + fonte distinta + coluna/operador/número); `[]` fora desta forma. `filter_result(ob, fonte, destino)` recompõe deterministicamente as linhas que passam o filtro a partir da FONTE ancorada e compara o CONJUNTO com o DESTINO (cabeçalho preservado, ordem irrelevante). Tri-estado: `True` satisfaz, `False` refuta, `None` não decide (coluna ausente na fonte, ficheiro ilegível/vazio) — nunca refuta por engano.
2. **`agent/executive.py` (+9/-3).** `filter_obligations` entra em `data_obligations` e em `data_value_requested` (o pedido passa a exigir valor de dados). `data_destinations` passa a incluir o destino da obrigação de filtro — o conjunto filtrado escrito nesse ficheiro é o valor pedido, pelo que o destino fica provável por `check:dados`, não por existência.
3. **`agent/validation.py` (+49/-3).** `data_checks` descasca as obrigações de filtro (como os outros QA tipados) e `_filter_checks` lê a fonte ancorada + o destino escrito (`_content_source`), chama `filter_result` e emite `check:dados:<fonte>#filtro:<coluna>` com o veredicto real; `data_sources_snapshot` ancora a fonte do filtro antes do 1.º passo (integridade: fonte alterada durante a task não dá veredicto).

**Porque não enfraquece a validação:** o destino só é aceite quando o `check:dados` do filtro está ok; um output errado (linha a mais/a menos, valor/coluna alterada, filtro ao contrário) tem `check:dados` ok=`False` — o critério DATA é refutado E `proven_data_destination` devolve `False`, logo o gate derivado continua a bloquear. A simples existência do CSV nunca compra a conclusão.

## D. Testes (`tests/test_fase5f_filtro_csv.py`, 21)

- **Contrato/obrigação:** o pedido cria 1 obrigação de filtro exacta e `data_value_requested` True; 5 pedidos sem filtro decidível (conversão, soma, contagem, sem destino, sem predicado) não criam obrigação.
- **`filter_result`, os 7 casos do contrato:** satisfaz integralmente; conserva linha que devia sair; elimina linha necessária; altera valor ou colunas; CSV válido mas semanticamente errado (filtro ao contrário); ordem irrelevante (passa); ausente/vazio/coluna inexistente não decide (`None`).
- **Integração `data_checks`:** output correto → `check:dados:vendas.csv#filtro:valor` ok=True nível content; output errado refuta; destino ausente → limitação, não check; a chave coincide com a que `_cobre_obrigacoes_de_dados` constrói; fonte alterada após âncora não passa.
- **Gate de conclusão (B1/§42):** `filtradas.csv` está em `data_destinations`; filtro correto → reconhecido como derivado, `proven_data_destination` True, `unproven_artifacts` vazio, `_derivado_sem_prova` devolve `""` (conclui); filtro errado → `proven_data_destination` False, `_derivado_sem_prova` bloqueia.

Os positivos falham na base (sem a correção); os negativos refutam em ambas.

## E. Replay offline (`fase5f/replay_offline.py` + `replay-offline.txt`)

Os scratch/AI_STATE históricos estão podados; reconstrói-se o PERCURSO REAL de validação+gate sobre o output histórico (`filtradas.csv = item,valor/b,150/c,300`). Mostra as duas camadas: camada 1 `check:dados` POSITIVO → critério DATA VERIFIED; camada 2 `_derivado_sem_prova` — CORRETO `''` → CONCLUI, ERRADO (linha a mais) `proven_data_destination=False`, `unproven=['filtradas.csv (de vendas.csv)']` → BLOQUEIA. O comportamento pós-correção do AGENTE não é reconstruível offline (muda o AI_STATE); só as corridas live mostram o estado final da LUNA.

## F. Corridas live (`qwen3.6:35b-a3b`, BENCH_MODE=auto, `LUNA_ROOT=/tmp/luna-f5f/wt`)

| | antes da correção | depois da correção |
|---|---|---|
| `bench-fase5f-live-1.jsonl` (11:27:50) | **INCOMPLETE** / real_ok=True / **false_failure** (VERIFICATION_GAP) — gate derivado bloqueou | — |
| `bench-fase5f-live-1.jsonl` (11:34:09) | — | **COMPLETED** / real_ok=True / verified_success |
| `bench-fase5f-final.jsonl` | — | **COMPLETED** / real_ok=True / verified_success / false_failure=0 |

Em ambas as corridas pós-correção o agente leu `vendas.csv`, filtrou (via `data_query`/`write_file`) e escreveu `filtradas.csv = item,valor/b,150/c,300`; a validação emitiu `check:dados:vendas.csv#filtro:valor` ok=True («2 linha(s) com valor > 100, iguais ao filtro da fonte»), o gate derivado deixou de bloquear e a task concluiu COMPLETED, verificada pelo verificador real. O registo INCOMPLETE anterior no mesmo ficheiro é a reprodução do defeito (o `bench.py` grava em modo append): mostra o antes (false_failure) e o depois (COMPLETED) lado a lado.

**Nota de ambiente:** a LUNA persiste o desfecho na memória Qdrant (`luna-qdrant`, 127.0.0.1:6333). Com o container parado, a escrita falha com `Connection refused` e o classificador do bench lê o padrão como ENVIRONMENT_FAILURE (FAILED), mascarando o resultado do gate — que, instrumentado, mostrou `check:dados` ok=True e `derivados=[]` na mesma. Arranquei o container (`podman start luna-qdrant`) e a corrida limpa (`bench-fase5f-final`) deu COMPLETED. O ruído é ortogonal ao filtro_csv e não altera o veredicto da transformação.

## G. Suites de regressão

- `fase5f/suite-afetada.log`: as suites diretamente afetadas (fase5f, derivados/§42 `closeout_b5`, `m35_artifact_evidence`, família `m362` dados/conclusão/proveniência/c4b, `m29_verification`, `d1d2/h1` resposta, `artifacts`, `fase5_multi_step`, os QA tipados `disk/file/ports/kernel/sqli`, oráculos `fase5b/5c/5d/5e`, `validation_sandbox`, `b1_planner_giveup`): **1961 passed, 629 subtests**.
- Varredura ampla `tests/test_*.py`: **7747 passed, 31 skipped, 3471 subtests** (exit 0).
- `agent/sqli_qa.py` byte-a-byte igual; C4b, `validate()`, `gate_completion`, estados finais e a semântica de `None`/INSUFFICIENT intactos.

## H. Riscos e âmbito

- A obrigação de filtro é lexical: fraseados muito fora da forma coberta não geram obrigação (direção segura — sem obrigação, cai no comportamento anterior; nunca aceita um output errado). O veredicto é sempre determinístico sobre a fonte ancorada.
- `data_destinations` passou a incluir o destino do filtro; num pedido MISTO (filtro + outra obrigação de valor) esse ficheiro entra também como superfície onde o valor pedido pode ser afirmado — não refuta (é uma de várias superfícies). Fora do âmbito de filtro_csv.
- Não expandi para `ops_service`, `doc_summary`, `leak_py` nem mexi na política SQLi. A contaminação geral dos oráculos `lambda p, o` (5B/5C) continua backlog.

## I. Manifesto

Ver `fase5f/SHA256SUMS.txt`.

**Resultado:** `FILTRO_CSV CORRIGIDO — TRANSFORMAÇÃO E EVIDÊNCIA VALIDADAS` (critério DATA verificado por `check:dados:<fonte>#filtro:<coluna>` determinístico; gate de conteúdo derivado só concede conclusão a um filtro provado; output errado continua refutado; duas corridas live COMPLETED, 21 testes novos, 1961/7747 passed sem regressões).
