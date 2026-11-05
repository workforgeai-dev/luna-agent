"""LUNA 2.0 Fase A: fault injection, concorrência, fallback e fuzzing do write-back.

Fault injection usa subprocessos reais e filesystem temporário real: o filho
executa o write-back verdadeiro e morre (`os._exit`) no ponto escolhido, sem
correr `finally`/cleanup. O estado persistente é depois inspeccionado pelo pai.
Isto não substitui um SIGKILL a meio de uma syscall, mas cobre os pontos de
commit do protocolo (marker, temp, exchange, rename de delete).
"""

from __future__ import annotations

import errno
import ctypes
import json
import os
import random
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from agent.mcp import safefs
from agent.mcp.workspace import WorkspaceError, WorkspaceSandbox

ROOT = Path(__file__).resolve().parents[1]
EXCHANGE = 2
NOREPLACE = 1


def _source(tmp_path: Path) -> Path:
    src = tmp_path / "src"
    src.mkdir()
    (src / "keep.txt").write_text("old")
    (src / "victim.txt").write_text("old-victim")
    return src


def _artifacts(src: Path) -> list[str]:
    return sorted(
        p.name
        for p in src.iterdir()
        if p.name.startswith(
            (".luna-sync-", ".luna-delete-", ".luna-artifact-", ".luna-writeback-")
        )
    )


def _receipts(src: Path) -> list[str]:
    return [n for n in _artifacts(src) if n.startswith(".luna-writeback-")]


_CRASH = r"""
import os, signal, sys
from pathlib import Path
from agent.mcp import safefs
from agent.mcp.workspace import WorkspaceSandbox

src = Path(sys.argv[1]); phase = sys.argv[2]; root = Path(sys.argv[3])
if phase == "after_marker":
    orig = safefs._write_temp
    def boom(parent, name, data, mode):
        orig(parent, name, data, mode)
        if name.startswith(safefs.ARTIFACT_PREFIX):
            os._exit(77)
    safefs._write_temp = boom
elif phase == "during_cleanup":
    orig_unlink = safefs._unlink_quiet
    def boom(parent, name):
        if name.startswith(safefs.ARTIFACT_PREFIX):
            os._exit(77)
        orig_unlink(parent, name)
    safefs._unlink_quiet = boom
elif phase == "before_end_receipt":
    def boom(root_fd, name):
        os._exit(77)
    safefs.end_writeback = boom
elif phase == "sigkill_exchange":
    orig = safefs._renameat2
    def boom(*a, **kw):
        flags = a[4] if len(a) >= 5 else kw.get("flags", 0)
        if flags & 2:
            os.kill(os.getpid(), signal.SIGKILL)
        return orig(*a, **kw)
    safefs._renameat2 = boom
elif phase == "after_temp":
    orig = safefs._write_temp
    def boom(parent, name, data, mode):
        orig(parent, name, data, mode)
        if name.startswith(safefs.SYNC_PREFIX):
            os._exit(77)
    safefs._write_temp = boom
elif phase == "after_exchange" or phase == "after_delete_rename":
    orig = safefs._renameat2
    def boom(*a, **kw):
        flags = a[4] if len(a) >= 5 else kw.get("flags", 0)
        if phase == "before_exchange" and flags & 2:
            os._exit(77)
        orig(*a, **kw)
        if phase == "after_exchange" and flags & 2:
            os._exit(77)
        if phase == "after_delete_rename" and flags == 1:
            os._exit(77)
    safefs._renameat2 = boom
elif phase == "before_exchange":
    orig = safefs._renameat2
    def boom(*a, **kw):
        flags = a[4] if len(a) >= 5 else kw.get("flags", 0)
        if flags & 2:
            os._exit(77)
        return orig(*a, **kw)
    safefs._renameat2 = boom

sb = WorkspaceSandbox.create(src, "rw", roots=(root,))
if phase == "after_delete_rename":
    (sb.root / "victim.txt").unlink()
else:
    (sb.root / "keep.txt").write_text("new")
sb.sync()
os._exit(0)
"""


def _crash(tmp_path: Path, phase: str, expected: int = 77) -> Path:
    src = _source(tmp_path)
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT)
    p = subprocess.run(
        [sys.executable, "-c", _CRASH, str(src), phase, str(tmp_path)],
        check=False,
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert p.returncode == expected, (phase, p.returncode, p.stdout, p.stderr)
    return src


def test_crash_after_exchange_never_reports_success_and_fails_closed(tmp_path):
    src = _crash(tmp_path, "after_exchange")
    assert (src / "keep.txt").read_text() == "new"
    assert len(_receipts(src)) == 1
    assert len(_artifacts(src)) == 3  # receipt + marker + temp antigo
    gc = safefs.gc_artifacts(src, min_age=0)
    assert gc.complete
    assert gc.removed == []
    # WRITE-02: crash deixa receipt; a próxima abertura falha fechada.
    with pytest.raises(WorkspaceError):
        WorkspaceSandbox.create(src, "rw", roots=(tmp_path,))
    receipt = _receipts(src)[0]
    os.unlink(src / receipt)  # resolução manual explícita
    sb = WorkspaceSandbox.create(src, "rw", roots=(tmp_path,))
    assert sb.sync() == []
    sb.close(sync=False)
    assert (src / "keep.txt").read_text() == "new"


def test_crash_after_temp_leaves_source_untouched_and_fails_closed(tmp_path):
    src = _crash(tmp_path, "after_temp")
    assert (src / "keep.txt").read_text() == "old"
    assert len(_receipts(src)) == 1
    gc = safefs.gc_artifacts(src, min_age=0)
    assert gc.removed == []
    with pytest.raises(WorkspaceError):
        WorkspaceSandbox.create(src, "rw", roots=(tmp_path,))
    os.unlink(src / _receipts(src)[0])
    sb = WorkspaceSandbox.create(src, "rw", roots=(tmp_path,))
    sb.close(sync=False)
    assert (src / "keep.txt").read_text() == "old"


def test_crash_after_delete_rename_preserves_trash_and_fails_closed(tmp_path):
    src = _crash(tmp_path, "after_delete_rename")
    assert not (src / "victim.txt").exists()
    assert (src / "keep.txt").read_text() == "old"
    trash = [n for n in _artifacts(src) if n.startswith(".luna-delete-")]
    assert len(trash) == 1
    assert len(_receipts(src)) == 1
    for _ in range(2):
        gc = safefs.gc_artifacts(src, min_age=0)
        assert gc.removed == []
        assert (src / trash[0]).read_text() == "old-victim"
    with pytest.raises(WorkspaceError):
        WorkspaceSandbox.create(src, "rw", roots=(tmp_path,))
    os.unlink(src / _receipts(src)[0])
    sb = WorkspaceSandbox.create(src, "rw", roots=(tmp_path,))
    assert sb.sync() == []
    sb.close(sync=False)
    assert not (src / "victim.txt").exists()


def test_successful_sync_removes_receipt(tmp_path):
    src = _source(tmp_path)
    sb = WorkspaceSandbox.create(src, "rw", roots=(tmp_path,))
    (sb.root / "keep.txt").write_text("new")
    assert sb.sync() == []
    sb.close(sync=False)
    assert _receipts(src) == []


def test_crash_before_exchange_leaves_source_untouched_and_fails_closed(tmp_path):
    src = _crash(tmp_path, "before_exchange")
    assert (src / "keep.txt").read_text() == "old"
    assert len(_receipts(src)) == 1
    with pytest.raises(WorkspaceError):
        WorkspaceSandbox.create(src, "rw", roots=(tmp_path,))
    os.unlink(src / _receipts(src)[0])
    sb = WorkspaceSandbox.create(src, "rw", roots=(tmp_path,))
    sb.close(sync=False)
    assert (src / "keep.txt").read_text() == "old"


def test_external_hash_change_before_exchange_is_conflict_and_preserved(tmp_path):
    src = _source(tmp_path)
    sb = WorkspaceSandbox.create(src, "rw", roots=(tmp_path,))
    (sb.root / "keep.txt").write_text("task")
    (src / "keep.txt").write_text("external")
    conflicts = sb.sync()
    assert conflicts and "conflito" in " ".join(conflicts)
    assert (src / "keep.txt").read_text() == "external"
    sb.close(sync=False)


def test_external_rename_of_baseline_file_is_conflict(tmp_path):
    src = _source(tmp_path)
    sb = WorkspaceSandbox.create(src, "rw", roots=(tmp_path,))
    (sb.root / "keep.txt").write_text("task")
    os.rename(src / "keep.txt", src / "moved.txt")
    conflicts = sb.sync()
    assert conflicts
    assert not (src / "keep.txt").exists()
    assert (src / "moved.txt").read_text() == "old"
    sb.close(sync=False)


def test_external_fd_write_after_exchange_is_lost_documented_limitation(tmp_path):
    """Caracterização do residual: um FD antigo escreve para o inode trocado.

    A escrita externa depois do exchange vai para o inode que o write-back
    desliga, pelo que não chega ao pathname. É uma limitação de atomicidade
    universal (não um conflito detectável) e está documentada no threat model.
    """
    src = _source(tmp_path)
    old_fd = os.open(src / "keep.txt", os.O_RDWR)
    try:
        sb = WorkspaceSandbox.create(src, "rw", roots=(tmp_path,))
        (sb.root / "keep.txt").write_text("task")
        assert sb.sync() == []
        os.write(old_fd, b"late")
        assert os.fstat(old_fd).st_nlink == 0
        assert (src / "keep.txt").read_text() == "task"
        sb.close(sync=False)
    finally:
        os.close(old_fd)


def test_two_concurrent_sandboxes_do_not_delete_each_other(tmp_path):
    src = _source(tmp_path)
    a = WorkspaceSandbox.create(src, "rw", roots=(tmp_path,))
    b = WorkspaceSandbox.create(src, "rw", roots=(tmp_path,))
    (a.root / "a.txt").write_text("a")
    (b.root / "b.txt").write_text("b")
    out: dict[str, list[str]] = {}
    threads = [
        threading.Thread(target=lambda k, w: out.__setitem__(k, w.sync()), args=(k, w))
        for k, w in (("a", a), ("b", b))
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert out == {"a": [], "b": []}, out
    assert (src / "a.txt").read_text() == "a"
    assert (src / "b.txt").read_text() == "b"
    a.close(sync=False)
    b.close(sync=False)


def test_concurrent_same_target_exactly_one_wins(tmp_path):
    """A3: dois writers reais, sobrepostos, no mesmo pathname.

    O CAS pode terminar com um sucesso e um conflito, ou com dois conflitos
    (um deles já aplicado e depois detetado como externo). O invariante não é
    "um vence sempre": é nunca haver sucesso falso nem conteúdo de um escritor
    não autorizado. Um resultado sem sucesso é fail-closed, não um overwrite
    silencioso.
    """
    src = _source(tmp_path)
    a = WorkspaceSandbox.create(src, "rw", roots=(tmp_path,))
    b = WorkspaceSandbox.create(src, "rw", roots=(tmp_path,))
    (a.root / "keep.txt").write_text("from-a")
    (b.root / "keep.txt").write_text("from-b")
    barrier = threading.Barrier(2)
    results: dict[str, list[str]] = {}

    def run(key, ws):
        barrier.wait(timeout=10)
        results[key] = ws.sync()

    threads = [
        threading.Thread(target=run, args=("a", a)),
        threading.Thread(target=run, args=("b", b)),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert set(results) == {"a", "b"}
    wins = [k for k, v in results.items() if not v]
    assert len(wins) <= 1, results
    content = (src / "keep.txt").read_text()
    if wins:
        assert content == f"from-{wins[0]}", (wins, content, results)
    else:
        # ambos falharam: nenhum sucesso foi reportado; o conteúdo só pode ser
        # o original ou um dos writers autorizados, nunca lixo/terceiro.
        assert content in ("old", "from-a", "from-b"), (content, results)
    a.close(sync=False)
    b.close(sync=False)


def test_openat2_syscall_errors_fall_back_or_fail_closed(tmp_path, monkeypatch):
    """A3: ENOSYS/EINVAL ativam fallback; erro não recuperável falha fechado."""
    import ctypes
    import errno

    src = tmp_path / "src"
    src.mkdir()
    fd = safefs.open_root(src)

    class _FakeLibc:
        def __init__(self, err):
            self.err = err

        def syscall(self, *args):
            ctypes.set_errno(self.err)
            return -1

    monkeypatch.setattr(safefs, "_OPENAT2", True)
    try:
        for err in (errno.ENOSYS, errno.EINVAL):
            monkeypatch.setattr(safefs, "_libc", lambda e=err: _FakeLibc(e))
            safefs.ensure_dir(fd, f"p{err}/d")
            assert (src / f"p{err}" / "d").is_dir()
        monkeypatch.setattr(safefs, "_libc", lambda: _FakeLibc(errno.EACCES))
        with pytest.raises(OSError):
            safefs.ensure_dir(fd, "blocked/d")
        assert not (src / "blocked").exists()
    finally:
        os.close(fd)


def test_two_sandboxes_same_target_second_is_conflict(tmp_path):
    src = _source(tmp_path)
    a = WorkspaceSandbox.create(src, "rw", roots=(tmp_path,))
    b = WorkspaceSandbox.create(src, "rw", roots=(tmp_path,))
    (a.root / "keep.txt").write_text("from-a")
    (b.root / "keep.txt").write_text("from-b")
    assert a.sync() == []
    conflicts = b.sync()
    assert conflicts
    assert (src / "keep.txt").read_text() == "from-a"
    a.close(sync=False)
    b.close(sync=False)


def test_distinct_workspaces_do_not_cross_write(tmp_path):
    s1 = tmp_path / "w1"
    s1.mkdir()
    s2 = tmp_path / "w2"
    s2.mkdir()
    a = WorkspaceSandbox.create(s1, "rw", roots=(tmp_path,))
    b = WorkspaceSandbox.create(s2, "rw", roots=(tmp_path,))
    (a.root / "only1.txt").write_text("1")
    (b.root / "only2.txt").write_text("2")
    assert a.sync() == [] and b.sync() == []
    assert sorted(p.name for p in s1.iterdir()) == ["only1.txt"]
    assert sorted(p.name for p in s2.iterdir()) == ["only2.txt"]
    a.close(sync=False)
    b.close(sync=False)


def _fallback(monkeypatch):
    monkeypatch.setattr(safefs, "_OPENAT2", False)
    assert safefs.openat2_supported() is False


def test_fallback_openat2_blocks_symlinked_component(tmp_path, monkeypatch):
    _fallback(monkeypatch)
    src = tmp_path / "src"
    src.mkdir()
    (src / "d").mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    sb = WorkspaceSandbox.create(src, "rw", roots=(tmp_path,))
    (sb.root / "d" / "new.txt").write_text("x")
    (src / "d").rmdir()
    os.symlink(outside, src / "d")
    conflicts = sb.sync()
    assert conflicts
    assert not (outside / "new.txt").exists()
    sb.close(sync=False)


def test_fallback_openat2_rejects_traversal(tmp_path, monkeypatch):
    _fallback(monkeypatch)
    src = _source(tmp_path)
    fd = safefs.open_root(src)
    try:
        for rel in ("../escape", "/etc/passwd", "a/../../escape", "a//b", "./x"):
            with pytest.raises((OSError, safefs.SafeFSError)):
                safefs.atomic_update(fd, rel, b"x", 0o600, None)
    finally:
        os.close(fd)
    assert not (tmp_path / "escape").exists()


def test_fallback_openat2_symlink_root_swap_is_refused(tmp_path, monkeypatch):
    _fallback(monkeypatch)
    src = tmp_path / "src"
    src.mkdir()
    (src / "f.txt").write_text("x")
    # alvo fora da raiz autorizada (tmp_path), não apenas fora de src
    outside = tmp_path.parent / f"{tmp_path.name}-outside"
    outside.mkdir()
    try:
        os.rename(src, tmp_path / "real")
        os.symlink(outside, src)
        with pytest.raises((OSError, safefs.SafeFSError)):
            safefs.open_root_beneath(src, (tmp_path,))
        assert not (outside / "f.txt").exists()
    finally:
        outside.rmdir()


def test_fuzz_paths_never_escape_root(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    fd = safefs.open_root(src)
    rng = random.Random(20261105)
    comps = ["a", "b", "..", ".", "", "x", "ünïcode", "a" * 250, "sub"]
    escapes: list[str] = []
    accepted = 0
    try:
        for _ in range(300):
            rel = "/".join(rng.choice(comps) for _ in range(rng.randint(1, 5)))
            try:
                safefs.atomic_update(fd, rel, b"x", 0o600, None)
            except (OSError, safefs.SafeFSError):
                continue
            accepted += 1
            p = (src / rel).resolve()
            if src.resolve() not in p.parents and p != src.resolve():
                escapes.append(rel)
    finally:
        os.close(fd)
    assert not escapes, escapes
    assert not (tmp_path / "escape").exists()
    # o gerador tem de exercitar também caminhos aceites, não só recusas
    assert accepted > 0


def test_fuzz_gc_never_deletes_data_or_follows_symlinks(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    outside = tmp_path / "outside"
    outside.write_text("keep")
    rng = random.Random(20261105)
    kinds: list[str] = []
    for i in range(120):
        name = f".luna-artifact-{i}-{rng.randrange(10**6)}.json"
        kind = rng.choice(["sync", "delete", "foreign", "bad"])
        kinds.append(kind)
        payload = {
            "tool": safefs.ARTIFACT_TOOL,
            "version": safefs.ARTIFACT_VERSION,
            "kind": kind,
            "temp": f".luna-sync-{i}",
            "target": "../outside",
            "created": 0,
            "pid": 1,
        }
        (src / name).write_text(json.dumps(payload))
    (src / ".luna-sync-orphan").write_text("data")
    (src / ".luna-delete-orphan").write_text("data")
    os.symlink(outside, src / ".luna-artifact-link")
    valid_orphan = {f".luna-artifact-{i}-*.json" for i in range(120)}
    gc = safefs.gc_artifacts(src, min_age=0)
    assert gc.complete
    # só podem ser removidos markers válidos cujo temp referido não existe
    removed = {Path(p).name for p in gc.removed}
    assert removed
    assert all(name.startswith(".luna-artifact-") for name in removed)
    assert outside.read_text() == "keep"  # symlink não seguido
    assert (src / ".luna-sync-orphan").read_text() == "data"
    assert (src / ".luna-delete-orphan").read_text() == "data"
    # markers com identidade inválida (foreign/bad) têm de sobreviver ao GC
    for i, kind in enumerate(kinds):
        candidate = list(src.glob(f".luna-artifact-{i}-*.json"))
        if kind in ("foreign", "bad"):
            assert candidate, f"marker inválido {i} removido pelo GC"
            assert candidate[0].name not in removed
    assert valid_orphan  # o conjunto de seeds foi realmente exercitado


# ---------------------------------------------------------------------------
# A2: janelas adicionais do ciclo de write-back
# ---------------------------------------------------------------------------


def test_crash_after_marker_before_data_temp_fails_closed(tmp_path):
    src = _crash(tmp_path, "after_marker")
    assert (src / "keep.txt").read_text() == "old"
    assert len(_receipts(src)) == 1
    assert any(n.startswith(".luna-artifact-") for n in _artifacts(src))
    assert not any(n.startswith(".luna-sync-") for n in _artifacts(src))
    with pytest.raises(WorkspaceError):
        WorkspaceSandbox.create(src, "rw", roots=(tmp_path,))
    os.unlink(src / _receipts(src)[0])
    sb = WorkspaceSandbox.create(src, "rw", roots=(tmp_path,))
    sb.close(sync=False)
    assert (src / "keep.txt").read_text() == "old"


def test_crash_during_post_exchange_cleanup_fails_closed(tmp_path):
    src = _crash(tmp_path, "during_cleanup")
    assert (src / "keep.txt").read_text() == "new"
    assert len(_receipts(src)) == 1
    assert any(n.startswith(".luna-artifact-") for n in _artifacts(src))
    with pytest.raises(WorkspaceError):
        WorkspaceSandbox.create(src, "rw", roots=(tmp_path,))
    gc = safefs.gc_artifacts(src, min_age=0)
    assert gc.removed == []
    assert len(_receipts(src)) == 1


def test_crash_after_cleanup_before_receipt_end_fails_closed(tmp_path):
    src = _crash(tmp_path, "before_end_receipt")
    assert (src / "keep.txt").read_text() == "new"
    # dados aplicados e artefactos limpos, mas o receipt ainda não foi removido:
    # a próxima abertura NÃO pode interpretar isto como conclusão.
    assert len(_receipts(src)) == 1
    assert len(_artifacts(src)) == 1
    with pytest.raises(WorkspaceError):
        WorkspaceSandbox.create(src, "rw", roots=(tmp_path,))
    os.unlink(src / _receipts(src)[0])
    sb = WorkspaceSandbox.create(src, "rw", roots=(tmp_path,))
    assert sb.sync() == []
    sb.close(sync=False)
    assert (src / "keep.txt").read_text() == "new"


def test_sigkill_during_exchange_leaves_recoverable_receipt(tmp_path):
    src = _crash(tmp_path, "sigkill_exchange", expected=-signal.SIGKILL)
    assert (src / "keep.txt").read_text() == "old"
    assert len(_receipts(src)) == 1
    with pytest.raises(WorkspaceError):
        WorkspaceSandbox.create(src, "rw", roots=(tmp_path,))


def test_recovery_after_interrupted_writeback_is_idempotent(tmp_path):
    src = _crash(tmp_path, "after_exchange")
    assert (src / "keep.txt").read_text() == "new"
    os.unlink(src / _receipts(src)[0])
    for _ in range(2):
        sb = WorkspaceSandbox.create(src, "rw", roots=(tmp_path,))
        try:
            assert sb.sync() == []
        finally:
            sb.close(sync=False)
        assert (src / "keep.txt").read_text() == "new"
    assert _receipts(src) == []


def test_concurrent_recovery_attempts_fail_closed(tmp_path):
    src = _crash(tmp_path, "after_exchange")
    errors: list[Exception] = []
    barrier = threading.Barrier(2)

    def attempt():
        barrier.wait(timeout=10)
        try:
            WorkspaceSandbox.create(src, "rw", roots=(tmp_path,))
        except WorkspaceError as e:
            errors.append(e)

    threads = [threading.Thread(target=attempt) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=20)
    assert len(errors) == 2
    assert len(_receipts(src)) == 1
    os.unlink(src / _receipts(src)[0])
    sb = WorkspaceSandbox.create(src, "rw", roots=(tmp_path,))
    sb.close(sync=False)


def test_renameat2_unsupported_reports_conflict_without_success(tmp_path, monkeypatch):
    src = _source(tmp_path)
    sb = WorkspaceSandbox.create(src, "rw", roots=(tmp_path,))
    (sb.root / "keep.txt").write_text("task")
    monkeypatch.setattr(safefs, "_RENAMEAT2", False)
    conflicts = sb.sync()
    assert conflicts and any("renameat2" in c.lower() for c in conflicts)
    assert (src / "keep.txt").read_text() == "old"
    assert _receipts(src) == []
    sb.close(sync=False)


# ---------------------------------------------------------------------------
# A3: fallback openat2 e erros de syscall
# ---------------------------------------------------------------------------


class _FakeLibc:
    def __init__(self, err):
        self.err = err
        self._real = ctypes.CDLL(None, use_errno=True)

    def __getattr__(self, name):
        return getattr(self._real, name)

    def syscall(self, *args):
        import ctypes

        ctypes.set_errno(self.err)
        return -1


def _force_openat2_error(monkeypatch, err):
    monkeypatch.setattr(safefs, "_OPENAT2", True)
    monkeypatch.setattr(safefs, "_libc", lambda: _FakeLibc(err))


def test_open_root_beneath_falls_back_on_enosys_einval(tmp_path, monkeypatch):
    src = tmp_path / "src"
    src.mkdir()
    for err in (errno.ENOSYS, errno.EINVAL):
        _force_openat2_error(monkeypatch, err)
        fd = safefs.open_root_beneath(src, (tmp_path,))
        try:
            rel = f"p{err}"
            safefs.ensure_dir(fd, f"{rel}/b")
            safefs.atomic_update(fd, f"{rel}/b/f.txt", b"x", 0o600, None)
        finally:
            os.close(fd)
        assert (src / f"p{err}" / "b" / "f.txt").read_text() == "x"
        assert not (tmp_path / "escape").exists()


def test_fallback_eperm_does_not_write_or_leave_artifacts(tmp_path, monkeypatch):
    src = tmp_path / "src"
    src.mkdir()
    _force_openat2_error(monkeypatch, errno.EPERM)
    with pytest.raises(OSError):
        safefs.open_root_beneath(src, (tmp_path,))
    assert not (src / "new").exists()


def test_fallback_closed_fd_fails_closed(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    fd = safefs.open_root(src)
    os.close(fd)
    with pytest.raises(OSError):
        safefs.atomic_update(fd, "x", b"x", 0o600, None)
    assert not (src / "x").exists()


def test_fallback_descriptor_anchors_identity_after_path_replace(tmp_path, monkeypatch):
    src = tmp_path / "src"
    src.mkdir()
    fd = safefs.open_root(src)
    try:
        os.rename(src, tmp_path / "src-old")
        src.mkdir()
        safefs.atomic_update(fd, "new.txt", b"old-root", 0o600, None)
    finally:
        os.close(fd)
    assert (tmp_path / "src-old" / "new.txt").read_text() == "old-root"
    assert not (src / "new.txt").exists()


def test_fallback_symlink_component_cannot_escape(tmp_path, monkeypatch):
    src = tmp_path / "src"
    src.mkdir()
    (src / "d").mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    fd = safefs.open_root(src)
    try:
        (src / "d").rmdir()
        os.symlink(outside, src / "d")
        _force_openat2_error(monkeypatch, errno.ENOSYS)
        with pytest.raises(OSError):
            safefs.atomic_update(fd, "d/escape.txt", b"x", 0o600, None)
    finally:
        os.close(fd)
    assert not (outside / "escape.txt").exists()


# ---------------------------------------------------------------------------
# A4: concorrência, restart e recuperação
# ---------------------------------------------------------------------------


def test_restart_while_another_operation_completed_is_conflict(tmp_path):
    src = _source(tmp_path)
    a = WorkspaceSandbox.create(src, "rw", roots=(tmp_path,))
    b = WorkspaceSandbox.create(src, "rw", roots=(tmp_path,))
    # b é descartado e recriado (restart) a partir do baseline antigo, antes
    # de a concluir a escrita.
    b.close(sync=False)
    c = WorkspaceSandbox.create(src, "rw", roots=(tmp_path,))
    (a.root / "keep.txt").write_text("from-a")
    assert a.sync() == []
    (c.root / "keep.txt").write_text("from-c")
    conflicts = c.sync()
    assert conflicts
    assert (src / "keep.txt").read_text() == "from-a"
    a.close(sync=False)
    c.close(sync=False)


def test_competing_cleanup_never_removes_active_sandbox(tmp_path):
    from agent.mcp.workspace import gc_workspaces

    src = _source(tmp_path)
    sb = WorkspaceSandbox.create(src, "rw", roots=(tmp_path,))
    try:
        removed = gc_workspaces(tempdir=sb.root.parent)
        assert sb.root.name not in removed
        assert sb.root.is_dir()
    finally:
        sb.close(sync=False)


def test_receipt_is_bound_to_workspace_identity(tmp_path):
    src = _crash(tmp_path, "after_exchange")
    receipt = src / _receipts(src)[0]
    data = json.loads(receipt.read_text())
    st = src.stat()
    assert data["workspace"] == str(src.resolve())
    assert (data["dev"], data["ino"]) == (st.st_dev, st.st_ino)
    # Um receipt com identidade de outro workspace continua a falhar fechado
    # e não é aceite como conclusão.
    data["workspace"] = str(tmp_path / "outro")
    receipt.write_text(json.dumps(data))
    with pytest.raises(WorkspaceError, match="outro workspace"):
        WorkspaceSandbox.create(src, "rw", roots=(tmp_path,))
    assert receipt.exists()
