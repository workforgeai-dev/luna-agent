# Diagnóstico das falhas da suite

## Comando

```
AI_KNOWLEDGE_PLANE=0 python3 -m pytest -q
```

## Resultado canónico final

`11 failed, 8768 passed, 96 skipped, 3473 subtests passed`, exit code `1`,
1106.44 s (0:18:26). Log:
`logs/integrity-full-suite-final.log`.

A suite foi executada enquanto uma sessão AICO usava `qwen3.8:27b-opencode`.
Isso não justifica declarar PASS; os testes que falharam por carga foram
reproduzidos isoladamente.

## Falhas ambientais

### 1. `test_embeddings_5b5_task4_live_metadata`

`EmbeddingModelUnknown: modelo observado ausente: bge-m3`. O modelo residente
era `qwen3.8:27b-opencode`; `bge-m3` não estava disponível. Dependência
ambiental; nenhum modelo foi descarregado ou substituído.

### 2. `test_legacy_ingest_verifies_real_qdrant_count_and_ids`

`ConnectionRefusedError` / `KnowledgeUnavailable` em `127.0.0.1:6333`. Qdrant
não está ativo. Dependência ambiental; serviço partilhado não foi iniciado.

### 3–5. `test_rag_services_contract.py::TestVerificacaoDeModelo`

`FileNotFoundError` e `SystemExit` por cache fastembed BM25 incompleta em
`~/.cache/fastembed/models--Qdrant--bm25/snapshots/22b8d2af...` (ficheiros
`arabic.txt`, `english.txt`, `config.json`, etc. ausentes). Dependência
ambiental.

## Falhas transientes sob carga

### 6–7. `test_p1c_job_egress_e2e.py`

- `test_job_llm_transport_through_p1b_and_cgroup`: a task ficou `QUEUED`.
- `test_job_scope_is_cleaned_after_llm_failure`: a task ficou `QUEUED`.

O teste usa LLM HTTP local simulado (não carrega modelo) e um supervisor de
job. Isolado:

```
python -m pytest -q tests/test_p1c_job_egress_e2e.py
2 passed in 124.06 s
```

A falha na suite é compatível com contenção/arranque transitório do supervisor
enquanto AICO e a suite disputavam CPU; não foi reproduzida isoladamente. Fica
classificada como **transiente de ambiente/carga**, não como correção de
código. Não foi convertida em skip.

### 8–10. `test_sqli_qa.py` (Ronda4Revisao3/5/6)

Falhas de orçamento temporal:

- `6.375849842999742 not less than 4` em `test_custo_por_profundidade`;
- `2.7973100320014055 not less than 2` e `2.991834514999937 not less than 2`
  nos testes de cadeia de sinks e chamadas locais.

Isolado:

```
python -m pytest -q tests/test_sqli_qa.py::Ronda4Revisao3::test_custo_por_profundidade \
  tests/test_sqli_qa.py::Ronda4Revisao5::test_cadeia_de_sinks_estaticos_sob_atributos \
  tests/test_sqli_qa.py::Ronda4Revisao6::test_chamadas_a_funcao_local_lineares
3 passed in 12.91 s
```

São thresholds de performance sensíveis a carga; não são falhas funcionais e
não foram mascaradas.

## Falha E2E não determinada

### 11. `TestRealMultiAgentEndToEnd::test_real_user_task_runs_through_full_team_pipeline`

`AssertionError: [] is not true : a equipa devia ter publicado mensagens
estruturadas`.

O endpoint real foi alcançado; o `TaskManager`/`TeamCoordinator` correu, mas
`done.context["team"]["messages"]` veio vazio. A causa não foi determinada sem
uma execução isolada com modelo livre; a sessão AICO não foi interrompida.
Classificação: **NOT VERIFIED**, não ambiental por defeito.

## Regra de classificação

- As cinco falhas de infraestrutura/modelo são ambientais e não foram
  convertidas em skips.
- As cinco falhas P1C/SQLi passam isoladamente; são transientes de carga, mas a
  suite continua FAILED.
- A E2E de equipa permanece não determinada.
- A suite canónica não pode ser descrita como aprovada.
