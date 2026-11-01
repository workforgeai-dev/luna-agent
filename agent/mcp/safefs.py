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
import os
import secrets
import stat

_SYS_OPENAT2 = 437
_AT_FDCWD = -100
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
            fd = _libc().syscall(_SYS_OPENAT2, parent_fd, name.encode(),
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
                os.mkdir(comp, 0o700, dir_fd=fd)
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


def atomic_update(root_fd: int, rel: str, data: bytes, mode: int,
                  baseline_hash: str | None) -> None:
    """Substitui `rel` atomicamente se o original ainda tem baseline_hash.
    baseline_hash=None exige que o alvo não exista. Symlink/hardlink => Conflict.
    """
    parent, name = _parent(root_fd, rel, create=True)
    tmp = f".luna-sync-{secrets.token_hex(8)}"
    try:
        exists = True
        try:
            st = os.stat(name, dir_fd=parent, follow_symlinks=False)
        except FileNotFoundError:
            exists = False
            st = None
        if exists:
            if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
                raise Conflict(f"alvo não é ficheiro regular: {rel}")
            if st.st_nlink > 1:
                raise Conflict(f"alvo com hardlink: {rel}")
            if baseline_hash is None:
                raise Conflict(f"novo ficheiro já existe: {rel}")
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC,
                         dir_fd=parent)
            try:
                if _hash_fd(fd) != baseline_hash:
                    raise Conflict(f"conflito externo: {rel}")
            finally:
                os.close(fd)
        elif baseline_hash is not None:
            raise Conflict(f"ficheiro externo removido: {rel}")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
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
        os.replace(tmp, name, src_dir_fd=parent, dst_dir_fd=parent)
        os.fsync(parent)
    except Exception:
        try:
            os.unlink(tmp, dir_fd=parent)
        except FileNotFoundError:
            pass
        raise
    finally:
        os.close(parent)


def atomic_delete(root_fd: int, rel: str, baseline_hash: str) -> None:
    parent, name = _parent(root_fd, rel, create=False)
    try:
        try:
            st = os.stat(name, dir_fd=parent, follow_symlinks=False)
        except FileNotFoundError:
            return
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
            raise Conflict(f"alvo não regular na remoção: {rel}")
        if st.st_nlink > 1:
            raise Conflict(f"alvo com hardlink na remoção: {rel}")
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC,
                     dir_fd=parent)
        try:
            if _hash_fd(fd) != baseline_hash:
                raise Conflict(f"conflito externo na remoção: {rel}")
        finally:
            os.close(fd)
        os.unlink(name, dir_fd=parent)
        os.fsync(parent)
    finally:
        os.close(parent)


def open_root(path) -> int:
    return os.open(str(path), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
