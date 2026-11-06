# LUNA 2.0 — Phase 5B.5 Task 3 Evidence

**Estado:** implementação concluída; segunda auditoria independente APROVADA (`e6db533`).
**Base:** `38d7d643894fe9b2953236937ea4490c8e045459` (Task 2)
**HEAD auditado:** `e6db5336d3ce85322d7659bda89738338642c8de`
**Branch:** `evolution/luna-2.0-phase5b5-task3-publication`
**Worktree:** `/home/elromeu/ai-worktrees/luna-2.0-phase5b5-task3`

## 1. Scope

Task 3 only:

- dedicated administrative creator/validator for `ai_documents`;
- typed publication orchestrator;
- durable publication-run integration with Task 1 fencing;
- independent Qdrant post-upsert verification;
- transactional SQLite finalization to `READY`;
- crash recovery and exact-identity compensation;
- adversarial tests against temporary real Qdrant collections.

Not implemented: persistent `ai_documents`, real document publication, live
embedding/Ollama integration, DocumentStore integration, retrieval changes, or
Phase 5C.

## 2. Architecture

### 2.1 Dedicated collection admin

`agent/qdrant_admin.py:DocumentCollectionAdmin` is separate from
`QdrantWriter.ensure_collection` and from the publication path.

- Inspects an existing collection before any change.
- Creates only with an explicit `allow_create=True` operator call.
- Validates 1024-dimensional unnamed Cosine vectors, no sparse vectors, and the
  seven required payload indexes.
- Never repairs, deletes or recreates an existing collection.
- Never touches `kb_hybrid`, `ai_memory`, `ai_skills` or other collections.
- Schema absence/mismatch is explicit (`COLLECTION_ABSENT`,
  `SCHEMA_MISMATCH`), never a permissive fallback.

### 2.2 Publication manifest and point identity

`agent/publication.py` builds deterministic points from persisted SQLite
chunks and caller-supplied chunk text. Text is checked against the persisted
`chunks.text_hash`; there is no unverified text source.

Point IDs use the Task 2 UUID5 contract over:

```text
project_id, document_id, version_id, chunks.ordinal, text_hash,
model_digest, schema_version
```

Payload includes `project_id`, `scope`, document/version identity,
`content_hash`, `extracted_hash`, `chunk_id`, `ordinal`, `text_hash`, page,
section, content type, `model_id`, `model_digest`, `schema_version`,
`publication_run_id`, and `state="PENDING"`. `READY` is not accepted by the
Qdrant client.

### 2.3 Orchestrator

`PublicationOrchestrator.publish` follows the approved sequence:

1. validate binding, document and version through `KnowledgeStore`;
2. validate persisted chunks against caller text;
3. inspect the Qdrant contract before durable intent;
4. build the deterministic manifest;
5. create/reuse the Task 1 publication run and obtain the SQLite fence;
6. persist `INDEXING` on document/version;
7. transition the run `PREPARED -> UPSERTING`;
8. upsert with `wait=true` through the Task 2 client;
9. transition through `UPSERTED -> VERIFYING`;
10. perform independent count/scroll/payload/vector verification;
11. finalize atomically in SQLite at the fence/generation/current-version
    boundary;
12. record every transition in AuditLog.

`PublicationOrchestrator.recover` re-verifies Qdrant before any promotion. It
never promotes a `PREPARED`, partial, expired, stale or foreign-binding run.
Compensation deletes only the exact six-field identity:

```text
project_id + document_id + version_id + publication_run_id +
model_digest + schema_version
```

### 2.4 Finalization and fencing

`KnowledgeStore._finalize_publication` is deliberately non-public. It executes
inside one `BEGIN IMMEDIATE` transaction and checks:

- binding signature and generation (`MAX(project_bindings.generation)`);
- run `binding_id`/`binding_generation`;
- run `fence` and that the run is the newest MAC-protected run for the
  document;
- document and version MACs inside the transaction;
- run state `VERIFYING`/`VERIFIED`;
- expected version;
- document/version project and state;
- version/document transitions under the canonical ingestion map.

The fence is derived from `MAX(publication_runs.fence)` and finalization
requires the current run to be the newest run for the document. The advisory
`documents.publication_epoch` is not an authorization gate; tampering it does
not revive a stale run. It writes version `VERIFIED`, document
`VERIFIED -> READY`, run `VERIFIED`, all MACs and AuditLog events in the same
transaction. A binding reissued, expired or replaced cannot finalize an old
run. The state authority is SQLite, not the Qdrant payload.

`KnowledgeStore._tx` now takes a cross-process `flock` around the SQLite
transaction and writes the external AuditLog head before `COMMIT`. A failed
head write rolls back the database; a failed commit leaves a head ahead of the
database and verification fails closed. This prevents a committed `READY` from
losing its external audit anchor.

## 3. Embedding boundary

There is no verified `ModelGateway` embedding operation. `agent/config.py`
exposes the legacy Ollama HTTP `/api/embed` endpoint, and
`agent/knowledge.py`/`agent/qstore.py` call it directly, but that is not a
verified ModelGateway embedding contract.

Therefore Task 3 does **not** claim live embedding integration:

- `PublicationOrchestrator` accepts an injected `embedding_fn(text) ->
  list[float]` and a verified `ModelIdentity(model_id, model_digest, dim)`.
- Tests use deterministic transport-only vectors.
- These tests prove protocol/transport/fencing behavior, not semantic
  embedding quality or real model correctness.
- Live bge-m3/Ollama E2E remains **BLOCKED** under the no-model/GPU constraint.

## 4. Tests and results

All Qdrant tests used temporary collections named `luna_5b5_task3_*`; no
persistent `ai_documents` was created.

### 4.1 Task 3 suite

```text
python -m pytest -q tests/test_publication_5b5_task3.py --disable-warnings
33 passed in 54.95s
```

Coverage includes:

- valid publication to `READY`;
- idempotent replay with fresh verification;
- no chunks / chunk hash divergence;
- invalid vector and model identity;
- missing and incompatible Qdrant schema;
- partial upsert, extra point, timeout;
- SQLite failure and AuditLog/head failure;
- binding expiry, cross-project binding, new binding generation;
- old run after newer publication epoch;
- tampered advisory epoch cannot revive a stale run;
- stale recovery does not mutate the newer run;
- exact-identity compensation with a foreign point preserved;
- partial recovery, prepared-run recovery, `COMPENSATING` recovery;
- repeated recovery idempotence;
- late write after compensation;
- real SIGKILL child process after durable `UPSERTED`, followed by
  independent recovery;
- replay after point loss invalidates `READY`;
- two concurrent same-version publishers with no false `READY`.

### 4.2 Task 1 + Task 2 + Task 3 directed suite

```text
python -m pytest -q \
  tests/test_publication_5b5_task1.py \
  tests/test_publication_5b5_task2_qdrant.py \
  tests/test_publication_5b5_task3.py --disable-warnings
68 passed in 73.65s
```

### 4.3 Phase 5A/5B/5B-R, knowledge, policy/auth, budget, runtime, write-back

```text
python -m pytest -q \
  tests/test_knowledge_plane_5a.py \
  tests/test_knowledge_plane_5b.py \
  tests/test_knowledge_plane_5b_reliability.py \
  tests/test_knowledge.py \
  tests/test_l3_authorization.py \
  tests/test_l4_budget.py \
  tests/test_budget_effects.py \
  tests/test_luna2_writeback_adversarial.py \
  tests/test_m26_1_runtime.py \
  tests/test_closeout_authority.py \
  tests/test_completion_single_authority.py \
  tests/test_audit_20260928_policy.py --disable-warnings
312 passed, 28 subtests passed in 43.28s
```

### 4.4 Documents regression

```text
python -m pytest -q \
  tests/test_documents_cli_prefix.py \
  tests/test_doc_sheet_write.py \
  tests/test_documents.py --disable-warnings
38 passed, 3 failed in 15.34s
```

The 3 failures are the pre-existing Docling/office ingestion failures in
`tests/test_documents.py` (`test_docx`, `test_pdf`, `test_xlsx_table_structure`)
caused by the parser writing under a read-only `/workspace` path. They are
outside Task 3 and were not changed.

### 4.5 Full suite

**NOT RUN.** The full suite is not executed because the environment constraint
prohibits starting Ollama/loading models/occupying the GPU, and the historical
baseline (`8610 passed, 12 failed, 73 skipped`) is not a current result. No
present result is claimed from it.

## 5. Real Qdrant evidence

Qdrant endpoint: `http://127.0.0.1:6333` (1.19.1).

Final inspection after tests:

```text
collections: ai_e2e_rag_84ea67d2, ai_e2e_rag_b6fc399c, ai_memory,
             ai_memtest_27114e49, ai_skills, kb_hybrid, m35_skills
ai_documents present: false
luna_5b5_task3_* remaining: none
```

Existing collections were not modified. `kb_hybrid` was not used.

## 6. Findings and limitations

- **Live embedding integration is not implemented.** The injected function is
  a contract for tests/protocol only. This is not a ModelGateway integration.
- **Persistent `ai_documents` is absent.** The admin was tested only on temporary
  collections and is not invoked by the normal ingestion path.
- **`AI_KNOWLEDGE_PLANE` remains OFF.** No feature-flag default was changed.
- **No DocumentStore integration.** Publication remains a separate component.
- **In-process authority boundary.** `_finalize_publication` is private and
  requires an existing `VERIFYING`/`VERIFIED` run, but any in-process caller
  with the store and valid binding could still call it. There is no OS-level
  capability separating the orchestrator from other trusted control-plane code.
  The runtime/PolicyEngine remains the external authorization authority; the
  feature is not wired into runtime.
- **`transition_publication` remains the Task 1 repository primitive.** It is
  not exposed to runtime and is used by the orchestrator/recovery state machine.
- **Independent review notes addressed.** The first audit returned APPROVED
  WITH NOTES and one MEDIUM: `publication_epoch` was not MAC-covered. The
  finalization gate was changed to the newest MAC-protected publication run;
  `publication_epoch` remains advisory. LOW findings (finalization error
  classification, document/version MAC checks in the final transaction,
  schema check in recovery, `max_points` bound), and stale-run recovery not
  mutating a newer run, were also fixed. A second read-only audit of the final
  HEAD is required.
- **Full suite not run** for the resource reasons above.
- **Legacy Docling failures remain** and are not Task 3 regressions.

## 7. Evidence hashes

```text
5647443ca87394caf23cd36a5cdd88720df792bb0cb9a6c9d9d62798499ac97d  task3-poststale-test.log
8b8d2e453227d57c63cc5c138527d5d0e3568e8b5de4e493a9572b753f8b06fa  task3-final3-task123.log
bc002d5a4666768ccad6e9b91dc98961060d0faca8a040c66401efdf2c83c8f5  task3-final3-directed.log
fd7e4f4e4f37b56c45b99a9d2b47d63536328cb6ae600b1ef0241a4ceb9038d7  task3-documents.log
```

The evidence document hash is recorded in the final delivery report after the
final commit; it cannot contain its own SHA-256.

## 8. Acceptance status

| Criterion | Status |
|---|---|
| Dedicated creator enforces exact schema | VERIFIED (temporary Qdrant) |
| Orchestrator validates binding/fencing | VERIFIED |
| Independent post-upsert verification | VERIFIED (real Qdrant) |
| Timeout/late writes cannot create success | VERIFIED (injection + late-write tests) |
| Stale version cannot finalize | VERIFIED |
| Recovery idempotent/fail-closed | VERIFIED (unit + SIGKILL) |
| Compensation exact identity | VERIFIED |
| READY only after verify + final transaction | VERIFIED |
| Real Qdrant temp integration | VERIFIED |
| Crash/concurrency relevant tests | VERIFIED (SIGKILL + two-worker race) |
| No CRITICAL/HIGH/MEDIUM open | VERIFIED (segunda auditoria) |
| Persistent `ai_documents` absent | VERIFIED |
| Real document not published | VERIFIED |
| Feature flag OFF | VERIFIED |
| Full suite | NOT RUN |

## 9. Independent audit

Second read-only audit of HEAD `e6db533` returned **APPROVED**:

- previous MEDIUM (unprotected `publication_epoch` used as a gate) is CLOSED;
  the gate is now the newest MAC-protected publication run;
- previous LOW findings (finalization error classification, document/version
  MAC checks, schema check in recovery, `max_points`) are closed;
- no new CRITICAL/HIGH/MEDIUM findings;
- audit ran 33 Task 3 tests, 35 Task 1+2 tests, and 96 Phase 5A/5B/5B-R tests
  (164 passed);
- `ai_documents` remains absent; temporary collections were cleaned; flag OFF;
  no real publication.

Residual INFO items are non-blocking: explicit `allow_retry` can revive an
`ABORTED_STALE` run (operator action, not the default flow); a VERIFIED-stale
run is not point-cleaned by the stale branch (not reachable through normal
`publish`); the idempotent early-return does not re-verify the document MAC
(nothing is changed on that path); and `max_points=2000` fails closed above the
limit.

Task 3 is **not** Phase 5B.5 completion. Phase 5B.5 still requires the remaining
authorized integration/verification/recovery/release gates.
