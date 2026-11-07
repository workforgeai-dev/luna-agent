# LUNA 2.0 — Phase 5B.5 Embedding Integration Evidence

**Estado executivo:** PARTIAL. Contrato, integração, qualificação live e E2E
isolado **VERIFIED**; ativação operacional/persistente e Phase 5B.5 **não concluídas**.
**Base:** `7296f2b6209660698f7f4f7d101e57866ea6c99f` (Task 4)
**Branch:** `evolution/luna-2.0-phase5b5-task4-embedding-contract`
**Worktree:** `/home/elromeu/ai-worktrees/luna-2.0-phase5b5-task4`

## 1. Track A — live qualification

Executado em 2026-11-07 com os serviços locais existentes:

- Ollama iniciado via unit systemd existente, sem alterar configuração;
- Qdrant iniciado a partir do container Podman `luna-qdrant` existente;
- modelo carregado: apenas `bge-m3:latest`;
- identidade: `PROVIDER_REPORTED`, digest
  `7907646426070047a77226ac3e684fbbe8410524f7b4a74d02837e43f2146bab`;
- dimensão observada: 1024; contexto: 8192; pooling metadata
  `provider_reported:2`; tokenizer `t5`;
- batch de 4 inputs sintéticos fixos;
- todos os vetores com 1024 valores finitos, norma 1.0, sem vazios/parciais;
- repetição do mesmo batch: `max_abs_diff = 0.0`, mesma identidade/digest;
- primeira execução 1654 ms; repetição 55 ms;
- telemetria sem conteúdo textual (apenas hashes/dimensões/normas/latências);
- modelo residente `~689 MB` VRAM; `ollama stop bge-m3` executado;
- Ollama e Qdrant parados no fim, restaurando o estado inativo inicial.

Classificação live: **VERIFIED** para inferência real via
`OllamaEmbeddingProvider`. A identidade do modelo continua a ser
`PROVIDER_REPORTED`, não uma prova criptográfica dos pesos.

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

## 3.1 Track C — E2E isolado real

`tests/test_phase5b5_live_e2e.py` executou:

```text
ProjectBinding
 -> DocumentStore.ingest_bound(publish_qdrant=True)
 -> real bge-m3 provider
 -> temporary Qdrant collection
 -> independent count/scroll/payload/vector verification
 -> SQLite finalization
 -> persisted READY
```

Resultado observado: **1 passed**, 1.81 s. A coleção temporária foi removida.
Não foi criada `ai_documents`; nenhum documento real foi publicado.

## 4. Testes observados

```text
python -m pytest -q \
  tests/test_publication_5b5_task1.py \
  tests/test_publication_5b5_task2_qdrant.py \
  tests/test_publication_5b5_task3.py \
  tests/test_embeddings_5b5_task4.py \
  tests/test_embedding_integration_5b5.py \
  tests/test_document_publication_5b5.py \
  tests/test_phase5b5_live_e2e.py --disable-warnings
96 passed in 88.97s
```

```text
python -m pytest -q \
  tests/test_knowledge_plane_5a.py \
  tests/test_knowledge_plane_5b.py \
  tests/test_knowledge_plane_5b_reliability.py \
  tests/test_knowledge.py tests/test_memory.py \
  tests/test_skill_governance.py tests/test_documents_cli_prefix.py \
  tests/test_doc_sheet_write.py --disable-warnings
227 passed, 3 failed in 54.87s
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
312 passed, 28 subtests passed in 43.80s
```

```text
python -m pytest -q tests/test_documents_cli_prefix.py \
  tests/test_doc_sheet_write.py tests/test_documents.py -rs --disable-warnings
30 passed, 11 skipped in 0.44s
```

Os 3 failures são os testes legacy do Docling (`test_docx`, `test_pdf`,
`test_xlsx_table_structure`), que escrevem em `/workspace/luna-docling-*`
read-only; são pré-existentes e fora do âmbito. As restantes suites dirigidas
passaram. A suite completa não foi executada por poder carregar modelos/ocupar
GPU.

## 5. Segurança e auditoria

- Identidade de modelo não é fornecida pelo caller; o provider usa metadata
  observada e revalida antes/depois do batch.
- O provider é `PROVIDER_REPORTED`, não uma verificação criptográfica dos pesos.
- Sem fallback silencioso: provider configurado falha com erro; não cai para
  `/api/embed` direto.
- Cross-project/scope, binding, fencing, recovery e compensation continuam
  cobertos pelas Tasks 1–3; esta integração não altera esses mecanismos.
- A qualificação live e o E2E isolado foram executados com sucesso; a
  ativação persistente continua por autorizar.

Revisão independente: `0b21a03`/`6cdc8e5`/`f2d1815` aprovados após fechar
MEDIUM-1, LOW-2, retry pré-`begin_publication` e legacy por omissão. O teste
live e a evidência final são posteriores e requerem verificação final do HEAD
entregue; o código de produção não foi alterado por eles.

## 6. Confirmações operacionais

- `ai_documents` persistente: ausente.
- Nenhum documento real publicado.
- `AI_KNOWLEDGE_PLANE`: OFF.
- Ollama e Qdrant foram iniciados para a janela de teste e parados no fim;
  modelo `bge-m3` descarregado (`ollama stop`).
- Nenhuma coleção persistente alterada; `ai_documents` ausente; nenhuma
  `luna_5b5_*` residual.
- AICO/D17/`/mnt/cofre`: não tocados.
