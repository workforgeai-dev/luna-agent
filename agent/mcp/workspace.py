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

import hashlib
import os
import shutil
import stat
import tempfile
from dataclasses import dataclass, field
from pathlib import Path


class WorkspaceError(RuntimeError):
    pass


MAX_FILES = 20000
MAX_BYTES = 512 * 1024 * 1024
MAX_DEPTH = 64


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
    skipped: list[str] = field(default_factory=list)
    symlinks: dict[str, str] = field(default_factory=dict)
    conflicts: list[str] = field(default_factory=list)

    @classmethod
    def create(cls, source: Path, mode: str = "rw", *,
               max_files: int = MAX_FILES, max_bytes: int = MAX_BYTES,
               max_depth: int = MAX_DEPTH) -> "WorkspaceSandbox":
        source = source.resolve()
        if mode not in ("ro", "rw"):
            raise WorkspaceError(f"workspace_mode inválido: {mode}")
        if not source.is_dir():
            raise WorkspaceError(f"workspace inexistente: {source}")
        home = Path.home().resolve()
        if source == Path("/") or source == home or source in home.parents:
            raise WorkspaceError("workspace /, HOME ou ascendente de HOME recusado")
        root = Path(tempfile.mkdtemp(prefix="luna-mcp-ws-"))
        os.chmod(root, 0o700)
        ws = cls(source=source, mode=mode, root=root)
        try:
            ws._copy(max_files, max_bytes, max_depth)
        except Exception:
            ws.close(sync=False)
            raise
        return ws

    def _copy(self, max_files: int, max_bytes: int, max_depth: int) -> None:
        n = 0
        total = 0
        for dirpath, dirnames, filenames in os.walk(self.source, followlinks=False):
            src_dir = Path(dirpath)
            rel_dir = src_dir.relative_to(self.source)
            if len(rel_dir.parts) > max_depth:
                raise WorkspaceError("workspace excedeu profundidade máxima")
            dst_dir = self.root / rel_dir
            dst_dir.mkdir(parents=True, exist_ok=True)
            os.chmod(dst_dir, 0o700)
            # symlinks para directórios não são seguidos
            for name in list(dirnames):
                p = src_dir / name
                if p.is_symlink():
                    dirnames.remove(name)
                    self._copy_symlink(p, dst_dir / name)
            for name in filenames:
                p = src_dir / name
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
                dst = dst_dir / name
                shutil.copyfile(p, dst)
                os.chmod(dst, stat.S_IMODE(st.st_mode) & 0o777)
                self.baseline[str(p.relative_to(self.source))] = _sha(dst)

    def _copy_symlink(self, src: Path, dst: Path) -> None:
        try:
            target = os.readlink(src)
            resolved = (src.parent / target).resolve() if not os.path.isabs(target) else Path(target).resolve()
            resolved.relative_to(self.source)
        except (OSError, ValueError):
            # alvo externo/loop: não entra na cópia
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

    def _target(self, rel: str) -> Path:
        t = self.source / rel
        # a raiz e o pai têm de continuar dentro do source (sem symlink)
        if not _under(t.parent, self.source):
            raise WorkspaceError(f"write-back fora do workspace: {rel}")
        return t

    def sync(self) -> list[str]:
        """Write-back selectivo RW. Devolve conflitos; nunca sobrescreve
        alterações externas. Só ficheiros regulares; symlinks novos são conflito."""
        if self.mode != "rw":
            return ["workspace ro não tem write-back"]
        self.conflicts = []
        present: set[str] = set()
        for dirpath, dirnames, filenames in os.walk(self.root, followlinks=False):
            d = Path(dirpath)
            for name in filenames:
                p = d / name
                rel = str(p.relative_to(self.root))
                if p.is_symlink():
                    cur = os.readlink(p)
                    if self.symlinks.get(rel) != cur:
                        self.conflicts.append(f"symlink novo/alterado não sincronizado: {rel}")
                    continue
                st = p.lstat()
                if not stat.S_ISREG(st.st_mode):
                    self.conflicts.append(f"tipo especial não sincronizado: {rel}")
                    continue
                present.add(rel)
                h = _sha(p)
                if self.baseline.get(rel) == h:
                    continue
                try:
                    target = self._target(rel)
                    if not _under(target.parent, self.source):
                        raise WorkspaceError("pai fora do workspace")
                    target.parent.mkdir(parents=True, exist_ok=True)
                    if not _under(target.parent, self.source):
                        raise WorkspaceError("pai mudou para fora do workspace")
                    cur = None
                    if target.exists() or target.is_symlink():
                        if target.is_symlink() or not target.is_file():
                            raise WorkspaceError("alvo não é ficheiro regular")
                        if target.lstat().st_nlink > 1:
                            raise WorkspaceError("alvo ganhou hardlink externo")
                        cur = _sha(target)
                    if rel in self.baseline:
                        if cur != self.baseline[rel]:
                            self.conflicts.append(f"conflito externo: {rel}")
                            continue
                    elif target.exists():
                        self.conflicts.append(f"novo ficheiro já existe: {rel}")
                        continue
                    fd, tmp = tempfile.mkstemp(prefix=".luna-sync-", dir=str(target.parent))
                    try:
                        with os.fdopen(fd, "wb") as out, p.open("rb") as inp:
                            shutil.copyfileobj(inp, out)
                        os.chmod(tmp, stat.S_IMODE(st.st_mode) & 0o777)
                        os.replace(tmp, target)
                    finally:
                        if os.path.exists(tmp):
                            os.unlink(tmp)
                except (OSError, WorkspaceError) as e:
                    self.conflicts.append(f"{rel}: {type(e).__name__}")
        for rel in set(self.baseline) - present:
            try:
                copy_path = self.root / rel
                if copy_path.exists() or copy_path.is_symlink():
                    self.conflicts.append(f"tipo substituiu ficheiro na cópia: {rel}")
                    continue
                target = self._target(rel)
                if not target.exists() and not target.is_symlink():
                    continue
                if target.is_symlink() or not target.is_file():
                    self.conflicts.append(f"remoção de alvo não regular: {rel}")
                    continue
                if target.lstat().st_nlink > 1:
                    self.conflicts.append(f"alvo com hardlink na remoção: {rel}")
                    continue
                if _sha(target) != self.baseline[rel]:
                    self.conflicts.append(f"conflito externo na remoção: {rel}")
                    continue
                target.unlink()
            except (OSError, WorkspaceError) as e:
                self.conflicts.append(f"{rel}: {type(e).__name__}")
        return list(self.conflicts)

    def close(self, *, sync: bool = True) -> list[str]:
        conflicts: list[str] = []
        if sync and self.mode == "rw":
            try:
                conflicts = self.sync()
            except Exception as e:  # noqa: BLE001 - cleanup deve continuar
                conflicts = [f"sync falhou: {type(e).__name__}"]
        def _force_rmtree(root: Path) -> None:
            try:
                os.chmod(root, 0o700)
            except OSError:
                pass
            for dirpath, dirnames, filenames in os.walk(root):
                for name in dirnames + filenames:
                    try:
                        os.chmod(os.path.join(dirpath, name), 0o700)
                    except OSError:
                        pass
                try:
                    os.chmod(dirpath, 0o700)
                except OSError:
                    pass
            shutil.rmtree(root, ignore_errors=True)
        _force_rmtree(self.root)
        return conflicts
