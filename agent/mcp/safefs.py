"""P1-A.3: operações de ficheiro confinadas por directory FDs.

`openat2` é usado quando o kernel o suporta (RESOLVE_BENEATH|NO_SYMLINKS);
caso contrário, a travessia componente-a-componente usa `os.open(..., dir_fd=,
O_NOFOLLOW)` e nunca resolve um pathname completo. O rename é relativo ao
directory FD do pai, pelo que trocar o pathname depois da abertura não redireciona
a escrita.
"""

from __future__ import annotations

import ctypes
import errno
import hashlib
import json
import os
import secrets
import stat
import time
from dataclasses import dataclass, field
from pathlib import Path

_SYS_OPENAT2 = 437
_RENAME_NOREPLACE = 1
_RENAME_EXCHANGE = 2
_AT_FDCWD = -100
ARTIFACT_TOOL = "luna-mcp-artifact"
ARTIFACT_VERSION = 1
ARTIFACT_PREFIX = ".luna-artifact-"
SYNC_PREFIX = ".luna-sync-"
DELETE_PREFIX = ".luna-delete-"
WRITEBACK_PREFIX = ".luna-writeback-"
_RESOLVE_NO_SYMLINKS = 0x04
_RESOLVE_BENEATH = 0x08


class SafeFSError(RuntimeError):
    pass


class Conflict(SafeFSError):
    pass


class _OpenHow(ctypes.Structure):
    _fields_ = [
        ("flags", ctypes.c_uint64),
        ("mode", ctypes.c_uint64),
        ("resolve", ctypes.c_uint64),
    ]


def _libc():
    return ctypes.CDLL(None, use_errno=True)


_RENAMEAT2: bool | None = None


def renameat2_supported() -> bool:
    global _RENAMEAT2
    if _RENAMEAT2 is not None:
        return _RENAMEAT2
    try:
        _RENAMEAT2 = hasattr(_libc(), "renameat2")
    except (OSError, AttributeError):
        _RENAMEAT2 = False
    return bool(_RENAMEAT2)


def _renameat2(src_fd: int, src: str, dst_fd: int, dst: str, flags: int) -> None:
    if not renameat2_supported():
        raise SafeFSError("renameat2 indisponível: write-back recusado")
    fn = _libc().renameat2
    fn.argtypes = [
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_uint,
    ]
    fn.restype = ctypes.c_int
    rc = fn(src_fd, os.fsencode(src), dst_fd, os.fsencode(dst), flags)
    if rc != 0:
        e = ctypes.get_errno()
        raise OSError(e, os.strerror(e), src)


_OPENAT2: bool | None = None


def openat2_supported() -> bool:
    global _OPENAT2
    if _OPENAT2 is not None:
        return _OPENAT2
    try:
        d = os.open("/tmp", os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            how = _OpenHow(
                os.O_RDONLY | os.O_CLOEXEC, 0, _RESOLVE_BENEATH | _RESOLVE_NO_SYMLINKS
            )
            fd = _libc().syscall(
                _SYS_OPENAT2, d, b".", ctypes.byref(how), ctypes.sizeof(how)
            )
            if fd >= 0:
                os.close(fd)
                _OPENAT2 = True
            else:
                _OPENAT2 = False
        finally:
            os.close(d)
    except (OSError, AttributeError):
        _OPENAT2 = False
    return bool(_OPENAT2)


def _parts(rel: str) -> list[str]:
    if not rel or os.path.isabs(rel):
        raise SafeFSError(f"path inválido: {rel!r}")
    parts = rel.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise SafeFSError(f"path não normalizado: {rel!r}")
    return parts


def _open_dir(parent_fd: int, name: str) -> int:
    if openat2_supported():
        how = _OpenHow(
            os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC,
            0,
            _RESOLVE_BENEATH | _RESOLVE_NO_SYMLINKS,
        )
        for _ in range(3):
            fd = _libc().syscall(
                _SYS_OPENAT2,
                parent_fd,
                os.fsencode(name),
                ctypes.byref(how),
                ctypes.sizeof(how),
            )
            if fd >= 0:
                return fd
            e = ctypes.get_errno()
            if e == errno.EAGAIN:
                continue
            if e not in (errno.ENOSYS, errno.EINVAL, errno.E2BIG):
                raise OSError(e, os.strerror(e), name)
            break
    return os.open(
        name,
        os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
        dir_fd=parent_fd,
    )


def _parent(root_fd: int, rel: str, *, create: bool) -> tuple[int, str]:
    parts = _parts(rel)
    fd = os.dup(root_fd)
    try:
        for comp in parts[:-1]:
            try:
                nfd = _open_dir(fd, comp)
            except FileNotFoundError:
                if not create:
                    raise
                try:
                    os.mkdir(comp, 0o700, dir_fd=fd)
                except FileExistsError:
                    pass
                nfd = _open_dir(fd, comp)
            os.close(fd)
            fd = nfd
        return fd, parts[-1]
    except Exception:
        os.close(fd)
        raise


def _hash_fd(fd: int) -> str:
    h = hashlib.sha256()
    while True:
        b = os.read(fd, 1024 * 1024)
        if not b:
            break
        h.update(b)
    return h.hexdigest()


def hash_at(root_fd: int, rel: str) -> str:
    parent, name = _parent(root_fd, rel, create=False)
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=parent)
        try:
            return _hash_fd(fd)
        finally:
            os.close(fd)
    finally:
        os.close(parent)


def _write_marker(parent: int, name: str, *, kind: str, temp: str, rel: str) -> None:
    data = json.dumps(
        {
            "tool": ARTIFACT_TOOL,
            "version": ARTIFACT_VERSION,
            "kind": kind,
            "temp": temp,
            "target": rel,
            "created": time.time(),
            "pid": os.getpid(),
        },
        ensure_ascii=True,
    ).encode()
    _write_temp(parent, name, data, 0o600)


def _unlink_quiet(parent: int, name: str) -> None:
    try:
        os.unlink(name, dir_fd=parent)
    except FileNotFoundError:
        pass


def _write_temp(parent: int, name: str, data: bytes, mode: int) -> None:
    fd = os.open(
        name,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
        0o600,
        dir_fd=parent,
    )
    try:
        view = memoryview(data)
        while view:
            n = os.write(fd, view)
            view = view[n:]
        os.fchmod(fd, mode & 0o777)
        os.fsync(fd)
    finally:
        os.close(fd)


def _hash_name(parent: int, name: str) -> str:
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=parent)
    try:
        return _hash_fd(fd)
    finally:
        os.close(fd)


def begin_writeback(
    root_fd: int,
    *,
    workspace: str = "",
    identity: tuple[int, int] | None = None,
) -> str:
    """Regista duravelmente que um write-back começou (WRITE-02).

    O receipt fica no source até o sync terminar. Se o processo morrer, a
    próxima abertura encontra-o e falha fechada; não há replay automático. A
    identidade do workspace/inode fica no próprio receipt para que a recuperação
    distinga "este workspace" de um receipt copiado ou de outro directório.
    """
    name = f"{WRITEBACK_PREFIX}{secrets.token_hex(8)}.json"
    data = json.dumps(
        {
            "tool": ARTIFACT_TOOL,
            "version": ARTIFACT_VERSION,
            "kind": "writeback",
            "pid": os.getpid(),
            "started": time.time(),
            "workspace": workspace,
            "dev": identity[0] if identity else None,
            "ino": identity[1] if identity else None,
        }
    ).encode()
    fd = os.open(
        name,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
        0o600,
        dir_fd=root_fd,
    )
    try:
        view = memoryview(data)
        while view:
            n = os.write(fd, view)
            view = view[n:]
        os.fsync(fd)
    finally:
        os.close(fd)
    os.fsync(root_fd)
    return name


def end_writeback(root_fd: int, name: str) -> None:
    os.unlink(name, dir_fd=root_fd)
    os.fsync(root_fd)


def pending_writebacks(root_fd: int) -> list[str]:
    with os.scandir(root_fd) as it:
        return sorted(e.name for e in it if e.name.startswith(WRITEBACK_PREFIX))


def pending_writeback_records(root_fd: int) -> list[dict | None]:
    """Conteúdo dos receipts pendentes; None quando ilegível.

    Um receipt ilegível continua a bloquear a abertura (fail closed); a lista
    existe para validar a identidade gravada, nunca para a aceitar como prova
    de conclusão.
    """
    out: list[dict | None] = []
    for name in pending_writebacks(root_fd):
        data = None
        try:
            fd = os.open(
                name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=root_fd
            )
            try:
                with os.fdopen(fd, "rb") as f:
                    data = json.loads(f.read(8192))
            except (OSError, ValueError, UnicodeDecodeError):
                data = None
        except OSError:
            data = None
        if not isinstance(data, dict):
            out.append(None)
            continue
        out.append(data)
    return out


def ensure_dir(root_fd: int, rel: str, mode: int = 0o700) -> None:
    """Cria um diretório relativo ao root FD, sem seguir symlinks no caminho."""
    parent, name = _parent(root_fd, rel, create=True)
    try:
        os.mkdir(name, mode, dir_fd=parent)
    except FileExistsError:
        st = os.stat(name, dir_fd=parent, follow_symlinks=False)
        if not stat.S_ISDIR(st.st_mode):
            raise Conflict(f"novo diretório colide com não-diretório: {rel}")
    else:
        try:
            os.chmod(name, mode & 0o777, dir_fd=parent, follow_symlinks=False)
        except (OSError, NotImplementedError):
            pass
        # A criação do diretório é um efeito do write-back: torná-la durável
        # antes de o sync poder devolver sucesso.
        os.fsync(parent)


def atomic_update(
    root_fd: int, rel: str, data: bytes, mode: int, baseline_hash: str | None
) -> None:
    """Substitui `rel` com CAS best-effort: renameat2 EXCHANGE + verificação
    do inode antigo. Escritores não cooperativos por FD antigo podem perder
    uma escrita depois do unlink; essa limitação é documentada."""
    parent, name = _parent(root_fd, rel, create=True)
    nonce = secrets.token_hex(8)
    tmp = f"{SYNC_PREFIX}{nonce}"
    marker = f"{ARTIFACT_PREFIX}{nonce}.json"
    exchanged = False
    preserve = False
    try:
        _write_marker(parent, marker, kind="sync", temp=tmp, rel=rel)
        _write_temp(parent, tmp, data, mode)
        try:
            st = os.stat(name, dir_fd=parent, follow_symlinks=False)
            exists = True
        except FileNotFoundError:
            exists = False
            st = None
        if not exists:
            if baseline_hash is not None:
                raise Conflict(f"ficheiro externo removido: {rel}")
            try:
                _renameat2(parent, tmp, parent, name, _RENAME_NOREPLACE)
            except FileExistsError:
                raise Conflict(f"novo ficheiro já existe: {rel}")
            os.fsync(parent)
            _unlink_quiet(parent, marker)
            return
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
            raise Conflict(f"alvo não é ficheiro regular: {rel}")
        if st.st_nlink > 1:
            raise Conflict(f"alvo com hardlink: {rel}")
        if baseline_hash is None:
            raise Conflict(f"novo ficheiro já existe: {rel}")
        if _hash_name(parent, name) != baseline_hash:
            raise Conflict(f"conflito externo: {rel}")
        _renameat2(parent, tmp, parent, name, _RENAME_EXCHANGE)
        exchanged = True
        try:
            old_hash = _hash_name(parent, tmp)
            if old_hash != baseline_hash:
                # o pathname/inode antigo mudou entre a verificação e o
                # exchange: repor o original e PRESERVAR tmp (pode conter
                # escritas externas concorrentes).
                try:
                    _renameat2(parent, tmp, parent, name, _RENAME_EXCHANGE)
                finally:
                    preserve = True
                raise Conflict(f"conflito externo após exchange: {rel}")
            # target deve conter exactamente o que escrevemos; um escritor
            # que substituiu o pathname depois do exchange é conflito.
            if _hash_name(parent, name) != hashlib.sha256(data).hexdigest():
                preserve = True
                raise Conflict(f"escrita externa após exchange: {rel}")
            os.unlink(tmp, dir_fd=parent)
            _unlink_quiet(parent, marker)
            exchanged = False
            os.fsync(parent)
        except Exception:
            # se o exchange já aconteceu e o rollback falhou, preservar tmp
            raise
    except Exception:
        if not exchanged and not preserve:
            _unlink_quiet(parent, tmp)
            _unlink_quiet(parent, marker)
        raise
    finally:
        os.close(parent)


def atomic_delete(root_fd: int, rel: str, baseline_hash: str) -> None:
    """Remove com rename para trash + verificação; repõe se o inode antigo
    já não corresponde ao baseline."""
    parent, name = _parent(root_fd, rel, create=False)
    nonce = secrets.token_hex(8)
    trash = f"{DELETE_PREFIX}{nonce}"
    marker = f"{ARTIFACT_PREFIX}{nonce}.json"
    moved = False
    try:
        _write_marker(parent, marker, kind="delete", temp=trash, rel=rel)
        try:
            st = os.stat(name, dir_fd=parent, follow_symlinks=False)
        except FileNotFoundError:
            _unlink_quiet(parent, marker)
            return
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
            raise Conflict(f"alvo não regular na remoção: {rel}")
        if st.st_nlink > 1:
            raise Conflict(f"alvo com hardlink na remoção: {rel}")
        if _hash_name(parent, name) != baseline_hash:
            raise Conflict(f"conflito externo na remoção: {rel}")
        _renameat2(parent, name, parent, trash, _RENAME_NOREPLACE)
        moved = True
        try:
            if _hash_name(parent, trash) != baseline_hash:
                raise Conflict(f"conteúdo mudou após rename: {rel}")
            os.unlink(trash, dir_fd=parent)
            _unlink_quiet(parent, marker)
            os.fsync(parent)
        except Exception:
            try:
                _renameat2(parent, trash, parent, name, _RENAME_NOREPLACE)
            except Exception:
                pass  # preserva trash, não apaga externo
            raise
    except Exception:
        if not moved:
            _unlink_quiet(parent, marker)
        raise
    finally:
        os.close(parent)


def symlink_at(root_fd: int, rel: str, target: str) -> None:
    """Cria um symlink relativo ao root FD sem seguir symlinks no caminho.

    O chamador valida o alvo; aqui garante-se apenas que a escrita não segue
    componentes symlink e que não substitui um pathname existente.
    """
    if not target or os.path.isabs(target):
        raise SafeFSError("symlink: alvo absoluto recusado")
    parent, name = _parent(root_fd, rel, create=True)
    try:
        try:
            os.lstat(name, dir_fd=parent)
        except FileNotFoundError:
            pass
        else:
            raise Conflict(f"symlink colide com pathname existente: {rel}")
        os.symlink(target, name, dir_fd=parent)
        os.fsync(parent)
    finally:
        os.close(parent)


def fifo_at(root_fd: int, rel: str, baseline_hash: str | None) -> None:
    """Substitui/cria um FIFO no source com CAS sobre o ficheiro regular que
    ele substitui. Um FIFO é um efeito explícito do comando (ex.: mkfifo),
    não um canal aberto para o host; a validação deve vê-lo como artefacto
    especial em vez de o confundir com o ficheiro antigo."""
    parent, name = _parent(root_fd, rel, create=True)
    nonce = secrets.token_hex(8)
    tmp = f"{SYNC_PREFIX}{nonce}"
    exchanged = False
    try:
        os.mkfifo(tmp, 0o600, dir_fd=parent)
        try:
            st = os.stat(name, dir_fd=parent, follow_symlinks=False)
            exists = True
        except FileNotFoundError:
            exists = False
            st = None
        if not exists:
            if baseline_hash is not None:
                raise Conflict(f"ficheiro externo removido: {rel}")
            try:
                _renameat2(parent, tmp, parent, name, _RENAME_NOREPLACE)
            except FileExistsError:
                raise Conflict(f"novo FIFO já existe: {rel}")
            os.fsync(parent)
            return
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
            raise Conflict(f"alvo não é ficheiro regular: {rel}")
        if st.st_nlink > 1:
            raise Conflict(f"alvo com hardlink: {rel}")
        if baseline_hash is None:
            raise Conflict(f"novo FIFO colide com pathname existente: {rel}")
        if _hash_name(parent, name) != baseline_hash:
            raise Conflict(f"conflito externo: {rel}")
        _renameat2(parent, tmp, parent, name, _RENAME_EXCHANGE)
        exchanged = True
        if _hash_name(parent, tmp) != baseline_hash:
            raise Conflict(f"conflito externo após exchange: {rel}")
        os.unlink(tmp, dir_fd=parent)
        exchanged = False
        os.fsync(parent)
    except Exception:
        if not exchanged:
            _unlink_quiet(parent, tmp)
        raise
    finally:
        os.close(parent)


def _openat2_dir(root_fd: int, rel: str) -> int:
    """Abre um directory relativo ao root FD sem symlinks nem fuga."""
    if not rel or rel == ".":
        return os.dup(root_fd)
    if openat2_supported():
        how = _OpenHow(
            os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC,
            0,
            _RESOLVE_BENEATH | _RESOLVE_NO_SYMLINKS,
        )
        fd = _libc().syscall(
            _SYS_OPENAT2,
            root_fd,
            os.fsencode(rel),
            ctypes.byref(how),
            ctypes.sizeof(how),
        )
        if fd >= 0:
            return fd
        err = ctypes.get_errno()
        if err not in (errno.ENOSYS, errno.EINVAL, errno.E2BIG):
            raise OSError(err, os.strerror(err), rel)
        # Kernel sem openat2 utilizável (ENOSYS/EINVAL/E2BIG): cair para a
        # travessia componente-a-componente com O_NOFOLLOW, ancorada no mesmo
        # root FD. A confinação não depende de o openat2 existir.
    # Fallback sem openat2: traversal componente-a-componente, NOFOLLOW.
    fd = os.dup(root_fd)
    try:
        for comp in _parts(rel):
            nfd = os.open(
                comp,
                os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                dir_fd=fd,
            )
            os.close(fd)
            fd = nfd
        return fd
    except Exception:
        os.close(fd)
        raise


def open_root_beneath(path, roots) -> int:
    """Abre `path` ancorado numa raiz autorizada, com resolução sem symlinks.

    A validação pode ter devolvido um pathname; esta abertura é a operação que
    fixa a identidade do directório para a cópia. Um ancestral trocado depois
    da validação não pode redireccionar a captura para outro inode.
    """
    p = Path(path).expanduser().resolve()
    for raw in roots:
        root = Path(raw).expanduser().resolve()
        try:
            rel = p.relative_to(root)
        except ValueError:
            continue
        rfd = open_root(root)
        try:
            return _openat2_dir(rfd, str(rel))
        finally:
            os.close(rfd)
    raise SafeFSError(f"workspace fora das raízes autorizadas: {p}")


def stat_at(root_fd: int, rel: str):
    """stat sem seguir symlinks, relativo ao root FD."""
    parent, name = _parent(root_fd, rel, create=False)
    try:
        return os.stat(name, dir_fd=parent, follow_symlinks=False)
    finally:
        os.close(parent)


def rmdir_at(root_fd: int, rel: str) -> None:
    """Remove um diretório vazio relativo ao root FD, sem symlinks.

    Não faz remoção recursiva: se o diretório tiver conteúdo externo, devolve
    Conflict/OSError; o chamador preserva o original e regista conflito.
    """
    parent, name = _parent(root_fd, rel, create=False)
    try:
        st = os.stat(name, dir_fd=parent, follow_symlinks=False)
        if not stat.S_ISDIR(st.st_mode):
            raise Conflict(f"alvo não é diretório: {rel}")
        os.rmdir(name, dir_fd=parent)
        os.fsync(parent)
    finally:
        os.close(parent)


def open_root(path) -> int:
    return os.open(
        str(path), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    )


@dataclass
class GCResult:
    """Resultado auditável de uma execução de GC.

    `complete=False` significa que a travessia foi interrompida por deadline,
    cancelamento ou limite; nunca deve ser apresentada como GC completo.
    O objecto é iterável como `(removed, retained)` por compatibilidade.
    """

    complete: bool = True
    reason: str | None = None
    examined: int = 0
    dirs_visited: int = 0
    removed: list[str] = field(default_factory=list)
    retained: list[str] = field(default_factory=list)
    refused: list[str] = field(default_factory=list)
    findings: list[dict] = field(default_factory=list)
    duration: float = 0.0
    deadline_seconds: float | None = None

    @property
    def removed_count(self) -> int:
        return len(self.removed)

    @property
    def retained_count(self) -> int:
        return len(self.retained)

    @property
    def refused_count(self) -> int:
        return len(self.refused)

    @property
    def unexamined(self) -> bool:
        return not self.complete

    @property
    def unexamined_count(self) -> int | None:
        if self.complete:
            return 0
        return None

    def __iter__(self):
        yield self.removed
        yield self.retained


def _gc_cancelled(cancel) -> bool:
    if cancel is None:
        return False
    if hasattr(cancel, "is_set"):
        return bool(cancel.is_set())
    try:
        return bool(cancel())
    except TypeError:
        return False


def _gc_stop(result: GCResult, reason: str) -> None:
    if result.complete:
        result.complete = False
        result.reason = reason


def _gc_retain(
    result: GCResult, path: str, state: str, reason: str, *, refused: bool = False
) -> None:
    name = os.path.basename(path)
    result.retained.append(f"{name}: {reason}")
    if refused:
        result.refused.append(f"{name}: {reason}")
    result.findings.append(
        {"path": path, "state": state, "action": "retain", "reason": reason}
    )


def gc_artifacts(
    root,
    *,
    min_age: float = 30 * 24 * 3600,
    limit: int = 100,
    max_seconds: float | None = 5.0,
    max_entries: int = 10000,
    max_dirs: int = 1000,
    max_depth: int = 32,
    cancel=None,
    clock=time.monotonic,
) -> GCResult:
    """GC conservador e limitado de markers `.luna-artifact-*.json`.

    Contrato:
    - deadline monotónico (`clock`) configurável em `max_seconds`;
    - limites de entradas examinadas, directórios visitados, profundidade e
      remoções;
    - qualquer limite ou cancelamento produz `complete=False` e um `reason`;
    - nunca remove `.luna-sync-*`/`.luna-delete-*` (dados recuperáveis), nunca
      segue symlinks e nunca remove markers inválidos/activos/recentes.

    Só remove um marker válido, regular, owner actual, `nlink=1`, cujo `temp`
    referido não existe e cuja idade >= `min_age`. Dados de conflito ficam
    sempre retidos. Devolve `GCResult` (iterável como removed, retained).
    """
    root = os.path.abspath(str(root))
    result = GCResult(deadline_seconds=max_seconds)
    start = clock()
    halt = False

    def limits_hit() -> bool:
        nonlocal halt
        if _gc_cancelled(cancel):
            _gc_stop(result, "cancelled")
            halt = True
            return True
        if max_seconds is not None and clock() - start >= max_seconds:
            _gc_stop(result, "deadline")
            halt = True
            return True
        if max_entries <= 0 or result.examined >= max_entries:
            _gc_stop(result, "max_entries")
            halt = True
            return True
        if max_dirs <= 0 or result.dirs_visited >= max_dirs:
            _gc_stop(result, "max_dirs")
            halt = True
            return True
        return False

    if not os.path.isdir(root):
        _gc_stop(result, "not_directory")
        result.duration = clock() - start
        return result
    # Um receipt de write-back pendente significa recuperação por resolver. O
    # GC não pode apagar markers/temps que são a evidência dessa recuperação.
    try:
        rfd = os.open(
            root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
        )
        try:
            pending = pending_writebacks(rfd)
        finally:
            os.close(rfd)
    except OSError:
        pending = []
    if pending:
        result.reason = "writeback_pending"
        result.retained.append(f"{pending[0]}: write-back pendente")
        result.findings.append(
            {
                "path": os.path.join(root, pending[0]),
                "state": "writeback_pending",
                "action": "retain",
                "reason": "recuperação por resolver",
            }
        )
        result.duration = clock() - start
        return result
    if limits_hit():
        result.duration = clock() - start
        return result

    stack: list[tuple[str, int]] = [(root, 0)]
    now_wall = time.time()
    while stack and not halt:
        dirpath, depth = stack.pop()
        if limits_hit():
            break
        try:
            dfd = os.open(
                dirpath, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
            )
        except OSError:
            _gc_stop(result, "read_error")
            continue
        result.dirs_visited += 1
        entries: list[tuple[str, bool, bool, bool]] = []
        try:
            with os.scandir(dfd) as it:
                for e in it:
                    if limits_hit():
                        break
                    result.examined += 1
                    try:
                        is_dir = e.is_dir(follow_symlinks=False)
                        is_link = e.is_symlink()
                        is_file = e.is_file(follow_symlinks=False)
                    except OSError:
                        is_dir = is_link = is_file = False
                    entries.append((e.name, is_dir, is_link, is_file))
                    if result.examined >= max_entries:
                        _gc_stop(result, "max_entries")
                        halt = True
                        break
        except OSError:
            _gc_stop(result, "read_error")
        if halt:
            os.close(dfd)
            break
        entries.sort(key=lambda x: x[0])
        subdirs: list[tuple[str, int]] = []
        for name, is_dir, is_link, is_file in entries:
            if limits_hit():
                break
            path = os.path.join(dirpath, name)
            if is_dir:
                if (
                    name.startswith(ARTIFACT_PREFIX)
                    or name.startswith(SYNC_PREFIX)
                    or name.startswith(DELETE_PREFIX)
                ):
                    _gc_retain(
                        result,
                        path,
                        "unexpected_directory",
                        "directório inesperado",
                        refused=True,
                    )
                    continue
                if is_link:
                    _gc_retain(
                        result, path, "symlink", "symlink não seguido", refused=True
                    )
                    continue
                if depth + 1 > max_depth:
                    _gc_stop(result, "max_depth")
                    halt = True
                    break
                subdirs.append((path, depth + 1))
                continue
            if is_link:
                if (
                    name.startswith(ARTIFACT_PREFIX)
                    or name.startswith(SYNC_PREFIX)
                    or name.startswith(DELETE_PREFIX)
                ):
                    _gc_retain(
                        result, path, "symlink", "symlink não seguido", refused=True
                    )
                continue
            if not is_file:
                if (
                    name.startswith(ARTIFACT_PREFIX)
                    or name.startswith(SYNC_PREFIX)
                    or name.startswith(DELETE_PREFIX)
                ):
                    _gc_retain(
                        result, path, "special_file", "ficheiro especial", refused=True
                    )
                continue
            if name.startswith(SYNC_PREFIX) or name.startswith(DELETE_PREFIX):
                _gc_retain(
                    result, path, "unmarked_data", "dados sem marker", refused=True
                )
                continue
            if not (name.startswith(ARTIFACT_PREFIX) and name.endswith(".json")):
                continue
            try:
                st = os.stat(name, dir_fd=dfd, follow_symlinks=False)
            except OSError:
                _gc_retain(result, path, "stat_error", "stat falhou", refused=True)
                continue
            if (
                not stat.S_ISREG(st.st_mode)
                or st.st_nlink != 1
                or st.st_uid != os.getuid()
            ):
                _gc_retain(
                    result, path, "invalid_identity", "tipo/owner/nlink", refused=True
                )
                continue
            try:
                fd = os.open(
                    name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=dfd
                )
                with os.fdopen(fd, "rb") as f:
                    marker_data = json.loads(f.read(4096))
            except (OSError, ValueError, UnicodeDecodeError):
                _gc_retain(
                    result, path, "invalid_marker", "marker inválido", refused=True
                )
                continue
            if (
                not isinstance(marker_data, dict)
                or marker_data.get("tool") != ARTIFACT_TOOL
                or marker_data.get("version") != ARTIFACT_VERSION
                or marker_data.get("kind") not in ("sync", "delete")
            ):
                _gc_retain(
                    result, path, "invalid_marker", "identidade inválida", refused=True
                )
                continue
            temp = marker_data.get("temp")
            if not isinstance(temp, str) or os.path.basename(temp) != temp:
                _gc_retain(
                    result, path, "invalid_marker", "temp inválido", refused=True
                )
                continue
            if not (temp.startswith(SYNC_PREFIX) or temp.startswith(DELETE_PREFIX)):
                _gc_retain(
                    result,
                    path,
                    "invalid_marker",
                    "temp de tipo desconhecido",
                    refused=True,
                )
                continue
            try:
                os.stat(temp, dir_fd=dfd, follow_symlinks=False)
                _gc_retain(
                    result,
                    path,
                    "conflict_recoverable",
                    "dados recuperáveis presentes",
                    refused=True,
                )
                continue
            except FileNotFoundError:
                pass
            except OSError:
                _gc_retain(
                    result, path, "stat_error", "stat do temp falhou", refused=True
                )
                continue
            age = now_wall - st.st_mtime
            if age < 0 or st.st_mtime > now_wall + 60:
                _gc_retain(
                    result, path, "unknown_age", "idade desconhecida", refused=True
                )
                continue
            if age < min_age:
                _gc_retain(result, path, "active_or_recent", "recente", refused=True)
                continue
            if len(result.removed) >= limit:
                _gc_stop(result, "max_removals")
                halt = True
                break
            # revalidar identidade imediatamente antes do unlink; se o
            # pathname foi substituído, não remover a nova entrada.
            try:
                st2 = os.stat(name, dir_fd=dfd, follow_symlinks=False)
            except OSError:
                _gc_retain(result, path, "replaced", "pathname mudou", refused=True)
                continue
            ident = (
                st.st_dev,
                st.st_ino,
                st.st_size,
                st.st_mtime_ns,
                st.st_nlink,
                st.st_uid,
            )
            ident2 = (
                st2.st_dev,
                st2.st_ino,
                st2.st_size,
                st2.st_mtime_ns,
                st2.st_nlink,
                st2.st_uid,
            )
            if ident != ident2:
                _gc_retain(result, path, "replaced", "pathname mudou", refused=True)
                continue
            try:
                os.unlink(name, dir_fd=dfd)
                result.removed.append(path)
                result.findings.append(
                    {
                        "path": path,
                        "state": "orphan_marker",
                        "action": "remove",
                        "reason": "marker sem dados e antigo",
                    }
                )
            except FileNotFoundError:
                pass
            except OSError:
                _gc_retain(result, path, "unlink_error", "unlink falhou", refused=True)
        os.close(dfd)
        if not halt:
            for item in reversed(subdirs):
                stack.append(item)
    result.duration = clock() - start
    return result
