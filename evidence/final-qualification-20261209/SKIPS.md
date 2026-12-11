# Matriz dos 101 skips — suite host 2026-12-09

Suite host: **8970 passed, 101 skipped, 3494 subtests, 899,15 s, exit 0**
(`/tmp/luna-suite-host-20261209-134755/pytest.log`, host). O log não é visível
no sandbox; a matriz abaixo usa a classificação local dos mesmos testes
(`logs/skips-*.log`) e fecha exatamente em **101**.

## Resumo por dependência

| Grupo | Nº | Testes | Dependência |
|---|---:|---|---|
| Qdrant apenas | 85 | publicação 5b5 (58), documents (12), memory (7), knowledge (2), knowledge_plane legacy (1), rag_e2e (5) | Qdrant efémero (gate) |
| Qdrant + Ollama embeddings | 11 | freeze_a4 (6), 5b5 live (1), 5b6 (1), 5c2 (1), 5d (1), 5e (1) | Qdrant + `bge-m3` |
| Modelo `bge-m3` | 1 | `test_real_bge_m3_metadata_identity…` | Ollama `bge-m3` |
| Modelos Docling (PDF) | 2 | formatos `[pdf]`, injeção/segredo | cache HF Docling |
| Modelo SECURITY | 1 | `test_real_user_task_runs_through_full_team_pipeline` | `cy4k:latest` |
| Gateway live | 1 | `test_model_gateway_live.py` | `AI_GATEWAY_LIVE=1` + modelo |
| **Total** | **101** | | |

## Detalhe

### Qdrant apenas — 85

- `tests/test_publication_5b5_task3.py` — 36
- `tests/test_publication_5b5_task2_qdrant.py` — 16
- `tests/test_documents.py` — 12
- `tests/test_memory.py` — 7
- `tests/test_document_publication_5b5.py` — 6
- `tests/test_rag_e2e_degradation.py` — 5
- `tests/test_knowledge.py` — 2
- `tests/test_knowledge_plane_5b_reliability.py::test_legacy_ingest_verifies_real_qdrant_count_and_ids` — 1

Motivo: `AI_QDRANT_URL não definido…` (fail-closed do conftest).
Impacto: publicação, memória, conhecimento, freeze e RAG não exercitados live.
Comando: `bash qualification/run_qdrant_gate.sh <worktree> <log>` (Qdrant
efémero, `LUNA_REQUIRE_SERVICES=1`). Requer Podman funcional + imagem.

### Qdrant + Ollama embeddings — 11

- `tests/test_freeze_a4_rag_ghosts.py` — 6 ("Qdrant/embed indisponíveis")
- `tests/test_phase5b5_live_e2e.py` — 1
- `tests/test_phase5b6_persistent_e2e.py` — 1
- `tests/test_phase5c2_republish_e2e.py` — 1
- `tests/test_phase5d_memory_e2e.py` — 1
- `tests/test_phase5e_eval_live.py` — 1

Motivo: Qdrant efémero **e** `bge-m3` real (1024 dims).
Comando: gate Qdrant + `ollama pull bge-m3` (download, requer autorização);
depois `AI_QDRANT_URL=… LUNA_REQUIRE_SERVICES=1 pytest …`.

### Modelo `bge-m3` — 1

`tests/test_embeddings_5b5_task4_live_metadata.py` — sonda `/api/tags` e não
encontra `bge-m3`. Impacto: identidade/contrato do embedding não verificado live.
Comando: `pytest tests/test_embeddings_5b5_task4_live_metadata.py` depois de
instalar o modelo. Requisito: `bge-m3`, 1024 dims, Ollama local.

### Docling PDF — 2

`tests/test_knowledge_plane_5b_reliability.py`:
`test_real_docling_formats_through_secure_ingestion[pdf]` e
`test_secure_docling_rejects_injection_and_secret`.
Motivo: `HF_HUB_OFFLINE=1` e cache sem modelos de layout/tabela. Docx/xlsx/
pptx/html passam. Impacto: parsing/segurança de PDF não exercitados.
Comando: após popular `~/.cache/huggingface` com os modelos Docling, correr os
dois testes. Sem download até autorização.

### Modelo SECURITY — 1

`tests/test_team.py::TestRealMultiAgentEndToEnd::…`.
Motivo: `cy4k:latest` ausente (29 GB no catálogo). Com `qwen4:35b-a3b` o
pipeline corre mas o oráculo fica `INCOMPLETE`; não é equivalente.
Impacto: pipeline real de equipa não qualificado neste host.
Comando: instalar `cy4k` ou decidir um SECURITY alternativo com benchmark.

### Gateway live — 1

`tests/test_model_gateway_live.py` — `AI_GATEWAY_LIVE=1` não definido.
Impacto: transporte do gateway live não exercitado.
Comando: definir `AI_GATEWAY_LIVE=1` e `AI_GATEWAY_LIVE_MODEL` com um modelo
instalado; não é requisito de conclusão do core local.

## Nota de proveniência

O número 101 fecha como 96 (grupo Qdrant/Ollama local) + 1
(`knowledge_plane` legacy) + 4 (bge-m3, 2 Docling, cy4k). O antigo skip de
socket systemd (`test_p0b1_mcp_network`) corre no host e já não conta. O log do
host não está acessível no sandbox; os comandos locais que sustentam a matriz
estão em `logs/skips-*.log`.
