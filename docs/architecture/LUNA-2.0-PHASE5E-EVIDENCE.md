# LUNA 2.0 — Phase 5E evidence

**Fonte:** `LUNA-2.0-KNOWLEDGE-PLANE.md` §9; G5E em
`LUNA-2.0-KNOWLEDGE-ACCEPTANCE.md`.

**Decisão:** **G5E PASS no âmbito explícito**, com limitações de cobertura.
Não é uma declaração de segurança global nem de produção.

## Critérios G5E

| Critério | Estado |
|---|---|
| Modelo de eventos documentado e implementado | VERIFIED |
| Métricas essenciais calculadas corretamente | VERIFIED (unit tests + campanha) |
| Observabilidade não expõe conteúdo privado | VERIFIED nos testes de privacidade |
| Isolamento entre projetos demonstrado | VERIFIED com leakage 0 na campanha |
| Datasets e ground truth reproduzíveis | VERIFIED (sintético, determinístico) |
| Retrieval/freshness/conflitos demonstrados | VERIFIED |
| Campanha quantitativa reproduzível | VERIFIED em 12/36/72 docs |
| Overhead medido | VERIFIED (17.06 µs/evento) |
| Regressões relevantes passam | VERIFIED nos grupos abaixo |
| Auditoria independente | PASS, com LOW/MEDIUM de cobertura corrigidos |

## Implementação

- `agent/knowledge_observability.py`: catálogo fechado, observer JSONL
  pseudonimizado/limitado, agregação, projecção read-only do AuditLog,
  métricas de ranking e leakage.
- `agent/knowledge_eval.py`: dataset sintético, campanha real Qdrant/bge-m3,
  cleanup de colecções e relatório.
- `agent/knowledge_cli.py`: `ai knowledge metrics|eval`.
- `agent/memory.py` / `memory_governance.py`: eventos de add/search/revalidate/
  forget/expire/conflict/downgrade/consolidate; observer best-effort.
- `agent/knowledge_governance.py`: evento de autorização allow/deny.
- `agent/knowledge_store.py`: projecção de AuditLog sem IDs/hashes brutos.
- `agent/documents.py` / `agent/cli.py`: wiring opcional do observer e CLI.

## Testes

| Comando | Resultado |
|---|---|
| `tests/test_phase5e_observability.py` | **13 passed** |
| `tests/test_phase5e_eval_live.py` | **1 passed** |
| 5E + 5D + memory/governance/5A/5B/5C | **206 passed** em 437.83 s |
| publication/embedding/document 5B.5 | **95 passed** em 88.74 s |
| governance/auth/budget/write-back | **111 passed** em 3.96 s |
| Suite integral | **NOT RUN** |

A execução conjunta de auth/budget com 5B.5 no mesmo processo continua a
sofrer a poluição pré-existente de `AI_RAG=0`/`AI_MEMORY=0`/`AI_DOCUMENTS=0`
no import de `test_l3_authorization.py`/`test_l4_budget.py`; os grupos isolados
passam (95 e 111). Não é regressão 5E.

O teste live inicialmente teve um timeout de embedding a frio; o provider foi
medido com timeout explícito de 120 s. A campanha final correu com modelo
carregado, colecções temporárias e cleanup.

## Campanha

Tamanhos 12/36/72 docs; 10 casos/corpus; Qdrant real + bge-m3 local.

| Corpus | P@5 | R@5 | MRR | nDCG@5 | stale/future/cross | conflito | contexto |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 12 | 0.16 | 0.70 | 0.65 | 0.663 | 0 / 0 / 0 | 1.00 | 1.00 |
| 36 | 0.16 | 0.70 | 0.65 | 0.663 | 0 / 0 / 0 | 1.00 | 1.00 |
| 72 | 0.16 | 0.70 | 0.65 | 0.663 | 0 / 0 / 0 | 1.00 | 1.00 |

Latência retrieval p50 ≈ 23.9–24.9 ms; p95 ≈ 25.6–25.9 ms. Embedding mean
≈ 45–56 ms, p95 ≈ 92–120 ms. `empty_collection_ok=true`. Overhead 1000 eventos
= 17.06 ms (17.06 µs/evento); CPU user 0.630 s, system 0.100 s, max RSS
36 752 KiB.

Os valores são sintéticos. Precision baixa reflete `top_k=5` com um relevante
por consulta; não é uma medição de documentos reais.

## Segurança e limitações

- Sink sem conteúdo, prompts, chunks, embeddings, paths ou segredos; campos
  desconhecidos descartados; project/task pseudonimizados; sem telemetria
  externa.
- Falha de observer/telemetria não altera resultados; testado com observer que
  levanta excepção.
- Auditoria de autorização continua no AuditLog; observabilidade não é
  autoridade.
- **NOT VERIFIED:** SIGKILL a meio do append, disco cheio, multi-host,
  overhead em produção, corpus real e suite integral.
- **PARTIALLY VERIFIED:** métricas de `empty_ok` no ranking (o vazio é provado
  por colecção real vazia, não por um caso `empty=True` no dataset).
- `AI_KNOWLEDGE_PLANE` OFF; sem documentos reais; `ai_documents` não tocada.

## Operação

- Qdrant parado no fim; Ollama ativo sem `bge-m3`.
- `ai_documents=0`; `ai_memory=594`; sem colecções `luna_5e_*` residuais.
