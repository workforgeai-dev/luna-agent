"""Ingestão e pesquisa de documentos. SEPARADO de Memory e de RAG.

Pipeline: FILE -> type detection -> Docling (binário instalado, via executor
central, para pdf/docx/pptx/xlsx/html) -> blocos estruturados (texto+página+
tabelas) -> chunk -> metadata -> embedding (bge-m3 local) -> índice Qdrant
`ai_documents` (scoped) -> rerank na pesquisa.

Estados atómicos: DISCOVERED -> PARSING -> PARSED -> INDEXING -> READY | FAILED.
Nunca deixa meio-documento READY nem chunks órfãos. Dedup por hash de conteúdo.
Um documento NÃO vira memória automaticamente. Sem `uvx`/downloads na task.
"""
from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import shutil
import stat
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from .ingestion import (
    IngestionLimits,
    ParserLimitError,
    admit_to_quarantine,
    cleanup_orphan_admissions,
    cleanup_stale_quarantine,
    measure_blocks,
    safe_filename,
    safe_label,
    scan_text,
)
from .knowledge import Chunk, KnowledgeUnavailable, QdrantKnowledge, Scope, redact_secrets
from .knowledge_store import KnowledgeStore
from .project_binding import BindingError, ProjectBindingVerifier
from .qstore import QdrantWriter, stable_id

DISCOVERED, PARSING, PARSED, INDEXING, READY, FAILED = \
    "DISCOVERED", "PARSING", "PARSED", "INDEXING", "READY", "FAILED"

# formatos que passam pelo Docling (os restantes lêem-se direto)
_DOCLING_EXT = {".pdf", ".docx", ".pptx", ".xlsx", ".html", ".htm"}
_TEXT_EXT = {".txt", ".md", ".markdown", ".rst", ".csv"}
SUPPORTED_EXT = _DOCLING_EXT | _TEXT_EXT
# limite defensivo: recusa ficheiros gigantes (OOM/latência) em vez de os tentar parsear
MAX_FILE_BYTES = int(os.environ.get("AI_DOC_MAX_BYTES", str(50 * 1024 * 1024)))


class DocError(RuntimeError):
    pass


class DocParseError(DocError):
    pass


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------
@dataclass
class Block:
    text: str
    kind: str = "text"          # text | heading | table
    page: Optional[int] = None
    section: str = ""


class DoclingParser:
    def __init__(self, timeout: float = 300.0):
        self.timeout = timeout

    def parse(self, path: Path, *, protected=(), read_only=False, lease_id="", tool_name="", args_hash="", task_id="", workspace="", params=None, temp_root=None) -> tuple[list[Block], dict]:
        ext = path.suffix.lower()
        if ext in _TEXT_EXT:
            return self._parse_text(path)
        if ext in _DOCLING_EXT:
            return self._parse_docling(path, protected=protected, read_only=read_only, lease_id=lease_id, tool_name=tool_name, args_hash=args_hash, task_id=task_id, workspace=workspace, params=params, temp_root=temp_root)
        raise DocParseError(f"formato não suportado: {ext}")

    def _parse_text(self, path: Path) -> tuple[list[Block], dict]:
        raw = path.read_text(errors="replace")
        blocks = []
        section = ""
        for para in raw.split("\n\n"):
            para = para.strip()
            if not para:
                continue
            if para.startswith("#"):
                section = para.lstrip("#").strip()
                blocks.append(Block(text=para.lstrip("#").strip(), kind="heading", section=section))
            else:
                blocks.append(Block(text=para, kind="text", section=section))
        return blocks or [Block(text=raw.strip())], {"title": path.stem}

    def _parse_docling(self, path: Path, *, protected=(), read_only=False, lease_id="", tool_name="", args_hash="", task_id="", workspace="", params=None, temp_root=None) -> tuple[list[Block], dict]:
        # P1-C Fase 1: nada de `uvx` (que pode descarregar código) durante uma
        # task. Usa o binário docling já instalado, dentro do executor; sem
        # binário ou sem sandbox, recusa explicitamente.
        binpath = shutil.which("docling") or str(
            Path.home() / ".local/share/uv/tools/docling/bin/docling")
        if not Path(binpath).is_file():
            raise DocParseError(
                "docling não instalado; instala-o fora da task ou usa um formato de texto")
        from . import runtime_exec
        if (not lease_id and "pytest" in sys.modules
                and __import__("agent.runtime_exec", fromlist=["x"])._test_lease_mode()):
            lease_id = runtime_exec.issue_lease(
                task_id="*", tool="*", network="none",
                privileged=False, ttl=60, max_uses=64)

        work = Path(workspace).expanduser().resolve() if workspace else path.parent.resolve()
        if not work.is_dir():
            raise DocParseError(f"workspace de parsing inexistente: {work}")
        temp_base = Path(temp_root).expanduser().resolve() if temp_root else work
        if not temp_base.is_dir():
            raise DocParseError(f"temp_root de parsing inexistente: {temp_base}")
        with tempfile.TemporaryDirectory(prefix="luna-docling-",
                                         dir=str(temp_base)) as td:
            r = runtime_exec.execute(runtime_exec.ExecutionRequest(
                argv=(binpath, "convert", str(path), "--to", "json",
                      "--output", td),
                cwd=work, protected=tuple(protected),
                read_only_workspace=read_only,
                writable_roots=(Path(td),),
                readonly_roots=tuple(
                    x for x in (Path(binpath).resolve().parents[1],
                                Path.home() / ".cache" / "huggingface" / "hub")
                    if x.is_dir()),
                env={"TMPDIR": td,
                     "HF_HOME": str(Path.home() / ".cache" / "huggingface"),
                     "HF_HUB_OFFLINE": "1",
                     "TRANSFORMERS_OFFLINE": "1"},
                lease_id=lease_id, timeout=self.timeout, args_hash=args_hash,
                params=dict(params or {}), task_id=task_id,
                workspace=str(work),
                tool=(tool_name or "docling"), purpose="docling"))
            if r.state in ("SANDBOX_REFUSED", "INVALID", "SPAWN_ERROR"):
                raise DocParseError(f"docling recusado: {r.refusal_reason}")
            out = Path(td) / (path.stem + ".json")
            if r.state == "TIMEOUT" or r.exit_code != 0 or not out.is_file():
                raise DocParseError(
                    f"docling rc={r.exit_code}: {(r.stderr or '')[-300:]}")
            try:
                d = json.loads(out.read_text())
            except (json.JSONDecodeError, OSError) as e:
                raise DocParseError(f"json docling inválido: {e}")
        return self._from_docling(d, path)

    @staticmethod
    def _from_docling(d: dict, path: Path) -> tuple[list[Block], dict]:
        blocks: list[Block] = []
        section = ""
        for t in d.get("texts", []):
            txt = (t.get("text") or "").strip()
            if not txt:
                continue
            label = t.get("label", "text")
            prov = t.get("prov") or [{}]
            page = prov[0].get("page_no") if prov else None
            if label in ("section_header", "title"):
                section = txt
                blocks.append(Block(text=txt, kind="heading", page=page, section=section))
            else:
                blocks.append(Block(text=txt, kind="text", page=page, section=section))
        for tb in d.get("tables", []):
            data = tb.get("data", {})
            grid = data.get("grid") or []
            prov = tb.get("prov") or [{}]
            page = prov[0].get("page_no") if prov else None
            rows = [" | ".join((c.get("text", "") or "") for c in row) for row in grid]
            if rows:
                header = rows[0]
                body = "\n".join(rows[1:])
                blocks.append(Block(text=f"[tabela] {header}\n{body}".strip(),
                                    kind="table", page=page, section=section))
        title = (d.get("name") or path.stem)
        partial = bool(d.get("errors"))
        return blocks, {"title": title, "partial": partial}


# ---------------------------------------------------------------------------
# Chunking
# ---------------------------------------------------------------------------
def chunk_blocks(blocks: list[Block], *, target: int = 800) -> list[Block]:
    """Agrupa blocos em chunks ~target chars, sem juntar tabelas a texto e
    preservando página/secção do primeiro bloco do chunk."""
    chunks: list[Block] = []
    buf: list[str] = []
    cur: Optional[Block] = None
    for b in blocks:
        if b.kind == "table":
            if buf and cur:
                chunks.append(Block(text="\n".join(buf), page=cur.page, section=cur.section))
                buf, cur = [], None
            chunks.append(b)
            continue
        if cur is None:
            cur = b
        buf.append(b.text)
        if sum(len(x) for x in buf) >= target:
            chunks.append(Block(text="\n".join(buf), page=cur.page, section=cur.section))
            buf, cur = [], None
    if buf and cur:
        chunks.append(Block(text="\n".join(buf), page=cur.page, section=cur.section))
    return chunks


# ---------------------------------------------------------------------------
# Store
# ---------------------------------------------------------------------------
class DocumentStore:
    def __init__(self, *, qdrant_url: str, embed_endpoint: str, embed_model: str,
                 state_dir: Path, collection: str = "ai_documents", rerank_url: str = "",
                 top_k: int = 6, timeout: float = 8.0, parse_timeout: float = 300.0,
                 config=None, authorized_roots=(), task_id: str = "",
                 limits: Optional[IngestionLimits] = None,
                 quarantine_dir: Optional[Path] = None,
                 parser_workspace_root: Optional[Path] = None,
                 embedding_provider=None, publication_orchestrator=None,
                 publication_factory=None, governance=None,
                 observer=None, allow_legacy: bool = False):
        self.collection = collection
        self.state_dir = Path(state_dir)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.writer = QdrantWriter(qdrant_url=qdrant_url, embed_endpoint=embed_endpoint,
                                   embed_model=embed_model, timeout=timeout,
                                   embedding_provider=embedding_provider)
        self.reader = QdrantKnowledge(
            qdrant_url=qdrant_url, collection=collection, embed_endpoint=embed_endpoint,
            embed_model=embed_model, rerank_url=rerank_url, vector_mode="single",
            scoped=True, top_k=top_k, timeout=timeout,
            embedding_provider=embedding_provider)
        self.embedding_provider = embedding_provider
        self.publication_orchestrator = publication_orchestrator
        self.publication_factory = publication_factory
        self.governance = governance
        self.observer = observer
        self.allow_legacy = bool(allow_legacy)
        self.parser = DoclingParser(timeout=parse_timeout)
        self.top_k = top_k
        # Phase 5B secure entry point. The legacy ingest(project_id=...) stays
        # available only while the Knowledge Plane is off; it is not an
        # authorization boundary and is refused when the flag is on.
        self.config = config
        self.authorized_roots = tuple(
            Path(p).expanduser().resolve() for p in (authorized_roots or ()))
        self.task_id = str(task_id or "")
        self.limits = limits or IngestionLimits(parse_timeout=parse_timeout)
        self.quarantine_root = (Path(quarantine_dir) if quarantine_dir is not None
                                else self.state_dir / "quarantine")
        if parser_workspace_root is not None:
            self.parser_workspace_root = Path(parser_workspace_root)
        elif config is not None:
            self.parser_workspace_root = Path(config.state_root).parent / "ingest-workspaces"
        else:
            self.parser_workspace_root = None
        self._verifier = None
        self._secure_guard = threading.Lock()
        self._secure_locks: dict[tuple[str, str], threading.Lock] = {}
        self._manifest_guard = threading.Lock()
        self._manifest_locks: dict[str, threading.Lock] = {}

    # -- manifesto (fonte de verdade do ciclo de vida) --------------------
    def _manifest_path(self, project_id: str) -> Path:
        safe = project_id.replace("/", "_")
        return self.state_dir / f"{safe}.json"

    def _load_manifest(self, project_id: str) -> dict:
        p = self._manifest_path(project_id)
        if p.is_file():
            try:
                return json.loads(p.read_text())
            except (json.JSONDecodeError, OSError):
                return {"documents": {}}
        return {"documents": {}}

    def _manifest_lock(self, project_id: str) -> threading.Lock:
        with self._manifest_guard:
            lock = self._manifest_locks.get(project_id)
            if lock is None:
                lock = threading.Lock()
                self._manifest_locks[project_id] = lock
            return lock

    def _save_manifest(self, project_id: str, data: dict) -> None:
        p = self._manifest_path(project_id)
        p.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(p.parent), prefix=".manifest-",
                                   suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, p)
        finally:
            try:
                os.unlink(tmp)
            except FileNotFoundError:
                pass

    def _set_state(self, pid: str, doc_id: str, **fields) -> None:
        # The manifest is a display-only read model. Serialize it per project
        # so concurrent documents cannot lose entries or collide on a temp name.
        with self._manifest_lock(pid):
            man = self._load_manifest(pid)
            entry = man["documents"].get(doc_id, {})
            entry.update(fields)
            man["documents"][doc_id] = entry
            self._save_manifest(pid, man)

    # -- ingestão segura (Phase 5B) ---------------------------------------
    def _secure_verifier(self) -> ProjectBindingVerifier:
        if self.config is None:
            raise BindingError("DocumentStore sem configuração para binding")
        if self._verifier is None:
            roots = self.authorized_roots
            if not roots and self.config is not None:
                roots = tuple(self.config.workspace_roots)
            self._verifier = ProjectBindingVerifier(
                self.config, roots)
        return self._verifier

    def _knowledge_for(self, binding) -> KnowledgeStore:
        if self.config is None:
            raise BindingError("DocumentStore sem configuração para proveniência")
        roots = self.authorized_roots
        if not roots:
            roots = tuple(self.config.workspace_roots)
        store = KnowledgeStore(
            self.config, roots, task_id=self.task_id or binding.task_id)
        store.migrate()
        store.register_binding(binding)
        return store

    def _secure_lock(self, binding, path: Path):
        key = (binding.project_id, str(Path(path).expanduser().absolute()))
        with self._secure_guard:
            lock = self._secure_locks.get(key)
            if lock is None:
                lock = threading.Lock()
                self._secure_locks[key] = lock
            return lock

    def _mirror_secure(self, binding, document_id: str, *, state: str,
                       version: str = "", **fields) -> None:
        """Keep the legacy manifest as a display-only read model."""
        data = {
            "document_id": document_id,
            "project_id": binding.project_id,
            "state": state,
            "publication": "BLOCKED",
        }
        data.update(fields)
        self._set_state(binding.project_id, document_id, **data)
        if version:
            self._set_state(binding.project_id, document_id, version=version)

    @staticmethod
    def _extracted_text(blocks) -> str:
        return "\n\n".join(str(getattr(b, "text", "") or "") for b in blocks)

    @staticmethod
    def _empty_hash() -> str:
        return hashlib.sha256(b"").hexdigest()

    def _secure_failure(self, store, binding, document_id: str, version_id: str,
                        *, state: str, error: str, content_hash: str,
                        extracted_hash: str, extractor: str,
                        extractor_version: str, publication: str = "BLOCKED") -> dict:
        state = "FAILED" if state != "REJECTED" else "REJECTED"
        vid = version_id
        if vid:
            try:
                store.update_version_state(binding, vid, state)
            except Exception:
                pass
        else:
            try:
                ver = store.register_version(
                    binding, document_id=document_id, content_hash=content_hash,
                    extracted_hash=extracted_hash, extractor=extractor,
                    extractor_version=extractor_version, state=state)
                vid = ver["version_id"]
            except Exception:
                pass
        try:
            store.update_document_state(binding, document_id, state)
        except Exception:
            pass
        safe_error = redact_secrets(str(error))[:300]
        self._mirror_secure(binding, document_id, state=state,
                            hash=content_hash, error=safe_error,
                            publication=publication)
        return {"document_id": document_id, "doc_id": document_id,
                "version_id": vid, "state": state,
                "publication": publication, "error": safe_error}

    def recover_secure(self, binding, *, older_than: Optional[float] = None,
                       quarantine_max_age: float = 3600.0) -> list[dict]:
        """Fail closed any interrupted secure runs and remove stale quarantine.

        This never turns an intermediate state into READY. It is deterministic:
        QUARANTINED/PARSING/INDEXING become FAILED and the transition is audited.
        """
        b = self._secure_verifier().verify(binding)
        store = self._knowledge_for(b)
        out = []
        for doc in store.documents_in_states(
                b, ("ADMITTED", "QUARANTINED", "PARSING", "INDEXING"),
                older_than=older_than):
            try:
                # Reconcile the version-first interruption before failing the
                # document, otherwise a CLASSIFIED version would make a later
                # retry return skipped success while the document is FAILED.
                for ver in store.versions_for_document(b, doc["document_id"]):
                    if ver["state"] in ("PARSED", "PARSED_INCOMPLETE",
                                        "CLASSIFIED"):
                        store.update_version_state(
                            b, ver["version_id"], "FAILED")
                row = store.update_document_state(
                    b, doc["document_id"], "FAILED")
                self._mirror_secure(
                    b, doc["document_id"], state=row["state"],
                    source_path=doc["canonical_path"], error="recovery")
                out.append({"document_id": doc["document_id"],
                            "state": row["state"]})
            except Exception as e:
                out.append({"document_id": doc["document_id"],
                            "state": "ERROR", "error": str(e)[:200]})
        cleanup_stale_quarantine(
            self.quarantine_root, max_age=quarantine_max_age)
        cleanup_orphan_admissions(
            self.quarantine_root, max_age=quarantine_max_age)
        return out

    def _make_parser_workspace(self, binding) -> Path:
        root = self.parser_workspace_root
        if root is None:
            raise DocError("sem parser_workspace_root para Docling")
        root = Path(root)
        if root.is_symlink():
            raise DocError("parser workspace root é symlink")
        root.mkdir(parents=True, exist_ok=True)
        os.chmod(root, 0o700)
        project = "".join(c if c.isalnum() or c in "._-" else "_"
                          for c in binding.project_id)[:100] or "project"
        parent = root / project
        if parent.is_symlink():
            raise DocError("parser project workspace é symlink")
        parent.mkdir(parents=True, exist_ok=True)
        os.chmod(parent, 0o700)
        ws = Path(tempfile.mkdtemp(prefix="ingest-", dir=str(parent)))
        os.chmod(ws, 0o700)
        return ws

    @staticmethod
    def _copy_parser_input(admission, workspace: Path) -> Path:
        src_fd = os.open(str(admission.quarantine_path),
                         os.O_RDONLY | os.O_NOFOLLOW)
        try:
            st = os.fstat(src_fd)
            if not stat.S_ISREG(st.st_mode):
                raise DocError("quarentena não é ficheiro regular")
            name = safe_filename(admission.original_name)
            if not Path(name).suffix.lower() and admission.ext:
                name += admission.ext
            dst = workspace / name
            dst_fd = os.open(str(dst),
                             os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                             0o600)
            try:
                while True:
                    chunk = os.read(src_fd, 65536)
                    if not chunk:
                        break
                    os.write(dst_fd, chunk)
                os.fsync(dst_fd)
            finally:
                os.close(dst_fd)
            return dst
        finally:
            os.close(src_fd)

    def ingest_bound(self, path: Path, *, binding, scope: str = Scope.PROJECT,
                     force: bool = False, lease_id: str = "",
                     publish_qdrant: bool = False) -> dict:
        """Admit/parse a bound document and optionally publish it.

        Publication is opt-in (`publish_qdrant=True`), requires an explicitly
        injected `PublicationOrchestrator`, and only this path can produce
        READY. It never accepts a caller-supplied project_id and never creates
        a collection implicitly.
        """
        if binding is None:
            raise BindingError("binding ausente")
        verifier = self._secure_verifier()
        b = verifier.verify(
            binding, required_scope=scope,
            expected_task_id=self.task_id or None)
        with self._secure_lock(b, path):
            admission = None
            parser_workspace = None
            parser_temp_workspace = None
            try:
                admission = admit_to_quarantine(
                    b, path, limits=self.limits,
                    quarantine_root=self.quarantine_root)
                store = self._knowledge_for(b)
                from .knowledge_governance import KnowledgeGovernance, Operation
                governance = self.governance or KnowledgeGovernance(
                    store, observer=self.observer)
                governance.require(b, Operation.CREATE, scope=scope)
                canonical = admission.canonical_path
                source = store.register_source(
                    b, kind="FILE", canonical_uri=f"file://{canonical}",
                    content_hash=admission.content_hash, scope=scope,
                    sensitivity="INTERNAL", source_quality="SECONDARY",
                    metadata={"filename": safe_filename(admission.original_name),
                              "mime_type": admission.mime,
                              "bytes": admission.size, "ext": admission.ext})
                doc = store.register_document(
                    b, source_id=source["source_id"], canonical_path=canonical,
                    scope=scope, state="ADMITTED",
                    verified_identity=(admission.dev, admission.ino))
                document_id = doc["document_id"]
                existing = store.get_version_by_hash(
                    b, document_id, admission.content_hash)
                # A version and its document must agree before an idempotent
                # skip is valid. This catches a crash between version
                # persistence and the final document transition instead of
                # returning a false skipped success.
                consistent = bool(
                    existing is not None
                    and doc["state"] == existing["state"]
                    and doc["current_version_id"] == existing["version_id"])
                retry = bool(existing is not None and (
                    force or existing["state"] == "FAILED" or not consistent))
                retry_version_id = existing["version_id"] if retry else ""
                if existing is not None and not retry:
                    chunks = store.chunks_for_version(b, existing["version_id"])
                    self._mirror_secure(
                        b, document_id, state=existing["state"],
                        hash=admission.content_hash,
                        version=existing["version"],
                        n_chunks=len(chunks),
                        source_path=canonical,
                        filename=safe_filename(admission.original_name),
                        mime_type=admission.mime, scope=scope,
                        skipped=True)
                    return {"document_id": document_id, "doc_id": document_id,
                            "version_id": existing["version_id"],
                            "state": existing["state"], "chunks": len(chunks),
                            "publication": "BLOCKED", "skipped": True,
                            "project_id": b.project_id}

                # A new version starts from ADMITTED even when the document was
                # previously classified/rejected. History is kept in SQLite.
                if doc["state"] != "ADMITTED":
                    store.update_document_state(b, document_id, "ADMITTED")
                store.update_document_state(b, document_id, "QUARANTINED")
                store.update_document_state(b, document_id, "PARSING")
                self._mirror_secure(b, document_id, state="PARSING",
                                    hash=admission.content_hash,
                                    source_path=canonical,
                                    filename=safe_filename(admission.original_name),
                                    mime_type=admission.mime, scope=scope)

                extractor = "docling" if admission.ext not in (
                    ".txt", ".md", ".markdown", ".rst", ".csv") else "text"
                extractor_version = "docling" if extractor == "docling" else "utf8"
                parse_input = Path(admission.quarantine_path)
                parse_kwargs = {}
                if admission.ext in _DOCLING_EXT:
                    parser_workspace = self._make_parser_workspace(b)
                    parse_input = self._copy_parser_input(admission, parser_workspace)
                    parser_temp_workspace = Path(tempfile.mkdtemp(
                        prefix="tmp-", dir=str(parser_workspace.parent)))
                    os.chmod(parser_temp_workspace, 0o700)
                    parse_kwargs = {
                        "lease_id": lease_id,
                        "task_id": self.task_id or b.task_id,
                        "workspace": str(parser_workspace),
                        "temp_root": str(parser_temp_workspace),
                    }
                try:
                    blocks, meta = self.parser.parse(parse_input, **parse_kwargs)
                    measure_blocks(blocks, self.limits)
                except (DocError, ParserLimitError, OSError, ValueError) as e:
                    state = "REJECTED" if isinstance(e, ParserLimitError) else "FAILED"
                    return self._secure_failure(
                        store, b, document_id, retry_version_id, state=state,
                        error=str(e), content_hash=admission.content_hash,
                        extracted_hash=self._empty_hash(), extractor=extractor,
                        extractor_version=extractor_version)

                extracted = self._extracted_text(blocks)
                extracted_hash = hashlib.sha256(extracted.encode()).hexdigest()
                title = safe_label(meta.get("title", Path(admission.original_name).stem))
                filename = safe_filename(admission.original_name)
                safe_meta = {"title": title, "filename": filename}
                report = scan_text(extracted, metadata=safe_meta)
                if report.unsafe:
                    return self._secure_failure(
                        store, b, document_id, retry_version_id, state="REJECTED",
                        error="conteúdo não seguro: " + ",".join(report.reasons),
                        content_hash=admission.content_hash,
                        extracted_hash=extracted_hash, extractor=extractor,
                        extractor_version=extractor_version)
                if meta.get("partial"):
                    try:
                        if retry_version_id:
                            ver = store.update_version_state(
                                b, retry_version_id, "PARSED_INCOMPLETE",
                                extracted_hash=extracted_hash)
                        else:
                            ver = store.register_version(
                                b, document_id=document_id,
                                content_hash=admission.content_hash,
                                extracted_hash=extracted_hash, extractor=extractor,
                                extractor_version=extractor_version,
                                state="PARSED_INCOMPLETE")
                        store.update_document_state(
                            b, document_id, "PARSED_INCOMPLETE",
                            current_version_id=ver["version_id"])
                    except Exception as e:
                        return self._secure_failure(
                            store, b, document_id, retry_version_id, state="FAILED",
                            error=str(e), content_hash=admission.content_hash,
                            extracted_hash=extracted_hash, extractor=extractor,
                            extractor_version=extractor_version)
                    self._mirror_secure(
                        b, document_id, state="PARSED_INCOMPLETE",
                        hash=admission.content_hash, version=ver["version"],
                        source_path=canonical, filename=filename,
                        mime_type=admission.mime, scope=scope,
                        n_blocks=len(blocks), error="partial_extraction")
                    return {"document_id": document_id, "doc_id": document_id,
                            "version_id": ver["version_id"],
                            "state": "PARSED_INCOMPLETE", "chunks": 0,
                            "publication": "BLOCKED",
                            "extracted_hash": extracted_hash,
                            "project_id": b.project_id}

                chunks = chunk_blocks(blocks)
                conn = store._connect()
                try:
                    documents_count = int(conn.execute(
                        "SELECT COUNT(*) FROM documents WHERE project_id=?",
                        (b.project_id,)).fetchone()[0])
                finally:
                    conn.close()
                try:
                    governance.check_ingest_quota(
                        bytes_count=admission.size, chunks=len(chunks),
                        documents=documents_count,
                        project_bytes=sum(int(e.get("bytes", 0) or 0)
                                          for e in self.list(b.project_id)))
                except Exception as e:
                    return self._secure_failure(
                        store, b, document_id, retry_version_id,
                        state="REJECTED", error=str(e),
                        content_hash=admission.content_hash,
                        extracted_hash=extracted_hash, extractor=extractor,
                        extractor_version=extractor_version,
                        publication="BLOCKED")
                if len(chunks) > self.limits.max_chunks:
                    return self._secure_failure(
                        store, b, document_id, retry_version_id, state="REJECTED",
                        error=f"demasiados chunks ({len(chunks)})",
                        content_hash=admission.content_hash,
                        extracted_hash=extracted_hash, extractor=extractor,
                        extractor_version=extractor_version)
                try:
                    if retry_version_id:
                        ver = store.update_version_state(
                            b, retry_version_id, "CLASSIFIED",
                            extracted_hash=extracted_hash)
                    else:
                        ver = store.register_version(
                            b, document_id=document_id,
                            content_hash=admission.content_hash,
                            extracted_hash=extracted_hash, extractor=extractor,
                            extractor_version=extractor_version,
                            state="CLASSIFIED")
                    publication_chunks = []
                    for i, ch in enumerate(chunks):
                        text = redact_secrets(ch.text).strip()
                        if not text:
                            continue
                        store.register_chunk(
                            b, version_id=ver["version_id"], ordinal=i,
                            text_hash=hashlib.sha256(text.encode()).hexdigest(),
                            page=ch.page, section=safe_label(ch.section, max_len=200),
                            tokens_est=max(1, (len(text) + 3) // 4),
                            chunker_version="phase5b-1", state="CANDIDATE")
                        publication_chunks.append({
                            "ordinal": i, "text": text,
                            "content_type": ch.kind})
                    store.update_document_state(
                        b, document_id, "PARSED",
                        current_version_id=ver["version_id"])
                    store.update_document_state(
                        b, document_id, "CLASSIFIED",
                        current_version_id=ver["version_id"])
                except Exception as e:
                    return self._secure_failure(
                        store, b, document_id, retry_version_id, state="FAILED",
                        error=str(e), content_hash=admission.content_hash,
                        extracted_hash=extracted_hash, extractor=extractor,
                        extractor_version=extractor_version)
                self._mirror_secure(
                    b, document_id, state="CLASSIFIED",
                    hash=admission.content_hash, version=ver["version"],
                    source_path=canonical, filename=filename,
                    mime_type=admission.mime, scope=scope,
                    title=title, n_blocks=len(blocks), n_chunks=len(chunks))
                if not publish_qdrant:
                    return {"document_id": document_id, "doc_id": document_id,
                            "version_id": ver["version_id"], "state": "CLASSIFIED",
                            "chunks": len(chunks), "publication": "BLOCKED",
                            "extracted_hash": extracted_hash,
                            "project_id": b.project_id}
                orchestrator = self.publication_orchestrator
                if orchestrator is None and self.publication_factory is not None:
                    orchestrator = self.publication_factory(store)
                if orchestrator is None:
                    raise DocError(
                        "publish_qdrant=True requer um PublicationOrchestrator explícito")
                try:
                    result = orchestrator.publish(
                        b, document_id, ver["version_id"], publication_chunks)
                except Exception as e:
                    safe_error = redact_secrets(str(e))[:300]
                    row = store.get_document(b, document_id)
                    # A pre-begin publication failure can leave the document at
                    # CLASSIFIED. Mark both document and version FAILED so a
                    # retry is a real retry, not an idempotent BLOCKED skip.
                    if row["state"] == "CLASSIFIED":
                        return self._secure_failure(
                            store, b, document_id, ver["version_id"],
                            state="FAILED", error=safe_error,
                            content_hash=admission.content_hash,
                            extracted_hash=extracted_hash,
                            extractor=extractor,
                            extractor_version=extractor_version,
                            publication="FAILED")
                    self._mirror_secure(
                        b, document_id, state=row["state"],
                        hash=admission.content_hash, version=ver["version"],
                        source_path=canonical, filename=filename,
                        mime_type=admission.mime, scope=scope,
                        title=title, n_blocks=len(blocks),
                        n_chunks=len(publication_chunks),
                        publication="FAILED", error=safe_error)
                    return {"document_id": document_id, "doc_id": document_id,
                            "version_id": ver["version_id"], "state": row["state"],
                            "chunks": len(publication_chunks),
                            "publication": "FAILED", "error": safe_error,
                            "extracted_hash": extracted_hash,
                            "project_id": b.project_id}
                if result.state != "READY":
                    raise DocError(
                        f"publicação não concluiu READY: {result.state}")
                row = store.get_document(b, document_id)
                if row["state"] != "READY":
                    raise DocError(
                        f"orchestrator devolveu READY mas o documento está {row['state']}")
                self._mirror_secure(
                    b, document_id, state="READY",
                    hash=admission.content_hash, version=ver["version"],
                    source_path=canonical, filename=filename,
                    mime_type=admission.mime, scope=scope,
                    title=title, n_blocks=len(blocks),
                    n_chunks=len(publication_chunks), publication="READY",
                    publication_run_id=result.run_id,
                    bytes=admission.size, version_id=ver["version_id"])
                return {"document_id": document_id, "doc_id": document_id,
                        "version_id": ver["version_id"], "state": "READY",
                        "chunks": len(publication_chunks),
                        "publication": "READY", "run_id": result.run_id,
                        "extracted_hash": extracted_hash,
                        "project_id": b.project_id}
            finally:
                if parser_temp_workspace is not None:
                    shutil.rmtree(str(parser_temp_workspace), ignore_errors=True)
                if parser_workspace is not None:
                    shutil.rmtree(str(parser_workspace), ignore_errors=True)
                if admission is not None:
                    try:
                        admission.cleanup()
                    except OSError:
                        # The state is already terminal; a leftover private
                        # quarantine file is reported by the recovery helper.
                        pass

    # -- ingestão legacy (não é fronteira de autorização) ------------------
    def ingest(self, path: Path, *, project_id: str, scope: str = Scope.PROJECT,
               force: bool = False) -> dict:
        if not self.allow_legacy:
            raise DocError(
                "ingest(project_id=...) está desativado nas factories de "
                "produção; usa ingest_bound(binding=...)")
        if self.config is not None and getattr(
                self.config, "knowledge_plane_enabled", False):
            raise DocError(
                "ingest(project_id=...) é legacy e está desativado com "
                "AI_KNOWLEDGE_PLANE=1; usa ingest_bound(binding=...)")
        path = path.resolve()
        if not path.is_file():
            raise DocError(f"não é ficheiro: {path}")
        if path.suffix.lower() not in SUPPORTED_EXT:
            raise DocError(f"formato não suportado: {path.suffix}")
        size = path.stat().st_size
        if size > MAX_FILE_BYTES:
            raise DocError(f"documento demasiado grande ({size} bytes > {MAX_FILE_BYTES}); recusado")
        try:
            raw = path.read_bytes()
        except OSError as e:
            raise DocError(f"não consegui ler {path.name}: {e}")
        content_hash = hashlib.sha256(raw).hexdigest()
        doc_id = stable_id("doc", project_id, str(path))
        man = self._load_manifest(project_id)
        prev = man["documents"].get(doc_id)
        # dedup: salta se inalterado E já READY. `force` ignora o dedup (reindex forçado,
        # p.ex. recuperar de perda de chunks no Qdrant sem o manifesto ter mudado).
        if not force and prev and prev.get("hash") == content_hash and prev.get("state") == READY:
            return {"doc_id": doc_id, "state": READY, "skipped": True, "reason": "inalterado"}
        version = content_hash[:12]
        mime = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        base = {"document_id": doc_id, "project_id": project_id, "source_path": str(path),
                "filename": path.name, "mime_type": mime, "hash": content_hash,
                "version": version, "scope": scope, "modified_at": path.stat().st_mtime,
                "created_at": (prev or {}).get("created_at", time.time())}
        # A4: a versão activa é a que acaba de entrar. NÃO se apagam chunks
        # antigos aqui (antes do parse): o doc_id deriva do path, não do
        # manifesto, por isso a limpeza da versão anterior faz-se DEPOIS do
        # upsert com sucesso, guardando só os pontos novos (`keep`). Assim a
        # perda do manifesto — `prev` None mas chunks v1 ainda no Qdrant — não
        # deixa ghosts: v2 entra e todos os pontos do mesmo doc_id que não
        # sejam v2 desaparecem, com ou sem manifesto.
        self._set_state(project_id, doc_id, **base, state=PARSING, n_chunks=0)
        try:
            blocks, meta = self.parser.parse(path)
        except DocParseError as e:
            self._set_state(project_id, doc_id, state=FAILED, error=str(e)[:200])
            raise
        # title/section vêm do CONTEÚDO do documento (docling) -> podem conter segredos
        # e são redigidos como o texto. filename é escolha local do utilizador, mas
        # também se redige por precaução (é campo de proveniência exibido).
        title = redact_secrets(meta.get("title", path.stem))
        filename = redact_secrets(path.name)
        chunks = chunk_blocks(blocks)
        self._set_state(project_id, doc_id, state=PARSED, title=title, n_blocks=len(blocks))
        # INDEXING: embed + upsert. Falha -> apaga o que entrou e marca FAILED (atómico).
        self._set_state(project_id, doc_id, state=INDEXING)
        points = []
        try:
            for i, ch in enumerate(chunks):
                text = redact_secrets(ch.text).strip()   # documentos: REDIGE segredos
                if not text:
                    continue
                vec = self.writer.embed(text)
                points.append({"id": stable_id(doc_id, version, str(i)), "vector": vec,
                               "payload": {"text": text, "document_id": doc_id, "project_id": project_id,
                                           "source_path": str(path), "filename": filename,
                                           "mime_type": mime, "title": title, "page": ch.page,
                                           "section": redact_secrets(ch.section), "chunk_id": f"{version}:{i}",
                                           "hash": content_hash, "scope": scope, "version": version,
                                           "content_type": ch.kind, "trust": "DOCUMENT",
                                           "created_at": base["created_at"], "modified_at": base["modified_at"]}})
            self.writer.ensure_collection(self.collection)
            self.writer.upsert(self.collection, points)
            self._verify_legacy_published(project_id, doc_id, version,
                                          content_hash, points)
            # A4: limpeza da versão anterior DEPOIS do upsert, guardando os
            # pontos novos. Faz parte do mesmo try: se falhar, a task cai no
            # caminho de falha (apaga TUDO do doc e marca FAILED) em vez de
            # ficar READY com v1 e v2 juntas. Sem points (documento só de texto
            # vazio) não há o que guardar e apagam-se todos os chunks do doc.
            self._delete_chunks(project_id, doc_id, keep=[p["id"] for p in points])
        except (KnowledgeUnavailable, KeyError, OSError, DocError) as e:
            self._delete_chunks(project_id, doc_id)       # sem chunks parciais
            self._set_state(project_id, doc_id, state=FAILED, error=str(e)[:200])
            raise DocError(f"indexação falhou (estado FAILED, sem chunks parciais): {e}")
        self._set_state(project_id, doc_id, state=READY, n_chunks=len(points))
        return {"doc_id": doc_id, "state": READY, "chunks": len(points), "title": title}

    def _verify_legacy_published(self, project_id: str, doc_id: str,
                                 version: str, content_hash: str,
                                 points: list[dict]) -> None:
        """Minimal post-upsert proof for the legacy path.

        Phase 5B.5 will add the full versioned publication protocol. Until
        then, legacy cannot write READY on the strength of an upsert alone:
        the exact count, IDs and critical payload fields must be observed.
        """
        if len(points) > 10_000:
            raise DocError("demasiados pontos para verificação legacy")
        flt = {"must": [
            {"key": "document_id", "match": {"value": doc_id}},
            {"key": "project_id", "match": {"value": project_id}},
            {"key": "version", "match": {"value": version}},
            {"key": "hash", "match": {"value": content_hash}},
        ]}
        count = self.writer.count(self.collection, flt)
        if count != len(points):
            raise DocError(
                f"verificação pós-upsert: esperados {len(points)} pontos, "
                f"encontrados {count}")
        if not points:
            return
        scrolled = self.writer.scroll(self.collection, flt,
                                      limit=max(1, len(points) + 1))
        got = {str(p.get("id")): p for p in scrolled}
        expected = {str(p["id"]) for p in points}
        if set(got) != expected:
            raise DocError("verificação pós-upsert: conjunto de IDs divergente")
        for pid, point in got.items():
            payload = point.get("payload") or {}
            if (str(payload.get("document_id")) != doc_id
                    or str(payload.get("project_id")) != project_id
                    or str(payload.get("version")) != version
                    or str(payload.get("hash")) != content_hash):
                raise DocError(f"verificação pós-upsert: payload divergente em {pid}")

    def _delete_chunks(self, project_id: str, doc_id: str,
                       keep: Optional[list] = None) -> None:
        """Apaga os chunks do doc. Com `keep`, apaga só os que NÃO estão nessa
        lista de ids: é como se troca a versão activa sem janela de ghosts —
        a nova já está no Qdrant, a antiga sai. `_delete_chunks` sem `keep`
        (caminho de falha) apaga tudo do doc.

        `keep` FORNECIDO (mesmo vazio: documento que parseou a 0 chunks) marca
        o caminho pós-upsert e a falha de indisponibilidade PROPAGA: deixar a
        v1 para trás por o Qdrant ter piscado é exactamente o ghost que A4
        combate, por isso o chamador tem de a tratar como falha da ingestão.
        `keep=None` (limpeza defensiva pós-falha) engole, como antes."""
        flt = {"must": [
            {"key": "document_id", "match": {"value": doc_id}},
            {"key": "project_id", "match": {"value": project_id}}]}
        if keep:
            flt["must_not"] = [{"has_id": list(keep)}]
        try:
            self.writer.delete_by_filter(self.collection, flt)
        except KnowledgeUnavailable:
            if keep is not None:
                raise

    # -- gestão ------------------------------------------------------------
    def list(self, project_id: str) -> list[dict]:
        return sorted(self._load_manifest(project_id)["documents"].values(),
                      key=lambda e: e.get("created_at", 0), reverse=True)

    def inspect(self, doc_id: str, project_id: str) -> Optional[dict]:
        return self._load_manifest(project_id)["documents"].get(doc_id)

    def remove(self, doc_id: str, project_id: str) -> bool:
        man = self._load_manifest(project_id)
        if doc_id not in man["documents"]:
            return False
        self._delete_chunks(project_id, doc_id)           # elimina chunks -> sem ghosts
        del man["documents"][doc_id]
        self._save_manifest(project_id, man)
        return True

    def reindex(self, project_id: str) -> list[dict]:
        results = []
        for entry in list(self.list(project_id)):
            p = Path(entry["source_path"])
            if p.is_file():
                try:
                    results.append(self.ingest(p, project_id=project_id,
                                               scope=entry.get("scope", Scope.PROJECT), force=True))
                except DocError as e:
                    results.append({"doc_id": entry["document_id"], "state": FAILED, "error": str(e)[:120]})
        return results

    def status(self, project_id: str) -> dict:
        counts: dict[str, int] = {}
        for e in self.list(project_id):
            counts[e.get("state", "?")] = counts.get(e.get("state", "?"), 0) + 1
        return {"project_id": project_id, "documents": len(self.list(project_id)), "by_state": counts}

    def _search_candidates(self, query: str, *, project_id: str,
                           top_k: Optional[int] = None) -> list[Chunk]:
        return self._so_versao_activa(project_id, self.reader.search(
            query, project_id=project_id,
            scopes=(Scope.GLOBAL, Scope.PROJECT, Scope.PRIVATE),
            top_k=top_k or self.top_k))

    def search(self, query: str, *, project_id: str,
               top_k: Optional[int] = None) -> list[Chunk]:
        if (self.config is not None
                and getattr(self.config, "knowledge_plane_enabled", False)):
            raise DocError("search(project_id=...) requer search_bound(binding=...)")
        return self._search_candidates(query, project_id=project_id, top_k=top_k)

    def search_bound(self, query: str, *, binding, top_k: Optional[int] = None) -> list[Chunk]:
        """Authorized retrieval path. Direct project_id search remains internal."""
        from .knowledge_governance import KnowledgeGovernance
        b = self._secure_verifier().verify(binding)
        chunks = self._search_candidates(query, project_id=b.project_id, top_k=top_k)
        gov = self.governance or KnowledgeGovernance(
            self._knowledge_for(b), observer=self.observer)
        gov.check_retrieval(candidates=len(chunks),
                            context_chars=sum(len(getattr(c, "text", "")) for c in chunks))
        return gov.filter_chunks(
            b, chunks, max_results=(top_k or self.top_k))

    def recall_bound(self, query: str, *, binding, top_k: Optional[int] = None) -> list[Chunk]:
        return self.search_bound(query, binding=binding, top_k=top_k)

    def _so_versao_activa(self, project_id: str, chunks: list[Chunk]) -> list[Chunk]:
        """Audit 2026-09-28: o caminho de LEITURA respeita a mesma identidade e
        versão que o de escrita. A limpeza de A4 é pós-upsert e engole a
        indisponibilidade do Qdrant no caminho defensivo (`remove`, falha de
        ingestão), por isso podem sobrar chunks de uma versão que já não é a
        activa, ou de um documento já removido do manifesto: nenhum deles pode
        voltar como resultado. Não muda nada no esquema nem no que se escreve.

        Só se julga o que ESTE manifesto conhece: um chunk de outro projeto
        (GLOBAL partilhado) passa intacto — aqui não há informação sobre ele."""
        docs = self._load_manifest(project_id)["documents"]
        out = []
        for c in chunks:
            entrada = docs.get(c.doc_id)
            if entrada is None:
                if c.project_id and c.project_id == project_id:
                    continue                       # doc removido do manifesto: ghost
                out.append(c)                      # doc de outro projeto: não se julga
                continue
            if entrada.get("state") != READY:
                continue                           # PARSING/INDEXING/FAILED não se lê
            current_version_id = entrada.get("version_id")
            if current_version_id:
                if c.version_id and c.version_id != current_version_id:
                    continue                       # versão antiga sobrevivente
                if not c.version_id and c.content_hash:
                    # Legacy payloads have no version_id; compare the content
                    # hash prefix recorded in the display manifest.
                    if c.content_hash[:12] != entrada.get("version"):
                        continue
                if not c.version_id and not c.content_hash:
                    continue
            else:
                # Historical manifests have no version_id. Prefer the content
                # hash recorded in the Qdrant payload; only old payloads
                # without a hash fall back to the legacy chunk_id convention.
                if c.content_hash:
                    if c.content_hash[:12] != entrada.get("version"):
                        continue
                else:
                    versao = c.chunk_id.split(":")[0] if c.chunk_id else ""
                    if versao and versao != entrada.get("version"):
                        continue
            out.append(c)
        return out

    def recall(self, query: str, *, project_id: str, top_k: Optional[int] = None) -> list[Chunk]:
        return self.search(query, project_id=project_id, top_k=top_k)

    def health(self) -> dict:
        return self.reader.health()


def build_document_store(config, *, publication_enabled: bool = False,
                         publication_factory=None, governance=None,
                         observer=None) -> Optional["DocumentStore"]:
    if not getattr(config, "documents_enabled", True):
        return None
    from .embeddings import build_ollama_embedding_provider
    if publication_enabled and publication_factory is None:
        publication_factory = lambda store: build_publication_orchestrator(
            config, store)
    limits = IngestionLimits(parse_timeout=config.doc_parse_timeout)
    return DocumentStore(
        qdrant_url=config.qdrant_url, embed_endpoint=config.embed_endpoint,
        embed_model=config.embed_model, state_dir=config.documents_dir,
        collection=config.documents_collection, rerank_url=config.rerank_url,
        top_k=config.documents_top_k, timeout=config.rag_timeout,
        parse_timeout=config.doc_parse_timeout, config=config,
        authorized_roots=config.workspace_roots, limits=limits,
        quarantine_dir=config.documents_dir / "quarantine",
        embedding_provider=build_ollama_embedding_provider(config),
        publication_factory=publication_factory,
        governance=governance,
        observer=observer,
        allow_legacy=False)


def build_publication_orchestrator(config, store, *, collection=None,
                                   client=None, embedding_provider=None):
    """Compose the publication boundary without creating a collection.

    This is the explicit production wiring helper; callers must still request
    publication per ingestion and the collection must already exist.
    """
    from .embeddings import build_ollama_embedding_provider
    from .publication import PublicationOrchestrator
    from .qdrant_documents import QdrantDocuments
    if embedding_provider is None:
        embedding_provider = build_ollama_embedding_provider(config)
    if client is None:
        client = QdrantDocuments(config.qdrant_url, timeout=config.rag_timeout)
    return PublicationOrchestrator(
        store, client, embedding_provider=embedding_provider,
        collection=collection or config.documents_collection)
