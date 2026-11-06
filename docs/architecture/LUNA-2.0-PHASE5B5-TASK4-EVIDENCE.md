# LUNA 2.0 — Phase 5B.5 Task 4 Evidence

**Estado:** contratos, provider metadata, validação e integração provider→orchestrator **VERIFIED**; inferência live de embeddings **BLOCKED**.
**Base:** `fdc987692e3b851edff43836bcb65111ae90e945` (Task 3)
**Branch:** `evolution/luna-2.0-phase5b5-task4-embedding-contract`
**Worktree:** `/home/elromeu/ai-worktrees/luna-2.0-phase5b5-task4`

## 1. Scope

Task 4 only:

- typed embedding contract and identity;
- local Ollama bge-m3 provider with injectable transport;
- metadata-derived model identity (declared/observed/provider-reported);
- bounded batch, timeout, deadline, cancellation and typed errors;
- vector validation and identity consistency;
- provider-only integration with `PublicationOrchestrator`;
- persistence of model/contract identity in Qdrant payloads;
- tests and independent review.

Not implemented: live inference, persistent `ai_documents`, real document
publication, DocumentStore/runtime integration, flag activation, 5B.6/5B.7/5C.

## 2. Root cause and investigation

### 2.1 Why no embedding contract existed

`ModelGateway` exposes `Capability.EMBEDDINGS` only for selection metadata. It
has no `embed()` operation, no embedding request/response type, no vector
validation and no model-identity authority for vectors. The existing paths
(`QdrantWriter.embed`, `QdrantKnowledge._embed`, `memory`, `skills`,
`documents`) call Ollama `/api/embed` directly and assume `embeddings[0]`.

The catalog declares `bge-m3` as PRIMARY for RAG/MEMORY/DOCUMENTS-INDEX, but its
`digest` field is `"1"`, not the model digest. There was no binding between the
declared model, the observed provider model, the vector dimension and the
published point payload.

### 2.2 Environment observed (read-only metadata)

- Ollama `127.0.0.1:11434` responds.
- `bge-m3:latest` is installed.
- full digest: `7907646426070047a77226ac3e684fbbe8410524f7b4a74d02837e43f2146bab`
- family `bert`; `bert.embedding_length=1024`; context length 8192;
  `bert.pooling_type=2`; tokenizer model `t5`.
- `/api/ps` is empty: the model is **not loaded**.
- `/api/embed` was **not called**. Doing so would load the model and occupy
  the GPU, which is prohibited in this mission.
- Qdrant `ai_documents` remains absent (HTTP 404).

## 3. Contract implemented

`agent/embeddings.py`:

- `CONTRACT_VERSION = "embedding-v1"`;
- `EmbeddingModelIdentity`: model id, SHA-256 digest, dimension, provider,
  contract version, pooling, normalization, tokenizer, max tokens/bytes,
  identity status, observed model, source and probe timestamp;
- `IdentityStatus`: `VERIFIED`, `PROVIDER_REPORTED`, `DECLARED`, `UNKNOWN`,
  `INCOMPATIBLE`;
- `EmbeddingRequest`: texts, task, timeout, monotonic deadline, cancellation
  callback, batch limit;
- `EmbeddingBatch`: validated vectors, identity, input hashes, latency, count;
- typed errors: unavailable, timeout, cancelled, unknown model, incompatible
  model, invalid response, identity changed;
- `validate_vector`: exact 1024 dimensions, numeric only, booleans rejected,
  NaN/Inf rejected, non-zero norm;
- `validate_batch`: identity fingerprint match, exact count, input-hash count,
  every vector validated;
- publication batches are split at the provider limit and the identity is
  revalidated for every batch, so documents above 32 chunks remain publishable
  without a single unbounded request;
- no silent fallback, no dimension coercion, no caller-supplied digest.

`OllamaEmbeddingProvider`:

- probes `/api/tags` and `/api/show` (metadata only, no model load);
- requires exact observed model (tag normalisation only), full 64-hex digest,
  `embedding` capability and observed dimension 1024;
- records provider-reported identity as `PROVIDER_REPORTED`, never as
  independent cryptographic verification;
- re-probes identity before and after each batch; any digest/model/dimension
  change fails with `EmbeddingIdentityChanged`;
- sends `truncate=false`; any provider refusal/error is typed and fail-closed;
- enforces byte, batch, timeout and cancellation limits;
- emits telemetry with model/digest/dimension/count/bytes/latency only, never
  input text;
- does not retry silently.

## 4. Orchestrator integration

`PublicationOrchestrator` no longer accepts a caller-provided `ModelIdentity`
or unverified `embedding_fn`. It requires an `EmbeddingProvider`, calls
`identity()` before durable publication intent, embeds the chunks in deterministic batches of at most 32, validates every
batch and identity, and only then builds the manifest and begins the
publication run.

The payload now includes:

- `model_id`;
- `model_digest`;
- `embedding_contract_version`;
- `embedding_normalization`;
- `embedding_pooling`.

All points in a run share the provider-returned identity. A provider failure,
identity change, partial response, malformed vector, timeout, cancellation or
digest mismatch creates no publication run and no `READY`.

Fencing, MAC, recovery and compensation remain the Task 3 implementation.

## 5. Files changed

- `agent/embeddings.py` (new)
- `agent/publication.py`
- `tests/test_embeddings_5b5_task4.py` (new, 12 tests)
- `tests/test_embeddings_5b5_task4_live_metadata.py` (new, metadata-only)
- `tests/test_publication_5b5_task3.py` (updated to use the provider contract)
- `docs/architecture/LUNA-2.0-PHASE5B5-TASK4-EVIDENCE.md` (new)
- `.claude/NOTAS.md`

## 6. Tests

### 6.1 Contract/provider

```text
python -m pytest -q tests/test_embeddings_5b5_task4.py --disable-warnings
12 passed
```

Covers valid identity, empty/excess input, missing model, invalid digest, wrong
dimension, missing embedding capability, model mismatch, malformed/partial
responses, count mismatch, zero/NaN/Inf/bool vectors, identity change during
batch, timeout, cancellation, no retry, deadline, telemetry without content,
and status validation.

### 6.2 Integration and regression

```text
python -m pytest -q \
  tests/test_publication_5b5_task1.py \
  tests/test_publication_5b5_task2_qdrant.py \
  tests/test_publication_5b5_task3.py \
  tests/test_embeddings_5b5_task4.py \
  tests/test_embeddings_5b5_task4_live_metadata.py \
  --disable-warnings
83 passed, 1 skipped in 78.09s
```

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
310 passed, 2 skipped, 28 subtests passed in 47.32s
```

Task 3 suite now includes:

- provider failure creates no run and no `READY`;
- identity change during publication is rejected;
- published payloads contain one consistent model/contract identity.

### 6.3 Documents

```text
python -m pytest -q tests/test_documents_cli_prefix.py \
  tests/test_doc_sheet_write.py tests/test_documents.py -rs --disable-warnings
30 passed, 11 skipped in 0.44s
```

The 11 skips are document/RAG tests that declare Ollama unavailable
(`http://127.0.0.1:11434/api/tags`). Ollama was down after the earlier metadata
observation and was not restarted. No live embedding call was made.

### 6.4 Full suite

**NOT RUN.** It could start Ollama/models or occupy the GPU; the prohibition
applies. The historical baseline is not a current result.

## 7. Live test status

- **Metadata probe:** real Ollama `/api/tags` + `/api/show` passed when the
  service was up; the final rerun skipped because Ollama stopped responding and
  was **not** restarted (prohibited). The earlier observed identity is recorded
  above.
- **Vector inference:** **BLOCKED**, not executed. Calling `/api/embed` would
  load bge-m3 and occupy the GPU. Consequently no live semantic quality,
  normalization behaviour, truncation behaviour or real vector E2E is claimed.
- Recommended later live gate: authorized maintenance window, load only
  bge-m3, call a small fixed batch, verify exact 1024 dimension, finite values,
  non-zero norm, digest stability, and compare a second identical request for
  reproducibility. Do not mix these vectors with old collections until the
  gate passes.

## 8. Security review

Independent read-only review was performed on `b7b0b2e` (APPROVED WITH NOTES,
one MEDIUM: documents above 32 chunks could not publish) and on `ce060ac`
after the batching fix (APPROVED, no CRITICAL/HIGH/MEDIUM open). The final
delivery HEAD is checked read-only after the documentation-only closeout.

## 9. Acceptance status

| Criterion | Status |
|---|---|
| Typed contract implemented/tested | VERIFIED |
| Model identity not caller-controlled | VERIFIED (provider probe; no digest argument) |
| Dimension/vectors validated | VERIFIED |
| Orchestrator receives consistent identity | VERIFIED |
| Model change cannot mix vectors | VERIFIED |
| Relevant security tests pass | VERIFIED |
| Live integration demonstrated | **BLOCKED** (no model/GPU load authorization) |

Task 4 is therefore **PARTIALLY VERIFIED**: the contract/provider/integration
dimension is verified, while live embedding inference remains BLOCKED. This does
not complete Phase 5B.5.

## 10. Operational confirmations

- `ai_documents` persistent: absent.
- No real document published.
- `AI_KNOWLEDGE_PLANE`: OFF.
- No Ollama start, model load, `/api/embed`, or GPU use.
- No AICO/D17/`/mnt/cofre` access.
- Existing Qdrant collections untouched; temporary test collections removed.
