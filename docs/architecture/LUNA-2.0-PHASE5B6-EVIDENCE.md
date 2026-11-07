# LUNA 2.0 — Phase 5B.6 Persistent Knowledge Store Evidence

**Estado:** preparação persistente **VERIFIED**; publicação real e Knowledge
Plane global continuam **NOT AUTHORIZED**.
**Baseline:** `7c16c844cb56c748ae776f4f2a88b2a92cf77e1b`
**Branch:** `evolution/luna-2.0-phase5b5-task4-embedding-contract`
**Worktree:** `/home/elromeu/ai-worktrees/luna-2.0-phase5b5-task4`

## 1. Decisão de existência e criação

`ai_documents` não existia na inspeção inicial.

- Qdrant: container Podman existente `luna-qdrant`
- volume persistente: `/home/elromeu/.local/share/containers/storage/volumes/luna-qdrant/_data`
- endpoint: `127.0.0.1:6333`
- imagem: `qdrant/qdrant:latest` (`dd57172b0bbe...`)
- criação feita exclusivamente pelo `DocumentCollectionAdmin.ensure(
  "ai_documents", allow_create=True)`;
- nenhuma outra coleção criada, alterada ou apagada.

Schema verificado:

```text
vectors: unnamed
size: 1024
distance: Cosine
sparse vectors: absent
payload indexes: chunk_id, content_hash, document_id, project_id,
                 scope, state, version_id
```

## 2. Inventário inicial

Antes da criação:

| Coleção | Pontos | Vetor |
|---|---:|---|
| ai_e2e_rag_84ea67d2 | 0 | 1024 Cosine |
| ai_e2e_rag_b6fc399c | 0 | 1024 Cosine |
| ai_memory | 594 | 1024 Cosine |
| ai_memtest_27114e49 | 0 | 1024 Cosine |
| ai_skills | 16854 | 1024 Cosine |
| kb_hybrid | 25703 | dense 1024 Cosine |
| m35_skills | 64 | 1024 Cosine |

`ai_documents`: ausente antes desta missão; criada no schema aprovado.

## 3. E2E sintético persistente

`tests/test_phase5b6_persistent_e2e.py`:

```text
ProjectBinding
 -> DocumentStore.ingest_bound(publish_qdrant=True)
 -> quarantine/parsing/classification
 -> real bge-m3 provider
 -> persistent ai_documents
 -> independent count/scroll/payload/vector verification
 -> SQLite finalization
 -> READY persisted
```

Resultado: **1 passed**.

Verificado:

- estado devolvido `READY`;
- `documents.state == READY`;
- `current_version_id` coincide com a versão publicada;
- run/pontos com `publication_run_id`, `model_digest`, `schema_version`;
- payload `embedding_contract_version == "embedding-v1"`;
- 1024 dimensões, valores finitos e não nulos;
- count exato e scroll com a identidade do run;
- limpeza apenas da identidade exata do run;
- total da coleção voltou ao baseline (`0`);
- coleção persistente mantida.

## 4. Restart e reconnection

Qdrant foi parado e iniciado novamente pelo mecanismo local já existente
(`podman stop/start luna-qdrant`), sem alterar configuração.

Antes/depois:

- `ai_documents` presente;
- count total `0`;
- `vectors = 1024/Cosine`;
- índices inalterados:
  `chunk_id`, `content_hash`, `document_id`, `project_id`, `scope`,
  `state`, `version_id`;
- status da coleção: `green`;
- nenhum dado persistente perdido.

No fim da janela, Qdrant foi parado porque estava inativo antes da missão.
Ollama já estava ativo no início e foi preservado; `bge-m3` foi descarregado com
`ollama stop bge-m3`.

## 5. Factory e default-deny

- `build_document_store(publication_enabled=False)` por omissão;
- `publication_factory=None` por omissão;
- `publication_orchestrator=None` por omissão;
- `allow_legacy=False` por omissão;
- `build_publication_orchestrator` não cria coleções;
- `ingest_bound(publish_qdrant=False)` continua `CLASSIFIED`/`BLOCKED`;
- publicação exige opt-in explícito e orchestrator/factory;
- sem orchestrator: falha fechada;
- READY só após estado SQLite persistido READY;
- `ProjectBinding` continua a autoridade;
- nenhuma ativação por variável de ambiente.

Testes de wiring e default-deny passaram em `test_embedding_integration_5b5.py`
e `test_document_publication_5b5.py`.

## 6. Testes executados

Com Ollama e Qdrant locais disponíveis:

```text
python -m pytest -q \
  tests/test_publication_5b5_task1.py \
  tests/test_publication_5b5_task2_qdrant.py \
  tests/test_publication_5b5_task3.py \
  tests/test_embeddings_5b5_task4.py \
  tests/test_embedding_integration_5b5.py \
  tests/test_document_publication_5b5.py \
  tests/test_phase5b5_live_e2e.py \
  tests/test_phase5b6_persistent_e2e.py --disable-warnings
97 passed in 85.57s
```

```text
python -m pytest -q \
  tests/test_knowledge_plane_5a.py \
  tests/test_knowledge_plane_5b.py \
  tests/test_knowledge_plane_5b_reliability.py \
  tests/test_knowledge.py tests/test_memory.py \
  tests/test_skill_governance.py tests/test_documents_cli_prefix.py \
  tests/test_doc_sheet_write.py --disable-warnings
215 passed in 36.83s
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
312 passed, 28 subtests passed in 43.21s
```

```text
python -m pytest -q tests/test_documents_cli_prefix.py \
  tests/test_doc_sheet_write.py tests/test_documents.py -rs --disable-warnings
38 passed, 3 failed in 16.52s
```

As 3 falhas são os testes legacy Docling (`test_docx`, `test_pdf`,
`test_xlsx_table_structure`) que escrevem em `/workspace/luna-docling-*`
read-only; são pré-existentes e fora do âmbito. Não foram alterados.

A suite completa não foi executada por poder carregar modelos/ocupar GPU.

## 7. Estado final e limpeza

- `ai_documents`: **presente**;
- pontos: `0`;
- schema e índices: confirmados;
- coleções existentes: inalteradas;
- nenhuma coleção temporária `luna_5b5_*` residual;
- nenhum documento real publicado;
- `AI_KNOWLEDGE_PLANE`: **OFF**;
- Qdrant parado no fim (estava inativo antes da missão);
- Ollama deixado ativo (já estava ativo no início); `bge-m3` descarregado;
- AICO, D17 e `/mnt/cofre`: não tocados.

## 8. Limitações

- A publicação persistente real continua por autorizar; apenas o E2E sintético
  foi executado.
- `ai_documents` permanece vazia.
- O wiring de produção existe, mas não está ativado.
- Identidade de modelo é `PROVIDER_REPORTED`, não prova criptográfica.
- A suite completa não foi executada.
- Os 3 failures Docling são legado fora do âmbito.

## 9. Evidência

- este documento;
- logs:
  - core: `6598fd2b0bbbd9631584cfa16b0f262602ece8f09b441481b5df9be11aa6d7d3`
  - integração: `26c5e896355dcfb0d630970620ec8e75273018f5113e853b7a9c77dad921a57e`
  - directed: `bbad7ce711035c99c85849f086256acfcf0585e4ce69607065006ea41481fdec`
  - documentos: `ed1b6463c9d2f1c2d9ef80c0ad8ec7ec82ba230da566f7ac6422315f09f32fe9`
  - E2E persistente: `a132c74d7b7c74739e7571fb00cd0a8be848d9686b936586ce31a93451c151b2`

## 10. Revisão independente

Revisão read-only do HEAD `d644251` concluída com **APPROVED**:

- sem findings CRITICAL/HIGH/MEDIUM;
- `ai_documents` schema/índices consistentes com o código;
- E2E persistente usa limpeza exata e baseline total;
- default-deny, ProjectBinding, fencing, MAC, recovery e compensação
  preservados;
- LOW: os logs SHA-256 estão em `/tmp` e não foram commitados; os resultados
  foram reconciliados aritmeticamente, não reexecutados na auditoria;
- INFO: Qdrant estava parado na auditoria; o estado vivo foi confirmado antes
  da paragem.

Esta secção é documental; o código de produção é idêntico ao HEAD auditado.
