# LUNA 2.0 — Phase 5B.5 Task 2 Evidence

**Estado:** implementação concluída; revisão independente final pendente.
**Base:** `63e2b19fde4009297abd64d2f6e50c4f534bc61f`
**Branch:** `evolution/luna-2.0-phase5b5-task2-qdrant-client`
**Worktree:** `/home/elromeu/ai-worktrees/luna-2.0-phase5b5-task2`

## 1. Scope

Task 2 only:

- dedicated Qdrant `ai_documents` client;
- strict collection schema inspection;
- exact count, bounded paginated scroll, upsert, scoped delete;
- deterministic point IDs, payload and vector validation;
- typed fail-closed errors.

Not implemented: publication orchestration, verification state transitions,
recovery, compensation, READY, DocumentStore integration, 5B.6/5B.7/5C.

## 2. Binding/publication lifetime policy

The policy is fixed as follows:

- A publication run remains permanently bound to its original ProjectBinding
  identity and generation.
- A run cannot be transferred to a reissued binding.
- A run cannot gain authorization beyond the original binding's validity.
- Expiry prevents finalization.
- An expired run cannot be resumed under a different binding.
- A new attempt requires a new valid binding and a new publication run.
- Partial points from an expired run remain invisible to retrieval.
- Later compensation must be restricted to the exact publication identity.
- The Qdrant client never makes authorization decisions and never treats
  caller-supplied project IDs/scopes as proof.

This is consistent with Task 1: it stores `binding_id` and
`binding_generation`; it does not extend or transfer binding lifetime. The
publication orchestrator remains responsible for expiry/finalization.

## 3. Implementation

### Collection contract

`ai_documents` expected shape:

- one unnamed dense vector;
- size 1024;
- distance Cosine;
- no sparse vectors;
- payload indexes `project_id`, `scope`, `document_id`, `version_id`,
  `state`, `content_hash`, `chunk_id`.

`inspect_schema` returns a typed `CollectionSchema`; collection 404 is
`COLLECTION_ABSENT`; wrong dimension/distance/named vectors/sparse/missing
indexes are `SCHEMA_MISMATCH`; malformed JSON/shape is `RESPONSE_INVALID`.
No auto-creation.

### Point identity

UUID5 namespace over:

```text
project_id, document_id, version_id, persisted chunks.ordinal,
text_hash, model_digest, schema_version
```

`chunks.ordinal` is not compacted. The client verifies that the supplied point
ID equals the derived identity and the payload fields.

### Payload/vector

- Required critical fields are validated, including `publication_run_id` and
  `state`.
- `state` must be `PENDING`; `READY` is rejected by this client.
- Vector must be exactly 1024 finite numeric values, no booleans, non-zero norm.
- No silent normalization.

### Operations

- `count_exact`: full identity filter required; transport failure never becomes
  zero; malformed response is an error.
- `scroll_page`/`scroll_all`: bounded page size/point count, duplicate ID and
  non-progress detection, invalid offset rejection. Scrolling is **not**
  snapshot-isolated; pages are not claimed atomic.
- `upsert_points`: validates all points/IDs/payloads/vectors, deduplicates IDs
  in the batch, sends batches with `wait=true`; the acknowledgement is not
  treated as publication proof.
- `delete_exact`: requires `project_id + document_id + version_id +
  publication_run_id + model_digest + schema_version`; no collection-wide or
  document-only deletion.
- Errors are typed: `COLLECTION_ABSENT`, `SCHEMA_MISMATCH`,
  `QDRANT_UNAVAILABLE`, `QDRANT_TIMEOUT`, `INVALID_FILTER`, `INVALID_POINT`,
  `INVALID_VECTOR`, `INVALID_PAYLOAD`, `RESPONSE_INVALID`,
  `PAGINATION_LIMIT`, `INCOMPLETE_SCROLL`, `DELETE_SCOPE_INCOMPLETE`.

## 4. Files changed

- `agent/qdrant_documents.py` (new)
- `tests/test_publication_5b5_task2_qdrant.py` (new)
- `docs/architecture/LUNA-2.0-PHASE5B5-TASK2-EVIDENCE.md` (this file)

No `agent/qstore.py`, `kstore`, DocumentStore, Ollama, embeddings or persistent
Qdrant collection changes.

## 5. Git

- Base: `63e2b19fde4009297abd64d2f6e50c4f534bc61f`
- Implementation commit: `a7bb2ae7348f715d4d064b60105a07fce057b262`
- Review-fix commit: `79a5cb14a456c7794dcc7a35ab94424ad7d95bb6`
- Evidence commit: pending this document
- Worktree clean after commit; no remotes/remote operations

## 6. Tests

### Task 2

`pytest tests/test_publication_5b5_task2_qdrant.py -q`:

**16 passed**, 0 failed, 0 skipped, 17.55 s.

Real Qdrant temp collections cover schema correct/wrong dimension/wrong
distance/named vector/missing indexes, exact count/zero, multi-page scroll,
vector validation, point identity, payload rejection, scoped deletes, unrelated
version preservation, concurrent identical upserts and error injection.

### Directed regressions

`pytest tests/test_publication_5b5_task2_qdrant.py
tests/test_publication_5b5_task1.py tests/test_knowledge_plane_5a.py
tests/test_knowledge_plane_5b.py -q`:

**111 passed**, 0 failed, 18.49 s, exit 0.

Log: `/tmp/opencode/phase5b5-task2-targeted-final2.txt`
SHA-256: `ccf31d7fae1ce43517d610cd425aa4e3a4c1e8bf05a57e521ab1a7e97df41fa4`

### Real Qdrant cleanup

After the tests, collections were:

```text
ai_e2e_rag_84ea67d2, ai_e2e_rag_b6fc399c, ai_memory,
ai_memtest_27114e49, ai_skills, kb_hybrid, m35_skills
```

No `luna_5b5_task2_*` remained. `ai_documents` remains 404. `kb_hybrid` was not
modified.

### Full suite

Not run in this task because Ollama is active and the mission prohibits loading
models/occupying GPU. The historical 5B-R baseline is 8610 passed, 12 failed,
73 skipped, exit 1; it is not presented as a new result.

## 7. Limitations

- No publication orchestrator, post-upsert verification, recovery, compensation
  or READY.
- Qdrant scroll is not snapshot isolation; concurrent writes can cause retries.
- Timeout after server-side application and late writes require the future
  orchestrator's run/fence reconciliation; the client cannot prove absence of
  a late point.
- Client does not authorize; callers must validate binding/fencing.
- Real Qdrant tested on 1.19.1 single-node; cluster consistency not covered.
- Full suite not re-run due model/GPU restriction.
- Independent security review pending exact HEAD.
- LOW finding from review corrected: `identity_filter` now validates string fields and integer `schema_version`; invalid types are `INVALID_FILTER`, never an empty successful filter.

## 8. Evidence hashes

- Directed regression log: `ccf31d7fae1ce43517d610cd425aa4e3a4c1e8bf05a57e521ab1a7e97df41fa4`
- Implementation commit: `a7bb2ae7348f715d4d064b60105a07fce057b262`
- v2 schema checksum remains: `2f824cfd5bd25475ab4d74284612dcf102892e773526d5a64a2285ff43fed0bd`
- v1 checksum remains: `fbc994635020cc168d6380e828a25de451b9a2173b7c32a5c49bf6a5028cbb41`
