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
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Iterable, Optional

from .knowledge import Chunk, Scope
from .knowledge_observability import classify_reason
from .knowledge_store import IntegrityError, KnowledgeStore, _mac
from .project_binding import load_key, load_or_create_key
from .qdrant_documents import make_point_id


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
    RECONCILE = "knowledge.reconcile"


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
                 qdrant=None, actor: str = "knowledge-governance", observer=None):
        self.store = store
        self.quotas = quotas or GovernanceQuotas()
        self.quotas.validate()
        self.qdrant = qdrant
        self.actor = str(actor)[:200]
        self.policy_version = "5c-v1"
        self.observer = observer

    def _ensure_ops(self) -> None:
        with self.store._tx() as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS knowledge_operations (
                op_id TEXT PRIMARY KEY,
                op_type TEXT NOT NULL,
                project_id TEXT NOT NULL,
                binding_id TEXT NOT NULL,
                binding_generation INTEGER NOT NULL,
                document_id TEXT NOT NULL DEFAULT '',
                version_id TEXT NOT NULL DEFAULT '',
                state TEXT NOT NULL,
                payload TEXT NOT NULL,
                progress TEXT NOT NULL DEFAULT '{}',
                attempts INTEGER NOT NULL DEFAULT 0,
                last_error TEXT NOT NULL DEFAULT '',
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                expires_at REAL,
                mac TEXT NOT NULL
            )""")
            conn.execute("""CREATE INDEX IF NOT EXISTS idx_knowledge_operation_project
                ON knowledge_operations(project_id, state, updated_at)""")
            conn.execute("""CREATE TABLE IF NOT EXISTS knowledge_operation_leases (
                op_id TEXT PRIMARY KEY,
                owner TEXT NOT NULL,
                expires_at REAL NOT NULL,
                fence INTEGER NOT NULL,
                mac TEXT NOT NULL
            )""")

    def _op_fields(self, r: dict) -> dict:
        return {k: r[k] for k in (
            "op_id", "op_type", "project_id", "binding_id",
            "binding_generation", "document_id", "version_id", "state",
            "payload", "progress", "attempts", "last_error", "created_at",
            "updated_at", "expires_at")}

    def _new_operation(self, binding, op_type: str, *, document_id: str = "",
                       version_id: str = "", payload: Optional[dict] = None,
                       op_id: Optional[str] = None, state: str = "AUTHORIZED",
                       expires_at: Optional[float] = None) -> dict:
        b = self._binding(binding)
        self._ensure_ops()
        op_id = op_id or uuid.uuid4().hex
        now = time.time()
        fields = {
            "op_id": op_id, "op_type": str(op_type)[:80],
            "project_id": b.project_id, "binding_id": b.binding_id,
            "binding_generation": b.generation,
            "document_id": str(document_id), "version_id": str(version_id),
            "state": str(state)[:40],
            "payload": json.dumps(payload or {}, sort_keys=True,
                                  separators=(",", ":")),
            "progress": "{}", "attempts": 0, "last_error": "",
            "created_at": now, "updated_at": now, "expires_at": expires_at,
        }
        key = load_or_create_key(self.store.config, self.store.key_path)
        fields["mac"] = _mac(key, "knowledge_operation", fields)
        with self.store._tx() as conn:
            conn.execute(
                "INSERT INTO knowledge_operations(op_id,op_type,project_id,binding_id,"
                "binding_generation,document_id,version_id,state,payload,progress,"
                "attempts,last_error,created_at,updated_at,expires_at,mac)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (fields["op_id"], fields["op_type"], fields["project_id"],
                 fields["binding_id"], fields["binding_generation"],
                 fields["document_id"], fields["version_id"], fields["state"],
                 fields["payload"], fields["progress"], 0, "", now, now,
                 expires_at, fields["mac"]))
        self.store.append_audit(self.actor, f"knowledge.operation.{state}",
                                "knowledge_operation", op_id,
                                after_hash=fields["mac"])
        return fields

    def get_operation(self, binding, op_id: str) -> dict:
        b = self._binding(binding)
        self._ensure_ops()
        conn = self.store._connect()
        try:
            r = conn.execute("SELECT * FROM knowledge_operations WHERE op_id=?",
                             (str(op_id),)).fetchone()
        finally:
            conn.close()
        if r is None or r["project_id"] != b.project_id:
            raise KnowledgeDenied("operação inexistente ou de outro projeto")
        key = load_key(self.store.config, self.store.key_path)
        fields = self._op_fields(dict(r))
        if not __import__("hmac").compare_digest(
                _mac(key, "knowledge_operation", fields), r["mac"]):
            raise KnowledgeDenied("MAC inválido da operação")
        if (r["binding_id"] != b.binding_id
                or int(r["binding_generation"]) != b.generation):
            raise KnowledgeDenied("operação ligada a outro binding/geração")
        return dict(r)

    def _update_operation(self, binding, op_id: str, *, state: str,
                          progress: Optional[dict] = None,
                          error: str = "", increment_attempt: bool = False) -> dict:
        b = self._binding(binding)
        self._ensure_ops()
        with self.store._tx() as conn:
            r = conn.execute("SELECT * FROM knowledge_operations WHERE op_id=?",
                             (str(op_id),)).fetchone()
            if r is None or r["project_id"] != b.project_id:
                raise KnowledgeDenied("operação inexistente")
            fields = self._op_fields(dict(r))
            fields["state"] = str(state)[:40]
            if progress is not None:
                fields["progress"] = json.dumps(progress, sort_keys=True,
                                                separators=(",", ":"))
            fields["last_error"] = str(error)[:500]
            fields["attempts"] = int(r["attempts"]) + (1 if increment_attempt else 0)
            fields["updated_at"] = time.time()
            key = load_or_create_key(self.store.config, self.store.key_path)
            mac = _mac(key, "knowledge_operation", fields)
            conn.execute(
                "UPDATE knowledge_operations SET state=?, progress=?, attempts=?,"
                " last_error=?, updated_at=?, mac=? WHERE op_id=? AND project_id=?",
                (fields["state"], fields["progress"], fields["attempts"],
                 fields["last_error"], fields["updated_at"], mac, op_id,
                 b.project_id))
        self.store.append_audit(self.actor, f"knowledge.operation.{state}",
                                "knowledge_operation", op_id, after_hash=mac)
        return dict(self.get_operation(binding, op_id))

    def list_operations(self, binding, *, limit: int = 50) -> list[dict]:
        b = self._binding(binding)
        self._ensure_ops()
        conn = self.store._connect()
        try:
            rows = list(conn.execute(
                "SELECT * FROM knowledge_operations WHERE project_id=?"
                " ORDER BY updated_at DESC LIMIT ?", (b.project_id, int(limit))))
        finally:
            conn.close()
        return [self.get_operation(binding, r["op_id"]) for r in rows]

    def recover_operations(self, binding, *, qdrant=None, limit: int = 20) -> list[dict]:
        """Bounded recovery of durable mutation/plan operations.

        Revoke/delete steps are replayed idempotently. Plans are only resumed
        if still valid; ambiguous states remain RECOVERY_REQUIRED.
        """
        b = self._binding(binding)
        out = []
        for op in self.list_operations(binding, limit=limit):
            if op["state"] in ("COMPLETED", "FAILED", "ABORTED_STALE"):
                continue
            try:
                payload = json.loads(op["payload"] or "{}")
                if op["op_type"] in ("document.revoke", "document.delete"):
                    if op["document_id"]:
                        row = self._revoke_state(binding, op["document_id"],
                                                 reason="recovery")
                        if op["op_type"] == "document.delete":
                            # delete() removes Qdrant points regardless of the
                            # physical-content flag; recovery must repeat that
                            # exact step before it may claim completion.
                            if qdrant is not None:
                                for run in payload.get("runs", []):
                                    qdrant.delete_exact(run["collection"], {
                                        "project_id": op["project_id"],
                                        "document_id": op["document_id"],
                                        "version_id": run["version_id"],
                                        "publication_run_id": run["run_id"],
                                        "model_digest": run["model_digest"],
                                        "schema_version": int(run["schema_version"]),
                                    })
                            if payload.get("physical_content"):
                                with self.store._tx() as conn:
                                    versions = [r["version_id"] for r in conn.execute(
                                        "SELECT version_id FROM document_versions"
                                        " WHERE project_id=? AND document_id=?",
                                        (op["project_id"], op["document_id"]))]
                                    for vid in versions:
                                        conn.execute("DELETE FROM chunks WHERE project_id=?"
                                                     " AND version_id=?",
                                                     (op["project_id"], vid))
                    self._update_operation(binding, op["op_id"], state="COMPLETED",
                                           progress={"recovered": True},
                                           increment_attempt=True)
                    out.append({"op_id": op["op_id"], "state": "COMPLETED"})
                elif op["op_type"] == "reconciliation.plan":
                    self._update_operation(binding, op["op_id"], state="RECOVERY_REQUIRED",
                                           error="plan requires explicit apply",
                                           increment_attempt=True)
                    out.append({"op_id": op["op_id"], "state": "RECOVERY_REQUIRED"})
                else:
                    self._update_operation(binding, op["op_id"],
                                           state="RECOVERY_REQUIRED",
                                           error="unsupported operation",
                                           increment_attempt=True)
                    out.append({"op_id": op["op_id"], "state": "RECOVERY_REQUIRED"})
            except Exception as e:
                try:
                    self._update_operation(binding, op["op_id"],
                                           state="RECOVERY_REQUIRED",
                                           error=str(e)[:300])
                except Exception:
                    pass
                out.append({"op_id": op["op_id"], "state": "RECOVERY_REQUIRED",
                            "error": str(e)[:200]})
        return out

    def acquire_operation_lease(self, binding, op_id: str, owner: str,
                                *, ttl: float = 120.0) -> dict:
        self.get_operation(binding, op_id)  # MAC/authority
        if not owner or ttl <= 0:
            raise KnowledgeDenied("lease inválida")
        self._ensure_ops()
        now = time.time()
        with self.store._tx() as conn:
            row = conn.execute(
                "SELECT * FROM knowledge_operation_leases WHERE op_id=?",
                (str(op_id),)).fetchone()
            key = load_or_create_key(self.store.config, self.store.key_path)
            if row is not None:
                lf = {"op_id": row["op_id"], "owner": row["owner"],
                      "expires_at": row["expires_at"], "fence": row["fence"]}
                if not __import__("hmac").compare_digest(
                        _mac(key, "knowledge_operation_lease", lf), row["mac"]):
                    raise KnowledgeDenied("MAC inválido da lease")
            if row is not None and float(row["expires_at"]) > now                     and row["owner"] != str(owner):
                raise KnowledgeDenied("operação tem lease ativa de outro owner")
            fence = int(row["fence"]) + 1 if row is not None else 1
            fields = {"op_id": str(op_id), "owner": str(owner)[:200],
                      "expires_at": now + float(ttl), "fence": fence}
            mac = _mac(key, "knowledge_operation_lease", fields)
            conn.execute(
                "INSERT INTO knowledge_operation_leases(op_id,owner,expires_at,fence,mac)"
                " VALUES (?,?,?,?,?) ON CONFLICT(op_id) DO UPDATE SET"
                " owner=excluded.owner, expires_at=excluded.expires_at,"
                " fence=excluded.fence, mac=excluded.mac",
                (fields["op_id"], fields["owner"], fields["expires_at"],
                 fence, mac))
        return {**fields, "mac": mac}

    def release_operation_lease(self, binding, op_id: str, owner: str,
                                *, fence: int) -> None:
        self.get_operation(binding, op_id)
        self._ensure_ops()
        with self.store._tx() as conn:
            row = conn.execute(
                "SELECT * FROM knowledge_operation_leases WHERE op_id=?",
                (str(op_id),)).fetchone()
            if row is None:
                return
            key = load_or_create_key(self.store.config, self.store.key_path)
            lf = {"op_id": row["op_id"], "owner": row["owner"],
                  "expires_at": row["expires_at"], "fence": row["fence"]}
            if not __import__("hmac").compare_digest(
                    _mac(key, "knowledge_operation_lease", lf), row["mac"]):
                raise KnowledgeDenied("MAC inválido da lease")
            if row["owner"] != str(owner) or int(row["fence"]) != int(fence):
                raise KnowledgeDenied("lease perdida/stale")
            # Keep the row as a fence counter; only release the lease window,
            # and re-sign the changed lease fields.
            lf["expires_at"] = 0.0
            new_mac = _mac(key, "knowledge_operation_lease", lf)
            conn.execute("UPDATE knowledge_operation_leases SET expires_at=0,"
                         " mac=? WHERE op_id=?", (new_mac, str(op_id)))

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
        if self.observer is not None:
            try:
                self.observer.record(
                    "knowledge.authorization", project_id=decision.project_id,
                    outcome="OK" if decision.allowed else "DENIED",
                    operation=decision.operation.split(".", 1)[-1],
                    reason_code=classify_reason(decision.reason))
            except Exception:
                pass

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
        if operation is not Operation.CREATE and operation is not Operation.RECONCILE:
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
            elif operation is Operation.RECONCILE:
                pass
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
        op = self._new_operation(binding, "document.revoke",
                                 document_id=document_id,
                                 payload={"reason": reason})
        try:
            row = self._revoke_state(binding, document_id, reason=reason)
            self.store.append_audit(
                self.actor, "knowledge.document.revoked", "document", document_id,
                after_hash=str(row.get("state", "")))
            self._update_operation(binding, op["op_id"], state="COMPLETED",
                                   progress={"state": row.get("state")})
            row["operation_id"] = op["op_id"]
            return row
        except Exception as e:
            self._update_operation(binding, op["op_id"], state="RECOVERY_REQUIRED",
                                   error=str(e)[:300])
            raise

    def delete(self, binding, document_id: str, *, reason: str = "",
               physical_content: bool = False) -> dict:
        """Logical deletion/tombstone with exact Qdrant cleanup.

        SQLite provenance and audit remain immutable evidence (retention).
        Physical provenance deletion is deliberately not automatic.
        """
        self.require(binding, Operation.DELETE, document_id=document_id)
        doc = self.store.get_document(binding, document_id)
        conn = self.store._connect()
        try:
            run_ids = [r["run_id"] for r in conn.execute(
                "SELECT run_id FROM publication_runs"
                " WHERE project_id=? AND document_id=?",
                (binding.project_id, document_id))]
        finally:
            conn.close()
        rows = [self.store.get_publication(binding, rid) for rid in run_ids]
        op = self._new_operation(
            binding, "document.delete", document_id=document_id,
            payload={"reason": reason, "physical_content": bool(physical_content),
                     "runs": [{"run_id": r["run_id"], "collection": r["collection"],
                               "version_id": r["version_id"],
                               "model_digest": r["model_digest"],
                               "schema_version": r["schema_version"]} for r in rows]})
        deleted = 0
        if self.qdrant is not None:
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
        content_deleted = 0
        if physical_content:
            conn = self.store._connect()
            try:
                versions = [r["version_id"] for r in conn.execute(
                    "SELECT version_id FROM document_versions"
                    " WHERE project_id=? AND document_id=?",
                    (binding.project_id, document_id))]
            finally:
                conn.close()
            with self.store._tx() as conn:
                for vid in versions:
                    content_deleted += int(conn.execute(
                        "DELETE FROM chunks WHERE project_id=? AND version_id=?",
                        (binding.project_id, vid)).rowcount)
        row = self._revoke_state(binding, document_id, reason=reason)
        self.store.append_audit(
            self.actor, "knowledge.document.deleted", "document", document_id,
            before_hash=str(doc.get("state", "")),
            after_hash=f"{row.get('state','')}:qdrant_runs={deleted}:chunks={content_deleted}")
        self._update_operation(binding, op["op_id"], state="COMPLETED",
                               progress={"qdrant_runs": deleted,
                                         "chunks": content_deleted,
                                         "state": row.get("state")})
        return {"document_id": document_id, "state": row.get("state"),
                "qdrant_runs_deleted": deleted, "content_chunks_deleted": content_deleted,
                "retained_provenance": True, "operation_id": op["op_id"]}

    def _source_state(self, binding, collection: str):
        """Return (fingerprint, expected_ids, expected_payloads) from SQLite."""
        b = self._binding(binding)
        conn = self.store._connect()
        try:
            docs = list(conn.execute(
                "SELECT document_id, current_version_id, state FROM documents"
                " WHERE project_id=?", (b.project_id,)))
        finally:
            conn.close()
        expected = {}
        for d in docs:
            if d["state"] != "READY" or not d["current_version_id"]:
                continue
            try:
                run_id = self.store.latest_publication_id(b, d["document_id"])
                run = self.store.get_publication(b, run_id)
                if run["state"] != "VERIFIED":
                    raise KnowledgeDenied("documento READY sem run VERIFIED")
                chunks = self.store.chunks_for_version(b, d["current_version_id"])
            except KnowledgeDenied:
                raise
            except Exception as e:
                raise KnowledgeDenied(
                    f"documento READY com proveniência inconsistente: {e}") from e
            for ch in chunks:
                pid = make_point_id(
                    b.project_id, d["document_id"], d["current_version_id"],
                    int(ch["ordinal"]), ch["text_hash"], run["model_digest"],
                    int(run["schema_version"]))
                expected[str(pid)] = {
                    "document_id": d["document_id"],
                    "version_id": d["current_version_id"],
                    "project_id": b.project_id,
                }
        state_rows = [(str(d["document_id"]), str(d["current_version_id"] or ""),
                       str(d["state"])) for d in docs]
        canon = json.dumps({"project": b.project_id,
                            "documents": sorted(state_rows),
                            "expected": sorted(expected.items())},
                           sort_keys=True, separators=(",", ":")).encode()
        return hashlib.sha256(canon).hexdigest(), expected

    def reconciliation_plan(self, binding, qdrant, collection: str = "ai_documents",
                            *, max_points: int = 2000,
                            ttl: float = 900.0) -> dict:
        """Read-only INSPECT+PLAN. No mutation and no collection creation."""
        self.require(binding, Operation.RECONCILE)
        b = self._binding(binding)
        if qdrant is None:
            raise KnowledgeDenied("reconciliação requer cliente Qdrant")
        source_fp, expected = self._source_state(b, collection)
        observed = qdrant.scan_bounded(collection, page_size=256,
                                       max_points=max_points)
        actions = []
        seen = set()
        for point in observed:
            pid = str(point.get("id", ""))
            payload = point.get("payload") or {}
            if payload.get("project_id") != b.project_id:
                continue  # unrelated project: do not touch
            seen.add(pid)
            if pid not in expected:
                # Only an extra PENDING point with a document identity is
                # eligible; ambiguous points are retained for manual review.
                if payload.get("document_id") and payload.get("version_id")                         and payload.get("state") == "PENDING":
                    actions.append({"action": "delete_point", "id": pid,
                                    "document_id": str(payload.get("document_id")),
                                    "version_id": str(payload.get("version_id")),
                                    "reason": "unexpected PENDING point"})
                else:
                    actions.append({"action": "review_required", "id": pid,
                                    "reason": "point without exact lifecycle identity"})
        for pid, meta in expected.items():
            if pid not in seen:
                actions.append({"action": "republish_required", "id": pid,
                                "document_id": meta["document_id"],
                                "version_id": meta["version_id"],
                                "reason": "SQLite READY point missing in Qdrant"})
        actions.sort(key=lambda a: (a["action"], a["id"]))
        now = time.time()
        op_id = uuid.uuid4().hex
        plan = {
            "plan_id": uuid.uuid4().hex,
            "operation_id": op_id,
            "project_id": b.project_id,
            "binding_id": b.binding_id,
            "binding_generation": b.generation,
            "collection": collection,
            "policy_version": self.policy_version,
            "source_fingerprint": source_fp,
            "created_at": now,
            "expires_at": now + float(ttl),
            "actions": actions,
        }
        plan["fingerprint"] = self._plan_fingerprint(plan)
        self._new_operation(binding, "reconciliation.plan",
                            payload=plan, op_id=op_id, state="PLANNED",
                            expires_at=plan["expires_at"])
        self.store.append_audit(self.actor, "knowledge.reconcile.plan", "project",
                                b.project_id, after_hash=plan["fingerprint"])
        return plan

    @staticmethod
    def _plan_fingerprint(plan: dict) -> str:
        body = {k: v for k, v in plan.items() if k != "fingerprint"}
        return hashlib.sha256(json.dumps(body, sort_keys=True,
                                         separators=(",", ":")).encode()).hexdigest()

    def apply_reconciliation_plan(self, binding, qdrant, plan: dict) -> dict:
        """Apply a previously generated plan; exact IDs and fresh source state."""
        self.require(binding, Operation.RECONCILE)
        b = self._binding(binding)
        if qdrant is None:
            raise KnowledgeDenied("reconciliação requer cliente Qdrant")
        if not isinstance(plan, dict) or plan.get("fingerprint") != self._plan_fingerprint(plan):
            raise KnowledgeDenied("fingerprint do plano inválido")
        op_id = plan.get("operation_id")
        if not op_id:
            raise KnowledgeDenied("plano sem operação durável")
        op = self.get_operation(binding, op_id)
        if op["state"] == "COMPLETED":
            return {"plan_id": plan.get("plan_id"), "already_completed": True,
                    "deleted_points": 0, "planned_deletes": 0, "verified": True,
                    "operation_id": op_id}
        if op["state"] not in ("PLANNED", "APPLYING", "RECOVERY_REQUIRED"):
            raise KnowledgeDenied(f"operação de plano em estado não aplicável: {op['state']}")
        if op["payload"] != json.dumps(plan, sort_keys=True, separators=(",", ":")):
            raise KnowledgeDenied("plano não coincide com a operação durável")
        if plan.get("project_id") != b.project_id or plan.get("binding_id") != b.binding_id                 or int(plan.get("binding_generation", 0)) != b.generation:
            raise KnowledgeDenied("plano ligado a outro projeto/binding")
        if time.time() > float(plan.get("expires_at", 0)):
            raise KnowledgeDenied("plano expirado")
        source_fp, expected = self._source_state(b, plan.get("collection", "ai_documents"))
        if source_fp != plan.get("source_fingerprint"):
            raise KnowledgeDenied("estado SQLite mudou desde o plano")
        if any(a.get("action") != "delete_point" for a in plan.get("actions", [])):
            raise KnowledgeDenied("plano contém ações não destrutivas; requer revisão")
        deletes = [str(a["id"]) for a in plan.get("actions", [])
                   if a.get("action") == "delete_point"]
        for pid in deletes:
            if pid not in expected:
                # Exact identity only; never delete an expected live point.
                continue
            raise KnowledgeDenied("plano tenta apagar ponto esperado")
        self._update_operation(binding, op_id, state="APPLYING",
                               progress={"deletes": len(deletes)})
        before = qdrant.scan_bounded(plan.get("collection", "ai_documents"),
                                     page_size=256, max_points=2000)
        before_ids = {str(p.get("id")) for p in before}
        if deletes:
            qdrant.delete_point_ids(plan.get("collection", "ai_documents"), deletes)
        # Verify deletion independently for the exact IDs.
        remaining = qdrant.scan_bounded(plan.get("collection", "ai_documents"),
                                         page_size=256, max_points=2000)
        remaining_ids = {str(p.get("id")) for p in remaining}
        if any(pid in remaining_ids for pid in deletes):
            raise KnowledgeDenied("deleção de reconciliação não verificada")
        actual_deleted = len((set(deletes) & before_ids) - remaining_ids)
        self.store.append_audit(self.actor, "knowledge.reconcile.apply", "project",
                                b.project_id, after_hash=plan["fingerprint"])
        self._update_operation(binding, op_id, state="COMPLETED",
                               progress={"deleted_points": actual_deleted,
                                         "planned_deletes": len(deletes)})
        return {"plan_id": plan.get("plan_id"), "deleted_points": actual_deleted,
                "planned_deletes": len(deletes), "verified": True,
                "operation_id": op_id}

    def apply_republish_plan(self, binding, plan: dict, orchestrator,
                              chunks_by_document: dict, qdrant) -> dict:
        """Apply only republish_required actions with verified source chunks.

        Caller supplies chunk text; the existing PublicationOrchestrator
        revalidates text hashes, embedding identity, Qdrant verification and
        SQLite finalization. No new publication mechanism is introduced.
        """
        self.require(binding, Operation.RECONCILE)
        b = self._binding(binding)
        if not isinstance(plan, dict) or plan.get("fingerprint") != self._plan_fingerprint(plan):
            raise KnowledgeDenied("fingerprint do plano inválido")
        op_id = plan.get("operation_id")
        if not op_id:
            raise KnowledgeDenied("plano sem operação durável")
        op = self.get_operation(binding, op_id)
        if op["state"] == "COMPLETED":
            return {"plan_id": plan.get("plan_id"), "already_completed": True,
                    "republished": 0, "operation_id": op_id}
        if op["payload"] != json.dumps(plan, sort_keys=True, separators=(",", ":")):
            raise KnowledgeDenied("plano não coincide com a operação durável")
        if plan.get("project_id") != b.project_id or plan.get("binding_id") != b.binding_id                 or int(plan.get("binding_generation", 0)) != b.generation:
            raise KnowledgeDenied("plano ligado a outro projeto/binding")
        if time.time() > float(plan.get("expires_at", 0)):
            raise KnowledgeDenied("plano expirado")
        source_fp, _expected = self._source_state(b, plan.get("collection", "ai_documents"))
        if source_fp != plan.get("source_fingerprint"):
            raise KnowledgeDenied("estado SQLite mudou desde o plano")
        actions = [a for a in plan.get("actions", [])
                   if a.get("action") == "republish_required"]
        if len(actions) != len(plan.get("actions", [])):
            raise KnowledgeDenied("plano mistura republish com outras ações")
        self._update_operation(binding, op_id, state="APPLYING",
                               progress={"republish": len(actions)})
        published = 0
        try:
            for a in actions:
                doc_id = str(a.get("document_id") or "")
                version_id = str(a.get("version_id") or "")
                chunks = chunks_by_document.get(doc_id)
                if not doc_id or not version_id or not chunks:
                    raise KnowledgeDenied("chunks ausentes para republish")
                repair = getattr(orchestrator, "repair_missing", None)
                if repair is None:
                    raise KnowledgeDenied("orchestrator não suporta reparação de pontos")
                out = repair(binding, doc_id, version_id, chunks)
                if getattr(out, "state", "") != "READY":
                    raise KnowledgeDenied("republish não atingiu READY verificado")
                published += 1
            observed = qdrant.scan_bounded(plan.get("collection", "ai_documents"),
                                           page_size=256, max_points=2000)
            ids = {str(p.get("id")) for p in observed}
            missing = [a["id"] for a in actions if str(a["id"]) not in ids]
            if missing:
                raise KnowledgeDenied("republish verification: pontos em falta")
        except Exception as e:
            self._update_operation(binding, op_id, state="RECOVERY_REQUIRED",
                                   error=str(e)[:300])
            raise
        self.store.append_audit(self.actor, "knowledge.reconcile.republish",
                                "project", b.project_id,
                                after_hash=plan["fingerprint"])
        self._update_operation(binding, op_id, state="COMPLETED",
                               progress={"republished": published})
        return {"plan_id": plan.get("plan_id"), "republished": published,
                "verified": True, "operation_id": op_id}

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
