"""P1-A.2: workspace isolado por servidor MCP, sem inodes partilhados.

Cada servidor recebe uma cópia privada do workspace. A cópia:
  - não preserva hardlinks (e recusa a admissão de ficheiros com st_nlink>1);
  - copia ficheiros regulares para inodes novos;
  - só preserva symlinks cujo alvo resolvido fica dentro da árvore;
  - ignora sockets/FIFOs/dispositivos;
  - impõe limites de ficheiros, bytes e profundidade.

RO: a cópia é bind-mounted read-only; é descartada no fim.
RW: o servidor escreve na cópia; `sync()` faz write-back selectivo com
deteção de conflitos por SHA-256/inode/ctime. Symlinks internos e FIFOs
validados são sincronizados; alvos externos, hardlinks e tipos não suportados
falham fechados. Crash/timeout descartam a cópia.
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
from ..workspace_guard import (
    WorkspaceError as GuardError,
    roots_from_env,
    validate_workspace,
)


class WorkspaceError(RuntimeError):
    pass


@dataclass(frozen=True)
class WorkspaceBinding:
    """Identidade imutável de um workspace MCP autorizado.

    Liga, no mesmo objecto, a task, a raiz canónica, o inode do directório e o
    conjunto de roots que autorizou a operação. O sandbox, a guarda de paths, o
    write-back e a lease verificam esta identidade; nenhum deles re-resolve o
    workspace por conta própria (MEDIUM-03).
    """

    task_id: str
    workspace: Path
    roots: tuple[Path, ...]
    state_roots: tuple[Path, ...]
    dev: int
    ino: int
    fingerprint: str

    @staticmethod
    def _stat_dir(path: Path) -> tuple[int, int]:
        """Abre sem seguir symlink e devolve o inode efectivo do directório."""
        fd = os.open(
            str(path),
            os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
        )
        try:
            st = os.fstat(fd)
        finally:
            os.close(fd)
        if not stat.S_ISDIR(st.st_mode):
            raise WorkspaceError(f"workspace não é directório: {path}")
        return st.st_dev, st.st_ino

    @classmethod
    def create(
        cls,
        workspace: Path,
        roots: tuple[Path, ...],
        *,
        task_id: str = "",
        state_roots: tuple[Path, ...] = (),
    ) -> "WorkspaceBinding":
        if not roots:
            raise WorkspaceError("sem raízes de workspace autorizadas")
        try:
            roots = tuple(Path(r).expanduser().resolve(strict=True) for r in roots)
        except OSError as e:
            raise WorkspaceError(f"raiz autorizada inválida: {e}") from e
        for r in roots:
            if not r.is_dir():
                raise WorkspaceError(f"raiz autorizada não é directório: {r}")
        p = Path(workspace).expanduser()
        if not p.is_absolute():
            raise WorkspaceError(f"workspace não absoluto: {workspace}")
        # lstat do componente final: um symlink no lugar do workspace não é a
        # identidade autorizada, mesmo que aponte para dentro das roots.
        try:
            st = os.lstat(p)
        except OSError as e:
            raise WorkspaceError(f"workspace inexistente/inacessível: {p}") from e
        if stat.S_ISLNK(st.st_mode):
            raise WorkspaceError(f"workspace é symlink: {p}")
        try:
            resolved = p.resolve(strict=True)
        except OSError as e:
            raise WorkspaceError(f"workspace não resolvido: {p}") from e
        try:
            validate_workspace(resolved, roots=roots, state_roots=state_roots)
        except GuardError as e:
            raise WorkspaceError(f"workspace recusado: {e}") from e
        dev, ino = cls._stat_dir(resolved)
        sr = tuple(Path(r).expanduser().resolve() for r in state_roots)
        raw = json.dumps(
            {
                "task_id": task_id,
                "workspace": str(resolved),
                "roots": [str(r) for r in roots],
                "state_roots": [str(r) for r in sr],
                "dev": dev,
                "ino": ino,
            },
            sort_keys=True,
        )
        return cls(
            task_id=task_id,
            workspace=resolved,
            roots=roots,
            state_roots=sr,
            dev=dev,
            ino=ino,
            fingerprint=hashlib.sha256(raw.encode()).hexdigest(),
        )

    def verify(self) -> None:
        """Falha fechado se o workspace deixou de ser o inode autorizado."""
        try:
            st = os.lstat(self.workspace)
        except OSError as e:
            raise WorkspaceError(
                f"workspace autorizado desapareceu: {self.workspace}"
            ) from e
        if stat.S_ISLNK(st.st_mode):
            raise WorkspaceError("workspace autorizado substituído por symlink")
        try:
            dev, ino = self._stat_dir(self.workspace)
        except OSError as e:
            raise WorkspaceError(f"workspace autorizado inacessível: {e}") from e
        if (dev, ino) != (self.dev, self.ino):
            raise WorkspaceError(
                "workspace autorizado substituído (inode diferente); "
                "autorização invalidada"
            )
        try:
            validate_workspace(
                self.workspace, roots=self.roots, state_roots=self.state_roots
            )
        except GuardError as e:
            raise WorkspaceError(f"workspace autorizado deixou de ser válido: {e}") from e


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
                continue  # workspace activo
            except OSError:
                continue  # flock indisponível/não suportado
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
    def create(
        cls,
        source: Path,
        mode: str = "rw",
        *,
        max_files: int = MAX_FILES,
        max_bytes: int = MAX_BYTES,
        max_depth: int = MAX_DEPTH,
        exclude: tuple[Path, ...] = (),
        roots: tuple[Path, ...] | None = None,
        state_roots: tuple[Path, ...] | None = None,
    ) -> "WorkspaceSandbox":
        try:
            source = validate_workspace(source, roots=roots, state_roots=state_roots)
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
        # Excluir o filho de topo que contém um protected root. Sem isto, uma
        # cópia de um ancestral ainda pode renomear/criar esse topo e o
        # write-back voltaria a introduzir state real no source (F1/R3).
        ex_set: set[Path] = set()
        for x in exclude:
            x = Path(x).resolve()
            if x == source:
                raise WorkspaceError("workspace é caminho protegido")
            if source in x.parents:
                # x está dentro do source: excluir o topo que o contém.
                rel = x.relative_to(source)
                ex_set.add(source / rel.parts[0])
            elif x in source.parents:
                # x é um state root acima de um projeto legítimo. O source
                # já é a fronteira; excluir x apagaria o próprio projeto.
                continue
            else:
                ex_set.add(x)
        ex = tuple(sorted(ex_set))
        ws = cls(source=source, mode=mode, root=root, gc_result=gc_result, excluded=ex)
        try:
            # lock primeiro: GC nunca remove um workspace com lock activo
            ws.lock_fd = os.open(
                root / LOCK,
                os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                0o600,
            )
            fcntl.flock(ws.lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            marker = {
                "tool": PREFIX,
                "version": 1,
                "pid": os.getpid(),
                "started": time.time(),
                "nonce": os.urandom(16).hex(),
                "mode": mode,
                "source": str(source),
            }
            with open(root / MARKER, "x", encoding="utf-8") as f:
                json.dump(marker, f)
            allowed_roots = tuple(
                Path(r).resolve() for r in (roots or roots_from_env())
            )
            try:
                ws.src_fd = safefs.open_root_beneath(source, allowed_roots)
                # Validar o inode efectivamente aberto, não o pathname que
                # pode ter sido trocado antes da abertura. /proc/self/fd é
                # resolvido para o objecto real; a cópia só começa se este
                # objecto continuar a passar a allowlist e as regras de
                # credenciais/state.
                try:
                    validate_workspace(
                        Path(f"/proc/self/fd/{ws.src_fd}"),
                        roots=allowed_roots,
                        state_roots=state_roots,
                    )
                except GuardError as e:
                    raise WorkspaceError(
                        f"abertura segura do workspace falhou: {e}"
                    ) from e
                pending = safefs.pending_writebacks(ws.src_fd)
                if pending:
                    # O receipt é prova de uma operação interrompida. Se a
                    # identidade gravada não for a deste workspace, ainda é
                    # motivo de recusa: nunca se interpreta um receipt ambíguo
                    # como sucesso nem se apaga evidência de outro workspace.
                    st = os.fstat(ws.src_fd)
                    for rec in safefs.pending_writeback_records(ws.src_fd):
                        if not rec:
                            continue
                        if rec.get("workspace") not in (None, str(source)):
                            raise WorkspaceError(
                                f"receipt de outro workspace ({pending[0]}); "
                                "resolução manual necessária"
                            )
                        if rec.get("dev") is not None and (
                            rec.get("dev"), rec.get("ino")
                        ) != (st.st_dev, st.st_ino):
                            raise WorkspaceError(
                                f"receipt com identidade de inode diferente "
                                f"({pending[0]}); resolução manual necessária"
                            )
                    raise WorkspaceError(
                        f"write-back interrompido ({pending[0]}); "
                        "resolução manual necessária"
                    )
            except safefs.SafeFSError as e:
                raise WorkspaceError(f"abertura segura do workspace falhou: {e}") from e
            ws._copy(max_files, max_bytes, max_depth)
        except Exception:
            ws.close(sync=False)
            raise
        return ws

    def _excluded(self, p: Path) -> bool:
        return any(_under(p, e) for e in self.excluded)

    def _excluded_lexical(self, p: Path) -> bool:
        """Exclusão para o próprio symlink, sem resolver o alvo."""
        p = Path(p)
        return any(p == e or e in p.parents for e in self.excluded)

    def _copy(self, max_files: int, max_bytes: int, max_depth: int) -> None:
        """Copia a árvore a partir do FD já aberto, sem re-resolver o pathname."""
        if self.src_fd < 0:
            raise WorkspaceError("source fd ausente")
        n = 0
        total = 0

        def _walk(parent_fd: int, rel_dir: str, depth: int) -> None:
            nonlocal n, total
            with os.scandir(parent_fd) as entries:
                for entry in entries:
                    name = entry.name
                    if name in (MARKER, LOCK):
                        continue
                    # Artefactos de recuperação do write-back pertencem ao
                    # source, não à task: copiá-los deixaria a task apagá-los
                    # e o sync removê-los-ia como baseline (HIGH-01).
                    if name.startswith(
                        (
                            safefs.ARTIFACT_PREFIX,
                            safefs.SYNC_PREFIX,
                            safefs.DELETE_PREFIX,
                            safefs.WRITEBACK_PREFIX,
                        )
                    ):
                        continue
                    rel = f"{rel_dir}/{name}" if rel_dir else name
                    p = self.source / rel
                    st = entry.stat(follow_symlinks=False)
                    dst = self.root / rel
                    if stat.S_ISLNK(st.st_mode):
                        # A exclusão do alvo não deve apagar o link: um link
                        # para protected fica pendente (inacessível), para que
                        # uma escrita não crie um ficheiro regular no seu lugar.
                        if self._excluded_lexical(p):
                            continue
                        self._copy_symlink_at(parent_fd, name, dst, rel)
                        continue
                    if self._excluded(p):
                        continue
                    if stat.S_ISDIR(st.st_mode):
                        child_fd = os.open(
                            name,
                            os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                            dir_fd=parent_fd,
                        )
                        try:
                            dst.mkdir(parents=True, exist_ok=True)
                            os.chmod(dst, 0o700)
                            self.baseline_dirs.add(rel)
                            if depth + 1 > max_depth:
                                raise WorkspaceError(
                                    "workspace excedeu profundidade máxima"
                                )
                            _walk(child_fd, rel, depth + 1)
                        finally:
                            os.close(child_fd)
                        continue
                    if not stat.S_ISREG(st.st_mode):
                        self.skipped.append(rel)
                        continue
                    if st.st_nlink > 1:
                        raise WorkspaceError(
                            f"workspace contém hardlink (st_nlink={st.st_nlink}): {rel}"
                        )
                    n += 1
                    total += st.st_size
                    if n > max_files or total > max_bytes:
                        raise WorkspaceError(
                            "workspace excedeu limites de ficheiros/bytes"
                        )
                    self.baseline_inodes[rel] = st.st_ino
                    self._copy_file_at(parent_fd, name, dst, st)
                    self.baseline_ctime[rel] = dst.lstat().st_ctime_ns
                    self.baseline[rel] = _sha(dst)

        _walk(self.src_fd, "", 0)

    def _copy_file_at(self, parent_fd: int, name: str, dst: Path, st) -> None:
        src_fd = os.open(
            name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=parent_fd
        )
        try:
            fst = os.fstat(src_fd)
            if not stat.S_ISREG(fst.st_mode) or fst.st_nlink != 1:
                raise WorkspaceError(f"tipo/inode inesperado ao copiar: {name}")
            with os.fdopen(src_fd, "rb") as fin, open(dst, "wb") as fout:
                src_fd = -1
                shutil.copyfileobj(fin, fout, 1024 * 1024)
            os.chmod(dst, stat.S_IMODE(st.st_mode) & 0o777)
        finally:
            if src_fd >= 0:
                os.close(src_fd)

    def _copy_symlink_at(self, parent_fd: int, name: str, dst: Path, rel: str) -> None:
        target = os.readlink(name, dir_fd=parent_fd)
        src = self.source / rel
        self._copy_symlink(src, dst, target=target)

    def _copy_symlink(self, src: Path, dst: Path, *, target: str | None = None) -> None:
        try:
            target = os.readlink(src) if target is None else target
            resolved = (
                (src.parent / target).resolve()
                if not os.path.isabs(target)
                else Path(target).resolve()
            )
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
            # O alvo está excluído do workspace privado. Preservar um symlink
            # pendente faz a operação falhar (não criar um ficheiro regular
            # novo no lugar do link nem expor o state real).
            rel = str(src.relative_to(self.source))
            self.skipped.append(rel)
            try:
                os.symlink("/.luna-unavailable", dst)
                self.symlinks[rel] = "/.luna-unavailable"
            except OSError:
                pass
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
            self.conflicts.append(
                f"symlink novo/alterado recusado: {rel}: {type(e).__name__}"
            )

    def _target(self, rel: str) -> Path:
        t = self.source / rel
        # a raiz e o pai têm de continuar dentro do source (sem symlink)
        if not _under(t.parent, self.source):
            raise WorkspaceError(f"write-back fora do workspace: {rel}")
        return t

    def sync(self) -> list[str]:
        """Write-back selectivo RW via directory FDs/openat2. Nunca segue
        symlinks nem escreve fora da raiz. Hardlinks e symlinks externos são
        conflito; symlinks internos são validados e FIFOs usam CAS."""
        if self.mode != "rw":
            return ["workspace ro não tem write-back"]
        self.conflicts = []
        if self.src_fd < 0:
            return ["workspace source fd fechado"]

        def _root_matches() -> bool:
            """O pathname actual ainda aponta para o inode capturado no create?"""
            try:
                fd_st = os.fstat(self.src_fd)
                path_st = os.stat(self.source, follow_symlinks=False)
            except OSError:
                return False
            return (fd_st.st_dev, fd_st.st_ino) == (path_st.st_dev, path_st.st_ino)

        if not _root_matches():
            self.conflicts.append("workspace source root mudou: write-back recusado")
            return list(self.conflicts)

        try:
            st_src = os.fstat(self.src_fd)
            receipt = safefs.begin_writeback(
                self.src_fd,
                workspace=str(self.source),
                identity=(st_src.st_dev, st_src.st_ino),
            )
        except OSError:
            self.conflicts.append("write-back receipt indisponível")
            return list(self.conflicts)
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
            # Nunca criar no source um caminho que a cópia excluiu
            # (state/protected): a execução pode criar esse nome na cópia.
            if self._excluded(self.source / rel_dir):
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
                st = safefs.stat_at(self.src_fd, rel)
            except OSError:
                self.conflicts.append(f"ficheiro externo removido: {rel}")
                blocked.add(rel)
                continue
            if not stat.S_ISREG(st.st_mode) or st.st_ino != ino or st.st_nlink != 1:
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
                if self._excluded(self.source / rel):
                    continue
                if p.is_symlink():
                    self._sync_symlink(p, rel)
                    continue
                st = p.lstat()
                if stat.S_ISFIFO(st.st_mode):
                    try:
                        safefs.fifo_at(self.src_fd, rel, self.baseline.get(rel))
                    except (OSError, safefs.SafeFSError, safefs.Conflict) as e:
                        self.conflicts.append(
                            f"FIFO recusado: {rel}: {type(e).__name__}"
                        )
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
                if (
                    self.baseline.get(rel) == h
                    and self.baseline_ctime.get(rel) == st.st_ctime_ns
                ):
                    continue
                try:
                    fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
                    try:
                        with os.fdopen(fd, "rb") as f:
                            data = f.read()
                    finally:
                        pass
                    safefs.atomic_update(
                        self.src_fd,
                        rel,
                        data,
                        stat.S_IMODE(st.st_mode),
                        self.baseline.get(rel),
                    )
                except safefs.Conflict as e:
                    self.conflicts.append(str(e))
                except (OSError, safefs.SafeFSError) as e:
                    self.conflicts.append(f"{rel}: {type(e).__name__}: {e}")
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
        # Diretórios baseline que deixaram de existir na cópia e ficaram
        # vazios no source são uma remoção de output explícita. Só se remove
        # o diretório vazio; um conteúdo externo é conflito e fica intacto.
        for rel_dir in sorted(
            self.baseline_dirs, key=lambda r: r.count(os.sep), reverse=True
        ):
            cp = self.root / rel_dir
            if cp.exists() or cp.is_symlink():
                continue  # diretório ainda presente na cópia
            try:
                safefs.rmdir_at(self.src_fd, rel_dir)
            except FileNotFoundError:
                continue
            except safefs.Conflict as e:
                self.conflicts.append(str(e))
            except OSError as e:
                self.conflicts.append(f"{rel_dir}: {type(e).__name__}")
        try:
            safefs.end_writeback(self.src_fd, receipt)
        except OSError:
            self.conflicts.append("write-back receipt não removido")
        if not _root_matches():
            self.conflicts.append("workspace source root mudou durante o write-back")
        return list(self.conflicts)

    def close(
        self, *, sync: bool = True, preserve_on_conflict: bool = False
    ) -> list[str]:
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
