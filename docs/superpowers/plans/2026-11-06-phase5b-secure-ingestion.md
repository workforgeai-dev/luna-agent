# Phase 5B.1–5B.4 Secure Local Ingestion Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax.

**Goal:** Add binding-authoritative admission, quarantine, immutable provenance and parser hardening for local document ingestion, without enabling the Knowledge Plane or publishing to Qdrant.

**Architecture:** `ProjectBinding` remains the identity authority. A new `agent/ingestion.py` owns admission, safe file reads, content sniffing, limits, scanners and the canonical state machine. `DocumentStore.ingest_bound()` is the secure entry point; it verifies the binding before filesystem access, quarantines a private copy, parses the copy, records provenance in 5A SQLite, and stops at `CLASSIFIED` because Qdrant publication is out of scope. The legacy `ingest(project_id=...)` path stays available only with the flag off and is explicitly not a protected entry point.

**Tech Stack:** Python 3.14, pytest/unittest, SQLite WAL, HMAC, Linux `openat`/`O_NOFOLLOW`/`fstat`, existing Docling `RuntimeExecutor`.

**Spec:** `docs/architecture/LUNA-2.0-KNOWLEDGE-PLANE.md`, `LUNA-2.0-KNOWLEDGE-DATA-MODEL.md`, `LUNA-2.0-KNOWLEDGE-THREAT-MODEL.md`, `LUNA-2.0-KNOWLEDGE-ACCEPTANCE.md`, ADR 0005.

## Global constraints

- `AI_KNOWLEDGE_PLANE=0` by default; never enable globally.
- No Qdrant publication, no embedding, no E2E ingestion in this phase.
- Do not change PolicyEngine, AuthorizationScope, MissionSpec, RuntimeExecutor or sandbox semantics.
- Qdrant/publication/E2E remain `BLOCKED`; PDF/DOCX/XLSX remain `PARTIALLY VERIFIED`.
- Do not weaken existing tests or use mocks to prove parser/dependency availability.

## Review focus

- A path containing a symlink component must never be followed; final-component only checks are insufficient.
- A file replaced after admission must not change the parsed bytes; the quarantine copy is the parsed authority.
- A binding for one project must not be usable to read or write another project's path or DB rows.
- A parser timeout, partial extraction or unsafe content must never leave `READY` or retrievable chunks.
- Repeating the same content must reuse the immutable version, not create duplicate chunks or versions.

---

### Task 1: Admission and state-machine contracts

**Files:**
- Create: `agent/ingestion.py`
- Test: `tests/test_knowledge_plane_5b.py`

**Interfaces:**
- `IngestionLimits(max_bytes, max_pages, max_blocks, max_chunks, max_tokens, max_chars, parse_timeout)`.
- `Admission` with `canonical_path`, `quarantine_path`, `content_hash`, `size`, `mime`, `original_name`, `cleanup()`.
- `admit_to_quarantine(binding, path, *, limits, quarantine_root) -> Admission`.
- `validate_transition(current, target)` and `INGESTION_TRANSITIONS`.

- [ ] Write failing tests for symlink, traversal, magic mismatch, size limit, special file, quarantine permissions.
- [ ] Run and watch fail.
- [ ] Implement safe `openat` walk, bounded read, fstat identity checks, content sniffing and quarantine copy.
- [ ] Run tests green.

### Task 2: Binding-authoritative DocumentStore entry point

**Files:**
- Modify: `agent/documents.py`
- Modify: `agent/documents_cli.py`
- Test: `tests/test_knowledge_plane_5b.py`

**Interfaces:**
- `DocumentStore.ingest_bound(path, *, binding, scope=Scope.PROJECT) -> dict`.
- `DocumentStore` accepts `config`, `authorized_roots`, `limits`.
- `build_document_store` passes config and roots.
- CLI `ai documents ingest --binding FILE` for secure mode.

- [ ] Write failing tests for binding absent, spoofed project, wrong task/scope/root, no filesystem read before verification, and cross-project rejection.
- [ ] Implement binding verification, secure path, idempotency and manifest read-model mirror.
- [ ] Run tests green; confirm legacy path remains off/flag-gated and Qdrant is never called.

### Task 3: Provenance, immutable versions and state transitions

**Files:**
- Modify: `agent/knowledge_store.py`
- Test: `tests/test_knowledge_plane_5b.py`

**Interfaces:**
- `KnowledgeStore.get_document(binding, document_id)`.
- `KnowledgeStore.get_version(binding, version_id)`.
- `KnowledgeStore.update_document_state(binding, document_id, state, *, current_version_id=None, reason="")`.
- Existing `register_source`, `register_document`, `register_version`, `register_chunk`, `append_audit`.

- [ ] Write failing tests for original/extracted hashes, duplicate reuse, changed content new version, old version retention, audit chain and invalid transitions.
- [ ] Implement methods without changing existing MAC fields or duplicating schema.
- [ ] Run tests green.

### Task 4: Parser hardening and safety scans

**Files:**
- Modify: `agent/documents.py`
- Modify: `agent/ingestion.py`
- Test: `tests/test_knowledge_plane_5b.py`

**Interfaces:**
- `DoclingParser.parse(path, *, limits=None, ...)`.
- `safety_scan(text, metadata) -> SafetyReport`.
- Secure ingestion states: `ADMITTED -> QUARANTINED -> PARSING -> PARSED | PARSED_INCOMPLETE -> CLASSIFIED | REJECTED | FAILED`.

- [ ] Write failing tests for empty/malformed input, partial extraction, timeout, prompt injection, secret rejection, metadata normalization, chunk/page/token limits and zero READY.
- [ ] Implement limits, partial metadata, scanners and explicit failure states.
- [ ] Run tests green.

### Task 5: Regression and evidence

- [ ] Run targeted suites: new 5B + 5A + documents/CLI + knowledge/memory/context/rag/policy/auth/runtime.
- [ ] Run full suite, record exact exit/failures/skips and compare to `ba17ce5` baseline.
- [ ] Security review and independent read-only audit of final HEAD.
- [ ] Write `docs/architecture/LUNA-2.0-PHASE5B-EVIDENCE.md` with limitations and BLOCKED gates.
