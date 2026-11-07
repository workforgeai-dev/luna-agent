# LUNA 2.0 — Phase 5C.2 Evidence

**Estado:** PARTIAL. Durable operations/MAC, delete/revoke intent, persisted
plans, replay resistance, bounded recovery and CLI implemented; missing-point
republish, full crash injection and persistent mutable E2E remain NOT VERIFIED.

## Tests

```text
python -m pytest -q tests/test_knowledge_governance_5c.py
18 passed
```

```text
python -m pytest -q \
  tests/test_knowledge_governance_5c.py tests/test_knowledge_plane_5a.py \
  tests/test_knowledge_plane_5b.py tests/test_knowledge_plane_5b_reliability.py \
  tests/test_publication_5b5_task1.py tests/test_publication_5b5_task2_qdrant.py \
  tests/test_publication_5b5_task3.py tests/test_embeddings_5b5_task4.py \
  tests/test_embedding_integration_5b5.py tests/test_document_publication_5b5.py \
  --disable-warnings
209 passed in 116.25s
```

Directed 312 passed + 28 subtests was previously observed; not rerun after the
durable-operation changes. Full suite not run.

## Security properties

- Operation records are MAC-protected and binding/generation bound.
- Invalid MAC, tampering, cross-project, expired/changed plans and non-delete
  actions fail closed.
- Replay of completed plan returns no-op (`already_completed`).
- Exact point IDs only; unrelated projects ignored; post-delete scan verifies.
- SQLite/audit evidence retained.
- No real documents; `ai_documents` remains 0 points and persistent.
- Qdrant was started for tests and stopped; `AI_KNOWLEDGE_PLANE` OFF.

## Leases and republish

- Operation leases have owner/expiry/fence and MAC verification; stale-owner
  acquisition is denied, expired leases can be reacquired with a higher fence.
- `PublicationOrchestrator.repair_missing` reuses the existing run/manifest/
  provider/verifier; `apply_republish_plan` verifies exact IDs after repair.
- Tests use a controlled orchestrator; real-provider/persistent CLI republish
  E2E remains NOT VERIFIED.

## Not demonstrated

- Persistent CLI E2E of republish against real Qdrant and a real provider.
- Full SIGKILL injection at every mutation boundary.
- Multi-process lease contention demonstration.
- Full crash safety at every mutation boundary.
- Multi-operator concurrency/leases.
- Persistent mutable CLI E2E against real Qdrant.
- Full count proof for every delete path.
- Physical deletion of SQLite provenance/audit.


## Audit correction

Recovery of `document.delete` now repeats the exact Qdrant `delete_exact`
step for every recorded publication run regardless of `physical_content`;
only SQLite chunk deletion is gated by `physical_content`. This closes the
HIGH finding where recovery could report `COMPLETED` while Qdrant points
remained. A dedicated regression test was added.


## Final acceptance (2026-11-07)

- Real republish E2E: 1 passed in 3.28s against temporary Qdrant and real
  bge-m3; missing point repaired, counts/IDs restored, replay no-op.
- Core + governance + E2E: 210 passed in 115.71s.
- Directed: 312 passed, 28 subtests in 43.76s.
- Decision: PARTIAL — ACCEPTED WITH DOCUMENTED LIMITATIONS.
- Remaining limitations: SIGKILL coverage, multi-process leases, complete CLI
  E2E, full count proof, physical provenance deletion, full suite.
