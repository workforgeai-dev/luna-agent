"""Phase 7 closeout: Docling temp output stays on its explicit RW mount."""
from __future__ import annotations

from pathlib import Path

from agent.runtime_exec import _map_workspace_args


def test_cwd_is_still_mapped_to_private_workspace(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    assert _map_workspace_args([str(ws / "input.pdf")], ws) == ["/workspace/input.pdf"]


def test_explicit_writable_child_is_not_mapped_to_read_only_workspace(tmp_path):
    ws = tmp_path / "ws"
    out = ws / "luna-docling-output"
    out.mkdir(parents=True)
    argv = [str(ws / "input.pdf"), "--output", str(out)]
    mapped = _map_workspace_args(argv, ws, writable_roots=(out,))
    assert mapped == ["/workspace/input.pdf", "--output", str(out)]
    # o cwd continua mapeado; só o root RW explícito fica no caminho host
    assert mapped[0].startswith("/workspace/")


def test_writable_sibling_of_cwd_is_not_mapped(tmp_path):
    ws = tmp_path / "ws"
    out = tmp_path / "out"
    ws.mkdir(); out.mkdir()
    assert _map_workspace_args([str(out / "x.json")], ws, writable_roots=(out,)) == [
        str(out / "x.json")]
