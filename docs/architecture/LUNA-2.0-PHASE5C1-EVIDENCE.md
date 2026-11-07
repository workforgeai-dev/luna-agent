# LUNA 2.0 — Phase 5C.1 Evidence

**Estado:** PARTIAL. Mutable revoke/delete, tombstone physical chunks,
reconciliation INSPECT/PLAN/APPLY and CLI implemented and tested offline;
durable operation recovery and complete deletion verification remain gaps.

## Implemented

- `KnowledgeGovernance.delete(physical_content=...)`;
- reconciliation plan/apply with source fingerprint, plan fingerprint, expiry,
  exact IDs and post-delete verification;
- exact Qdrant `delete_point_ids` (bounded, UUID-validated);
- CLI revoke/delete/deletion-status/reconcile inspect/plan/apply;
- audit records for revoke/delete/reconcile;
- existing Task 3 fencing/MAC/recovery/compensation preserved.

## Tests

```text
python -m pytest -q tests/test_knowledge_governance_5c.py
11 passed
```

```text
python -m pytest -q \
  tests/test_knowledge_governance_5c.py tests/test_knowledge_plane_5a.py \
  tests/test_knowledge_plane_5b.py tests/test_knowledge_plane_5b_reliability.py \
  tests/test_publication_5b5_task1.py tests/test_publication_5b5_task2_qdrant.py \
  tests/test_publication_5b5_task3.py tests/test_embeddings_5b5_task4.py \
  tests/test_embedding_integration_5b5.py tests/test_document_publication_5b5.py \
  --disable-warnings
202 passed
```

Directed policy/auth/runtime/budget/write-back/audit was previously 312 passed
with 28 subtests; not rerun after the final governance change.

## Security checks

- Missing/expired/foreign binding denied.
- Scope cannot be widened.
- Plan modification, expiry, cross-project/binding and changed source state
  rejected.
- Non-delete plan actions fail closed.
- Exact point IDs only; other-project points ignored.
- Post-delete scan verifies IDs absent.
- SQLite/audit evidence retained.
- `AI_KNOWLEDGE_PLANE` OFF.
- No real document; `ai_documents` remains empty/persistent; Qdrant stopped.

## Limitations

- Deleting physical SQLite provenance is not implemented; only chunks are
  physically removed, with document/version/audit retained.
- No durable operation state/recovery table; crash at deletion boundaries is
  not fully demonstrated.
- No full Qdrant count proof after every deletion.
- Missing points produce `republish_required`; APPLY refuses non-delete actions.
- CLI and reconciliation are not end-to-end tested against persistent
  `ai_documents`.
- Full suite not run.
- Three legacy Docling failures remain outside scope.

## Audit fixes

- `_source_state` now raises on inconsistent READY provenance instead of
  silently omitting the document from the authoritative expected set.
- Physical chunk deletion no longer requires a Qdrant client; Qdrant cleanup is
  a separate exact-identity step.
- CLI catches `QdrantDocumentError` and `IntegrityError`.
- Plan apply measures actual deleted point IDs and reports planned vs actual.
- `deletion-status` uses the governance decision path.
- Reconciliation apply refuses any non-delete actions and revalidates source
  fingerprint, plan fingerprint, binding/generation and expiry.
- INSPECT/PLAN remain read-only except for the intentional audit record.
