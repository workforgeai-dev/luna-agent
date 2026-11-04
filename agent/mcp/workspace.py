"""P1-A.2: workspace isolado por servidor MCP, sem inodes partilhados.

Cada servidor recebe uma cópia privada do workspace. A cópia:
  - não preserva hardlinks (e recusa a admissão de ficheiros com st_nlink>1);
  - copia ficheiros regulares para inodes novos;
  - só preserva symlinks cujo alvo resolvido fica dentro da árvore;
  - ignora sockets/FIFOs/dispositivos;
  - impõe limites de ficheiros, bytes e profundidade.

RO: a cópia é bind-mounted read-only; é descartada no fim.
RW: o servidor escreve na cópia; `sync()` faz write-back selectivo com
deteção de conflitos por SHA-256. Alterações só são persistidas no fecho
limpo; crash/timeout descartam a cópia.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import shutil
import stat
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import safefs
from ..workspace_guard import WorkspaceError as GuardError, validate_workspace


class WorkspaceError(RuntimeError):
    pass


MAX_FILES = 20000
MAX_BYTES = 512 * 1024 * 1024
MAX_DEPTH = 64
MARKER = ".luna-workspace.json"
LOCK = ".luna-workspace.lock"
PREFIX = "luna-mcp-ws-"


def _chmod_nofollow(path: str) -> None:
    try:
        os.chmod(path, 0o700, follow_symlinks=False)
    except (OSError, NotImplementedError):
        try:
            os.lchmod(path, 0o700)
        except (AttributeError, OSError):
            pass


def _force_rmtree(root: Path) -> None:
    _chmod_nofollow(str(root))
    for dirpath, dirnames, filenames in os.walk(root):
        for name in dirnames + filenames:
            _chmod_nofollow(os.path.join(dirpath, name))
        _chmod_nofollow(dirpath)
    shutil.rmtree(root, ignore_errors=True)


def _read_marker(root: Path) -> dict | None:
    p = root / MARKER
    try:
        fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
        with os.fdopen(fd, "rb") as f:
            d = json.loads(f.read(4096))
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    if not isinstance(d, dict) or d.get("tool") != PREFIX or d.get("version") != 1:
        return None
    if not isinstance(d.get("nonce"), str) or not isinstance(d.get("pid"), int):
        return None
    return d


def gc_workspaces(limit: int = 100, *, tempdir: Path | None = None) -> list[str]:
    """Recolhe workspaces abandonados. Só remove se marker válido + lock
    exclusivo adquirível; nunca segue symlinks, nunca remove dirs de outro uid,
    nunca remove activos (lock held). Devolve nomes removidos."""
    base = Path(tempdir or tempfile.gettempdir())
    removed: list[str] = []
    try:
        entries = list(os.scandir(base))
    except OSError:
        return removed
    for e in entries:
        if len(removed) >= limit:
            break
        if not e.name.startswith(PREFIX):
            continue
        try:
            if not e.is_dir(follow_symlinks=False):
                continue
            st = e.stat(follow_symlinks=False)
            if st.st_uid != os.getuid():
                continue
            root = Path(e.path)
            if (root / ".luna-conflict").exists():
                continue
            if _read_marker(root) is None:
                continue
            lock_path = root / LOCK
            lfd = os.open(lock_path, os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC)
        except OSError:
            continue
        try:
            try:
                fcntl.flock(lfd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                continue                     # workspace activo
            except OSError:
                continue                     # flock indisponível/não suportado
            # lock adquirido: owner não está vivo; revalidar marker/uid
            if _read_marker(root) is None:
                continue
            _force_rmtree(root)
            removed.append(e.name)
        finally:
            os.close(lfd)
    return removed


def _sha(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _under(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


@dataclass
class WorkspaceSandbox:
    source: Path
    mode: str
    root: Path
    baseline: dict[str, str] = field(default_factory=dict)
    baseline_dirs: set[str] = field(default_factory=set)
    baseline_inodes: dict[str, int] = field(default_factory=dict)
    baseline_ctime: dict[str, int] = field(default_factory=dict)
    skipped: list[str] = field(default_factory=list)
    symlinks: dict[str, str] = field(default_factory=dict)
    conflicts: list[str] = field(default_factory=list)
    excluded: tuple[Path, ...] = ()
    lock_fd: int = -1
    src_fd: int = -1
    gc_result: safefs.GCResult | None = None

    @classmethod
    def create(cls, source: Path, mode: str = "rw", *,
               max_files: int = MAX_FILES, max_bytes: int = MAX_BYTES,
               max_depth: int = MAX_DEPTH,
               exclude: tuple[Path, ...] = (),
               roots: tuple[Path, ...] | None = None) -> "WorkspaceSandbox":
        try:
            source = validate_workspace(source, roots=roots)
        except GuardError as e:
            raise WorkspaceError(f"workspace recusado: {e}") from e
        if mode not in ("ro", "rw"):
            raise WorkspaceError(f"workspace_mode inválido: {mode}")
        if not source.is_dir():
            raise WorkspaceError(f"workspace inexistente: {source}")
        home = Path.home().resolve()
        if source == Path("/") or source == home or source in home.parents:
            raise WorkspaceError("workspace /, HOME ou ascendente de HOME recusado")
        # GC conservador de markers de conflitos antigos do source
        gc_result = None
        try:
            gc_result = safefs.gc_artifacts(source, limit=100)
        except Exception:  # noqa: BLE001 - GC nunca impede o arranque
            pass
        root = Path(tempfile.mkdtemp(prefix=PREFIX))
        os.chmod(root, 0o700)
        ex = tuple(Path(x).resolve() for x in exclude)
        ws = cls(source=source, mode=mode, root=root, gc_result=gc_result,
                 excluded=ex)
        try:
            # lock primeiro: GC nunca remove um workspace com lock activo
            ws.lock_fd = os.open(root / LOCK,
                                 os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                                 0o600)
            fcntl.flock(ws.lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            marker = {"tool": PREFIX, "version": 1, "pid": os.getpid(),
                      "started": time.time(), "nonce": os.urandom(16).hex(),
                      "mode": mode, "source": str(source)}
            with open(root / MARKER, "x", encoding="utf-8") as f:
                json.dump(marker, f)
            ws.src_fd = safefs.open_root(source)
            ws._copy(max_files, max_bytes, max_depth)
        except Exception:
            ws.close(sync=False)
            raise
        return ws

    def _excluded(self, p: Path) -> bool:
        return any(_under(p, e) for e in self.excluded)

    def _copy(self, max_files: int, max_bytes: int, max_depth: int) -> None:
        n = 0
        total = 0
        for dirpath, dirnames, filenames in os.walk(self.source, followlinks=False):
            src_dir = Path(dirpath)
            if self._excluded(src_dir):
                dirnames[:] = []
                continue
            rel_dir = src_dir.relative_to(self.source)
            if len(rel_dir.parts) > max_depth:
                raise WorkspaceError("workspace excedeu profundidade máxima")
            dst_dir = self.root / rel_dir
            dst_dir.mkdir(parents=True, exist_ok=True)
            os.chmod(dst_dir, 0o700)
            if rel_dir.parts:
                self.baseline_dirs.add(str(rel_dir))
            # symlinks para directórios não são seguidos
            for name in list(dirnames):
                p = src_dir / name
                if name in (MARKER, LOCK) or self._excluded(p):
                    dirnames.remove(name)
                    continue
                if p.is_symlink():
                    dirnames.remove(name)
                    self._copy_symlink(p, dst_dir / name)
            for name in filenames:
                p = src_dir / name
                if name in (MARKER, LOCK) or self._excluded(p):
                    continue
                st = p.lstat()
                if stat.S_ISLNK(st.st_mode):
                    self._copy_symlink(p, dst_dir / name)
                    continue
                if not stat.S_ISREG(st.st_mode):
                    self.skipped.append(str(p.relative_to(self.source)))
                    continue
                if st.st_nlink > 1:
                    # Um hardlink não revela de onde vem o outro link; copiar o
                    # conteúdo poderia trazer dados externos. Fail-closed.
                    raise WorkspaceError(
                        f"workspace contém hardlink (st_nlink={st.st_nlink}): "
                        f"{p.relative_to(self.source)}")
                n += 1
                total += st.st_size
                if n > max_files or total > max_bytes:
                    raise WorkspaceError("workspace excedeu limites de ficheiros/bytes")
                rel = str(p.relative_to(self.source))
                dst = dst_dir / name
                shutil.copyfile(p, dst)
                self.baseline_inodes[rel] = st.st_ino
                os.chmod(dst, stat.S_IMODE(st.st_mode) & 0o777)
                self.baseline_ctime[rel] = dst.lstat().st_ctime_ns
                self.baseline[str(p.relative_to(self.source))] = _sha(dst)

    def _copy_symlink(self, src: Path, dst: Path) -> None:
        try:
            target = os.readlink(src)
            resolved = (src.parent / target).resolve() if not os.path.isabs(target) else Path(target).resolve()
            resolved.relative_to(self.source)
        except (OSError, ValueError):
            # Alvo externo/loop: não se segue nem se expõe o host. Mantém-se
            # um symlink pendente no mesmo caminho para que uma ferramenta que
            # o tente abrir falhe (em vez de o caminho desaparecer e o erro
            # ser confundido com "ficheiro inexistente").
            rel = str(src.relative_to(self.source))
            self.skipped.append(rel)
            try:
                os.symlink("/.luna-unavailable", dst)
                self.symlinks[rel] = "/.luna-unavailable"
            except OSError:
                pass
            return
        if self._excluded(resolved):
            self.skipped.append(str(src.relative_to(self.source)))
            return
        if os.path.isabs(target):
            # aponta para a cópia, não para o path original do host
            copy_target = self.root / resolved.relative_to(self.source)
            rel_target = os.path.relpath(copy_target, dst.parent)
            os.symlink(rel_target, dst)
        else:
            os.symlink(target, dst)
        self.symlinks[str(src.relative_to(self.source))] = target

    def _sync_symlink(self, p: Path, rel: str) -> None:
        cur = os.readlink(p)
        if self.symlinks.get(rel) == cur:
            return
        # symlink criado/alterado pela execução: só é write-back se resolver
        # dentro da árvore e o alvo for relativo.
        try:
            resolved = (p.parent / cur).resolve()
            resolved.relative_to(self.root.resolve())
            if os.path.isabs(cur):
                raise ValueError("alvo absoluto")
            safefs.symlink_at(self.src_fd, rel, cur)
            self.symlinks[rel] = cur
        except (OSError, ValueError, safefs.SafeFSError, safefs.Conflict) as e:
            self.conflicts.append(f"symlink novo/alterado recusado: {rel}: {type(e).__name__}")

    def _target(self, rel: str) -> Path:
        t = self.source / rel
        # a raiz e o pai têm de continuar dentro do source (sem symlink)
        if not _under(t.parent, self.source):
            raise WorkspaceError(f"write-back fora do workspace: {rel}")
        return t

    def sync(self) -> list[str]:
        """Write-back selectivo RW via directory FDs/openat2. Nunca segue
        symlinks nem escreve fora da raiz; hardlinks/symlinks => conflito."""
        if self.mode != "rw":
            return ["workspace ro não tem write-back"]
        self.conflicts = []
        if self.src_fd < 0:
            return ["workspace source fd fechado"]
        # Diretórios vazios criados pela execução também são output. Criar
        # primeiro os pais; a validação de conflito continua a ser por inode.
        link_dirs: list[Path] = []
        for dirpath, dirnames, _filenames in os.walk(self.root, followlinks=False):
            d = Path(dirpath)
            dirnames[:] = [n for n in dirnames if n not in (MARKER, LOCK)]
            for name in list(dirnames):
                p = d / name
                if p.is_symlink():
                    dirnames.remove(name)
                    link_dirs.append(p)
            rel_dir = d.relative_to(self.root)
            if not rel_dir.parts or str(rel_dir) in self.baseline_dirs:
                continue
            try:
                safefs.ensure_dir(self.src_fd, str(rel_dir))
            except safefs.Conflict as e:
                self.conflicts.append(str(e))
            except (OSError, safefs.SafeFSError) as e:
                self.conflicts.append(f"{rel_dir}: {type(e).__name__}")
        for p in link_dirs:
            try:
                rel = str(p.relative_to(self.root))
            except ValueError:
                continue
            self._sync_symlink(p, rel)
        blocked: set[str] = set()
        for rel, ino in self.baseline_inodes.items():
            try:
                st = os.stat(self.source / rel, follow_symlinks=False)
            except OSError:
                self.conflicts.append(f"ficheiro externo removido: {rel}")
                blocked.add(rel)
                continue
            if (not stat.S_ISREG(st.st_mode) or st.st_ino != ino
                    or st.st_nlink != 1):
                self.conflicts.append(f"inode externo substituído: {rel}")
                blocked.add(rel)
        present: set[str] = set()
        for dirpath, dirnames, filenames in os.walk(self.root, followlinks=False):
            d = Path(dirpath)
            for name in filenames:
                if name in (MARKER, LOCK):
                    continue
                p = d / name
                rel = str(p.relative_to(self.root))
                if p.is_symlink():
                    self._sync_symlink(p, rel)
                    continue
                st = p.lstat()
                if stat.S_ISFIFO(st.st_mode):
                    try:
                        safefs.fifo_at(self.src_fd, rel, self.baseline.get(rel))
                    except (OSError, safefs.SafeFSError, safefs.Conflict) as e:
                        self.conflicts.append(f"FIFO recusado: {rel}: {type(e).__name__}")
                    continue
                if not stat.S_ISREG(st.st_mode):
                    self.conflicts.append(f"tipo especial não sincronizado: {rel}")
                    continue
                present.add(rel)
                if rel in blocked:
                    continue
                h = _sha(p)
                # Um comando pode escrever exactamente o mesmo conteúdo (ex.:
                # `uname -r > k.txt` sobre k.txt já correcto). O ctime da
                # cópia prova que houve escrita; sem ele a validação perdia o
                # rasto da operação e um alvo pré-existente ficava "não provado".
                if self.baseline.get(rel) == h and self.baseline_ctime.get(rel) == st.st_ctime_ns:
                    continue
                try:
                    fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
                    try:
                        with os.fdopen(fd, "rb") as f:
                            data = f.read()
                    finally:
                        pass
                    safefs.atomic_update(self.src_fd, rel, data,
                                         stat.S_IMODE(st.st_mode), self.baseline.get(rel))
                except safefs.Conflict as e:
                    self.conflicts.append(str(e))
                except (OSError, safefs.SafeFSError) as e:
                    self.conflicts.append(f"{rel}: {type(e).__name__}")
        for rel in set(self.baseline) - present:
            copy_path = self.root / rel
            if copy_path.exists() or copy_path.is_symlink():
                self.conflicts.append(f"tipo substituiu ficheiro na cópia: {rel}")
                continue
            try:
                safefs.atomic_delete(self.src_fd, rel, self.baseline[rel])
            except safefs.Conflict as e:
                self.conflicts.append(str(e))
            except (OSError, safefs.SafeFSError) as e:
                self.conflicts.append(f"{rel}: {type(e).__name__}")
        return list(self.conflicts)

    def close(self, *, sync: bool = True, preserve_on_conflict: bool = False) -> list[str]:
        conflicts: list[str] = []
        if sync and self.mode == "rw":
            try:
                conflicts = self.sync()
            except Exception as e:  # noqa: BLE001 - cleanup deve continuar
                conflicts = [f"sync falhou: {type(e).__name__}"]
        if conflicts and preserve_on_conflict:
            # A cópia é a evidência do conflito. Fechar os FDs na mesma evita
            # locks/fugas, mas não apagar os bytes.
            if self.src_fd >= 0:
                try:
                    os.close(self.src_fd)
                except OSError:
                    pass
                self.src_fd = -1
            if self.lock_fd >= 0:
                try:
                    os.close(self.lock_fd)
                except OSError:
                    pass
                self.lock_fd = -1
            return conflicts
        _force_rmtree(self.root)
        if self.src_fd >= 0:
            try:
                os.close(self.src_fd)
            except OSError:
                pass
            self.src_fd = -1
        if self.lock_fd >= 0:
            try:
                os.close(self.lock_fd)
            except OSError:
                pass
            self.lock_fd = -1
        return conflicts
