# LUNA 2.0 — Phase 5C Final Evidence

**Estado executivo:** PARTIAL. Governance core, retrieval guard, revocation,
tombstone, quotas and audit **VERIFIED**; full physical deletion/reconciliation,
complete new lifecycle persistence and production activation **NOT VERIFIED**.

## 1. Base and Git

- Base: `d187ce75fc00ce0d237f662225a4a2e0602cc9ac`
- Branch: `evolution/luna-2.0-phase5c-knowledge-governance`
- Worktree: `/home/elromeu/ai-worktrees/luna-2.0-phase5c-knowledge-governance`

## 2. Implemented

- `agent/knowledge_governance.py`:
  - explicit operations create/read/update/reindex/revoke/delete/metadata/audit;
  - ProjectBinding signature/expiry/generation/scope authority;
  - fail-closed decisions with MAC AuditLog evidence;
  - revocation using existing INVALIDATED/FAILED states;
  - tombstone deletion with exact Qdrant publication identity and retained SQLite evidence;
  - post-retrieval filtering by project, scope, READY, current version and content hash;
  - quotas for document/project bytes, chunks, candidates and context;
  - status and audit-friendly decisions.
- `DocumentStore.ingest_bound` applies governance/quota on the secure path.
- `DocumentStore.search_bound(binding, ...)` is the authorized retrieval path.
- `ai documents search --binding` uses the authorized path when the Knowledge
  Plane is active; without a binding it refuses.
- `Chunk.provenance()` includes content hash when present.
- Existing publication fencing/MAC/recovery/compensation retained.

## 3. Tests

Core governance + Phase5A/5B/5B-R + publication + embedding integration:

```text
199 passed in 152.03s
```

Directed policy/auth/budget/runtime/write-back/audit:

```text
312 passed, 28 subtests passed in 45.75s
```

Governance-only:

```text
8 passed
```

Offline targeted core:

```text
44 passed
```

A Qdrant-down ingestion run produced one environmental failure
(`test_legacy_ingest_verifies_real_qdrant_count_and_ids`, connection refused)
and skips; with Qdrant up the relevant suites passed.

Known legacy Docling failures (`test_docx`, `test_pdf`,
`test_xlsx_table_structure`) remain outside scope and were not altered.

## 3.1 Correções após revisão adversarial

- H1: o filtro de versão passou a usar `Chunk.version_id` (identidade Qdrant),
  não `chunk_id.split(':')`; `_so_versao_activa` usa `version_id` quando o
  manifesto o tem e, para manifestos históricos sem esse campo, compara o
  `content_hash` do ponto com o prefixo de versão do manifesto. Chunks UUID5
  reais e pontos históricos com content_hash já não são descartados.
- M1: falha de quota em `ingest_bound` passa por `_secure_failure` e termina
  `REJECTED`, sem deixar documento em `PARSING`.
- M2: contagem de documentos vem da tabela SQLite `documents`, não do manifesto
  display-only. Documentos novos espelham `bytes` no manifesto ao chegar a
  READY; entradas antigas sem `bytes` não são contabilizadas. `max_project_bytes`
  é, por isso, best-effort para dados históricos — limitação explícita.
- M3: `DocumentStore.search`/`recall` são bloqueados com Knowledge Plane ativo
  e store sem legacy; retenção autorizada usa `search_bound`.
- L1: `delete()` verifica MAC dos publication runs via `get_publication`.
- L2: CLI captura `KnowledgeDenied`/`KnowledgeQuotaExceeded`.

## 4. Security properties

- No caller-supplied project ID is authority.
- Scope widening via request/metadata denied.
- Expired/foreign binding denied.
- Non-READY, revoked, superseded, wrong-project/scope and content-hash-less
  document chunks denied.
- Document text cannot change policy; malicious text was tested and treated as
  data only.
- Qdrant filters are not the sole boundary; application post-filter remains.
- Deletion is exact-identity only and does not broad-delete.
- Audit decision failure is fail-closed.
- `AI_KNOWLEDGE_PLANE` remains OFF.

## 5. Limitations

- Physical SQLite provenance/audit deletion is not implemented; retention is
  explicit.
- No new persistent lifecycle state table or migration; revocation uses
  INVALIDATED/FAILED.
- No full destructive reconciliation/repair engine.
- No complete mutating CLI for revoke/delete/reconciliation.
- No full suite run.
- Live provider/real documents not exercised in Phase 5C.
- Three Docling legacy failures remain.

## 6. Operational state

- `ai_documents` persistent collection remains the Phase 5B.6 collection; no
  schema or points were modified by Phase 5C.
- Qdrant was started only for the test window and stopped afterwards.
- Ollama was active before the mission and was not restarted; no model was
  requested by Phase 5C tests.
- No real document was published.
- AICO, D17 and `/mnt/cofre` were not touched.

## 7. Evidence paths

- Governance architecture: `docs/architecture/LUNA-2.0-PHASE5C-GOVERNANCE.md`
- This evidence: `docs/architecture/LUNA-2.0-PHASE5C-EVIDENCE.md`
- `.claude/NOTAS.md`

Exact SHA-256 values are recorded in the final delivery after the final commit.
