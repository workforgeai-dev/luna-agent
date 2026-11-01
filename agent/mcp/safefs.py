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

_SYS_OPENAT2 = 437
_RENAME_NOREPLACE = 1
_RENAME_EXCHANGE = 2
_AT_FDCWD = -100
ARTIFACT_TOOL = "luna-mcp-artifact"
ARTIFACT_VERSION = 1
ARTIFACT_PREFIX = ".luna-artifact-"
SYNC_PREFIX = ".luna-sync-"
DELETE_PREFIX = ".luna-delete-"
_RESOLVE_NO_SYMLINKS = 0x04
_RESOLVE_BENEATH = 0x08


class SafeFSError(RuntimeError):
    pass


class Conflict(SafeFSError):
    pass


class _OpenHow(ctypes.Structure):
    _fields_ = [("flags", ctypes.c_uint64), ("mode", ctypes.c_uint64),
                ("resolve", ctypes.c_uint64)]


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
    fn.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int,
                   ctypes.c_char_p, ctypes.c_uint]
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
            how = _OpenHow(os.O_RDONLY | os.O_CLOEXEC, 0,
                           _RESOLVE_BENEATH | _RESOLVE_NO_SYMLINKS)
            fd = _libc().syscall(_SYS_OPENAT2, d, b".", ctypes.byref(how),
                                 ctypes.sizeof(how))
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
        how = _OpenHow(os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC, 0,
                       _RESOLVE_BENEATH | _RESOLVE_NO_SYMLINKS)
        for _ in range(3):
            fd = _libc().syscall(_SYS_OPENAT2, parent_fd, os.fsencode(name),
                                 ctypes.byref(how), ctypes.sizeof(how))
            if fd >= 0:
                return fd
            e = ctypes.get_errno()
            if e == errno.EAGAIN:
                continue
            if e not in (errno.ENOSYS, errno.EINVAL, errno.E2BIG):
                raise OSError(e, os.strerror(e), name)
            break
    return os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                   dir_fd=parent_fd)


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
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC,
                     dir_fd=parent)
        try:
            return _hash_fd(fd)
        finally:
            os.close(fd)
    finally:
        os.close(parent)


def _write_marker(parent: int, name: str, *, kind: str, temp: str, rel: str) -> None:
    data = json.dumps({
        "tool": ARTIFACT_TOOL, "version": ARTIFACT_VERSION, "kind": kind,
        "temp": temp, "target": rel, "created": time.time(), "pid": os.getpid(),
    }, ensure_ascii=True).encode()
    _write_temp(parent, name, data, 0o600)


def _unlink_quiet(parent: int, name: str) -> None:
    try:
        os.unlink(name, dir_fd=parent)
    except FileNotFoundError:
        pass


def _write_temp(parent: int, name: str, data: bytes, mode: int) -> None:
    fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                 0o600, dir_fd=parent)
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
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC,
                 dir_fd=parent)
    try:
        return _hash_fd(fd)
    finally:
        os.close(fd)


def atomic_update(root_fd: int, rel: str, data: bytes, mode: int,
                  baseline_hash: str | None) -> None:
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
                pass                      # preserva trash, não apaga externo
            raise
    except Exception:
        if not moved:
            _unlink_quiet(parent, marker)
        raise
    finally:
        os.close(parent)


def open_root(path) -> int:
    return os.open(str(path), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)


def gc_artifacts(root, *, min_age: float = 30 * 24 * 3600, limit: int = 100):
    """GC conservador de markers .luna-artifact-*.json.

    Só remove um marker quando: é regular, owner atual, marker válido, o
    `temp` referido NÃO existe e o marker é mais antigo que min_age. Nunca
    remove `.luna-sync-*`/`.luna-delete-*` (dados potencialmente recuperáveis)
    sem marker, nem segue symlinks.
    Devolve (removidos, retidos_com_motivo).
    """
    root = os.path.abspath(str(root))
    removed: list[str] = []
    retained: list[str] = []
    now = time.time()
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        # não descer em symlinks
        dirnames[:] = [d for d in dirnames if not os.path.islink(os.path.join(dirpath, d))]
        if len(removed) >= limit:
            break
        try:
            dfd = os.open(dirpath, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        except OSError:
            continue
        try:
            for name in filenames:
                if len(removed) >= limit:
                    break
                if not name.startswith(ARTIFACT_PREFIX) or not name.endswith(".json"):
                    continue
                try:
                    st = os.stat(name, dir_fd=dfd, follow_symlinks=False)
                except OSError:
                    continue
                if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_uid != os.getuid():
                    retained.append(f"{name}: tipo/owner/nlink")
                    continue
                try:
                    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=dfd)
                    with os.fdopen(fd, "rb") as f:
                        d = json.loads(f.read(4096))
                except (OSError, ValueError, UnicodeDecodeError):
                    retained.append(f"{name}: marker inválido")
                    continue
                if (not isinstance(d, dict) or d.get("tool") != ARTIFACT_TOOL
                        or d.get("version") != ARTIFACT_VERSION
                        or d.get("kind") not in ("sync", "delete")):
                    retained.append(f"{name}: identidade inválida")
                    continue
                temp = d.get("temp")
                if not isinstance(temp, str) or os.path.basename(temp) != temp:
                    retained.append(f"{name}: temp inválido")
                    continue
                if not (temp.startswith(SYNC_PREFIX) or temp.startswith(DELETE_PREFIX)):
                    retained.append(f"{name}: temp de tipo desconhecido")
                    continue
                try:
                    os.stat(temp, dir_fd=dfd, follow_symlinks=False)
                    retained.append(f"{name}: dados recuperáveis presentes")
                    continue
                except FileNotFoundError:
                    pass
                except OSError:
                    retained.append(f"{name}: stat do temp falhou")
                    continue
                age = now - st.st_mtime
                if age < min_age:
                    retained.append(f"{name}: recente")
                    continue
                try:
                    os.unlink(name, dir_fd=dfd)
                    removed.append(os.path.join(dirpath, name))
                except FileNotFoundError:
                    pass
                except OSError:
                    retained.append(f"{name}: unlink falhou")
        finally:
            os.close(dfd)
    return removed, retained
