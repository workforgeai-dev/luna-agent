from __future__ import annotations

import json
from pathlib import Path

import importlib.util

path = Path(__file__).parents[1] / "bin" / "luna-supervisor"
spec = importlib.util.spec_from_loader("luna_supervisor", importlib.machinery.SourceFileLoader("luna_supervisor", str(path)))
assert spec and spec.loader
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def test_parse_session_id_from_backgrounded_output():
    assert mod.parse_session_id("backgrounded · a4ba67bc\nclaude attach a4ba67bc") == "a4ba67bc"


def test_log_fingerprint_changes_when_output_changes():
    assert mod.log_fingerprint("abc") != mod.log_fingerprint("abd")


def test_log_fingerprint_ignores_terminal_color_codes():
    assert mod.log_fingerprint("[31mabc[0m") == mod.log_fingerprint("abc")


def test_state_is_json_serializable(tmp_path, monkeypatch):
    monkeypatch.setattr(mod, "STATE_DIR", tmp_path)
    state = {"phase": "test", "status": "RUNNING", "session_id": "x"}
    mod.save_state(state)
    loaded = mod.load_state("test")
    assert loaded["phase"] == "test"
    json.dumps(loaded)


def test_process_snapshot_unknown_pid():
    stat, args = mod.process_snapshot(999999999)
    assert stat == ""
    assert args == ""
