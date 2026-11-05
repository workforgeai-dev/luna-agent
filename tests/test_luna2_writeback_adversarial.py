"""Fase 3 LUNA 2.0: regressões adversariais de write-back."""
from __future__ import annotations

import os
from pathlib import Path

from agent.mcp.workspace import WorkspaceSandbox


def _source(tmp_path):
    src = tmp_path / "src"; src.mkdir()
    (src / "dir").mkdir()
    (src / "dir" / "keep.txt").write_text("old")
    return src


def test_deleted_directory_is_removed_when_empty(tmp_path):
    src = _source(tmp_path)
    sandbox = WorkspaceSandbox.create(src, "rw")
    (sandbox.root / "dir" / "keep.txt").unlink()
    (sandbox.root / "dir").rmdir()
    conflicts = sandbox.sync()
    assert not conflicts, conflicts
    assert not (src / "dir").exists()
    sandbox.close(sync=False)


def test_deleted_directory_with_external_content_is_preserved(tmp_path):
    src = _source(tmp_path)
    sandbox = WorkspaceSandbox.create(src, "rw")
    (sandbox.root / "dir" / "keep.txt").unlink()
    (sandbox.root / "dir").rmdir()
    (src / "dir" / "external.txt").write_text("external")
    conflicts = sandbox.sync()
    assert conflicts
    assert (src / "dir" / "external.txt").read_text() == "external"
    sandbox.close(sync=False)


def test_safefs_rejects_dotdot_relative_to_source(tmp_path):
    import pytest
    from agent.mcp import safefs
    src = _source(tmp_path)
    fd = safefs.open_root(src)
    try:
        with pytest.raises((OSError, safefs.SafeFSError)):
            safefs.atomic_update(fd, "../escape", b"x", 0o644, None)
    finally:
        os.close(fd)
    assert not (tmp_path / "escape").exists()


def test_external_symlink_created_after_capture_fails_closed(tmp_path):
    src = _source(tmp_path)
    outside = tmp_path / "outside"; outside.write_text("protected")
    sandbox = WorkspaceSandbox.create(src, "rw")
    (sandbox.root / "evil").symlink_to(outside)
    conflicts = sandbox.sync()
    assert conflicts
    assert outside.read_text() == "protected"
    sandbox.close(sync=False)


def test_close_without_sync_removes_private_copy(tmp_path):
    src = _source(tmp_path)
    sandbox = WorkspaceSandbox.create(src, "rw")
    root = sandbox.root
    assert root.exists()
    sandbox.close(sync=False)
    assert not root.exists()
