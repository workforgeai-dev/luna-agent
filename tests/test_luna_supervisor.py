from __future__ import annotations

import json
from pathlib import Path

import importlib.util

import pytest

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


def test_missing_session_triggers_recovery_instead_of_done(tmp_path, monkeypatch):
    monkeypatch.setattr(mod, "STATE_DIR", tmp_path)
    starts = []
    checkpoints = iter([None, {"phase": "phase-loss", "status": "DONE"}])
    agents = iter([None, {"id": "recovered", "pid": None, "status": "busy"}])

    monkeypatch.setattr(mod, "start_claude", lambda prompt, *, name, phase: starts.append((name, phase)) or ("initial" if len(starts) == 1 else "recovered"))
    monkeypatch.setattr(mod, "agents", lambda: [])
    monkeypatch.setattr(mod, "find_agent", lambda sid: next(agents))
    monkeypatch.setattr(mod, "read_checkpoint", lambda phase, kind="done": next(checkpoints) if kind == "done" else None)
    monkeypatch.setattr(mod, "run_cmd", lambda argv, timeout=15.0: type("P", (), {"stdout": ""})())
    monkeypatch.setattr(mod, "git_fingerprint", lambda: "git")
    monkeypatch.setattr(mod, "process_snapshot", lambda pid: ("", ""))
    monkeypatch.setattr(mod, "has_active_children", lambda pid: False)
    monkeypatch.setattr(mod, "stop_claude", lambda sid: None)
    monkeypatch.setattr(mod.time, "sleep", lambda seconds: None)

    assert mod.supervisor_run("phase-loss", "test", idle_seconds=1, stall_seconds=1, max_restarts=1) == 0
    assert starts == [("luna:phase-loss", "phase-loss"), ("luna:phase-loss:recovery1", "phase-loss")]
    state = mod.load_state("phase-loss")
    assert state["status"] == "DONE"
    assert state["restart_count"] == 1


@pytest.mark.parametrize("ended", ["stopped", "done"])
def test_ended_session_without_status_triggers_recovery(tmp_path, monkeypatch, ended):
    # sessão terminada fica listada como {"state": "stopped"|"done"} sem "status": antes o
    # supervisor via status "" e ficava em loop sem recovery (closeout 2026-10-05, CLOSEOUT-LH2);
    # no arranque vem {"state": "working"} sem "status" e isso NÃO é stall (CLOSEOUT-LH3)
    monkeypatch.setattr(mod, "STATE_DIR", tmp_path)
    starts = []
    checkpoints = iter([None, None, {"phase": "phase-stop", "status": "DONE"}])
    agents = iter([{"id": "initial", "state": "working"}, {"id": "initial", "state": ended},
                   {"id": "recovered", "pid": None, "status": "busy"}])

    monkeypatch.setattr(mod, "start_claude", lambda prompt, *, name, phase: starts.append((name, phase)) or ("initial" if len(starts) == 1 else "recovered"))
    monkeypatch.setattr(mod, "agents", lambda: [])
    monkeypatch.setattr(mod, "find_agent", lambda sid: next(agents))
    monkeypatch.setattr(mod, "read_checkpoint", lambda phase, kind="done": next(checkpoints) if kind == "done" else None)
    monkeypatch.setattr(mod, "run_cmd", lambda argv, timeout=15.0: type("P", (), {"stdout": ""})())
    monkeypatch.setattr(mod, "git_fingerprint", lambda: "git")
    monkeypatch.setattr(mod, "process_snapshot", lambda pid: ("", ""))
    monkeypatch.setattr(mod, "has_active_children", lambda pid: False)
    monkeypatch.setattr(mod, "stop_claude", lambda sid: None)
    monkeypatch.setattr(mod.time, "sleep", lambda seconds: None)

    assert mod.supervisor_run("phase-stop", "test", idle_seconds=1, stall_seconds=1, max_restarts=1) == 0
    assert starts == [("luna:phase-stop", "phase-stop"), ("luna:phase-stop:recovery1", "phase-stop")]
    state = mod.load_state("phase-stop")
    assert state["status"] == "DONE"
    assert state["restart_count"] == 1


def test_missing_session_fails_after_restart_budget(tmp_path, monkeypatch):
    monkeypatch.setattr(mod, "STATE_DIR", tmp_path)
    monkeypatch.setattr(mod, "start_claude", lambda prompt, *, name, phase: "initial")
    monkeypatch.setattr(mod, "agents", lambda: [])
    monkeypatch.setattr(mod, "find_agent", lambda sid: None)
    monkeypatch.setattr(mod, "run_cmd", lambda argv, timeout=15.0: type("P", (), {"stdout": ""})())
    monkeypatch.setattr(mod, "git_fingerprint", lambda: "git")

    assert mod.supervisor_run("phase-fail", "test", idle_seconds=1, stall_seconds=1, max_restarts=0) == 2
    state = mod.load_state("phase-fail")
    assert state["status"] == "FAILED"
    assert state["stall_reason"].startswith("Claude session disappeared")


def test_checkpoint_status_must_match_kind(tmp_path, monkeypatch):
    monkeypatch.setattr(mod, "STATE_DIR", tmp_path)
    mod.checkpoint_path("p", "done").write_text(json.dumps({"phase": "p", "status": "FAILED"}))
    mod.checkpoint_path("p", "failed").write_text(json.dumps({"phase": "p", "status": "DONE"}))
    assert mod.read_checkpoint("p", "done") is None
    assert mod.read_checkpoint("p", "failed") is None
    mod.checkpoint_path("p", "done").write_text(json.dumps({"phase": "p", "status": "DONE"}))
    assert mod.read_checkpoint("p", "done") == {"phase": "p", "status": "DONE"}


def test_lock_follows_state_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(mod, "STATE_DIR", tmp_path)
    fh = mod.acquire_lock()
    try:
        assert Path(fh.name) == tmp_path / "supervisor.lock"
    finally:
        fh.close()


def _done_imediato(tmp_path, monkeypatch, phase):
    monkeypatch.setattr(mod, "STATE_DIR", tmp_path)
    monkeypatch.setattr(mod, "start_claude", lambda prompt, *, name, phase: "sid")
    monkeypatch.setattr(mod, "agents", lambda: [])
    monkeypatch.setattr(mod, "find_agent", lambda sid: {"id": "sid", "pid": None, "status": "busy"})
    monkeypatch.setattr(mod, "read_checkpoint",
                        lambda p, kind="done": {"phase": phase, "status": "DONE"} if kind == "done" else None)
    monkeypatch.setattr(mod, "run_cmd", lambda argv, timeout=15.0: type("P", (), {"stdout": ""})())
    monkeypatch.setattr(mod, "git_fingerprint", lambda: "git")
    monkeypatch.setattr(mod, "stop_claude", lambda sid: None)


def test_done_sem_verify_fica_marcado_como_declaracao_do_worker(tmp_path, monkeypatch):
    _done_imediato(tmp_path, monkeypatch, "pv0")
    assert mod.supervisor_run("pv0", "t", idle_seconds=1, stall_seconds=1, max_restarts=0) == 0
    state = mod.load_state("pv0")
    assert state["status"] == "DONE"
    assert state["verification"]["verified"] is False


def test_done_do_worker_com_verify_a_falhar_nao_e_done(tmp_path, monkeypatch):
    _done_imediato(tmp_path, monkeypatch, "pv1")
    assert mod.supervisor_run("pv1", "t", idle_seconds=1, stall_seconds=1, max_restarts=0,
                              verify="exit 3") == 2
    state = mod.load_state("pv1")
    assert state["status"] == "VERIFY_FAILED"
    assert state["verification"] == {"verified": False, "cmd": "exit 3", "exit": 3, "tail": ""}


def test_done_do_worker_com_verify_a_passar_e_done(tmp_path, monkeypatch):
    _done_imediato(tmp_path, monkeypatch, "pv2")
    assert mod.supervisor_run("pv2", "t", idle_seconds=1, stall_seconds=1, max_restarts=0,
                              verify="true") == 0
    state = mod.load_state("pv2")
    assert state["status"] == "DONE"
    assert state["verification"]["verified"] is True
