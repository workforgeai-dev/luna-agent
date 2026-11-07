# LUNA 2.0 — Phase 5C.1 Controlled Operations

**Estado:** PARTIAL — operações mutáveis, tombstone/physical chunk deletion,
reconciliação INSPECT/PLAN/APPLY e CLI implementadas; operação persistente
crash-safe completa, reparação de missing points e testes de crash de deletion
continuam por completar.

## 1. Authority and mutation

`KnowledgeGovernance` remains the only document-operation policy layer. Every
operation validates the existing ProjectBinding (signature, expiry, generation,
task/scope) and records a decision in the AuditLog.

Added operations:

```text
document.revoke
document.delete
knowledge.reconcile
```

CLI commands:

```text
ai documents revoke <document_id> --binding <binding.json>
ai documents delete <document_id> --binding <binding.json> [--physical-content]
ai documents deletion-status <document_id> --binding <binding.json>
ai documents reconcile inspect --binding <binding.json>
ai documents reconcile plan --binding <binding.json>
ai documents reconcile apply --binding <binding.json> --plan-file <plan.json>
```

No `--force` exists. CLI arguments are locators; binding remains authority.

## 2. Deletion semantics

- `revoke`: READY -> INVALIDATED; in-flight states -> FAILED; idempotent.
- `delete`: exact Qdrant publication identities are removed, document becomes
  INVALIDATED; audit/provenance retained.
- `delete --physical-content`: additionally deletes exact SQLite chunks for the
  document versions. Document/version/audit evidence is retained as a tombstone.
- No broad project or collection deletion.
- Qdrant deletion is by exact publication identity, validated with
  `get_publication` MAC before use.
- Physical Qdrant deletion is not independently counted in all paths; that is a
  remaining gap.

## 3. Reconciliation

`reconciliation_plan` is read-only and produces a fingerprinted plan:

- scans Qdrant with a bounded read-only scan;
- computes expected point IDs from authoritative SQLite READY versions,
  chunks, publication runs and model identity;
- ignores points from other projects;
- proposes deletion only for unexpected PENDING points carrying exact
  document/version identity;
- marks ambiguous points `review_required`;
- marks missing authoritative points `republish_required`;
- binds plan to project, binding/generation, policy, source fingerprint,
  creation time, expiry and exact IDs.

`apply_reconciliation_plan`:

- requires the same binding/generation;
- rejects modified fingerprints, expired plans and changed source state;
- refuses plans containing non-delete actions;
- deletes exact point IDs only;
- rescans after deletion and verifies those IDs are gone;
- records audit evidence.

No automatic/ambient apply, no broad filters, no collection creation.

## 4. Remaining gaps

- No durable `knowledge_operations` table for long-running deletion/reconcile
  recovery.
- No independent Qdrant count proof after every deletion path.
- No APPLY for missing points/republish actions.
- No full crash injection for delete/reconcile operations.
- CLI mutation paths are not end-to-end tested with a real persistent Qdrant.
- SQLite provenance is retained; physical full provenance deletion is not
  implemented.
- No production activation; `AI_KNOWLEDGE_PLANE` OFF.

## 5. Security boundaries

- No caller project/scope authority.
- Binding expiry/generation/MAC preserve.
- Plan fingerprint/source fingerprint and exact IDs.
- Audit events for decisions/plans/apply/delete.
- No document content in CLI output.
- Persistent `ai_documents` remains unchanged by the mission.
