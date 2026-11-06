"""Fase 5A — identidade autoritativa de projeto (ProjectBinding).

Um `ProjectBinding` liga `project_id`, path canónico, owner e scopes, e é
autenticado por MAC com uma chave que vive fora dos dados (state root). `.ai-project`,
`--project` e payloads do caller são sugestões; o verificador recalcula a
identidade a partir do path canónico e verifica o MAC. Nenhum caminho deste
módulo é chamado pelo runtime/retrieval enquanto a flag `AI_KNOWLEDGE_PLANE`
estiver desligada (default).
"""
from __future__ import annotations

import fcntl
import hashlib
import hmac
import json
import os
import re
import secrets
import stat
import tempfile
import time
import uuid
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Iterable, Optional

from .workspace_guard import validate_workspace

KEY_LEN = 32
MAX_TTL_SECONDS = 7 * 24 * 3600
DEFAULT_TTL_SECONDS = 24 * 3600
SCOPES = ("GLOBAL", "PROJECT", "PRIVATE")


class BindingError(RuntimeError):
    """Binding ausente, adulterado, expirado ou sem correspondência autorizada."""


class KnowledgePlaneDisabled(BindingError):
    """A flag AI_KNOWLEDGE_PLANE não está ligada."""


@dataclass(frozen=True)
class ProjectBinding:
    binding_id: str
    project_id: str
    root: str
    root_dev: int
    root_ino: int
    owner: str
    scopes: tuple[str, ...]
    task_id: str
    generation: int
    key_id: str
    issued_at: float
    expires_at: float
    provenance: str
    version: int
    mac: str = field(compare=False)

    def _content(self) -> dict:
        return {
            "binding_id": self.binding_id,
            "project_id": self.project_id,
            "root": self.root,
            "root_dev": self.root_dev,
            "root_ino": self.root_ino,
            "owner": self.owner,
            "scopes": list(self.scopes),
            "task_id": self.task_id,
            "generation": self.generation,
            "key_id": self.key_id,
            "issued_at": self.issued_at,
            "expires_at": self.expires_at,
            "provenance": self.provenance,
            "version": self.version,
        }

    def canonical_bytes(self) -> bytes:
        return json.dumps(self._content(), sort_keys=True,
                          separators=(",", ":")).encode()

    def to_dict(self) -> dict:
        d = self._content()
        d["mac"] = self.mac
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "ProjectBinding":
        if not isinstance(d, dict):
            raise BindingError("binding tem de ser objecto")
        required = {"binding_id", "project_id", "root", "root_dev", "root_ino",
                    "owner", "scopes", "task_id", "generation", "key_id",
                    "issued_at", "expires_at", "provenance", "version", "mac"}
        missing = required - set(d)
        if missing:
            raise BindingError(f"binding incompleto: {sorted(missing)}")
        if set(d) - required:
            raise BindingError(f"binding com campos desconhecidos: {sorted(set(d)-required)}")
        scopes = d.get("scopes")
        if not isinstance(scopes, (list, tuple)):
            raise BindingError("scopes tem de ser lista")
        try:
            return cls(
                binding_id=str(d["binding_id"]), project_id=str(d["project_id"]),
                root=str(d["root"]), root_dev=int(d["root_dev"]),
                root_ino=int(d["root_ino"]), owner=str(d["owner"]),
                scopes=tuple(str(s) for s in scopes), task_id=str(d["task_id"]),
                generation=int(d["generation"]), key_id=str(d["key_id"]),
                issued_at=float(d["issued_at"]), expires_at=float(d["expires_at"]),
                provenance=str(d["provenance"]), version=int(d["version"]),
                mac=str(d["mac"]),
            )
        except (TypeError, ValueError) as e:
            raise BindingError(f"binding inválido: {e}") from e


def _check_enabled(config) -> None:
    if not bool(getattr(config, "knowledge_plane_enabled", False)):
        raise KnowledgePlaneDisabled(
            "Knowledge Plane desligado (AI_KNOWLEDGE_PLANE!=1); binding recusado")


def _key_dir(config, key_path: Optional[Path]) -> Path:
    p = Path(key_path) if key_path is not None else Path(config.knowledge_key_path)
    p = p.expanduser()
    if not p.is_absolute():
        raise BindingError("chave de integridade tem de ser absoluta")
    parent = p.parent
    if parent.is_symlink():
        raise BindingError("diretório da chave é symlink: recusado")
    parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(parent, 0o700)
    except OSError:
        pass
    return p


def _read_key(path: Path) -> bytes:
    try:
        fd = os.open(str(path), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as e:
        raise BindingError(f"chave de integridade ilegível: {e}") from e
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise BindingError("chave de integridade não é ficheiro regular")
        data = os.read(fd, KEY_LEN + 1)
    finally:
        os.close(fd)
    if len(data) != KEY_LEN:
        raise BindingError(f"chave de integridade inválida (tamanho != {KEY_LEN})")
    return data


def load_or_create_key(config, key_path: Optional[Path] = None) -> bytes:
    p = _key_dir(config, key_path)
    lock_path = p.parent / (p.name + ".lock")
    lock_fd = os.open(str(lock_path),
                      os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        try:
            return _read_key(p)
        except BindingError:
            if p.exists() and not p.is_symlink():
                # A different creator may have won; the lock guarantees the
                # file is complete before we re-read it.
                return _read_key(p)
            if p.is_symlink():
                raise
        fd, tmp = tempfile.mkstemp(dir=str(p.parent), suffix=".keytmp")
        try:
            with os.fdopen(fd, "wb") as f:
                os.fchmod(f.fileno(), 0o600)
                f.write(secrets.token_bytes(KEY_LEN))
                f.flush()
                os.fsync(f.fileno())
            try:
                os.link(tmp, str(p))       # nunca substitui; corrida converge
            except FileExistsError:
                pass
        finally:
            try:
                os.unlink(tmp)
            except FileNotFoundError:
                pass
        dfd = os.open(str(p.parent), os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(dfd)
        except OSError:
            pass
        finally:
            os.close(dfd)
        return _read_key(p)
    finally:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
        finally:
            os.close(lock_fd)


def load_key(config, key_path: Optional[Path] = None) -> bytes:
    """Verificação nunca cria chave: ausência é falha fechada."""
    p = Path(key_path) if key_path is not None else Path(config.knowledge_key_path)
    p = p.expanduser()
    if not p.is_absolute():
        raise BindingError("chave de integridade tem de ser absoluta")
    if p.parent.is_symlink():
        raise BindingError("diretório da chave é symlink: recusado")
    return _read_key(p)


def key_id(key: bytes) -> str:
    return hashlib.sha256(key).hexdigest()[:16]


def _canonical_root(root, authorized_roots: Iterable[Path]) -> tuple[Path, int, int]:
    p = Path(root).expanduser()
    if not p.is_absolute():
        raise BindingError(f"root não absoluto: {root}")
    try:
        st = os.lstat(p)
    except OSError as e:
        raise BindingError(f"root inexistente/inacessível: {root}") from e
    if stat.S_ISLNK(st.st_mode):
        raise BindingError(f"root é symlink: {p}")
    try:
        resolved = validate_workspace(p, roots=tuple(authorized_roots))
    except Exception as e:
        raise BindingError(f"root não autorizado: {e}") from e
    try:
        st = os.stat(resolved, follow_symlinks=False)
    except OSError as e:
        raise BindingError(f"root inacessível após canonicalização: {e}") from e
    if not stat.S_ISDIR(st.st_mode):
        raise BindingError(f"root não é diretório: {resolved}")
    return resolved, st.st_dev, st.st_ino


def _derive_project_id(owner: str, root: Path) -> str:
    raw = f"{owner}\0{root}".encode()
    return "proj-" + hashlib.sha256(raw).hexdigest()[:16]


def _validated_roots(authorized_roots: Iterable[Path]) -> tuple[Path, ...]:
    out = []
    for raw in authorized_roots:
        p = Path(raw).expanduser()
        if not p.is_absolute():
            raise BindingError(f"root autorizada não absoluta: {raw}")
        try:
            st = os.lstat(p)
        except OSError as e:
            raise BindingError(f"root autorizada inacessível: {e}") from e
        if stat.S_ISLNK(st.st_mode):
            raise BindingError(f"root autorizada é symlink: {p}")
        try:
            rp = p.resolve(strict=True)
        except OSError as e:
            raise BindingError(f"root autorizada não resolvida: {e}") from e
        if rp == Path("/") or rp == Path.home() or rp in Path.home().parents:
            raise BindingError(f"root autorizada perigosa: {rp}")
        out.append(rp)
    # remove duplicados preservando ordem
    return tuple(dict.fromkeys(out))


def _validate_owner(owner: str) -> str:
    owner = str(owner or "").strip()
    if not owner or len(owner) > 200 or any(c in owner for c in "\0\r\n"):
        raise BindingError("owner inválido")
    return owner


def _validate_scopes(scopes) -> tuple[str, ...]:
    if not scopes:
        raise BindingError("scopes vazios")
    out = tuple(dict.fromkeys(str(s).upper() for s in scopes))
    bad = [s for s in out if s not in SCOPES]
    if bad:
        raise BindingError(f"scopes inválidos: {bad}")
    return out


def _validate_task(task_id: str) -> str:
    task_id = str(task_id or "")
    if len(task_id) > 200 or any(c in task_id for c in "\0\r\n"):
        raise BindingError("task_id inválido")
    return task_id


def _generation_file(config, project_id: str) -> tuple[Path, Path]:
    """Return (counter, lock) paths for a project's monotonic generation.

    Generation is persisted outside the signed binding so a fresh process
    cannot silently reissue generation 1 for a project that already has a
    binding. The lock serializes concurrent issuers.
    """
    auth = Path(config.authorization_dir).expanduser()
    if not auth.is_absolute():
        raise BindingError("authorization dir não absoluto")
    if auth.is_symlink():
        raise BindingError("authorization dir é symlink")
    auth.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(auth, 0o700)
    except OSError:
        pass
    gdir = auth / "knowledge.generations"
    if gdir.is_symlink():
        raise BindingError("diretório de gerações é symlink")
    gdir.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(gdir, 0o700)
    except OSError:
        pass
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", str(project_id))[:100]
    if not name:
        raise BindingError("project_id inválido para geração")
    return gdir / f"{name}.gen", gdir / f"{name}.lock"


def _next_generation(config, project_id: str) -> int:
    counter, lock = _generation_file(config, project_id)
    lock_fd = os.open(str(lock), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        try:
            fd = os.open(str(counter), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW,
                         0o600)
        except OSError as e:
            raise BindingError(f"contador de geração ilegível: {e}") from e
        try:
            raw = os.read(fd, 64).strip()
            try:
                current = int(raw or b"0")
            except ValueError as e:
                raise BindingError("contador de geração corrompido") from e
            nxt = current + 1
            os.lseek(fd, 0, os.SEEK_SET)
            os.ftruncate(fd, 0)
            os.write(fd, str(nxt).encode())
            os.fsync(fd)
            return nxt
        finally:
            os.close(fd)
    finally:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
        finally:
            os.close(lock_fd)


class ProjectBindingIssuer:
    """Emissor usado apenas na fronteira do Control Plane."""

    def __init__(self, config, authorized_roots: Iterable[Path],
                 key_path: Optional[Path] = None):
        _check_enabled(config)
        self.config = config
        self.authorized_roots = _validated_roots(authorized_roots)
        if not self.authorized_roots:
            raise BindingError("sem roots autorizadas")
        self.key_path = key_path

    def issue(self, root, *, owner: str, scopes=("PROJECT",), task_id: str = "",
              ttl: float = DEFAULT_TTL_SECONDS,
              provenance: str = "control-plane") -> ProjectBinding:
        root_p, dev, ino = _canonical_root(root, self.authorized_roots)
        owner = _validate_owner(owner)
        scopes_t = _validate_scopes(scopes)
        task_id = _validate_task(task_id)
        if not isinstance(ttl, (int, float)) or ttl <= 0:
            raise BindingError("ttl inválido")
        ttl = min(float(ttl), MAX_TTL_SECONDS)
        key = load_or_create_key(self.config, self.key_path)
        project_id = _derive_project_id(owner, root_p)
        generation = _next_generation(self.config, project_id)
        now = time.time()
        b = ProjectBinding(
            binding_id=uuid.uuid4().hex,
            project_id=project_id,
            root=str(root_p), root_dev=dev, root_ino=ino,
            owner=owner, scopes=scopes_t, task_id=task_id,
            generation=generation, key_id=key_id(key),
            issued_at=now, expires_at=now + ttl,
            provenance=str(provenance)[:200], version=1, mac="",
        )
        mac = hmac.new(key, b.canonical_bytes(), hashlib.sha256).hexdigest()
        return replace(b, mac=mac)


class ProjectBindingVerifier:
    """Verificador independente; nunca cria chave e nunca aceita ids do caller."""

    def __init__(self, config, authorized_roots: Iterable[Path],
                 key_path: Optional[Path] = None):
        _check_enabled(config)
        self.config = config
        self.authorized_roots = _validated_roots(authorized_roots)
        if not self.authorized_roots:
            raise BindingError("sem roots autorizadas")
        self.key_path = key_path

    def verify(self, binding, *, expected_project_id: Optional[str] = None,
               expected_root=None, expected_owner: Optional[str] = None,
               expected_task_id: Optional[str] = None,
               required_scope: Optional[str] = None,
               now: Optional[float] = None) -> ProjectBinding:
        b = binding if isinstance(binding, ProjectBinding) else ProjectBinding.from_dict(binding)
        key = load_key(self.config, self.key_path)
        if b.key_id != key_id(key):
            raise BindingError("binding assinado com outra chave (key_id diferente)")
        if b.version != 1 or b.generation < 1:
            raise BindingError("versão/geração de binding inválida")
        t = time.time() if now is None else now
        if not (isinstance(b.issued_at, (int, float)) and isinstance(b.expires_at, (int, float))):
            raise BindingError("timestamps de binding inválidos")
        if b.issued_at > t + 300:
            raise BindingError("binding emitido no futuro")
        if b.expires_at <= t:
            raise BindingError("binding expirado")
        if b.expires_at <= b.issued_at:
            raise BindingError("janela de validade inválida")
        root = Path(b.root)
        try:
            st = os.lstat(root)
        except OSError as e:
            raise BindingError(f"root do binding inacessível: {e}") from e
        if stat.S_ISLNK(st.st_mode):
            raise BindingError("root do binding é symlink")
        try:
            canonical = root.resolve(strict=True)
        except OSError as e:
            raise BindingError(f"root do binding não resolvido: {e}") from e
        if str(canonical) != b.root or (st.st_dev, st.st_ino) != (b.root_dev, b.root_ino):
            raise BindingError("root do binding mudou (path/inode)")
        if not any(canonical == r or r in canonical.parents for r in self.authorized_roots):
            raise BindingError("root do binding fora das roots autorizadas")
        if b.project_id != _derive_project_id(b.owner, canonical):
            raise BindingError("project_id não corresponde ao owner/root")
        if expected_project_id is not None and b.project_id != expected_project_id:
            raise BindingError("project_id diferente do autorizado")
        if expected_root is not None:
            exp = Path(expected_root).expanduser().resolve()
            if str(exp) != b.root:
                raise BindingError("root diferente da esperada")
        if expected_owner is not None and b.owner != expected_owner:
            raise BindingError("owner diferente do autorizado")
        if expected_task_id is not None and b.task_id not in ("", str(expected_task_id)):
            raise BindingError("binding de outra task")
        if required_scope is not None and required_scope.upper() not in b.scopes:
            raise BindingError(f"scope {required_scope} não autorizado pelo binding")
        expected = hmac.new(key, b.canonical_bytes(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, b.mac):
            raise BindingError("MAC do binding inválido")
        return b
