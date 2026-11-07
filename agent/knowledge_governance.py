"""Phase 5C governance layer over the existing KnowledgeStore/ProjectBinding.

This module deliberately does not create a second authorization engine. It
uses the existing signed ProjectBinding verifier/KnowledgeStore checks and
adds explicit document operations, lifecycle predicates, revocation/tombstone
semantics, post-retrieval filtering, quotas and audit records.

It never treats document/Qdrant content as authority.
"""
from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Iterable, Optional

from .knowledge import Chunk, Scope
from .knowledge_store import IntegrityError, KnowledgeStore


class KnowledgeDenied(RuntimeError):
    pass


class KnowledgeInvalidTransition(KnowledgeDenied):
    pass


class KnowledgeQuotaExceeded(KnowledgeDenied):
    pass


class Operation(str, Enum):
    CREATE = "document.create"
    READ = "document.read"
    UPDATE = "document.update"
    REINDEX = "document.reindex"
    REVOKE = "document.revoke"
    DELETE = "document.delete"
    METADATA_READ = "document.metadata.read"
    AUDIT_READ = "document.audit.read"


@dataclass(frozen=True)
class GovernanceQuotas:
    max_documents_per_project: int = 10_000
    max_document_bytes: int = 50 * 1024 * 1024
    max_project_bytes: int = 2 * 1024 * 1024 * 1024
    max_chunks_per_document: int = 2_000
    max_retrieval_candidates: int = 256
    max_context_chars: int = 8_000

    def validate(self) -> None:
        for name, value in self.__dict__.items():
            if not isinstance(value, int) or value <= 0:
                raise KnowledgeDenied(f"quota inválida: {name}")


@dataclass(frozen=True)
class Decision:
    operation: str
    allowed: bool
    reason: str
    project_id: str
    binding_id: str
    binding_generation: int
    document_id: str = ""
    version_id: str = ""
    scope: str = ""
    policy_version: str = "5c-v1"
    decided_at: float = field(default_factory=time.time)

    def fingerprint(self) -> str:
        raw = json.dumps({
            "operation": self.operation, "allowed": self.allowed,
            "reason": self.reason, "project_id": self.project_id,
            "binding_id": self.binding_id,
            "binding_generation": self.binding_generation,
            "document_id": self.document_id, "version_id": self.version_id,
            "scope": self.scope, "policy_version": self.policy_version,
            "decided_at": self.decided_at,
        }, sort_keys=True, separators=(",", ":")).encode()
        return hashlib.sha256(raw).hexdigest()


class KnowledgeGovernance:
    def __init__(self, store: KnowledgeStore, *, quotas: Optional[GovernanceQuotas] = None,
                 qdrant=None, actor: str = "knowledge-governance"):
        self.store = store
        self.quotas = quotas or GovernanceQuotas()
        self.quotas.validate()
        self.qdrant = qdrant
        self.actor = str(actor)[:200]
        self.policy_version = "5c-v1"

    def _decision(self, binding, op: Operation, *, allowed: bool, reason: str,
                  document_id: str = "", version_id: str = "",
                  scope: str = "") -> Decision:
        return Decision(
            operation=op.value, allowed=allowed, reason=str(reason)[:300],
            project_id=getattr(binding, "project_id", ""),
            binding_id=getattr(binding, "binding_id", ""),
            binding_generation=int(getattr(binding, "generation", 0) or 0),
            document_id=str(document_id), version_id=str(version_id),
            scope=str(scope), policy_version=self.policy_version)

    def _audit(self, decision: Decision, *, action: str) -> None:
        # Audit failure is fail-closed: a policy decision without durable
        # evidence must not be treated as authorized.
        self.store.append_audit(
            self.actor, action, "knowledge_decision",
            decision.fingerprint(),
            before_hash=decision.project_id,
            after_hash=("ALLOW" if decision.allowed else "DENY") + ":" +
                       decision.operation)

    def _binding(self, binding, scope: str = ""):
        # Existing authority: signature, expiry, generation, task/scope.
        b = self.store._check_binding(binding, scope or None)
        return b

    def _doc(self, b, document_id: str):
        try:
            return self.store.get_document(b, document_id)
        except Exception:
            return None

    def decide(self, binding, operation: Operation, *, document_id: str = "",
               version_id: str = "", scope: str = "",
               record: bool = True) -> Decision:
        b = None
        try:
            b = self._binding(binding, scope)
        except Exception as e:
            d = self._decision(binding, operation, allowed=False,
                               reason=f"binding: {e}", document_id=document_id,
                               version_id=version_id, scope=scope)
            if record:
                self._audit(d, action="knowledge.policy.denied")
            return d
        bad = ""
        doc = None
        if operation is not Operation.CREATE:
            doc = self._doc(b, document_id)
            if doc is None:
                bad = "documento inexistente ou inacessível"
            elif doc.get("project_id") != b.project_id:
                bad = "documento de outro projeto"
            elif version_id and doc.get("current_version_id") != version_id:
                bad = "versão não é a corrente"
        if not bad and doc is not None and doc.get("scope") not in b.scopes:
            bad = "scope documental fora do binding"
        if not bad:
            state = (doc or {}).get("state", "")
            if operation is Operation.CREATE:
                if not scope or scope.upper() not in b.scopes:
                    bad = "scope de criação não autorizado"
            elif operation in (Operation.READ,):
                if state != "READY":
                    bad = f"documento não READY: {state or '?'}"
                if state == "INVALIDATED":
                    bad = "documento revogado"
            elif operation in (Operation.UPDATE, Operation.REINDEX):
                if state not in ("READY", "FAILED"):
                    bad = f"estado não mutável: {state or '?'}"
            elif operation in (Operation.REVOKE, Operation.DELETE):
                if state == "INVALIDATED":
                    pass  # idempotent
                elif state not in ("READY", "FAILED", "INDEXING", "VERIFIED"):
                    bad = f"estado não revogável: {state or '?'}"
            elif operation is Operation.METADATA_READ:
                if doc is None:
                    bad = "documento inexistente"
            elif operation is Operation.AUDIT_READ:
                if doc is None:
                    bad = "documento inexistente"
        d = self._decision(
            b, operation, allowed=not bad, reason=bad or "allowed",
            document_id=document_id, version_id=version_id, scope=scope)
        if record:
            self._audit(d, action=("knowledge.policy.allowed" if d.allowed
                                   else "knowledge.policy.denied"))
        return d

    def require(self, binding, operation: Operation, **kw) -> Decision:
        d = self.decide(binding, operation, **kw)
        if not d.allowed:
            raise KnowledgeDenied(d.reason)
        return d

    def check_ingest_quota(self, *, bytes_count: int, chunks: int,
                           documents: int, project_bytes: int) -> None:
        if bytes_count < 0 or chunks < 0 or documents < 0 or project_bytes < 0:
            raise KnowledgeQuotaExceeded("contabilidade negativa")
        if bytes_count > self.quotas.max_document_bytes:
            raise KnowledgeQuotaExceeded("documento acima do limite de bytes")
        if chunks > self.quotas.max_chunks_per_document:
            raise KnowledgeQuotaExceeded("documento acima do limite de chunks")
        if documents >= self.quotas.max_documents_per_project:
            raise KnowledgeQuotaExceeded("limite de documentos do projeto")
        if project_bytes + bytes_count > self.quotas.max_project_bytes:
            raise KnowledgeQuotaExceeded("limite de armazenamento do projeto")

    def check_retrieval(self, *, candidates: int, context_chars: int = 0) -> None:
        if candidates > self.quotas.max_retrieval_candidates:
            raise KnowledgeQuotaExceeded("demasiados candidatos de retrieval")
        if context_chars > self.quotas.max_context_chars:
            raise KnowledgeQuotaExceeded("contexto acima do limite")

    def _revoke_state(self, binding, document_id: str, *, reason: str) -> dict:
        doc = self.store.get_document(binding, document_id)
        state = doc.get("state")
        if state == "READY":
            return self.store.update_document_state(binding, document_id, "INVALIDATED")
        if state in ("INDEXING", "VERIFIED", "CLASSIFIED", "PARSED"):
            return self.store.update_document_state(binding, document_id, "FAILED")
        return doc

    def revoke(self, binding, document_id: str, *, reason: str = "") -> dict:
        self.require(binding, Operation.REVOKE, document_id=document_id)
        row = self._revoke_state(binding, document_id, reason=reason)
        self.store.append_audit(
            self.actor, "knowledge.document.revoked", "document", document_id,
            after_hash=str(row.get("state", "")))
        return row

    def delete(self, binding, document_id: str, *, reason: str = "") -> dict:
        """Logical deletion/tombstone with exact Qdrant cleanup.

        SQLite provenance and audit remain immutable evidence (retention).
        Physical provenance deletion is deliberately not automatic.
        """
        self.require(binding, Operation.DELETE, document_id=document_id)
        doc = self.store.get_document(binding, document_id)
        deleted = 0
        if self.qdrant is not None:
            conn = self.store._connect()
            try:
                run_ids = [r["run_id"] for r in conn.execute(
                    "SELECT run_id FROM publication_runs"
                    " WHERE project_id=? AND document_id=?",
                    (binding.project_id, document_id))]
            finally:
                conn.close()
            rows = [self.store.get_publication(binding, rid) for rid in run_ids]
            for r in rows:
                self.qdrant.delete_exact(r["collection"], {
                    "project_id": binding.project_id,
                    "document_id": document_id,
                    "version_id": r["version_id"],
                    "publication_run_id": r["run_id"],
                    "model_digest": r["model_digest"],
                    "schema_version": int(r["schema_version"]),
                })
                deleted += 1
        row = self._revoke_state(binding, document_id, reason=reason)
        self.store.append_audit(
            self.actor, "knowledge.document.deleted", "document", document_id,
            before_hash=str(doc.get("state", "")),
            after_hash=f"{row.get('state','')}:qdrant_runs={deleted}")
        return {"document_id": document_id, "state": row.get("state"),
                "qdrant_runs_deleted": deleted, "retained_provenance": True}

    def filter_chunks(self, binding, chunks: Iterable[Chunk], *,
                      max_results: Optional[int] = None) -> list[Chunk]:
        b = self._binding(binding)
        allowed_scopes = set(b.scopes)
        out = []
        for c in chunks:
            if not isinstance(c, Chunk):
                continue
            if c.scope not in allowed_scopes:
                continue
            if c.project_id and c.project_id != b.project_id:
                continue
            if not c.doc_id:
                continue
            if not c.content_hash:
                continue
            doc = self._doc(b, c.doc_id)
            if doc is None or doc.get("state") != "READY":
                continue
            current = doc.get("current_version_id")
            if current:
                # Qdrant publication payloads carry version_id; chunk_id is a
                # UUID5 and must never be parsed as version:ordinal.
                if c.version_id:
                    if c.version_id != current:
                        continue
                elif c.content_hash:
                    try:
                        ver = self.store.get_version(b, current)
                    except Exception:
                        continue
                    if c.content_hash != ver.get("content_hash"):
                        continue
                else:
                    continue
            out.append(c)
            if max_results is not None and len(out) >= max_results:
                break
        return out

    def status(self, binding) -> dict:
        b = self._binding(binding)
        rows = self.store.documents_in_states(
            b, ("ADMITTED", "CLASSIFIED", "INDEXING", "VERIFIED", "READY",
                "INVALIDATED", "FAILED"))
        counts: dict[str, int] = {}
        for r in rows:
            counts[r["state"]] = counts.get(r["state"], 0) + 1
        return {"project_id": b.project_id, "binding_id": b.binding_id,
                "policy_version": self.policy_version, "documents": counts,
                "quotas": self.quotas.__dict__}
