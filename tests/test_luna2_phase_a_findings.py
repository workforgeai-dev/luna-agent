"""Fase A: regressões dos findings HIGH-01 e MEDIUM-02 e do fallback real.

Estes testes falham no commit auditado `b835a5e` e passam após a correção.
"""

from __future__ import annotations

import os
import stat

import pytest

from agent.mcp import safefs
from agent.mcp.workspace import WorkspaceSandbox


def test_recovery_artifacts_are_not_exposed_to_the_task(tmp_path):
    """HIGH-01: artefactos .luna-* não entram na cópia nem são apagados no sync."""
    src = tmp_path / "src"
    src.mkdir()
    (src / ".luna-sync-deadbeef").write_text("old")
    (src / ".luna-delete-deadbeef").write_text("old")
    (src / ".luna-artifact-deadbeef.json").write_text(
        '{"tool": "luna-mcp-artifact", "version": 1}'
    )
    sb = WorkspaceSandbox.create(src, "rw", roots=(tmp_path,))
    try:
        copied = {p.name for p in sb.root.iterdir()}
        assert not any(
            n.startswith((".luna-sync-", ".luna-delete-", ".luna-artifact-"))
            for n in copied
        )
        assert sb.sync() == []
        assert (src / ".luna-sync-deadbeef").read_text() == "old"
        assert (src / ".luna-delete-deadbeef").read_text() == "old"
        assert (src / ".luna-artifact-deadbeef.json").exists()
    finally:
        sb.close(sync=False)


def test_sync_new_directory_preserves_source_parent_mode(tmp_path):
    """MEDIUM-02: criar um diretório no source não pode alterar o pai."""
    src = tmp_path / "src"
    src.mkdir()
    os.chmod(src, 0o755)
    sb = WorkspaceSandbox.create(src, "rw", roots=(tmp_path,))
    try:
        (sb.root / "newdir").mkdir()
        (sb.root / "newdir" / "f.txt").write_text("x")
        assert sb.sync() == []
        assert stat.S_IMODE(src.stat().st_mode) == 0o755
        assert stat.S_IMODE((src / "newdir").stat().st_mode) == 0o700
        assert (src / "newdir" / "f.txt").read_text() == "x"
    finally:
        sb.close(sync=False)


def test_fallback_actually_traverses_and_refuses_symlink_component(
    tmp_path, monkeypatch
):
    """A4: com openat2 desligado, o fallback FD-relative é o caminho exercitado."""
    monkeypatch.setattr(safefs, "_OPENAT2", False)
    assert safefs.openat2_supported() is False
    src = tmp_path / "src"
    src.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    os.symlink(outside, src / "link")
    fd = safefs.open_root(src)
    try:
        with pytest.raises((OSError, safefs.SafeFSError)):
            safefs._openat2_dir(fd, "link")
        with pytest.raises((OSError, safefs.SafeFSError)):
            safefs.atomic_update(fd, "link/x", b"x", 0o600, None)
    finally:
        os.close(fd)
    assert not (outside / "x").exists()


def test_fallback_open_root_beneath_opens_relative_components(tmp_path, monkeypatch):
    """A4: o fallback abre caminhos legítimos componente-a-componente."""
    monkeypatch.setattr(safefs, "_OPENAT2", False)
    root = tmp_path / "root"
    root.mkdir()
    ws = root / "sub" / "ws"
    ws.mkdir(parents=True)
    (ws / "f.txt").write_text("ok")
    fd = safefs.open_root_beneath(ws, (root,))
    try:
        assert stat.S_ISDIR(os.fstat(fd).st_mode)
    finally:
        os.close(fd)


def test_sync_refuses_replaced_source_root(tmp_path):
    """HIGH-02: root substituído antes do sync não pode reportar sucesso."""
    src = tmp_path / "src"
    src.mkdir()
    (src / "keep.txt").write_text("old")
    sb = WorkspaceSandbox.create(src, "rw", roots=(tmp_path,))
    try:
        (sb.root / "keep.txt").write_text("new")
        os.rename(src, tmp_path / "moved")
        src.mkdir()
        conflicts = sb.sync()
        assert conflicts
        assert any("root" in c for c in conflicts)
        assert not (src / "keep.txt").exists()
        assert (tmp_path / "moved" / "keep.txt").read_text() == "old"
    finally:
        sb.close(sync=False)


def test_sync_detects_root_replaced_during_writeback(tmp_path, monkeypatch):
    """HIGH-02: troca do root a meio do sync não pode terminar em silêncio."""
    src = tmp_path / "src"
    src.mkdir()
    (src / "keep.txt").write_text("old")
    sb = WorkspaceSandbox.create(src, "rw", roots=(tmp_path,))
    try:
        (sb.root / "new.txt").write_text("new")
        real = safefs.atomic_update
        state = {"swapped": False}

        def swap_after_first_write(*args, **kwargs):
            result = real(*args, **kwargs)
            if not state["swapped"]:
                state["swapped"] = True
                os.rename(src, tmp_path / "moved")
                src.mkdir()
            return result

        monkeypatch.setattr(safefs, "atomic_update", swap_after_first_write)
        conflicts = sb.sync()
        assert conflicts
        assert any("root" in c for c in conflicts)
    finally:
        sb.close(sync=False)


def test_guard_error_on_reopened_inode_is_wrapped_as_workspace_error(
    tmp_path, monkeypatch
):
    """LOW-1: a revalidação de /proc/self/fd não pode deixar GuardError cru."""
    import agent.mcp.workspace as wsmod
    from agent.workspace_guard import WorkspaceError as GuardError

    real = wsmod.validate_workspace

    def fake(path, *, roots=None, state_roots=None):
        if str(path).startswith("/proc/self/fd/"):
            raise GuardError("swap de ancestral detectado")
        return real(path, roots=roots, state_roots=state_roots)

    monkeypatch.setattr(wsmod, "validate_workspace", fake)
    src = tmp_path / "src"
    src.mkdir()
    with pytest.raises(wsmod.WorkspaceError, match="abertura segura"):
        wsmod.WorkspaceSandbox.create(src, "rw", roots=(tmp_path,))
