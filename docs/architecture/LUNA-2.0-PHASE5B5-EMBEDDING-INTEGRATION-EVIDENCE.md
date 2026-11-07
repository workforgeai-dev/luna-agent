# LUNA 2.0 — Phase 5B.5 Embedding Integration Evidence

**Estado executivo:** PARTIAL. Integração técnica do contrato de embeddings nos
caminhos documentais/RAG **VERIFIED**; qualificação live **BLOCKED**.
**Base:** `7296f2b6209660698f7f4f7d101e57866ea6c99f` (Task 4)
**Branch:** `evolution/luna-2.0-phase5b5-task4-embedding-contract`
**Worktree:** `/home/elromeu/ai-worktrees/luna-2.0-phase5b5-task4`

## 1. Track A — live qualification

Preflight observado em 2026-11-06:

- host com 61 GiB de RAM total e cerca de 38 GiB disponíveis;
- Ollama em `127.0.0.1:11434` estava **em baixo** (`/api/version` connection
  refused); não foi reiniciado;
- nenhum modelo estava carregado (`/api/ps` inacessível por serviço em baixo);
- o processo `llama-server` do reranker estava ativo, mas não foi tocado;
- não foi feita nenhuma chamada `/api/embed`, nem carregado modelo, nem usada
  GPU.

Resultado live: **BLOCKED**. A missão não reinicia serviços de produção por
instrução explícita. A qualificação de identidade por `/api/tags`/`/api/show`
já tinha sido observada na Task 4; não é inferência live e não é promovida a
`VERIFIED` para esta dimensão.

## 2. Track B — arquitetura integrada

O provider dedicado continua a ser a fronteira explícita, porque o
`ModelGateway` continua sem operação de embeddings.

Fluxo de escrita existente:

```text
config.embed_endpoint/embed_model
  -> build_ollama_embedding_provider(config)
  -> QdrantWriter(embedding_provider=...)
  -> DocumentStore / MemoryStore / SkillRegistry
  -> provider.identity() + provider.embed()
  -> vetor validado
```

Fluxo de leitura RAG:

```text
build_knowledge(config)
  -> QdrantKnowledge(embedding_provider=...)
  -> _embed(query)
  -> provider.embed()
  -> vetor validado -> Qdrant query
```

Fluxo de publicação documental (opt-in isolado):

```text
DocumentStore.ingest_bound(binding, publish_qdrant=True)
  -> parser/classification/proveniência SQLite
  -> PublicationOrchestrator(embedding_provider=...)
  -> batches <=32, identidade revalidada
  -> verificação Qdrant -> finalização SQLite READY
  -> só devolve READY se o estado persistido for READY
```

`publish_qdrant` é `False` por omissão; nesse caso `ingest_bound` termina em
`CLASSIFIED`/`publication=BLOCKED`. Para publicar exige um
`PublicationOrchestrator` explicitamente injectado e uma coleção temporária ou
administrativa já existente; não cria `ai_documents` implicitamente. A
integração foi demonstrada apenas com SQLite/Qdrant temporários e provider
determinístico, sem documento real.

### Garantias

- O caller não fornece `model_digest` ao orchestrator; a identidade vem do
  provider.
- `QdrantWriter` e `QdrantKnowledge` usam o provider quando este é fornecido
  pelas factories. Chamadas diretas com `embedding_provider=None` mantêm o
  caminho legacy apenas para compatibilidade de testes/consumidores antigos;
  as factories de produção não o usam.
- Falhas do provider em consumidores legacy são convertidas em
  `KnowledgeUnavailable`, preservando o tratamento fail-closed existente.
- O digest/dimensão/contrato continuam a ser propagados pelo orchestrator para
  o payload e verificados na leitura pós-upsert.
- Fencing, MAC, recovery e compensation da Task 3 não foram alterados.

## 3. Ficheiros alterados

- `agent/embeddings.py` — factory `build_ollama_embedding_provider`;
- `agent/qstore.py` — writer com provider opcional e sem fallback quando
  fornecido;
- `agent/knowledge.py` — `QdrantKnowledge` com provider opcional e factory;
- `agent/documents.py` — `DocumentStore`/factory com provider;
- `agent/documents.py` — `ingest_bound(publish_qdrant=True)` com orchestrator
  explícito e transição só para READY após verificação; factory desativa o
  caminho legacy (`allow_legacy=False`);
- `agent/memory.py` — `MemoryStore`/factory com provider;
- `agent/skills.py` — `SkillRegistry`/factory com provider;
- `tests/test_embedding_integration_5b5.py` — testes de integração sem rede;
- este relatório e `.claude/NOTAS.md`.

## 4. Testes observados

```text
python -m pytest -q \
  tests/test_publication_5b5_task1.py \
  tests/test_publication_5b5_task2_qdrant.py \
  tests/test_publication_5b5_task3.py \
  tests/test_embeddings_5b5_task4.py \
  tests/test_embedding_integration_5b5.py \
  tests/test_document_publication_5b5.py --disable-warnings
93 passed in 91.08s
```

```text
python -m pytest -q \
  tests/test_knowledge_plane_5a.py \
  tests/test_knowledge_plane_5b.py \
  tests/test_knowledge_plane_5b_reliability.py \
  tests/test_knowledge.py tests/test_memory.py \
  tests/test_skill_governance.py tests/test_documents_cli_prefix.py \
  tests/test_doc_sheet_write.py --disable-warnings
206 passed, 9 skipped in 38.69s
```

```text
python -m pytest -q \
  tests/test_knowledge_plane_5a.py tests/test_knowledge_plane_5b.py \
  tests/test_knowledge_plane_5b_reliability.py tests/test_knowledge.py \
  tests/test_l3_authorization.py tests/test_l4_budget.py \
  tests/test_budget_effects.py tests/test_luna2_writeback_adversarial.py \
  tests/test_m26_1_runtime.py tests/test_closeout_authority.py \
  tests/test_completion_single_authority.py tests/test_audit_20260928_policy.py \
  --disable-warnings
310 passed, 2 skipped, 28 subtests passed in 48.03s
```

```text
python -m pytest -q tests/test_documents_cli_prefix.py \
  tests/test_doc_sheet_write.py tests/test_documents.py -rs --disable-warnings
30 passed, 11 skipped in 0.44s
```

Os 9/11 skips são declarados pelos fixtures por Ollama indisponível; não foram
transformados em sucesso. A suite completa não foi executada por poder carregar
modelos/ocupar GPU.

## 5. Segurança e auditoria

- Identidade de modelo não é fornecida pelo caller; o provider usa metadata
  observada e revalida antes/depois do batch.
- O provider é `PROVIDER_REPORTED`, não uma verificação criptográfica dos pesos.
- Sem fallback silencioso: provider configurado falha com erro; não cai para
  `/api/embed` direto.
- Cross-project/scope, binding, fencing, recovery e compensation continuam
  cobertos pelas Tasks 1–3; esta integração não altera esses mecanismos.
- A qualificação live permanece BLOCKED e não deve ser apresentada como
  integração E2E demonstrada.

Revisão independente: `0b21a03`/`6cdc8e5` aprovados após fechar os findings
MEDIUM-1, LOW-2, retry pré-`begin_publication` e legacy por omissão. O commit
`a8d2595` acrescenta apenas o wiring explícito da factory e testes, e requer
revisão final no HEAD entregue. A inferência live continua BLOCKED por ausência
de Ollama; o Qdrant estava em baixo na última verificação, pelo que os testes
que dependem dele ficaram skips/falha de conexão, não uma regressão de código.

## 6. Confirmações operacionais

- `ai_documents` persistente: ausente.
- Nenhum documento real publicado.
- `AI_KNOWLEDGE_PLANE`: OFF.
- Nenhum Ollama iniciado, modelo carregado, `/api/embed` chamado ou GPU usada.
- Nenhuma coleção persistente alterada.
- AICO/D17/`/mnt/cofre`: não tocados.
