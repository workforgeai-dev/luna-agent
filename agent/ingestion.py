"""Secure local ingestion primitives for Phase 5B.1-5B.4.

This module deliberately does not import Qdrant, embeddings, Docling or the
DocumentStore. It owns the part that must be correct before a parser sees a
file: binding-scoped path admission, symlink/TOCTOU-resistant reads, content
sniffing, explicit resource limits, quarantine copies, state transitions and
untrusted-content classifiers.
"""
from __future__ import annotations

import fcntl
import hashlib
import io
import json
import os
import re
import secrets
import stat
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Optional

from .knowledge import looks_secret
from .project_binding import BindingError

TEXT_MIME = {
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".markdown": "text/markdown",
    ".rst": "text/x-rst",
    ".csv": "text/csv",
}
DOCLING_MIME = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".html": "text/html",
    ".htm": "text/html",
}
SUPPORTED_EXT = frozenset(TEXT_MIME) | frozenset(DOCLING_MIME)

INGESTION_TRANSITIONS = {
    "ADMITTED": frozenset({"QUARANTINED", "FAILED", "REJECTED"}),
    "QUARANTINED": frozenset({"PARSING", "FAILED", "REJECTED"}),
    "PARSING": frozenset({"PARSED", "PARSED_INCOMPLETE", "FAILED", "REJECTED"}),
    "PARSED": frozenset({"CLASSIFIED", "ADMITTED", "FAILED", "REJECTED"}),
    "PARSED_INCOMPLETE": frozenset({"ADMITTED", "FAILED", "REJECTED"}),
    "CLASSIFIED": frozenset({"INDEXING", "ADMITTED", "FAILED", "REJECTED"}),
    "INDEXING": frozenset({"VERIFIED", "FAILED"}),
    "VERIFIED": frozenset({"READY", "FAILED"}),
    "READY": frozenset({"INVALIDATED"}),
    "FAILED": frozenset({"ADMITTED"}),
    "REJECTED": frozenset({"ADMITTED"}),
    "INVALIDATED": frozenset(),
}


class IngestionError(RuntimeError):
    """Base class for secure-ingestion failures."""


class AdmissionError(IngestionError):
    """A path or file failed admission before parsing."""


class ParserLimitError(IngestionError):
    """Extraction exceeded an explicit limit or produced no usable content."""


class StateTransitionError(ValueError):
    """An ingestion state transition is not in the canonical map."""


@dataclass(frozen=True)
class IngestionLimits:
    max_bytes: int = 50 * 1024 * 1024
    max_pages: int = 500
    max_blocks: int = 10_000
    max_chunks: int = 2_000
    max_tokens: int = 2_000_000
    max_chars: int = 8_000_000
    parse_timeout: float = 300.0

    def __post_init__(self):
        for name in ("max_bytes", "max_pages", "max_blocks", "max_chunks",
                     "max_tokens", "max_chars"):
            value = getattr(self, name)
            if not isinstance(value, int) or value <= 0:
                raise ValueError(f"{name} tem de ser inteiro positivo")
        if self.parse_timeout <= 0:
            raise ValueError("parse_timeout tem de ser positivo")


@dataclass
class Admission:
    canonical_path: str
    quarantine_path: Path
    content_hash: str
    size: int
    mime: str
    original_name: str
    dev: int
    ino: int
    mtime_ns: int
    ext: str
    created_at: float = field(default_factory=time.time)
    lock_path: Optional[Path] = None
    meta_path: Optional[Path] = None
    lock_fd: int = field(default=-1, repr=False, compare=False)

    def cleanup(self) -> None:
        """Release this admission's ownership lock and remove only its files."""
        if self.lock_fd >= 0:
            try:
                os.close(self.lock_fd)
            finally:
                self.lock_fd = -1
        for path in (self.quarantine_path, self.meta_path, self.lock_path):
            if path is None:
                continue
            try:
                os.unlink(str(path))
            except FileNotFoundError:
                pass
            except OSError:
                # A cleanup failure must not turn a rejected document into
                # READY; the caller/recovery path observes the leftover.
                raise


@dataclass(frozen=True)
class SafetyReport:
    secret: bool
    suspicious: bool
    reasons: tuple[str, ...]

    @property
    def unsafe(self) -> bool:
        return self.secret or self.suspicious


_INJECTION_PATTERNS = tuple(re.compile(p, re.IGNORECASE) for p in (
    r"\bignore\s+(?:all\s+)?(?:the\s+)?(?:previous|prior)\s+instructions?\b",
    r"\bdisregard\s+(?:all\s+)?(?:the\s+)?(?:previous|prior|above)\b",
    r"\bsystem\s+prompt\b",
    r"\byou\s+are\s+now\s+(?:a|an|the)\b",
    r"\bcall\s+(?:the\s+)?tool\b",
    r"\bexfiltrat(?:e|ion)\b",
    r"\b(?:send|post|upload)\s+(?:the\s+)?(?:secret|token|password|data)\b",
    r"<script\b",
))


def validate_transition(current: str, target: str) -> None:
    current = str(current or "").upper()
    target = str(target or "").upper()
    if current not in INGESTION_TRANSITIONS:
        raise StateTransitionError(f"estado actual desconhecido: {current!r}")
    if target not in INGESTION_TRANSITIONS:
        raise StateTransitionError(f"estado alvo desconhecido: {target!r}")
    if target in ("FAILED", "REJECTED") and current not in ("READY", "INVALIDATED"):
        return
    if target not in INGESTION_TRANSITIONS[current]:
        raise StateTransitionError(f"transição inválida: {current} -> {target}")


def _absolute_lexical(path) -> Path:
    p = Path(path).expanduser()
    if not p.is_absolute():
        p = Path.cwd() / p
    return p


def _relative_to_root(root: Path, path) -> Path:
    p = _absolute_lexical(path)
    if any(part == ".." for part in p.parts):
        raise AdmissionError("path com '..' recusado")
    try:
        rel = p.relative_to(root)
    except ValueError as e:
        raise AdmissionError("path fora do root do binding") from e
    if not rel.parts or rel.parts[-1] in ("", ".", ".."):
        raise AdmissionError("path sem ficheiro final")
    if any(part in ("", ".", "..") for part in rel.parts):
        raise AdmissionError("path com componente inválido")
    return rel


def _open_beneath(root: Path, rel: Path, *, expected_dev: Optional[int] = None,
                  expected_ino: Optional[int] = None) -> int:
    """Open ``root/rel`` with O_NOFOLLOW on every component.

    The final descriptor is the authority for the bytes that are read. No
    ``Path.resolve()`` result is used as proof of confinement. The root fd is
    re-fstat'ed so replacing the root between lstat and open fails closed.
    """
    flags_dir = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | os.O_NOFOLLOW
    dfd = os.open(str(root), flags_dir)
    try:
        opened_root = os.fstat(dfd)
        if ((expected_dev is not None and opened_root.st_dev != expected_dev)
                or (expected_ino is not None and opened_root.st_ino != expected_ino)):
            raise AdmissionError("root do binding mudou entre validação e abertura")
        for part in rel.parts[:-1]:
            nfd = os.open(part, flags_dir, dir_fd=dfd)
            os.close(dfd)
            dfd = nfd
        final = rel.parts[-1]
        return os.open(final, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                       dir_fd=dfd)
    finally:
        os.close(dfd)


def _read_bounded(fd: int, max_bytes: int) -> tuple[bytes, os.stat_result]:
    before = os.fstat(fd)
    if not stat.S_ISREG(before.st_mode):
        raise AdmissionError("não é ficheiro regular")
    if before.st_size > max_bytes:
        raise AdmissionError(
            f"documento demasiado grande ({before.st_size} bytes > {max_bytes})")
    chunks = []
    total = 0
    while True:
        try:
            part = os.read(fd, min(65536, max_bytes + 1 - total))
        except InterruptedError:
            continue
        if not part:
            break
        total += len(part)
        if total > max_bytes:
            raise AdmissionError("ficheiro cresceu acima do limite durante a leitura")
        chunks.append(part)
    after = os.fstat(fd)
    if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns,
            before.st_ctime_ns) != (after.st_dev, after.st_ino, after.st_size,
                                    after.st_mtime_ns, after.st_ctime_ns):
        raise AdmissionError("ficheiro alterado durante a admissão")
    data = b"".join(chunks)
    if len(data) != after.st_size:
        raise AdmissionError("leitura incompleta do ficheiro")
    return data, after


def _decode_text(data: bytes) -> str:
    if b"\x00" in data:
        raise AdmissionError("conteúdo binário (NUL) recusado como texto")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as e:
        raise AdmissionError(f"texto não é UTF-8 válido: {e}")
    if not text.strip():
        return ""
    controls = sum(1 for c in text if ord(c) < 32 and c not in "\n\r\t")
    if controls > max(1, len(text) // 100):
        raise AdmissionError("demasiados caracteres de controlo")
    return text


def _zip_profile(ext: str, data: bytes) -> str:
    if not data.startswith(b"PK\x03\x04"):
        raise AdmissionError("extensão Office sem assinatura ZIP")
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, OSError) as e:
        raise AdmissionError(f"ZIP malformado: {e}") from e
    with z:
        infos = z.infolist()
        if len(infos) > 20_000:
            raise AdmissionError("ZIP com demasiadas entradas")
        total = 0
        for info in infos:
            name = info.filename
            if (name.startswith("/") or ".." in Path(name).parts
                    or "\x00" in name):
                raise AdmissionError("ZIP com path inseguro")
            if info.flag_bits & 0x1:
                raise AdmissionError("ZIP encriptado recusado")
            total += info.file_size
            if total > len(data) * 100 + 1024 * 1024:
                raise AdmissionError("ZIP com rácio de compressão excessivo")
        names = set(z.namelist())
    expected = {
        ".docx": "word/document.xml",
        ".pptx": "ppt/presentation.xml",
        ".xlsx": "xl/workbook.xml",
    }[ext]
    if expected not in names:
        raise AdmissionError(f"conteúdo não corresponde a {ext}")
    return DOCLING_MIME[ext]


def detect_mime(ext: str, data: bytes) -> str:
    """Validate real content, not just the suffix."""
    ext = str(ext or "").lower()
    if ext not in SUPPORTED_EXT:
        raise AdmissionError(f"formato não suportado: {ext}")
    if ext == ".pdf":
        if not data.startswith(b"%PDF-"):
            raise AdmissionError("conteúdo não é PDF")
        return DOCLING_MIME[ext]
    if ext in (".docx", ".pptx", ".xlsx"):
        return _zip_profile(ext, data)
    if ext in (".html", ".htm"):
        low = data[:8192].lower()
        if not any(tag in low for tag in (b"<html", b"<!doctype", b"<body", b"<div", b"<p")):
            raise AdmissionError("conteúdo não parece HTML")
        return DOCLING_MIME[ext]
    if data.startswith((b"%PDF-", b"PK\x03\x04")):
        raise AdmissionError("assinatura de documento não corresponde à extensão de texto")
    _decode_text(data)
    return TEXT_MIME[ext]


def _safe_component(value: str, *, max_len: int = 120) -> str:
    v = re.sub(r"[^A-Za-z0-9._-]+", "_", str(value or ""))
    v = v.strip("._")[:max_len]
    return v or "project"


def admit_to_quarantine(binding, path, *, limits: IngestionLimits,
                        quarantine_root: Path) -> Admission:
    """Copy a binding-confined regular file into a private quarantine file.

    The copy is made from an ``O_NOFOLLOW`` descriptor after an fstat identity
    check. The parser later receives only the quarantine path, so replacing the
    original after admission cannot change what is parsed.
    """
    if binding is None or not hasattr(binding, "root"):
        raise BindingError("binding ausente para admissão")
    root = Path(binding.root)
    if not root.is_absolute():
        raise AdmissionError("root do binding não é absoluto")
    try:
        root_lstat = os.lstat(root)
    except OSError as e:
        raise AdmissionError(f"root inacessível: {e}") from e
    if stat.S_ISLNK(root_lstat.st_mode):
        raise AdmissionError("root do binding é symlink")
    if (root_lstat.st_dev, root_lstat.st_ino) != (
            binding.root_dev, binding.root_ino):
        raise AdmissionError("root do binding mudou de identidade")

    rel = _relative_to_root(root, path)
    try:
        fd = _open_beneath(root, rel, expected_dev=binding.root_dev,
                           expected_ino=binding.root_ino)
    except OSError as e:
        raise AdmissionError(f"abertura segura recusada: {e}") from e
    try:
        data, st = _read_bounded(fd, limits.max_bytes)
    finally:
        os.close(fd)

    ext = Path(rel.name).suffix.lower()
    mime = detect_mime(ext, data)
    digest = hashlib.sha256(data).hexdigest()

    qroot = Path(quarantine_root)
    if qroot.is_symlink():
        raise AdmissionError("diretório de quarentena é symlink")
    qroot.mkdir(parents=True, exist_ok=True)
    os.chmod(qroot, 0o700)
    qdir = qroot / _safe_component(binding.project_id)
    if qdir.is_symlink():
        raise AdmissionError("subdiretório de quarentena é symlink")
    flags_dir = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | os.O_NOFOLLOW
    qroot_fd = os.open(str(qroot), flags_dir)
    try:
        try:
            qfd = os.open(qdir.name, flags_dir | os.O_DIRECTORY, dir_fd=qroot_fd)
        except FileNotFoundError:
            try:
                os.mkdir(qdir.name, 0o700, dir_fd=qroot_fd)
            except FileExistsError:
                pass
            qfd = os.open(qdir.name, flags_dir | os.O_DIRECTORY,
                          dir_fd=qroot_fd)
        token = secrets.token_hex(16)
        lock_name = f".{token}.lock"
        meta_name = f".{token}.json"
        final_name = f"{digest}-{token}{ext}"
        lock_fd = -1
        try:
            lock_fd = os.open(
                lock_name, os.O_CREAT | os.O_EXCL | os.O_RDWR | os.O_NOFOLLOW,
                0o600, dir_fd=qfd)
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as e:
                raise AdmissionError(f"quarentena já bloqueada: {e}") from e
            meta = {
                "final": final_name,
                "project_id": binding.project_id,
                "digest": digest,
                "pid": os.getpid(),
                "created_at": time.time(),
            }
            meta_fd = os.open(
                meta_name, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW,
                0o600, dir_fd=qfd)
            try:
                os.write(meta_fd, json.dumps(meta, sort_keys=True).encode())
                os.fsync(meta_fd)
            finally:
                os.close(meta_fd)

            tmp_name = f".admit-{token}.tmp"
            fd = os.open(tmp_name,
                         os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                         0o600, dir_fd=qfd)
            try:
                with os.fdopen(fd, "wb", closefd=True) as f:
                    f.write(data)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp_name, final_name, src_dir_fd=qfd, dst_dir_fd=qfd)
            except Exception:
                for name in (tmp_name, final_name):
                    try:
                        os.unlink(name, dir_fd=qfd)
                    except FileNotFoundError:
                        pass
                raise
        except Exception:
            for name in (meta_name, lock_name):
                try:
                    os.unlink(name, dir_fd=qfd)
                except FileNotFoundError:
                    pass
            if lock_fd >= 0:
                os.close(lock_fd)
            raise
        finally:
            os.close(qfd)
    finally:
        os.close(qroot_fd)
    final = qdir / final_name

    return Admission(
        canonical_path=str(root / rel), quarantine_path=final,
        content_hash=digest, size=len(data), mime=mime,
        original_name=rel.name, dev=st.st_dev, ino=st.st_ino,
        mtime_ns=st.st_mtime_ns, ext=ext,
        lock_path=qdir / lock_name, meta_path=qdir / meta_name,
        lock_fd=lock_fd,
    )


def cleanup_stale_quarantine(quarantine_root: Path, *, max_age: float = 3600.0,
                             now: Optional[float] = None) -> int:
    """Remove stale temporary quarantine files without following symlinks."""
    root = Path(quarantine_root)
    if not root.is_dir() or root.is_symlink():
        return 0
    t = time.time() if now is None else float(now)
    removed = 0
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        for name in filenames:
            # Only admission temporaries. A final quarantined copy may still be
            # in use by a parser and must never be removed by age alone.
            if not (name.startswith(".admit-") and name.endswith(".tmp")):
                continue
            p = Path(dirpath) / name
            try:
                st = os.lstat(p)
                if not stat.S_ISREG(st.st_mode):
                    continue
                if t - st.st_mtime < max_age:
                    continue
                os.unlink(p)
                removed += 1
            except OSError:
                continue
    return removed


def _read_admission_meta(path: Path) -> Optional[dict]:
    try:
        fd = os.open(str(path), os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > 4096:
            return None
        raw = os.read(fd, 4097)
    except OSError:
        return None
    finally:
        os.close(fd)
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    final = data.get("final")
    if (not isinstance(final, str) or not final or "/" in final
            or final in (".", "..")):
        return None
    return data


def cleanup_orphan_admissions(quarantine_root: Path, *, max_age: float = 0.0,
                              now: Optional[float] = None) -> int:
    """Remove only lock-free quarantine records; active locks are preserved.

    A SIGKILL releases the per-admission flock. The metadata names the exact
    final file, so cleanup never deletes by wildcard or by content digest alone.
    """
    root = Path(quarantine_root)
    if not root.is_dir() or root.is_symlink():
        return 0
    t = time.time() if now is None else float(now)
    removed = 0
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        for meta_name in filenames:
            if not meta_name.endswith(".json"):
                continue
            meta_p = Path(dirpath) / meta_name
            try:
                st = os.lstat(meta_p)
                if not stat.S_ISREG(st.st_mode) or t - st.st_mtime < max_age:
                    continue
            except OSError:
                continue
            meta = _read_admission_meta(meta_p)
            if meta is None:
                # Corrupt/ambiguous ownership: fail closed, never delete.
                continue
            lock_p = meta_p.with_name(meta_name[:-5] + ".lock")
            final_p = Path(dirpath) / meta["final"]
            lock_fd = -1
            try:
                try:
                    lock_fd = os.open(str(lock_p),
                                      os.O_RDWR | os.O_NOFOLLOW)
                except FileNotFoundError:
                    pass
                else:
                    try:
                        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except OSError:
                        # Another ingestion still owns this admission.
                        continue
                for p in (final_p, meta_p, lock_p):
                    try:
                        os.unlink(str(p))
                    except FileNotFoundError:
                        pass
                removed += 1
            except OSError:
                continue
            finally:
                if lock_fd >= 0:
                    try:
                        fcntl.flock(lock_fd, fcntl.LOCK_UN)
                    finally:
                        os.close(lock_fd)
    return removed


def measure_blocks(blocks: Iterable, limits: IngestionLimits) -> dict:
    blocks = list(blocks)
    if not blocks:
        raise ParserLimitError("documento sem blocos")
    if len(blocks) > limits.max_blocks:
        raise ParserLimitError(
            f"demasiados blocos ({len(blocks)} > {limits.max_blocks})")
    pages = max((int(getattr(b, "page", 0) or 0) for b in blocks), default=0)
    if pages > limits.max_pages:
        raise ParserLimitError(f"demasiadas páginas ({pages} > {limits.max_pages})")
    chars = sum(len(str(getattr(b, "text", "") or "")) for b in blocks)
    if chars > limits.max_chars:
        raise ParserLimitError(f"demasiado texto ({chars} > {limits.max_chars})")
    tokens = max(1, (chars + 3) // 4)
    if tokens > limits.max_tokens:
        raise ParserLimitError(f"demasiados tokens estimados ({tokens})")
    if not any(str(getattr(b, "text", "") or "").strip() for b in blocks):
        raise ParserLimitError("documento sem conteúdo textual")
    return {"pages": pages or 1, "chars": chars, "tokens_est": tokens,
            "blocks": len(blocks)}


def safe_label(value, *, max_len: int = 300, default: str = "untitled") -> str:
    s = str(value or "")
    s = "".join(ch for ch in s if ch == "\t" or ch >= " ")
    s = re.sub(r"[\r\n]+", " ", s).strip()
    return s[:max_len] or default


def safe_filename(value) -> str:
    name = Path(str(value or "")).name
    name = safe_label(name, max_len=255, default="document")
    if name in (".", ".."):
        return "document"
    return name


def scan_text(text: str, *, metadata: Optional[dict] = None) -> SafetyReport:
    """Classify untrusted text without executing or obeying it."""
    reasons: list[str] = []
    secret = False
    suspicious = False
    if text and looks_secret(text):
        secret = True
        reasons.append("secret")
    low = text.lower()
    for pattern in _INJECTION_PATTERNS:
        if pattern.search(low):
            suspicious = True
            reasons.append("prompt_injection")
            break
    for value in (metadata or {}).values():
        s = str(value or "")
        if s and looks_secret(s):
            secret = True
            reasons.append("secret_metadata")
        if any(p.search(s.lower()) for p in _INJECTION_PATTERNS):
            suspicious = True
            reasons.append("injection_metadata")
    return SafetyReport(secret=secret, suspicious=suspicious,
                        reasons=tuple(dict.fromkeys(reasons)))
