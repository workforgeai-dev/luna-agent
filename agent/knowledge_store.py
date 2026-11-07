"""Fase 5A — schema SQLite de proveniência/linhagem e AuditLog append-only.

Feature flag: `AI_KNOWLEDGE_PLANE=1`. Desligada por omissão. Este módulo NÃO é
importado pelo retrieval/runtime; a migração cria apenas uma base nova em
`state_root/knowledge/knowledge.db` e não lê, reindexa, altera ou importa
documentos, memória, Qdrant ou manifestos existentes.

Limitação explícita: SQLite local não é imutável contra um administrador com
acesso ao state root. O MAC/hash-chain detecta alteração/remoção/reordenação
sem a chave; quem tiver a chave (processo/operador) pode reconstruir a cadeia.
"""
from __future__ import annotations

import fcntl
import hashlib
import hmac
import json
import os
import sqlite3
import stat
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Iterable, Optional

from .ingestion import validate_transition
from .project_binding import (
    BindingError,
    KnowledgePlaneDisabled,
    ProjectBinding,
    ProjectBindingVerifier,
    load_key,
    load_or_create_key,
)

SCHEMA_VERSION = 2
V1_SCHEMA_VERSION = 1
V1_SCHEMA_SUM = "fbc994635020cc168d6380e828a25de451b9a2173b7c32a5c49bf6a5028cbb41"
V1_TABLE_ORDER = ("schema_meta", "project_identities", "project_bindings",
                  "sources", "documents", "document_versions", "chunks",
                  "evidence", "audit_log")
_DOC_STATES = {"ADMITTED", "QUARANTINED", "PARSING", "PARSED",
               "PARSED_INCOMPLETE", "CLASSIFIED", "INDEXING", "VERIFIED",
               "READY", "FAILED", "REJECTED", "INVALIDATED", "SUPERSEDED"}
_SENSITIVITY = {"PUBLIC", "INTERNAL", "CONFIDENTIAL", "SECRET"}
_SOURCE_QUALITY = {"OFFICIAL", "PRIMARY", "SECONDARY", "UNKNOWN"}
PUBLICATION_STATES = frozenset({
    "PREPARED", "UPSERTING", "UPSERTED", "VERIFYING", "VERIFIED",
    "FAILED", "COMPENSATING", "COMPENSATED", "ABORTED_STALE",
})
PUBLICATION_TRANSITIONS = {
    "PREPARED": frozenset({"UPSERTING", "FAILED", "ABORTED_STALE"}),
    "UPSERTING": frozenset({"UPSERTED", "FAILED", "ABORTED_STALE"}),
    "UPSERTED": frozenset({"VERIFYING", "FAILED", "ABORTED_STALE"}),
    "VERIFYING": frozenset({"VERIFIED", "FAILED", "ABORTED_STALE"}),
    "FAILED": frozenset({"COMPENSATING"}),
    "COMPENSATING": frozenset({"COMPENSATED", "FAILED"}),
    "VERIFIED": frozenset(),
    "COMPENSATED": frozenset(),
    "ABORTED_STALE": frozenset(),
}
PUBLICATION_RETRY_STATES = frozenset({"FAILED", "COMPENSATED", "ABORTED_STALE"})
_TABLE_ORDER = ("schema_meta", "project_identities", "project_bindings",
                "sources", "documents", "document_versions", "chunks",
                "evidence", "publication_runs", "audit_log")

_SQL = (
    """CREATE TABLE IF NOT EXISTS schema_meta (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        version INTEGER NOT NULL,
        applied_at REAL NOT NULL,
        checksum TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS project_identities (
        project_id TEXT PRIMARY KEY,
        canonical_root TEXT NOT NULL UNIQUE,
        owner TEXT NOT NULL,
        created_at REAL NOT NULL,
        mac TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS project_bindings (
        binding_id TEXT PRIMARY KEY,
        project_id TEXT NOT NULL REFERENCES project_identities(project_id),
        root TEXT NOT NULL,
        root_dev INTEGER NOT NULL,
        root_ino INTEGER NOT NULL,
        owner TEXT NOT NULL,
        scopes TEXT NOT NULL,
        task_id TEXT NOT NULL DEFAULT '',
        generation INTEGER NOT NULL,
        key_id TEXT NOT NULL,
        issued_at REAL NOT NULL,
        expires_at REAL NOT NULL,
        provenance TEXT NOT NULL,
        version INTEGER NOT NULL,
        mac TEXT NOT NULL,
        UNIQUE (project_id, generation)
    )""",
    """CREATE TABLE IF NOT EXISTS sources (
        source_id TEXT PRIMARY KEY,
        project_id TEXT NOT NULL REFERENCES project_identities(project_id),
        kind TEXT NOT NULL,
        canonical_uri TEXT NOT NULL,
        content_hash TEXT NOT NULL,
        scope TEXT NOT NULL,
        sensitivity TEXT NOT NULL,
        source_quality TEXT NOT NULL,
        acquired_at REAL NOT NULL,
        metadata_hash TEXT NOT NULL,
        mac TEXT NOT NULL,
        UNIQUE (project_id, kind, canonical_uri, content_hash)
    )""",
    """CREATE TABLE IF NOT EXISTS documents (
        document_id TEXT PRIMARY KEY,
        source_id TEXT NOT NULL REFERENCES sources(source_id),
        project_id TEXT NOT NULL REFERENCES project_identities(project_id),
        canonical_path TEXT NOT NULL,
        scope TEXT NOT NULL,
        state TEXT NOT NULL,
        current_version_id TEXT,
        publication_epoch INTEGER NOT NULL DEFAULT 0,
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL,
        mac TEXT NOT NULL,
        UNIQUE (project_id, source_id, canonical_path)
    )""",
    """CREATE TABLE IF NOT EXISTS document_versions (
        version_id TEXT PRIMARY KEY,
        document_id TEXT NOT NULL REFERENCES documents(document_id),
        project_id TEXT NOT NULL REFERENCES project_identities(project_id),
        version TEXT NOT NULL,
        content_hash TEXT NOT NULL,
        extracted_hash TEXT NOT NULL,
        extractor TEXT NOT NULL,
        extractor_version TEXT NOT NULL,
        state TEXT NOT NULL,
        valid_from REAL,
        valid_until REAL,
        last_verified_at REAL,
        created_at REAL NOT NULL,
        mac TEXT NOT NULL,
        UNIQUE (document_id, content_hash)
    )""",
    """CREATE TABLE IF NOT EXISTS chunks (
        chunk_id TEXT PRIMARY KEY,
        version_id TEXT NOT NULL REFERENCES document_versions(version_id),
        project_id TEXT NOT NULL REFERENCES project_identities(project_id),
        ordinal INTEGER NOT NULL,
        text_hash TEXT NOT NULL,
        page INTEGER,
        section TEXT NOT NULL DEFAULT '',
        char_start INTEGER,
        char_end INTEGER,
        tokens_est INTEGER,
        chunker_version TEXT NOT NULL,
        state TEXT NOT NULL,
        created_at REAL NOT NULL,
        mac TEXT NOT NULL,
        UNIQUE (version_id, ordinal, text_hash)
    )""",
    """CREATE TABLE IF NOT EXISTS evidence (
        evidence_id TEXT PRIMARY KEY,
        project_id TEXT NOT NULL REFERENCES project_identities(project_id),
        source_id TEXT NOT NULL REFERENCES sources(source_id),
        evidence_type TEXT NOT NULL,
        excerpt_hash TEXT NOT NULL,
        observed_at REAL NOT NULL,
        independence_group TEXT NOT NULL DEFAULT '',
        result TEXT NOT NULL,
        created_at REAL NOT NULL,
        mac TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS publication_runs (
        run_id TEXT PRIMARY KEY,
        publication_key TEXT NOT NULL UNIQUE,
        binding_id TEXT NOT NULL,
        binding_generation INTEGER NOT NULL,
        project_id TEXT NOT NULL REFERENCES project_identities(project_id),
        document_id TEXT NOT NULL REFERENCES documents(document_id),
        version_id TEXT NOT NULL REFERENCES document_versions(version_id),
        collection TEXT NOT NULL,
        schema_version INTEGER NOT NULL,
        model_id TEXT NOT NULL,
        model_digest TEXT NOT NULL,
        dim INTEGER NOT NULL,
        expected_points INTEGER NOT NULL,
        expected_ids_hash TEXT NOT NULL,
        expected_payload_hash TEXT NOT NULL,
        state TEXT NOT NULL,
        attempt INTEGER NOT NULL DEFAULT 1,
        fence INTEGER NOT NULL,
        last_error TEXT NOT NULL DEFAULT '',
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL,
        verified_at REAL,
        mac TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_publication_document "
    "ON publication_runs(project_id, document_id, version_id)",
    "CREATE INDEX IF NOT EXISTS idx_publication_state "
    "ON publication_runs(state)",
    """CREATE TABLE IF NOT EXISTS audit_log (
        seq INTEGER PRIMARY KEY AUTOINCREMENT,
        audit_id TEXT NOT NULL UNIQUE,
        at REAL NOT NULL,
        actor TEXT NOT NULL,
        action TEXT NOT NULL,
        entity_kind TEXT NOT NULL,
        entity_id TEXT NOT NULL,
        before_hash TEXT NOT NULL DEFAULT '',
        after_hash TEXT NOT NULL DEFAULT '',
        prev_hash TEXT NOT NULL,
        mac TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_sources_project ON sources(project_id)",
    "CREATE INDEX IF NOT EXISTS idx_documents_project ON documents(project_id)",
    "CREATE INDEX IF NOT EXISTS idx_versions_document ON document_versions(document_id)",
    "CREATE INDEX IF NOT EXISTS idx_chunks_version ON chunks(version_id)",
    "CREATE INDEX IF NOT EXISTS idx_evidence_source ON evidence(source_id)",
    "CREATE INDEX IF NOT EXISTS idx_audit_entity ON audit_log(entity_kind, entity_id)",
    """CREATE TRIGGER IF NOT EXISTS audit_log_no_update
       BEFORE UPDATE ON audit_log
       BEGIN SELECT RAISE(ABORT, 'audit_log é append-only'); END""",
    """CREATE TRIGGER IF NOT EXISTS audit_log_no_delete
       BEFORE DELETE ON audit_log
       BEGIN SELECT RAISE(ABORT, 'audit_log é append-only'); END""",
)
_SCHEMA_SUM = hashlib.sha256("\n".join(_SQL).encode()).hexdigest()


class SchemaError(RuntimeError):
    pass


class IntegrityError(RuntimeError):
    pass


class PublicationError(RuntimeError):
    pass


class PublicationConflict(PublicationError):
    pass


class PublicationStateError(PublicationError):
    pass


def _canon(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()


def _mac(key: bytes, kind: str, fields: dict) -> str:
    return hmac.new(key, _canon({"kind": kind, **fields}), hashlib.sha256).hexdigest()


def _stable(*parts: str) -> str:
    ns = uuid.UUID("a1c3e5f7-0000-4000-8000-000000000000")
    return str(uuid.uuid5(ns, "::".join(str(p) for p in parts)))


def _validate_hash(value: str, name: str = "hash") -> str:
    value = str(value or "")
    if len(value) != 64 or any(c not in "0123456789abcdef" for c in value.lower()):
        raise BindingError(f"{name} inválido")
    return value.lower()


def _validate_scope(scope: str, allowed: Iterable[str]) -> str:
    scope = str(scope or "").upper()
    if scope not in tuple(allowed):
        raise BindingError(f"scope {scope!r} fora do binding")
    return scope


class KnowledgeStore:
    def __init__(self, config, authorized_roots: Iterable[Path], *,
                 db_path: Optional[Path] = None, key_path: Optional[Path] = None,
                 task_id: str = ""):
        if not bool(getattr(config, "knowledge_plane_enabled", False)):
            raise KnowledgePlaneDisabled(
                "Knowledge Plane desligado (AI_KNOWLEDGE_PLANE!=1)")
        self.config = config
        self.roots = tuple(Path(p).expanduser().resolve() for p in authorized_roots)
        if not self.roots:
            raise BindingError("sem roots autorizadas")
        self.db_path = Path(db_path) if db_path is not None else Path(config.knowledge_db_path)
        self.key_path = key_path
        self.task_id = str(task_id or "")
        self.verifier = ProjectBindingVerifier(config, self.roots, key_path=key_path)
        self._lock = threading.Lock()

    # -- ligação / migração ------------------------------------------------
    def _connect(self, *, create: bool = False) -> sqlite3.Connection:
        p = self.db_path
        parent = p.parent
        if parent.is_symlink():
            raise SchemaError("diretório da base é symlink: recusado")
        if not parent.exists():
            if not create:
                raise SchemaError(f"base inexistente: {p}")
            parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(parent, 0o700)
        except OSError:
            pass
        if p.is_symlink():
            raise SchemaError("base de conhecimento é symlink: recusado")
        if not p.exists() and not create:
            raise SchemaError(f"base inexistente: {p}")
        conn = sqlite3.connect(str(p), timeout=5.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=FULL")
            conn.execute("PRAGMA busy_timeout=5000")
        except sqlite3.DatabaseError as e:
            conn.close()
            raise SchemaError(f"base inválida: {e}") from e
        if p.exists():
            try:
                os.chmod(p, 0o600)
            except OSError:
                pass
        return conn

    def _tables(self, conn) -> set[str]:
        return {r["name"] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}

    @staticmethod
    def _columns(conn, table: str) -> set[str]:
        try:
            return {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
        except sqlite3.DatabaseError as e:
            raise SchemaError(f"tabela {table} ilegível: {e}") from e

    def _validate_v2(self, conn) -> None:
        required = set(_TABLE_ORDER)
        missing = required - self._tables(conn)
        if missing:
            raise SchemaError(f"schema v2 incompleto: {sorted(missing)}")
        doc_cols = self._columns(conn, "documents")
        if "publication_epoch" not in doc_cols:
            raise SchemaError("documents.publication_epoch ausente")
        pub_cols = self._columns(conn, "publication_runs")
        expected = {
            "run_id", "publication_key", "binding_id", "binding_generation",
            "project_id", "document_id", "version_id", "collection",
            "schema_version", "model_id", "model_digest", "dim",
            "expected_points", "expected_ids_hash", "expected_payload_hash",
            "state", "attempt", "fence", "last_error", "created_at",
            "updated_at", "verified_at", "mac",
        }
        if pub_cols != expected:
            raise SchemaError(
                f"publication_runs com colunas divergentes: "
                f"faltam={sorted(expected - pub_cols)} "
                f"extra={sorted(pub_cols - expected)}")

    def migrate(self) -> dict:
        """Cria o schema v1 de forma idempotente e transaccional.

        Não toca em documentos, manifestos, Qdrant, memória ou retrieval. Se a
        base já existir com schema desconhecido/versão futura, falha fechado.
        """
        last: Optional[Exception] = None
        for attempt in range(5):
            try:
                return self._migrate_once()
            except (sqlite3.OperationalError, SchemaError) as e:
                last = e
                text = str(e).lower()
                if "locked" in text or "busy" in text:
                    time.sleep(0.05 * (attempt + 1))
                    continue
                if isinstance(e, SchemaError):
                    raise
                raise SchemaError(f"migração falhou: {e}") from e
        raise SchemaError(f"migração concorrida não concluída: {last}")

    def _migrate_once(self) -> dict:
        conn = self._connect(create=True)
        try:
            conn.execute("BEGIN IMMEDIATE")
            version = int(conn.execute("PRAGMA user_version").fetchone()[0])
            tables = self._tables(conn)
            if version > SCHEMA_VERSION:
                raise SchemaError(f"schema futuro ({version}) recusado")
            if version == SCHEMA_VERSION:
                missing = set(_TABLE_ORDER) - tables
                if missing:
                    raise SchemaError(f"schema v{version} incompleto: {sorted(missing)}")
                meta = conn.execute("SELECT version, checksum FROM schema_meta WHERE id=1").fetchone()
                if meta is None or int(meta["version"]) != SCHEMA_VERSION:
                    raise SchemaError("schema_meta ausente/inconsistente")
                if meta["checksum"] != _SCHEMA_SUM:
                    raise SchemaError("checksum do schema diverge; migração recusada")
                self._validate_v2(conn)
                # Repor defesas de schema que um DROP deixaria em falta. O
                # conteúdo continua protegido por MAC; isto é profundidade.
                for name in ("audit_log_no_update", "audit_log_no_delete"):
                    conn.execute(f"DROP TRIGGER IF EXISTS {name}")
                for stmt in _SQL:
                    if stmt.startswith("CREATE TRIGGER"):
                        conn.execute(stmt)
                    elif stmt.startswith("CREATE INDEX"):
                        conn.execute(stmt)
                conn.execute("COMMIT")
                return {"version": version, "created": False, "tables": sorted(tables)}
            if version == V1_SCHEMA_VERSION:
                if set(tables) != set(V1_TABLE_ORDER):
                    raise SchemaError(
                        f"schema v1 com tabelas divergentes: {sorted(set(tables) ^ set(V1_TABLE_ORDER))}")
                meta = conn.execute("SELECT version, checksum FROM schema_meta WHERE id=1").fetchone()
                if meta is None or int(meta["version"]) != V1_SCHEMA_VERSION:
                    raise SchemaError("schema_meta v1 ausente/inconsistente")
                if meta["checksum"] != V1_SCHEMA_SUM:
                    raise SchemaError("checksum v1 diverge; migração recusada")
                conn.execute(
                    "ALTER TABLE documents ADD COLUMN publication_epoch "
                    "INTEGER NOT NULL DEFAULT 0")
                for stmt in _SQL:
                    if ("CREATE TABLE IF NOT EXISTS publication_runs" in stmt
                            or "idx_publication_document" in stmt
                            or "idx_publication_state" in stmt):
                        conn.execute(stmt)
                self._validate_v2(conn)
                conn.execute(
                    "UPDATE schema_meta SET version=?, checksum=?, applied_at=? WHERE id=1",
                    (SCHEMA_VERSION, _SCHEMA_SUM, time.time()))
                conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
                conn.execute("COMMIT")
                return {"version": SCHEMA_VERSION, "created": False,
                        "migrated_from": V1_SCHEMA_VERSION,
                        "tables": sorted(self._tables(conn))}
            if version != 0:
                raise SchemaError(f"versão de schema desconhecida: {version}")
            if tables:
                raise SchemaError(f"base existente sem schema_meta reconhecido: {sorted(tables)}")
            for stmt in _SQL:
                conn.execute(stmt)
            self._validate_v2(conn)
            conn.execute("INSERT INTO schema_meta(id, version, applied_at, checksum) "
                         "VALUES (1, ?, ?, ?)", (SCHEMA_VERSION, time.time(), _SCHEMA_SUM))
            conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
            conn.execute("COMMIT")
            # A chave só é criada depois de o schema estar commitado; uma falha
            # anterior não deixa uma chave órfã.
            load_or_create_key(self.config, self.key_path)
            self._write_audit_head()      # âncora GENESIS para base vazia
            return {"version": SCHEMA_VERSION, "created": True,
                    "tables": sorted(self._tables(conn))}
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            conn.close()

    def status(self) -> dict:
        conn = self._connect()
        try:
            version = int(conn.execute("PRAGMA user_version").fetchone()[0])
            counts = {}
            for t in _TABLE_ORDER:
                if t in self._tables(conn):
                    counts[t] = int(conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0])
            return {"version": version, "tables": sorted(self._tables(conn)),
                    "counts": counts, "db": str(self.db_path),
                    "wal": conn.execute("PRAGMA journal_mode").fetchone()[0]}
        finally:
            conn.close()

    def verify_audit_chain(self) -> dict:
        key = load_key(self.config, self.key_path)
        conn = self._connect()
        try:
            rows = list(conn.execute("SELECT * FROM audit_log ORDER BY seq"))
        finally:
            conn.close()
        prev = "GENESIS"
        expected_seq = 1
        for r in rows:
            if int(r["seq"]) != expected_seq:
                raise IntegrityError(f"audit_log com lacuna/reordenação em seq={r['seq']}")
            expected_seq += 1
            if r["prev_hash"] != prev:
                raise IntegrityError(f"audit_log com prev_hash inválido em seq={r['seq']}")
            fields = {
                "audit_id": r["audit_id"], "at": r["at"], "actor": r["actor"],
                "action": r["action"], "entity_kind": r["entity_kind"],
                "entity_id": r["entity_id"], "before_hash": r["before_hash"],
                "after_hash": r["after_hash"], "prev_hash": r["prev_hash"],
            }
            if not hmac.compare_digest(_mac(key, "audit", fields), r["mac"]):
                raise IntegrityError(f"audit_log MAC inválido em seq={r['seq']}")
            prev = r["mac"]
        head = self._read_audit_head()
        last_seq = int(rows[-1]["seq"]) if rows else 0
        last_mac = rows[-1]["mac"] if rows else "GENESIS"
        if head["seq"] != last_seq or head["mac"] != last_mac:
            raise IntegrityError("audit_log não corresponde à âncora de cauda")
        return {"events": len(rows), "last_mac": last_mac}

    def _head_path(self) -> Path:
        return Path(self.config.knowledge_audit_head_path)

    def _write_audit_head(self, conn=None) -> None:
        """Âncora externa da cauda; escrita atómica 0600.

        During a transaction, the caller passes the open connection so the head
        is written before COMMIT. A failed head write rolls back the DB; a
        failed COMMIT leaves the head ahead and verification fails closed.
        """
        own = conn is None
        conn = self._connect() if own else conn
        try:
            row = conn.execute("SELECT seq, mac FROM audit_log ORDER BY seq DESC LIMIT 1").fetchone()
        finally:
            if own:
                conn.close()
        head = {"seq": int(row["seq"]) if row else 0,
                "mac": row["mac"] if row else "GENESIS"}
        key = load_key(self.config, self.key_path)
        head["head_mac"] = _mac(key, "audit_head",
                                {"seq": head["seq"], "mac": head["mac"]})
        p = self._head_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(p.parent), suffix=".headtmp")
        try:
            with os.fdopen(fd, "w") as f:
                os.fchmod(f.fileno(), 0o600)
                json.dump(head, f, sort_keys=True)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, p)
            try:
                os.chmod(p, 0o600)
            except OSError:
                pass
        finally:
            try:
                os.unlink(tmp)
            except FileNotFoundError:
                pass

    def _read_audit_head(self) -> dict:
        p = self._head_path()
        try:
            fd = os.open(str(p), os.O_RDONLY | os.O_NOFOLLOW)
        except OSError as e:
            raise IntegrityError(f"âncora do AuditLog ausente/ilegível: {e}") from e
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                raise IntegrityError("âncora do AuditLog não é ficheiro regular")
            data = json.loads(os.read(fd, 4096))
        except (OSError, ValueError) as e:
            raise IntegrityError(f"âncora do AuditLog inválida: {e}") from e
        finally:
            os.close(fd)
        if (not isinstance(data, dict) or not isinstance(data.get("seq"), int)
                or not isinstance(data.get("mac"), str)
                or not isinstance(data.get("head_mac"), str)):
            raise IntegrityError("âncora do AuditLog inválida")
        key = load_key(self.config, self.key_path)
        expected = _mac(key, "audit_head",
                        {"seq": data["seq"], "mac": data["mac"]})
        if not hmac.compare_digest(expected, data["head_mac"]):
            raise IntegrityError("MAC da âncora do AuditLog inválido")
        return data

    def _append_audit_conn(self, conn, key: bytes, actor: str, action: str,
                           entity_kind: str, entity_id: str, *,
                           before_hash: str = "", after_hash: str = "",
                           at: Optional[float] = None) -> str:
        aid = uuid.uuid4().hex
        at = time.time() if at is None else float(at)
        fields = {"audit_id": aid, "at": at, "actor": str(actor)[:200],
                  "action": str(action)[:120], "entity_kind": str(entity_kind)[:80],
                  "entity_id": str(entity_id)[:200],
                  "before_hash": str(before_hash)[:128],
                  "after_hash": str(after_hash)[:128]}
        last = conn.execute("SELECT mac FROM audit_log ORDER BY seq DESC LIMIT 1").fetchone()
        fields["prev_hash"] = last["mac"] if last else "GENESIS"
        fields["mac"] = _mac(key, "audit", fields)
        conn.execute(
            "INSERT INTO audit_log(audit_id, at, actor, action, entity_kind, entity_id,"
            " before_hash, after_hash, prev_hash, mac) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (fields["audit_id"], fields["at"], fields["actor"], fields["action"],
             fields["entity_kind"], fields["entity_id"], fields["before_hash"],
             fields["after_hash"], fields["prev_hash"], fields["mac"]))
        return aid

    def audit_events(self, *, limit: int = 10_000) -> list[dict]:
        """Eventos de lifecycle/autorização derivados do AuditLog existente.

        Não é uma segunda auditoria: é uma projecção read-only, sem conteúdo,
        usada apenas por observabilidade/avaliação. O AuditLog continua a ser
        a autoridade e não é alterado.
        """
        if not self.db_path.exists():
            return []
        conn = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True, timeout=3.0)
        conn.row_factory = sqlite3.Row
        try:
            rows = conn.execute(
                "SELECT seq, at, actor, action, entity_kind, entity_id,"
                " before_hash, after_hash FROM audit_log ORDER BY seq DESC LIMIT ?",
                (max(1, int(limit)),)).fetchall()
        finally:
            conn.close()
        return [{
            "ts": float(r["at"]), "event": "knowledge.audit",
            "category": "audit",
            "outcome": "DENIED" if "denied" in str(r["action"]).lower() else "OK",
            "audit_seq": int(r["seq"]), "action": str(r["action"]),
            "entity_kind": str(r["entity_kind"]),
            "entity_id": str(r["entity_id"]),
            "before_hash": str(r["before_hash"]), "after_hash": str(r["after_hash"]),
        } for r in reversed(rows)]

    def append_audit(self, actor: str, action: str, entity_kind: str,
                     entity_id: str, *, before_hash: str = "",
                     after_hash: str = "", at: Optional[float] = None) -> str:
        key = load_or_create_key(self.config, self.key_path)
        with self._tx() as conn:
            aid = self._append_audit_conn(
                conn, key, actor, action, entity_kind, entity_id,
                before_hash=before_hash, after_hash=after_hash, at=at)
        return aid

    def verify_identity(self, project_id: str) -> dict:
        key = load_key(self.config, self.key_path)
        conn = self._connect()
        try:
            r = conn.execute("SELECT * FROM project_identities WHERE project_id=?",
                             (project_id,)).fetchone()
        finally:
            conn.close()
        if r is None:
            raise IntegrityError(f"identity inexistente: {project_id}")
        fields = {k: r[k] for k in ("project_id", "canonical_root", "owner", "created_at")}
        if not hmac.compare_digest(_mac(key, "identity", fields), r["mac"]):
            raise IntegrityError(f"MAC inválido para identity:{project_id}")
        return dict(r)

    def verify_entity(self, kind: str, entity_id: str) -> dict:
        table = {"source": "sources", "version": "document_versions",
                 "document": "documents", "chunk": "chunks",
                 "evidence": "evidence", "binding": "project_bindings",
                 "publication_run": "publication_runs"}.get(kind)
        if table is None:
            raise IntegrityError(f"entidade sem MAC verificável: {kind}")
        id_col = {"source": "source_id", "version": "version_id",
                  "document": "document_id", "chunk": "chunk_id",
                  "evidence": "evidence_id", "binding": "binding_id",
                  "publication_run": "run_id"}[kind]
        key = load_key(self.config, self.key_path)
        conn = self._connect()
        try:
            r = conn.execute(f"SELECT * FROM {table} WHERE {id_col}=?",
                             (entity_id,)).fetchone()
        finally:
            conn.close()
        if r is None:
            raise IntegrityError(f"{kind} inexistente: {entity_id}")
        fields = self._entity_fields(kind, dict(r))
        expected = (hmac.new(key, _canon(fields), hashlib.sha256).hexdigest()
                    if kind == "binding" else _mac(key, kind, fields))
        if not hmac.compare_digest(expected, r["mac"]):
            raise IntegrityError(f"MAC inválido para {kind}:{entity_id}")
        return dict(r)

    def _verified_row(self, binding, table: str, id_col: str, entity_id: str,
                      *, project_scoped: bool = True) -> dict:
        b = self._check_binding(binding)
        conn = self._connect()
        try:
            r = conn.execute(f"SELECT * FROM {table} WHERE {id_col}=?",
                             (entity_id,)).fetchone()
        finally:
            conn.close()
        if r is None or (project_scoped and r["project_id"] != b.project_id):
            raise IntegrityError(f"{table} inexistente ou de outro projeto")
        key = load_key(self.config, self.key_path)
        kind = {"documents": "document", "document_versions": "version",
                "chunks": "chunk"}[table]
        fields = self._entity_fields(kind, dict(r))
        if not hmac.compare_digest(_mac(key, kind, fields), r["mac"]):
            raise IntegrityError(f"MAC inválido para {kind}:{entity_id}")
        return dict(r)

    def get_document(self, binding, document_id: str) -> dict:
        return self._verified_row(binding, "documents", "document_id", document_id)

    def get_version(self, binding, version_id: str) -> dict:
        return self._verified_row(binding, "document_versions", "version_id",
                                  version_id)

    def documents_in_states(self, binding, states, *,
                            older_than: Optional[float] = None) -> list[dict]:
        b = self._check_binding(binding)
        wanted = tuple(str(s).upper() for s in states)
        if not wanted:
            return []
        q = ("SELECT document_id FROM documents WHERE project_id=? AND state IN ("
             + ",".join("?" for _ in wanted) + ")")
        params = [b.project_id, *wanted]
        if older_than is not None:
            q += " AND updated_at <= ?"
            params.append(float(older_than))
        q += " ORDER BY updated_at, document_id"
        conn = self._connect()
        try:
            ids = [r["document_id"] for r in conn.execute(q, tuple(params))]
        finally:
            conn.close()
        return [self.get_document(b, did) for did in ids]

    def update_version_state(self, binding, version_id: str, state: str, *,
                             extracted_hash: Optional[str] = None) -> dict:
        """Change the lifecycle state, and on retry the extracted hash.

        Content hash, extractor identity and version id are never changed.
        ``extracted_hash`` is optional: a first parse failure records the empty
        sentinel, and a successful retry must replace it with the real hash.
        Every change is MAC-protected and appended to the AuditLog.
        """
        b = self._check_binding(binding)
        state = str(state or "").upper()
        if state not in _DOC_STATES:
            raise BindingError("state de versão inválido")
        if extracted_hash is not None:
            extracted_hash = _validate_hash(extracted_hash, "extracted_hash")
        key = load_or_create_key(self.config, self.key_path)
        with self._tx() as conn:
            self._ensure_identity_for_write(conn, b)
            r = conn.execute("SELECT * FROM document_versions WHERE version_id=?",
                             (version_id,)).fetchone()
            if r is None or r["project_id"] != b.project_id:
                raise IntegrityError("versão inexistente ou de outro projeto")
            current = str(r["state"])
            if current == state and (
                    extracted_hash is None or r["extracted_hash"] == extracted_hash):
                return dict(r)
            if current == state:
                # force-retry may refresh extracted_hash without changing the
                # lifecycle state; content/extractor remain immutable.
                pass
            elif current in ("FAILED", "REJECTED") and state in (
                    "PARSED", "PARSED_INCOMPLETE", "CLASSIFIED", "FAILED",
                    "REJECTED"):
                pass
            else:
                try:
                    validate_transition(current, state)
                except ValueError as e:
                    raise BindingError(str(e)) from e
            fields = self._entity_fields("version", dict(r))
            fields["state"] = state
            if extracted_hash is not None:
                fields["extracted_hash"] = extracted_hash
            new_mac = _mac(key, "version", fields)
            conn.execute(
                "UPDATE document_versions SET state=?, extracted_hash=?, mac=?"
                " WHERE version_id=? AND project_id=?",
                (state, fields["extracted_hash"], new_mac, version_id,
                 b.project_id))
            self._append_audit_conn(
                conn, key, "control-plane", f"version.state.{state}",
                "version", version_id, before_hash=r["mac"],
                after_hash=new_mac)
            return dict(conn.execute(
                "SELECT * FROM document_versions WHERE version_id=?",
                (version_id,)).fetchone())

    def get_version_by_hash(self, binding, document_id: str,
                            content_hash: str) -> Optional[dict]:
        b = self._check_binding(binding)
        content_hash = _validate_hash(content_hash, "content_hash")
        conn = self._connect()
        try:
            r = conn.execute(
                "SELECT version_id FROM document_versions"
                " WHERE document_id=? AND project_id=? AND content_hash=?",
                (document_id, b.project_id, content_hash)).fetchone()
        finally:
            conn.close()
        return self.get_version(b, r["version_id"]) if r else None

    def versions_for_document(self, binding, document_id: str) -> list[dict]:
        b = self._check_binding(binding)
        conn = self._connect()
        try:
            ids = [r["version_id"] for r in conn.execute(
                "SELECT version_id FROM document_versions"
                " WHERE document_id=? AND project_id=? ORDER BY created_at, version_id",
                (document_id, b.project_id))]
        finally:
            conn.close()
        return [self.get_version(b, vid) for vid in ids]

    def chunks_for_version(self, binding, version_id: str) -> list[dict]:
        b = self._check_binding(binding)
        conn = self._connect()
        try:
            ids = [r["chunk_id"] for r in conn.execute(
                "SELECT chunk_id FROM chunks"
                " WHERE version_id=? AND project_id=? ORDER BY ordinal, chunk_id",
                (version_id, b.project_id))]
        finally:
            conn.close()
        return [self._verified_row(b, "chunks", "chunk_id", cid)
                for cid in ids]

    def update_document_state(self, binding, document_id: str, state: str, *,
                              current_version_id: Optional[str] = None) -> dict:
        """Update the mutable document state while keeping version rows immutable.

        Every transition is checked against the canonical ingestion map and is
        recorded in the append-only AuditLog with the old/new document MAC.
        """
        b = self._check_binding(binding)
        state = str(state or "").upper()
        if state not in _DOC_STATES:
            raise BindingError("state documental inválido")
        key = load_or_create_key(self.config, self.key_path)
        with self._tx() as conn:
            self._ensure_identity_for_write(conn, b)
            r = conn.execute("SELECT * FROM documents WHERE document_id=?",
                             (document_id,)).fetchone()
            if r is None or r["project_id"] != b.project_id:
                raise IntegrityError("documento inexistente ou de outro projeto")
            current = str(r["state"])
            if current == state:
                if current_version_id is not None:
                    return self._set_current_version_conn(
                        conn, key, dict(r), current_version_id)
                return dict(r)
            try:
                validate_transition(current, state)
            except ValueError as e:
                raise BindingError(str(e)) from e
            vid = r["current_version_id"] if current_version_id is None else str(current_version_id)
            if vid:
                ver = conn.execute(
                    "SELECT document_id, project_id FROM document_versions"
                    " WHERE version_id=?", (vid,)).fetchone()
                if (ver is None or ver["document_id"] != document_id
                        or ver["project_id"] != b.project_id):
                    raise IntegrityError("versão corrente inválida ou de outro projeto")
            now = time.time()
            fields = self._entity_fields("document", dict(r))
            fields.update(state=state, current_version_id=vid, updated_at=now)
            new_mac = _mac(key, "document", fields)
            conn.execute(
                "UPDATE documents SET state=?, current_version_id=?, updated_at=?,"
                " mac=? WHERE document_id=? AND project_id=?",
                (state, vid, now, new_mac, document_id, b.project_id))
            self._append_audit_conn(
                conn, key, "control-plane", f"document.state.{state}",
                "document", document_id, before_hash=r["mac"],
                after_hash=new_mac)
            out = dict(conn.execute("SELECT * FROM documents WHERE document_id=?",
                                    (document_id,)).fetchone())
        return out

    def _set_current_version_conn(self, conn, key: bytes, r: dict,
                                  version_id: str) -> dict:
        ver = conn.execute(
            "SELECT document_id, project_id FROM document_versions"
            " WHERE version_id=?", (str(version_id),)).fetchone()
        if (ver is None or ver["document_id"] != r["document_id"]
                or ver["project_id"] != r["project_id"]):
            raise IntegrityError("versão corrente inválida ou de outro projeto")
        if r["current_version_id"] == version_id:
            return r
        now = time.time()
        fields = self._entity_fields("document", r)
        fields.update(current_version_id=str(version_id), updated_at=now)
        new_mac = _mac(key, "document", fields)
        conn.execute(
            "UPDATE documents SET current_version_id=?, updated_at=?, mac=?"
            " WHERE document_id=? AND project_id=?",
            (str(version_id), now, new_mac, r["document_id"], r["project_id"]))
        self._append_audit_conn(
            conn, key, "control-plane", "document.current_version",
            "document", r["document_id"], before_hash=r["mac"],
            after_hash=new_mac)
        return dict(conn.execute("SELECT * FROM documents WHERE document_id=?",
                                 (r["document_id"],)).fetchone())

    @staticmethod
    def _entity_fields(kind: str, r: dict) -> dict:
        if kind == "source":
            return {k: r[k] for k in ("source_id", "project_id", "kind", "canonical_uri",
                                      "content_hash", "scope", "sensitivity",
                                      "source_quality", "acquired_at", "metadata_hash")}
        if kind == "version":
            return {k: r[k] for k in ("version_id", "document_id", "project_id", "version",
                                      "content_hash", "extracted_hash", "extractor",
                                      "extractor_version", "state", "valid_from",
                                      "valid_until", "last_verified_at", "created_at")}
        if kind == "document":
            return {k: r[k] for k in ("document_id", "source_id", "project_id",
                                      "canonical_path", "scope", "state",
                                      "current_version_id", "created_at", "updated_at")}
        if kind == "chunk":
            return {k: r[k] for k in ("chunk_id", "version_id", "project_id", "ordinal",
                                      "text_hash", "page", "section", "char_start",
                                      "char_end", "tokens_est", "chunker_version",
                                      "state", "created_at")}
        if kind == "binding":
            return {"binding_id": r["binding_id"], "project_id": r["project_id"],
                    "root": r["root"], "root_dev": r["root_dev"], "root_ino": r["root_ino"],
                    "owner": r["owner"], "scopes": json.loads(r["scopes"]),
                    "task_id": r["task_id"], "generation": r["generation"],
                    "key_id": r["key_id"], "issued_at": r["issued_at"],
                    "expires_at": r["expires_at"], "provenance": r["provenance"],
                    "version": r["version"]}
        if kind == "evidence":
            return {k: r[k] for k in ("evidence_id", "project_id", "source_id",
                                      "evidence_type", "excerpt_hash", "observed_at",
                                      "independence_group", "result", "created_at")}
        if kind == "publication_run":
            return {k: r[k] for k in (
                "run_id", "publication_key", "binding_id", "binding_generation",
                "project_id", "document_id", "version_id", "collection",
                "schema_version", "model_id", "model_digest", "dim",
                "expected_points", "expected_ids_hash", "expected_payload_hash",
                "state", "attempt", "fence", "last_error", "created_at",
                "updated_at", "verified_at")}
        raise IntegrityError(f"kind sem campos: {kind}")

    # -- transacções / identidade -----------------------------------------
    @contextmanager
    def _tx(self):
        # Serializa append/commit/âncora entre threads e processos. SQLite's
        # BEGIN IMMEDIATE protects rows; this file lock additionally orders the
        # external AuditLog head write after COMMIT.
        parent = self.db_path.parent
        parent.mkdir(parents=True, exist_ok=True)
        lock_path = parent / ".knowledge-tx.lock"
        fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW,
                     0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            with self._lock:
                conn = self._connect()
                try:
                    conn.execute("BEGIN IMMEDIATE")
                    yield conn
                    # Publish the external head from the still-uncommitted
                    # transaction. If this fails the DB rolls back; if COMMIT
                    # fails afterward the head is ahead and verification fails
                    # closed. A committed READY can never lose its anchor.
                    self._write_audit_head(conn=conn)
                    conn.execute("COMMIT")
                except Exception:
                    try:
                        conn.execute("ROLLBACK")
                    except sqlite3.Error:
                        pass
                    raise
                finally:
                    conn.close()
        finally:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)

    def _ensure_identity(self, conn, binding: ProjectBinding) -> None:
        row = conn.execute("SELECT * FROM project_identities WHERE project_id=?",
                           (binding.project_id,)).fetchone()
        if row is not None:
            if row["canonical_root"] != binding.root or row["owner"] != binding.owner:
                raise BindingError("project_id já ligado a outro root/owner")
            return
        key = load_or_create_key(self.config, self.key_path)
        fields = {"project_id": binding.project_id, "canonical_root": binding.root,
                  "owner": binding.owner, "created_at": time.time()}
        fields["mac"] = _mac(key, "identity", fields)
        conn.execute("INSERT INTO project_identities(project_id, canonical_root, owner, created_at, mac)"
                     " VALUES (?,?,?,?,?)",
                     (fields["project_id"], fields["canonical_root"], fields["owner"],
                      fields["created_at"], fields["mac"]))

    def register_binding(self, binding) -> ProjectBinding:
        b = self.verifier.verify(binding)
        with self._tx() as conn:
            self._ensure_identity(conn, b)
            max_row = conn.execute(
                "SELECT MAX(generation) AS g FROM project_bindings WHERE project_id=?",
                (b.project_id,)).fetchone()
            max_gen = int(max_row["g"] or 0) if max_row else 0
            if b.generation < max_gen:
                raise BindingError(
                    f"binding antigo (geração {b.generation} < {max_gen})")
            exists = conn.execute("SELECT binding_id FROM project_bindings WHERE binding_id=?",
                                  (b.binding_id,)).fetchone()
            if exists:
                if b.generation < max_gen:
                    raise BindingError("binding antigo reutilizado")
                return b
            same = conn.execute(
                "SELECT * FROM project_bindings WHERE project_id=? AND generation=?",
                (b.project_id, b.generation)).fetchone()
            if same is not None:
                # Upgrade path: an older database may already contain generation 1
                # before the persistent generation counter existed. Reuse it only
                # if every signed identity field matches; never merge two owners,
                # roots, tasks or scope sets.
                same_identity = (
                    same["root"] == b.root and same["root_dev"] == b.root_dev
                    and same["root_ino"] == b.root_ino and same["owner"] == b.owner
                    and same["task_id"] == b.task_id
                    and json.loads(same["scopes"]) == list(b.scopes)
                    and same["key_id"] == b.key_id)
                if not same_identity:
                    raise BindingError("geração de binding em conflito de identidade")
                return b
            conn.execute(
                "INSERT INTO project_bindings(binding_id, project_id, root, root_dev, root_ino,"
                " owner, scopes, task_id, generation, key_id, issued_at, expires_at,"
                " provenance, version, mac) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (b.binding_id, b.project_id, b.root, b.root_dev, b.root_ino, b.owner,
                 json.dumps(list(b.scopes)), b.task_id, b.generation, b.key_id,
                 b.issued_at, b.expires_at, b.provenance, b.version, b.mac))
            self._append_audit_conn(conn, load_or_create_key(self.config, self.key_path),
                                    "control-plane", "binding.registered", "binding",
                                    b.binding_id, after_hash=b.mac)
        return b

    def _check_binding(self, binding, scope: Optional[str] = None) -> ProjectBinding:
        required = scope.upper() if scope else None
        b = self.verifier.verify(binding, required_scope=required)
        if b.task_id:
            if not self.task_id or b.task_id != self.task_id:
                raise BindingError("binding pertence a outra task")
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT MAX(generation) AS g FROM project_bindings WHERE project_id=?",
                (b.project_id,)).fetchone()
        finally:
            conn.close()
        max_gen = int(row["g"] or 0) if row else 0
        if max_gen and b.generation < max_gen:
            raise BindingError(
                f"binding antigo (geração {b.generation} < {max_gen})")
        return b

    def _ensure_identity_for_write(self, conn, binding: ProjectBinding) -> None:
        self._ensure_identity(conn, binding)

    # -- publication run persistence (Task 1 only) ------------------------
    @staticmethod
    def _publication_key(project_id: str, document_id: str, version_id: str,
                         collection: str, schema_version: int,
                         model_digest: str) -> str:
        raw = "\0".join((str(project_id), str(document_id), str(version_id),
                         str(collection), str(schema_version),
                         str(model_digest))).encode()
        return "pub-" + hashlib.sha256(raw).hexdigest()

    @staticmethod
    def _validate_publication_args(*, collection: str, schema_version: int,
                                   model_id: str, model_digest: str, dim: int,
                                   expected_points: int, expected_ids_hash: str,
                                   expected_payload_hash: str) -> None:
        collection = str(collection or "")
        model_id = str(model_id or "")
        model_digest = str(model_digest or "")
        if not collection or len(collection) > 100 or "\0" in collection:
            raise BindingError("collection de publicação inválida")
        if not isinstance(schema_version, int) or schema_version < 1:
            raise BindingError("schema_version de publicação inválida")
        if not model_id or len(model_id) > 100 or "\0" in model_id:
            raise BindingError("model_id inválido")
        if not model_digest or len(model_digest) > 200 or "\0" in model_digest:
            raise BindingError("model_digest inválido")
        if not isinstance(dim, int) or dim != 1024:
            raise BindingError("dim de publicação tem de ser 1024")
        if not isinstance(expected_points, int) or expected_points < 0:
            raise BindingError("expected_points inválido")
        _validate_hash(expected_ids_hash, "expected_ids_hash")
        _validate_hash(expected_payload_hash, "expected_payload_hash")

    def _publication_fields(self, r: dict) -> dict:
        return self._entity_fields("publication_run", r)

    def _verify_publication_row(self, conn, binding: ProjectBinding, r) -> dict:
        if r is None or r["project_id"] != binding.project_id:
            raise IntegrityError("publication run inexistente ou de outro projeto")
        if (r["binding_id"] != binding.binding_id
                or int(r["binding_generation"]) != binding.generation):
            raise BindingError("publication run ligado a outro binding/geração")
        key = load_key(self.config, self.key_path)
        fields = self._publication_fields(dict(r))
        if not hmac.compare_digest(_mac(key, "publication_run", fields), r["mac"]):
            raise IntegrityError("MAC inválido para publication run")
        return dict(r)

    def get_publication(self, binding, run_id: str) -> dict:
        return self._get_pub_verified(self._check_binding(binding), run_id)

    def _get_pub_verified(self, b: ProjectBinding, run_id: str) -> dict:
        conn = self._connect()
        try:
            r = conn.execute("SELECT * FROM publication_runs WHERE run_id=?",
                             (str(run_id),)).fetchone()
            if r is None or r["project_id"] != b.project_id:
                raise IntegrityError("publication run inexistente ou de outro projeto")
            key = load_key(self.config, self.key_path)
            if not hmac.compare_digest(
                    _mac(key, "publication_run", self._publication_fields(dict(r))),
                    r["mac"]):
                raise IntegrityError("MAC inválido para publication run")
            return dict(r)
        finally:
            conn.close()

    def latest_publication_id(self, binding, document_id: str):
        """Return the newest run id for a document, or None.

        This is a fencing helper only; it does not authorize finalization. The
        final transaction rechecks the MAC-protected run and binding.
        """
        b = self._check_binding(binding)
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT run_id FROM publication_runs"
                " WHERE project_id=? AND document_id=?"
                " ORDER BY fence DESC, created_at DESC, run_id DESC LIMIT 1",
                (b.project_id, str(document_id))).fetchone()
            return row["run_id"] if row else None
        finally:
            conn.close()

    def get_publication_by_key(self, binding, publication_key: str) -> dict:
        b = self._check_binding(binding)
        conn = self._connect()
        try:
            r = conn.execute(
                "SELECT * FROM publication_runs WHERE publication_key=?",
                (str(publication_key),)).fetchone()
        finally:
            conn.close()
        if r is None or r["project_id"] != b.project_id:
            raise IntegrityError("publication run inexistente ou de outro projeto")
        return self._get_pub_verified(b, r["run_id"])

    def begin_publication(self, binding, *, document_id: str, version_id: str,
                          collection: str, schema_version: int, model_id: str,
                          model_digest: str, dim: int, expected_points: int,
                          expected_ids_hash: str, expected_payload_hash: str,
                          allow_retry: bool = False) -> dict:
        """Persist a PREPARED publication intent.

        This Task-1 repository does not touch Qdrant or document/version READY
        states. It owns only durable intent, fencing metadata and audit.
        """
        self._validate_publication_args(
            collection=collection, schema_version=schema_version,
            model_id=model_id, model_digest=model_digest, dim=dim,
            expected_points=expected_points,
            expected_ids_hash=expected_ids_hash,
            expected_payload_hash=expected_payload_hash)
        b = self._check_binding(binding)
        pub_key = self._publication_key(
            b.project_id, document_id, version_id, collection, schema_version,
            model_digest)
        key = load_or_create_key(self.config, self.key_path)
        with self._tx() as conn:
            self._ensure_identity_for_write(conn, b)
            max_row = conn.execute(
                "SELECT MAX(generation) AS g FROM project_bindings WHERE project_id=?",
                (b.project_id,)).fetchone()
            if b.generation < int(max_row["g"] or 0):
                raise BindingError("binding antigo para publicação")
            doc = conn.execute(
                "SELECT project_id, state, publication_epoch FROM documents"
                " WHERE document_id=?", (str(document_id),)).fetchone()
            if doc is None or doc["project_id"] != b.project_id:
                raise IntegrityError("documento inexistente ou de outro projeto")
            ver = conn.execute(
                "SELECT document_id, project_id, state FROM document_versions"
                " WHERE version_id=?", (str(version_id),)).fetchone()
            if (ver is None or ver["document_id"] != str(document_id)
                    or ver["project_id"] != b.project_id):
                raise IntegrityError("versão inexistente ou de outro projeto")
            if ver["state"] not in ("CLASSIFIED", "FAILED"):
                raise PublicationStateError(
                    f"versão não publicável no estado {ver['state']}")
            existing = conn.execute(
                "SELECT * FROM publication_runs WHERE publication_key=?",
                (pub_key,)).fetchone()
            if existing is not None:
                active = existing["state"] in (
                    "PREPARED", "UPSERTING", "UPSERTED", "VERIFYING")
                if active or existing["state"] == "VERIFIED":
                    return self._verify_publication_row(conn, b, existing)
                if existing["state"] not in PUBLICATION_RETRY_STATES:
                    raise PublicationConflict(
                        f"publication run em estado não retryable: {existing['state']}")
                if not allow_retry:
                    raise PublicationConflict(
                        f"publication run terminal {existing['state']}; retry explícito necessário")
                if (existing["binding_id"] != b.binding_id
                        or int(existing["binding_generation"]) != b.generation):
                    raise PublicationConflict("retry com binding diferente")
                # The fence is derived from MAC-protected publication runs,
                # not from the advisory, unprotected documents.publication_epoch.
                fence_row = conn.execute(
                    "SELECT MAX(fence) AS f FROM publication_runs"
                    " WHERE project_id=? AND document_id=?",
                    (b.project_id, str(document_id))).fetchone()
                epoch = int(fence_row["f"] or 0) + 1
                conn.execute("UPDATE documents SET publication_epoch=? WHERE document_id=?",
                             (epoch, str(document_id)))
                self._append_audit_conn(
                    conn, key, "control-plane", "document.publication_epoch",
                    "document", str(document_id),
                    before_hash=str(doc["publication_epoch"]),
                    after_hash=str(epoch))
                now = time.time()
                fields = self._publication_fields(dict(existing))
                fields.update(state="PREPARED", attempt=int(existing["attempt"]) + 1,
                              fence=epoch, last_error="", updated_at=now,
                              verified_at=None)
                new_mac = _mac(key, "publication_run", fields)
                conn.execute(
                    "UPDATE publication_runs SET state=?, attempt=?, fence=?,"
                    " last_error=?, updated_at=?, verified_at=?, mac=?"
                    " WHERE run_id=? AND project_id=?",
                    ("PREPARED", int(existing["attempt"]) + 1, epoch, "",
                     now, None, new_mac, existing["run_id"], b.project_id))
                self._append_audit_conn(
                    conn, key, "control-plane", "publication.retry",
                    "publication_run", existing["run_id"],
                    before_hash=existing["mac"], after_hash=new_mac)
                return dict(conn.execute(
                    "SELECT * FROM publication_runs WHERE run_id=?",
                    (existing["run_id"],)).fetchone())

            fence_row = conn.execute(
                "SELECT MAX(fence) AS f FROM publication_runs"
                " WHERE project_id=? AND document_id=?",
                (b.project_id, str(document_id))).fetchone()
            epoch = int(fence_row["f"] or 0) + 1
            conn.execute("UPDATE documents SET publication_epoch=? WHERE document_id=?",
                         (epoch, str(document_id)))
            self._append_audit_conn(
                conn, key, "control-plane", "document.publication_epoch",
                "document", str(document_id),
                before_hash=str(doc["publication_epoch"]),
                after_hash=str(epoch))
            run_id = uuid.uuid4().hex
            now = time.time()
            fields = {
                "run_id": run_id, "publication_key": pub_key,
                "binding_id": b.binding_id, "binding_generation": b.generation,
                "project_id": b.project_id, "document_id": str(document_id),
                "version_id": str(version_id), "collection": str(collection),
                "schema_version": int(schema_version), "model_id": str(model_id),
                "model_digest": str(model_digest), "dim": int(dim),
                "expected_points": int(expected_points),
                "expected_ids_hash": _validate_hash(expected_ids_hash),
                "expected_payload_hash": _validate_hash(expected_payload_hash),
                "state": "PREPARED", "attempt": 1, "fence": epoch,
                "last_error": "", "created_at": now, "updated_at": now,
                "verified_at": None,
            }
            fields["mac"] = _mac(key, "publication_run", fields)
            conn.execute(
                "INSERT INTO publication_runs(run_id, publication_key, binding_id,"
                " binding_generation, project_id, document_id, version_id, collection,"
                " schema_version, model_id, model_digest, dim, expected_points,"
                " expected_ids_hash, expected_payload_hash, state, attempt, fence,"
                " last_error, created_at, updated_at, verified_at, mac)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (fields["run_id"], fields["publication_key"], fields["binding_id"],
                 fields["binding_generation"], fields["project_id"],
                 fields["document_id"], fields["version_id"], fields["collection"],
                 fields["schema_version"], fields["model_id"], fields["model_digest"],
                 fields["dim"], fields["expected_points"], fields["expected_ids_hash"],
                 fields["expected_payload_hash"], fields["state"], fields["attempt"],
                 fields["fence"], fields["last_error"], fields["created_at"],
                 fields["updated_at"], fields["verified_at"], fields["mac"]))
            self._append_audit_conn(
                conn, key, "control-plane", "publication.created",
                "publication_run", run_id, after_hash=fields["mac"])
            return dict(conn.execute(
                "SELECT * FROM publication_runs WHERE run_id=?", (run_id,)).fetchone())

    def transition_publication(self, binding, run_id: str, from_state: str,
                               to_state: str, *, error: str = "") -> dict:
        b = self._check_binding(binding)
        from_state = str(from_state or "").upper()
        to_state = str(to_state or "").upper()
        with self._tx() as conn:
            r = conn.execute("SELECT * FROM publication_runs WHERE run_id=?",
                             (str(run_id),)).fetchone()
            if r is None or r["project_id"] != b.project_id:
                raise IntegrityError("publication run inexistente ou de outro projeto")
            max_row = conn.execute(
                "SELECT MAX(generation) AS g FROM project_bindings WHERE project_id=?",
                (b.project_id,)).fetchone()
            if b.generation < int(max_row["g"] or 0):
                raise BindingError("binding antigo para transição de publicação")
            if (r["binding_id"] != b.binding_id
                    or int(r["binding_generation"]) != b.generation):
                raise BindingError("binding diferente do run de publicação")
            self._verify_publication_row(conn, b, r)
            if r["state"] != from_state:
                raise PublicationStateError(
                    f"publication run está em {r['state']}, não {from_state}")
            if to_state not in PUBLICATION_STATES:
                raise PublicationStateError(f"estado de publicação inválido: {to_state}")
            if to_state not in PUBLICATION_TRANSITIONS.get(from_state, frozenset()):
                raise PublicationStateError(
                    f"transição de publicação inválida: {from_state} -> {to_state}")
            now = time.time()
            fields = self._publication_fields(dict(r))
            fields.update(state=to_state, last_error=str(error)[:500],
                          updated_at=now,
                          verified_at=(now if to_state == "VERIFIED" else r["verified_at"]))
            new_mac = _mac(load_or_create_key(self.config, self.key_path),
                           "publication_run", fields)
            conn.execute(
                "UPDATE publication_runs SET state=?, last_error=?, updated_at=?,"
                " verified_at=?, mac=? WHERE run_id=? AND project_id=?",
                (to_state, fields["last_error"], now, fields["verified_at"],
                 new_mac, r["run_id"], b.project_id))
            self._append_audit_conn(
                conn, load_or_create_key(self.config, self.key_path),
                "control-plane", f"publication.state.{to_state}",
                "publication_run", r["run_id"], before_hash=r["mac"],
                after_hash=new_mac)
            return dict(conn.execute(
                "SELECT * FROM publication_runs WHERE run_id=?",
                (r["run_id"],)).fetchone())

    def _finalize_publication(self, binding, run_id: str, *,
                             expected_version_id: Optional[str] = None) -> dict:
        """Atomically VERIFIED -> READY after independent publication proof.

        The caller must have verified Qdrant before calling this. This method
        rechecks binding generation, fence, current version and states inside
        one BEGIN IMMEDIATE transaction. It never deletes or writes Qdrant.
        """
        b = self._check_binding(binding)
        key = load_or_create_key(self.config, self.key_path)
        with self._tx() as conn:
            self._ensure_identity_for_write(conn, b)
            # Expiry must still hold at the final durable step, not only when
            # the caller began the run.
            self.verifier.verify(binding)
            max_row = conn.execute(
                "SELECT MAX(generation) AS g FROM project_bindings WHERE project_id=?",
                (b.project_id,)).fetchone()
            if b.generation < int(max_row["g"] or 0):
                raise BindingError("binding antigo para finalização")
            r = conn.execute("SELECT * FROM publication_runs WHERE run_id=?",
                             (str(run_id),)).fetchone()
            if r is None or r["project_id"] != b.project_id:
                raise IntegrityError("publication run inexistente ou de outro projeto")
            self._verify_publication_row(conn, b, r)
            if (r["binding_id"] != b.binding_id
                    or int(r["binding_generation"]) != b.generation):
                raise BindingError("binding diferente do run de publicação")
            if r["state"] not in ("VERIFYING", "VERIFIED"):
                raise PublicationStateError(
                    f"run não está verificável para finalização: {r['state']}")
            if expected_version_id is not None and r["version_id"] != str(expected_version_id):
                raise PublicationStateError("versão esperada diferente do run")
            # Fencing gate: only the newest MAC-protected run for this
            # document may finalize. The advisory documents.publication_epoch
            # is not used as an authorization gate.
            latest = conn.execute(
                "SELECT run_id, fence FROM publication_runs"
                " WHERE project_id=? AND document_id=?"
                " ORDER BY fence DESC, created_at DESC, run_id DESC LIMIT 1",
                (b.project_id, r["document_id"])).fetchone()
            if latest is None or latest["run_id"] != r["run_id"]:
                raise PublicationStateError("publication run stale (não é o mais recente)")
            doc = conn.execute("SELECT * FROM documents WHERE document_id=?",
                               (r["document_id"],)).fetchone()
            if doc is None or doc["project_id"] != b.project_id:
                raise IntegrityError("documento inexistente ou de outro projeto")
            # Defense in depth: the rows used as READY gates must have valid
            # MACs even though callers also verify them through public reads.
            if not hmac.compare_digest(
                    _mac(key, "document", self._entity_fields("document", dict(doc))),
                    doc["mac"]):
                raise IntegrityError("MAC inválido para documento na finalização")
            # The current version may still be the previous version; the
            # fence/epoch detects a newer publication. We never overwrite a
            # current version from a run with a different fence.
            if (doc["state"] == "READY"
                    and doc["current_version_id"] == r["version_id"]
                    and r["state"] == "VERIFIED"):
                return dict(r)
            if doc["state"] not in ("INDEXING", "VERIFIED"):
                raise PublicationStateError(
                    f"documento não está em INDEXING/VERIFIED: {doc['state']}")
            ver = conn.execute(
                "SELECT * FROM document_versions WHERE version_id=?",
                (r["version_id"],)).fetchone()
            if (ver is None or ver["document_id"] != r["document_id"]
                    or ver["project_id"] != b.project_id):
                raise IntegrityError("versão inexistente ou de outro projeto")
            if not hmac.compare_digest(
                    _mac(key, "version", self._entity_fields("version", dict(ver))),
                    ver["mac"]):
                raise IntegrityError("MAC inválido para versão na finalização")
            if ver["state"] not in ("INDEXING", "VERIFIED"):
                raise PublicationStateError(
                    f"versão não está em INDEXING/VERIFIED: {ver['state']}")
            now = time.time()
            # Version lifecycle: INDEXING -> VERIFIED (or idempotent VERIFIED).
            if ver["state"] == "INDEXING":
                vf = self._entity_fields("version", dict(ver))
                vf.update(state="VERIFIED", last_verified_at=now)
                vmac = _mac(key, "version", vf)
                conn.execute(
                    "UPDATE document_versions SET state=?, last_verified_at=?, mac=?"
                    " WHERE version_id=? AND project_id=?",
                    ("VERIFIED", now, vmac, r["version_id"], b.project_id))
                self._append_audit_conn(
                    conn, key, "control-plane", "version.state.VERIFIED",
                    "version", r["version_id"], before_hash=ver["mac"],
                    after_hash=vmac)
            # Document lifecycle: INDEXING/VERIFIED -> VERIFIED -> READY.
            if doc["state"] == "INDEXING":
                df = self._entity_fields("document", dict(doc))
                df.update(state="VERIFIED", updated_at=now)
                dmac = _mac(key, "document", df)
                conn.execute(
                    "UPDATE documents SET state=?, updated_at=?, mac=?"
                    " WHERE document_id=? AND project_id=?",
                    ("VERIFIED", now, dmac, r["document_id"], b.project_id))
                self._append_audit_conn(
                    conn, key, "control-plane", "document.state.VERIFIED",
                    "document", r["document_id"], before_hash=doc["mac"],
                    after_hash=dmac)
                doc = dict(conn.execute(
                    "SELECT * FROM documents WHERE document_id=?",
                    (r["document_id"],)).fetchone())
            df = self._entity_fields("document", dict(doc))
            df.update(state="READY", current_version_id=r["version_id"],
                      updated_at=now)
            dmac = _mac(key, "document", df)
            conn.execute(
                "UPDATE documents SET state='READY', current_version_id=?,"
                " updated_at=?, mac=? WHERE document_id=? AND project_id=?",
                (r["version_id"], now, dmac, r["document_id"], b.project_id))
            self._append_audit_conn(
                conn, key, "control-plane", "document.state.READY",
                "document", r["document_id"], before_hash=doc["mac"],
                after_hash=dmac)
            rf = self._publication_fields(dict(r))
            rf.update(state="VERIFIED", verified_at=(r["verified_at"] or now),
                      updated_at=now)
            rmac = _mac(key, "publication_run", rf)
            conn.execute(
                "UPDATE publication_runs SET state='VERIFIED', verified_at=?,"
                " updated_at=?, mac=? WHERE run_id=? AND project_id=?",
                (rf["verified_at"], now, rmac, r["run_id"], b.project_id))
            self._append_audit_conn(
                conn, key, "control-plane", "publication.state.VERIFIED",
                "publication_run", r["run_id"], before_hash=r["mac"],
                after_hash=rmac)
            return dict(conn.execute(
                "SELECT * FROM publication_runs WHERE run_id=?",
                (r["run_id"],)).fetchone())

    # -- proveniência ------------------------------------------------------
    def register_source(self, binding, *, kind: str, canonical_uri: str,
                        content_hash: str, scope: str = "PROJECT",
                        sensitivity: str = "INTERNAL",
                        source_quality: str = "UNKNOWN",
                        metadata: Optional[dict] = None,
                        acquired_at: Optional[float] = None) -> dict:
        b = self._check_binding(binding, scope)
        content_hash = _validate_hash(content_hash, "content_hash")
        uri = str(canonical_uri or "")
        if not uri or len(uri) > 2000 or "\0" in uri or "\n" in uri or "\r" in uri:
            raise BindingError("canonical_uri inválido")
        sid = _stable("source", b.project_id, kind, uri, content_hash)
        if scope not in ("GLOBAL", "PROJECT", "PRIVATE"):
            raise BindingError("scope inválido")
        if sensitivity not in _SENSITIVITY:
            raise BindingError("sensitivity inválida")
        if source_quality not in _SOURCE_QUALITY:
            raise BindingError("source_quality inválida")
        key = load_or_create_key(self.config, self.key_path)
        now = time.time()
        fields = {"source_id": sid, "project_id": b.project_id,
                  "kind": str(kind)[:80], "canonical_uri": uri,
                  "content_hash": content_hash, "scope": scope,
                  "sensitivity": str(sensitivity)[:40],
                  "source_quality": str(source_quality)[:40],
                  "acquired_at": float(acquired_at if acquired_at is not None else now),
                  "metadata_hash": hashlib.sha256(_canon(metadata or {})).hexdigest()}
        fields["mac"] = _mac(key, "source", fields)
        with self._tx() as conn:
            self._ensure_identity_for_write(conn, b)
            row = conn.execute("SELECT content_hash FROM sources WHERE source_id=?", (sid,)).fetchone()
            if row is not None:
                if row["content_hash"] != content_hash:
                    raise IntegrityError("source_id em conflito de conteúdo")
                return dict(conn.execute("SELECT * FROM sources WHERE source_id=?", (sid,)).fetchone())
            conn.execute(
                "INSERT INTO sources(source_id, project_id, kind, canonical_uri, content_hash,"
                " scope, sensitivity, source_quality, acquired_at, metadata_hash, mac)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (fields["source_id"], fields["project_id"], fields["kind"],
                 fields["canonical_uri"], fields["content_hash"], fields["scope"],
                 fields["sensitivity"], fields["source_quality"], fields["acquired_at"],
                 fields["metadata_hash"], fields["mac"]))
            self._append_audit_conn(conn, key, "control-plane", "source.registered",
                                    "source", sid, after_hash=content_hash)
        return fields

    def register_document(self, binding, *, source_id: str,
                          canonical_path: str, scope: str = "PROJECT",
                          state: str = "ADMITTED",
                          verified_identity: Optional[tuple[int, int]] = None) -> dict:
        b = self._check_binding(binding, scope)
        if state not in _DOC_STATES:
            raise BindingError("state documental inválido")
        path = Path(str(canonical_path)).expanduser()
        if not path.is_absolute() or "\0" in str(path):
            raise BindingError("canonical_path inválido")
        if verified_identity is not None:
            # The secure pipeline already opened a descriptor and read the
            # bytes. Do not resolve the path again; verify the same inode and
            # record the exact lexical canonical path instead.
            if (not isinstance(verified_identity, (tuple, list))
                    or len(verified_identity) != 2):
                raise BindingError("verified_identity inválida")
            try:
                st = os.lstat(path)
            except OSError as e:
                raise BindingError(f"canonical_path inacessível: {e}") from e
            if stat.S_ISLNK(st.st_mode):
                raise BindingError("canonical_path é symlink")
            if (st.st_dev, st.st_ino) != (int(verified_identity[0]),
                                         int(verified_identity[1])):
                raise BindingError("canonical_path mudou depois da admissão")
            resolved = path
        else:
            try:
                resolved = path.resolve(strict=False)
            except OSError as e:
                raise BindingError(f"canonical_path não resolvido: {e}") from e
            try:
                st = os.lstat(path)
                if stat.S_ISLNK(st.st_mode):
                    raise BindingError("canonical_path é symlink")
            except FileNotFoundError:
                pass
        root = Path(b.root)
        if resolved != root and root not in resolved.parents:
            raise BindingError("canonical_path fora do root do binding")
        # The logical document is the path within the project, not the content
        # source. A new source/version for changed bytes must keep the same
        # document_id so historical versions remain queryable.
        did = _stable("document", b.project_id, str(resolved))
        now = time.time()
        key = load_or_create_key(self.config, self.key_path)
        doc_fields = {"document_id": did, "source_id": source_id,
                      "project_id": b.project_id, "canonical_path": str(resolved),
                      "scope": scope, "state": str(state)[:40],
                      "current_version_id": None, "created_at": now,
                      "updated_at": now}
        doc_mac = _mac(key, "document", doc_fields)
        with self._tx() as conn:
            self._ensure_identity_for_write(conn, b)
            src = conn.execute("SELECT project_id FROM sources WHERE source_id=?",
                               (source_id,)).fetchone()
            if src is None or src["project_id"] != b.project_id:
                raise IntegrityError("source inexistente ou de outro projeto")
            row = conn.execute("SELECT * FROM documents WHERE document_id=?", (did,)).fetchone()
            if row is not None:
                if row["source_id"] != source_id:
                    now2 = time.time()
                    updated = self._entity_fields("document", dict(row))
                    updated.update(source_id=source_id, updated_at=now2)
                    new_mac = _mac(key, "document", updated)
                    conn.execute(
                        "UPDATE documents SET source_id=?, updated_at=?, mac=?"
                        " WHERE document_id=? AND project_id=?",
                        (source_id, now2, new_mac, did, b.project_id))
                    self._append_audit_conn(
                        conn, key, "control-plane", "document.source_updated",
                        "document", did, before_hash=row["mac"],
                        after_hash=new_mac)
                    return dict(conn.execute(
                        "SELECT * FROM documents WHERE document_id=?", (did,)).fetchone())
                return dict(row)
            conn.execute(
                "INSERT INTO documents(document_id, source_id, project_id, canonical_path,"
                " scope, state, current_version_id, created_at, updated_at, mac)"
                " VALUES (?,?,?,?,?,?,?,?,?,?)",
                (did, source_id, b.project_id, str(resolved), scope, str(state)[:40],
                 None, now, now, doc_mac))
            self._append_audit_conn(conn, key, "control-plane", "document.registered",
                                    "document", did, after_hash=doc_mac)
        return {"document_id": did, "source_id": source_id, "project_id": b.project_id,
                "canonical_path": str(resolved), "scope": scope, "state": state,
                "mac": doc_mac}

    def register_version(self, binding, *, document_id: str, content_hash: str,
                         extracted_hash: str, extractor: str, extractor_version: str,
                         state: str = "PARSED", valid_from: Optional[float] = None,
                         valid_until: Optional[float] = None) -> dict:
        b = self._check_binding(binding)
        if state not in _DOC_STATES:
            raise BindingError("state de versão inválido")
        if valid_from is not None and not isinstance(valid_from, (int, float)):
            raise BindingError("valid_from inválido")
        if valid_until is not None and not isinstance(valid_until, (int, float)):
            raise BindingError("valid_until inválido")
        if (valid_from is not None and valid_until is not None
                and valid_until < valid_from):
            raise BindingError("janela de validade inválida")
        content_hash = _validate_hash(content_hash, "content_hash")
        extracted_hash = _validate_hash(extracted_hash, "extracted_hash")
        key = load_or_create_key(self.config, self.key_path)
        now = time.time()
        vid = _stable("version", document_id, content_hash)
        fields = {"version_id": vid, "document_id": document_id,
                  "project_id": b.project_id, "version": content_hash[:12],
                  "content_hash": content_hash, "extracted_hash": extracted_hash,
                  "extractor": str(extractor)[:80],
                  "extractor_version": str(extractor_version)[:80],
                  "state": str(state)[:40], "valid_from": valid_from,
                  "valid_until": valid_until, "last_verified_at": None,
                  "created_at": now}
        fields["mac"] = _mac(key, "version", fields)
        with self._tx() as conn:
            self._ensure_identity_for_write(conn, b)
            doc = conn.execute("SELECT project_id FROM documents WHERE document_id=?",
                               (document_id,)).fetchone()
            if doc is None or doc["project_id"] != b.project_id:
                raise IntegrityError("documento inexistente ou de outro projeto")
            row = conn.execute("SELECT content_hash FROM document_versions WHERE version_id=?",
                               (vid,)).fetchone()
            if row is not None:
                if row["content_hash"] != content_hash:
                    raise IntegrityError("version_id em conflito de conteúdo")
                return dict(conn.execute("SELECT * FROM document_versions WHERE version_id=?",
                                         (vid,)).fetchone())
            conn.execute(
                "INSERT INTO document_versions(version_id, document_id, project_id, version,"
                " content_hash, extracted_hash, extractor, extractor_version, state,"
                " valid_from, valid_until, last_verified_at, created_at, mac)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (fields["version_id"], fields["document_id"], fields["project_id"],
                 fields["version"], fields["content_hash"], fields["extracted_hash"],
                 fields["extractor"], fields["extractor_version"], fields["state"],
                 fields["valid_from"], fields["valid_until"], fields["last_verified_at"],
                 fields["created_at"], fields["mac"]))
            self._append_audit_conn(conn, key, "control-plane", "version.registered",
                                    "version", vid, after_hash=content_hash)
        return fields

    def register_chunk(self, binding, *, version_id: str, ordinal: int,
                       text_hash: str, page: Optional[int] = None,
                       section: str = "", char_start: Optional[int] = None,
                       char_end: Optional[int] = None,
                       tokens_est: Optional[int] = None,
                       chunker_version: str = "", state: str = "ACTIVE") -> dict:
        b = self._check_binding(binding)
        text_hash = _validate_hash(text_hash, "text_hash")
        if not isinstance(ordinal, int) or ordinal < 0:
            raise BindingError("ordinal inválido")
        key = load_or_create_key(self.config, self.key_path)
        cid = _stable("chunk", version_id, str(ordinal), text_hash)
        now = time.time()
        fields = {"chunk_id": cid, "version_id": version_id, "project_id": b.project_id,
                  "ordinal": ordinal, "text_hash": text_hash, "page": page,
                  "section": str(section)[:200], "char_start": char_start,
                  "char_end": char_end, "tokens_est": tokens_est,
                  "chunker_version": str(chunker_version)[:80],
                  "state": str(state)[:40], "created_at": now}
        fields["mac"] = _mac(key, "chunk", fields)
        with self._tx() as conn:
            self._ensure_identity_for_write(conn, b)
            ver = conn.execute("SELECT project_id FROM document_versions WHERE version_id=?",
                               (version_id,)).fetchone()
            if ver is None or ver["project_id"] != b.project_id:
                raise IntegrityError("versão inexistente ou de outro projeto")
            row = conn.execute("SELECT text_hash FROM chunks WHERE chunk_id=?", (cid,)).fetchone()
            if row is not None:
                if row["text_hash"] != text_hash:
                    raise IntegrityError("chunk_id em conflito de conteúdo")
                return dict(conn.execute("SELECT * FROM chunks WHERE chunk_id=?", (cid,)).fetchone())
            conn.execute(
                "INSERT INTO chunks(chunk_id, version_id, project_id, ordinal, text_hash,"
                " page, section, char_start, char_end, tokens_est, chunker_version,"
                " state, created_at, mac) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (cid, version_id, b.project_id, ordinal, text_hash, page, fields["section"],
                 char_start, char_end, tokens_est, fields["chunker_version"],
                 fields["state"], now, fields["mac"]))
            self._append_audit_conn(conn, key, "control-plane", "chunk.registered",
                                    "chunk", cid, after_hash=text_hash)
        return fields

    def register_evidence(self, binding, *, source_id: str, evidence_type: str,
                          excerpt_hash: str, result: str = "SUPPORTS",
                          independence_group: str = "",
                          observed_at: Optional[float] = None) -> dict:
        b = self._check_binding(binding)
        excerpt_hash = _validate_hash(excerpt_hash, "excerpt_hash")
        key = load_or_create_key(self.config, self.key_path)
        if result not in ("SUPPORTS", "CONTRADICTS", "NEUTRAL"):
            raise BindingError("result de evidência inválido")
        eid = uuid.uuid4().hex
        now = time.time()
        fields = {"evidence_id": eid, "project_id": b.project_id, "source_id": source_id,
                  "evidence_type": str(evidence_type)[:80],
                  "excerpt_hash": excerpt_hash,
                  "observed_at": float(observed_at if observed_at is not None else now),
                  "independence_group": str(independence_group)[:200],
                  "result": result, "created_at": now}
        fields["mac"] = _mac(key, "evidence", fields)
        with self._tx() as conn:
            self._ensure_identity_for_write(conn, b)
            src = conn.execute("SELECT project_id FROM sources WHERE source_id=?",
                               (source_id,)).fetchone()
            if src is None or src["project_id"] != b.project_id:
                raise IntegrityError("source inexistente ou de outro projeto")
            conn.execute(
                "INSERT INTO evidence(evidence_id, project_id, source_id, evidence_type,"
                " excerpt_hash, observed_at, independence_group, result, created_at, mac)"
                " VALUES (?,?,?,?,?,?,?,?,?,?)",
                (fields["evidence_id"], fields["project_id"], fields["source_id"],
                 fields["evidence_type"], fields["excerpt_hash"], fields["observed_at"],
                 fields["independence_group"], fields["result"], fields["created_at"],
                 fields["mac"]))
            self._append_audit_conn(conn, key, "control-plane", "evidence.registered",
                                    "evidence", eid, after_hash=excerpt_hash)
        return fields
