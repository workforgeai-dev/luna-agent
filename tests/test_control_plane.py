"""LUNA 2.0 Control Plane snapshot: read-only, sem autoridade, sem segredos."""
from __future__ import annotations

from pathlib import Path

from agent import control, missions
from agent.config import AgentConfig
from agent.taskmanager import TaskManager


def _cfg(tmp_path):
    return AgentConfig(state_root=tmp_path / "state").ensure()


def test_snapshot_of_queued_task_has_state_and_no_signature(tmp_path):
    cfg = _cfg(tmp_path)
    ws = tmp_path / "ws"; ws.mkdir()
    tm = TaskManager(cfg)
    task = tm.create("uma tarefa", working_directory=str(ws))
    snap = control.task_snapshot(cfg, task.id)
    assert snap["found"] is True
    assert snap["task"]["status"] == "QUEUED"
    assert snap["task"]["working_directory"] == str(ws.resolve())
    assert "signature" not in snap["mission"] if snap.get("mission") else True
    assert "scope_key" not in str(snap)
    assert "signature" not in str(snap).lower()


def test_snapshot_reports_bound_mission_and_survives_switch(tmp_path):
    cfg = _cfg(tmp_path)
    ws = tmp_path / "ws"; ws.mkdir()
    mission = missions.build_from_cli("objective=ler;tools=read_file;ttl=1h", config=cfg)
    missions.save(mission, cfg); missions.set_active(mission.mission_id, cfg)
    task = TaskManager(cfg).create("ler", working_directory=str(ws))
    other = missions.build_from_cli("objective=outra;tools=list_dir;ttl=1h", config=cfg)
    missions.save(other, cfg); missions.set_active(other.mission_id, cfg)
    snap = control.task_snapshot(cfg, task.id)
    assert snap["mission"]["mission_id"] == mission.mission_id
    assert snap["mission"]["bound"] is True
    assert "signature" not in snap["mission"]


def test_recent_tasks_is_bounded(tmp_path):
    cfg = _cfg(tmp_path)
    ws = tmp_path / "ws"; ws.mkdir()
    tm = TaskManager(cfg)
    for n in range(3):
        tm.create(f"t{n}", working_directory=str(ws))
    assert len(control.recent_tasks(cfg, 2)) == 2


def test_budget_snapshot_exposes_limits_and_redacts_validation(tmp_path):
    cfg = _cfg(tmp_path)
    ws = tmp_path / "ws"; ws.mkdir()
    task = TaskManager(cfg).create("b", working_directory=str(ws))
    task.context["budget"] = {"consumed": {"steps": 1}, "max_steps": 10,
                              "max_tokens": 99, "signature": "do-not-expose"}
    task.validation = {"verdict": "FAIL", "detail": "a password é SuperSecret99"}
    TaskManager(cfg).store.save(task)
    snap = control.task_snapshot(cfg, task.id)
    assert snap["budget"]["max_steps"] == 10
    assert snap["budget"]["max_tokens"] == 99
    assert "signature" not in snap["budget"]
    assert "SuperSecret99" not in str(snap["validation"])
