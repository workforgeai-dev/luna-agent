# LUNA 2.0 — Phase 5C Governance Layer

**Estado:** PARTIAL — governance core, retrieval guard, revocation/tombstone,
quotas and audit implemented and tested; full physical deletion/reconciliation
and production activation remain out of scope.

## 1. Authority model

`agent/knowledge_governance.py` is an extension of the existing
`KnowledgeStore`/`ProjectBinding` authority, not a second policy engine.

Every operation uses the existing signed `ProjectBinding` verification:
signature, expiry, generation, task and scope. Caller-supplied project IDs are
never accepted as authority. A missing/invalid binding, wrong project, wrong
scope, stale generation or inaccessible document denies by default.

Operations:

- `document.create`
- `document.read`
- `document.update`
- `document.reindex`
- `document.revoke`
- `document.delete`
- `document.metadata.read`
- `document.audit.read`

Each decision is an explicit `Decision` with operation, binding identity,
generation, project, document, scope, policy version, allow/deny reason and a
fingerprint. Decisions are recorded in the existing AuditLog MAC chain.

## 2. Lifecycle and retrieval

The existing SQLite lifecycle states are retained. Governance adds strict
predicates over them:

- normal read requires `READY`;
- `INVALIDATED` is the revoked/tombstoned state and is never returned;
- non-READY, superseded, failed and revoked documents are denied;
- version identity must match the current version where supplied.

`DocumentStore.search_bound(binding, ...)` performs the authorized retrieval
path: existing project/scope candidate retrieval, then governance post-filter
by project, scope, document READY state, current version and chunk provenance.
`Chunk.provenance()` now includes `content_hash` when provided.

Qdrant payload filters remain an optimization, not the authorization boundary.
Direct low-level `QdrantKnowledge.search(project_id=...)` remains a low-level
facade; secure document retrieval is `DocumentStore.search_bound`.

## 3. Revocation and deletion

- `revoke()` marks READY documents `INVALIDATED`; for in-flight non-READY
  states it marks the document `FAILED`, preventing READY promotion.
- Retrieval denies revoked documents immediately.
- `delete()` is an exact-identity tombstone: it uses the exact publication
  identity for Qdrant cleanup when a client is supplied, then marks the
  document `INVALIDATED`. SQLite provenance and audit remain as retained
  evidence; physical provenance deletion is deliberately not automatic.
- No broad filter or collection-wide deletion is used.

## 4. Quotas and budgets

`GovernanceQuotas` bounds:

- documents per project;
- document bytes;
- project bytes (best-effort para documentos históricos sem tamanho espelhado);
- chunks per document;
- retrieval candidates;
- context characters.

`DocumentStore.ingest_bound` invokes admission governance and `check_ingest_quota`.
`search_bound` applies the retrieval result bound. Existing parser/embedding
limits remain authoritative; no second budget system was introduced.

## 5. Operational interface

`ai documents search --binding <ProjectBinding.json>` uses
`DocumentStore.search_bound` when the Knowledge Plane is enabled; without a
binding and with the Knowledge Plane active it refuses with a clear error.
Legacy/default-off behavior is preserved by the existing explicit legacy gate.

Read-only governance status is available through `KnowledgeGovernance.status`
and the existing document status/health surfaces. Mutating CLI paths remain
deliberately unavailable while the Knowledge Plane is OFF.

## 6. Prompt injection and trust

Retrieved text remains untrusted. Governance decisions are based only on
authenticated identity, lifecycle metadata and exact provenance, never on
document text, metadata instructions, scores or model output. The existing
context fence and secret redaction remain in force. This does not claim
prompt-injection is solved; it only prevents documents from becoming an
authorization source.

## 7. Recovery and reconciliation

Publication fencing, MACs, current-version checks, stale-run handling and exact
compensation from Phase 5B.5 remain intact. Governance decisions are audited.
A full destructive reconciliation engine is not implemented; deletion cleanup
is exact and retained provenance is explicit. This is a remaining gap.

## 8. Limitations

- No full physical deletion of SQLite provenance/audit (retention by design).
- No new standalone lifecycle states beyond existing SQLite states.
- No complete bounded Qdrant/SQLite repair engine.
- No full CLI for revoke/delete/reconciliation.
- No production activation; `AI_KNOWLEDGE_PLANE` remains OFF.
- Full test suite not run; Qdrant-dependent tests may be skipped when unavailable.
- Three legacy Docling failures remain outside this scope.

## 9. Tests

Offline governance suite:

```text
python -m pytest -q tests/test_knowledge_governance_5c.py
7 passed
```

Covers READY gating, cross-project denial, scope widening, expiration, quotas,
revocation/idempotency, post-retrieval filtering (including malicious text),
exact tombstone semantics, audit decisions and `search_bound`.

Targeted Phase 5B/5C offline regression:

```text
44 passed
```

Core governance + 5A/5B/5B-R + publication + embedding integration, with
Qdrant up:

```text
198 passed in 122.27s
```

Directed policy/auth/runtime/budget/write-back/audit:

```text
312 passed, 28 subtests passed in 45.75s
```

Ingestion/Qdrant-dependent run with Qdrant unavailable:
`58 passed, 17 skipped, 1 failed` — the failure is the known
`test_legacy_ingest_verifies_real_qdrant_count_and_ids` connection refusal,
not a governance regression.
