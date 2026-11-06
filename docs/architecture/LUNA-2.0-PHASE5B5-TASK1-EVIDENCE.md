# LUNA 2.0 — Phase 5B.5 Task 1 Evidence

**Estado:** implementação concluída; correções de revisão aplicadas; revisão final pendente no momento da escrita.
**Base:** `2c3cd55212c3e5293b3e7f853a583b5cce33be89`
**Branch:** `evolution/luna-2.0-phase5b5-task1-sqlite`
**Worktree:** `/home/elromeu/ai-worktrees/luna-2.0-phase5b5-task1`

## 1. Scope

Task 1 only:

- SQLite schema v1 -> v2 additive migration;
- `publication_runs` persistence;
- advisory `documents.publication_epoch`;
- typed validation, legal state transitions, MAC/AuditLog;
- migration and repository regressions.

Not implemented: Qdrant client/publication, embeddings, ModelIdentity, verification,
recovery, compensation, DocumentStore publication, READY transition, 5B.6/5B.7/5C.

## 2. Root cause / current implementation

- `SCHEMA_VERSION` was 1 and `_migrate_once` accepted only `user_version=0`
  (fresh) or the current version. A populated v1 database would be rejected
  after introducing v2.
- There was no `publication_runs` table and no advisory document epoch.
- Existing `documents` MAC fields do not include `publication_epoch`; it is
  deliberately advisory and is not included in the 5A document MAC.
- The existing `_tx` serializes AuditLog append/head within a process; the
  cross-process head barrier remains a later implementation concern.
- The legacy Docling path has a pre-existing 5B-R issue: without an explicit
  `temp_root` it writes under the read-only workspace and fails closed. This is
  outside Task 1 and was not changed here; the secure `ingest_bound` path passes
  its dedicated regression tests.

## 3. Implementation

### 3.1 Migration

- `SCHEMA_VERSION = 2`.
- Frozen `V1_SCHEMA_SUM = fbc994635020...` and `V1_TABLE_ORDER`.
- v1 branch:
  - `BEGIN IMMEDIATE`;
  - exact v1 table set;
  - `schema_meta.version=1` and known checksum;
  - `ALTER TABLE documents ADD COLUMN publication_epoch INTEGER NOT NULL DEFAULT 0`;
  - create `publication_runs` and indexes;
  - `_validate_v2`;
  - update `schema_meta.version/checksum` and `PRAGMA user_version=2`;
  - commit.
- Fresh v2 creates the complete schema and validates it.
- v2 idempotent path validates schema and repairs triggers/indexes.
- Any failure rolls back; no partial metadata.

### 3.2 Publication repository

`publication_runs` fields match the approved Task 1 contract:

```text
run_id, publication_key, binding_id, binding_generation,
project_id, document_id, version_id, collection, schema_version,
model_id, model_digest, dim, expected_points, expected_ids_hash,
expected_payload_hash, state, attempt, fence, last_error,
created_at, updated_at, verified_at, mac
```

Methods:

- `begin_publication(...)`: validates binding/document/version, computes a
  deterministic `publication_key`, increments advisory document epoch,
  persists `PREPARED`, and returns the MAC'd run. Duplicate active/verified
  keys are idempotent; terminal runs require `allow_retry=True`.
- `get_publication`, `get_publication_by_key`: project-scoped MAC verification.
- `get_publication_by_key`.
- `transition_publication(from_state, to_state, error=...)`: validates current
  state, legal transition, updates `last_error`/`verified_at`/MAC, appends
  AuditLog.
- `verify_entity("publication_run", ...)`.

States/transitions:

```text
PREPARED -> UPSERTING -> UPSERTED -> VERIFYING -> VERIFIED
FAILED -> COMPENSATING -> COMPENSATED
ABORTED_STALE
retry: FAILED | COMPENSATED | ABORTED_STALE -> PREPARED (attempt += 1)
```

`begin_publication` does not accept a caller fence; it increments and returns
the advisory epoch. The MAC'd run fence is authoritative together with the
existing `current_version_id` and binding generation.

## 4. Files changed

- `agent/knowledge_store.py`
- `tests/test_publication_5b5_task1.py` (new)
- `tests/fixtures/knowledge_v1_schema.sql` (frozen v1 schema fixture)
- `docs/architecture/LUNA-2.0-PHASE5B5-TASK1-EVIDENCE.md` (this file)

No Qdrant, embedding or publication files were changed.

## 5. Git

- Branch: `evolution/luna-2.0-phase5b5-task1-sqlite`
- Base: `2c3cd55212c3e5293b3e7f853a583b5cce33be89`
- Implementation commit: `4f5e641ff59bd68dfef0b33a868a2e9b30d1de36`
- Review-fix commit: `1d6a0ea4c3f5c988624eebac7594e612b4bbf489`
- Evidence commit: to be recorded after this document is committed
- Worktree clean after commit; no remotes/remote operations

## 6. Tests

### Migration evidence

`/tmp/opencode/phase5b5-task1-migration.txt`:

```text
before_version 1
before_checksum (1, fbc994...)
before_tables [v1 tables]
migrate {'version': 2, 'created': False, 'migrated_from': 1, ...}
after_version 2
after_checksum (2, 2f824cfd...)
after_document_columns [..., publication_epoch]
publication_columns [all 23 expected columns]
integrity ok
```

### Task 1 tests

`pytest tests/test_publication_5b5_task1.py -q`:

**19 passed**, 0 failed, 0 skipped, 0.23 s.

Covers fresh/v1 empty/v1 populated, wrong checksum, corrupt/future schema,
interrupted rollback, repeated migration, MAC/record preservation, repository
create/retrieve, uniqueness/idempotence, retry, invalid transition, stale
binding, caller fence rejection, cross-project, corruption, audit chain and
concurrent begin.

### Directed regressions

`pytest tests/test_publication_5b5_task1.py tests/test_knowledge_plane_5a.py
tests/test_knowledge_plane_5b.py tests/test_knowledge_plane_5b_reliability.py
tests/test_freeze_a4_rag_ghosts.py -q`:

**122 passed, 0 failed**, 55.52 s, exit 0.

Log: `/tmp/opencode/phase5b5-task1-targeted-4.txt`
SHA-256: `3d5b0996f2654b2aa4ae90fd1233d34bf4d5013ae8d51c5bee78234cc85ac3ac`

Task1-only log: `/tmp/opencode/phase5b5-task1-final-tests.txt`
SHA-256: `942efb5009e6557e36483fc7a42134d0c4f5d3952cd674e5415387e7e474582c`

`tests/test_documents.py` is not included in the 122-pass directed count: with
Ollama active its real Office legacy tests execute and expose a pre-existing
5B-R defect in the legacy `DocumentStore.ingest` Docling temp path (output under
the read-only workspace). It is not caused by Task 1 and was deliberately not
fixed in this scope; the secure `ingest_bound` path passes its dedicated
regressions.

### Full suite

Not executed in this task because Ollama became active during the session and
the mission forbids loading models/occupying GPU resources. The last 5B-R
baseline is historical: 8610 passed, 12 failed, 73 skipped, exit 1. This is not
a green suite and is not claimed here.

## 7. Limitations / unresolved

- Task 1 is persistence only. No publication run reaches READY.
- No Qdrant collection created or modified.
- No embedding/ModelIdentity/verification/recovery/compensation.
- Cross-process AuditLog head fencing remains a later design/implementation item.
- Full suite not re-run because of the model/GPU restriction.
- Independent security review must inspect the exact committed HEAD before this
  task is marked VERIFIED.
- The legacy Docling failure above is pre-existing 5B-R debt, not Task 1 code.

## 8. Evidence hashes

- Migration transcript: `76f775905d9c4db723613f908b22892a06f674f578e6d617b15d1ad904d58573`
- Directed regression log: `3d5b0996f2654b2aa4ae90fd1233d34bf4d5013ae8d51c5bee78234cc85ac3ac`
- v1 checksum: `fbc994635020cc168d6380e828a25de451b9a2173b7c32a5c49bf6a5028cbb41`
- v2 checksum: `2f824cfd5bd25475ab4d74284612dcf102892e773526d5a64a2285ff43fed0bd`
- Implementation commit: `4f5e641ff59bd68dfef0b33a868a2e9b30d1de36`
- Review-fix commit: `1d6a0ea4c3f5c988624eebac7594e612b4bbf489`
