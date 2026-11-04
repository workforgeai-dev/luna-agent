"""P1-C Fase 3: cgroup v2/systemd supervision — processos reais."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest

from agent import cgroup_supervisor as cs


def _require_cgroup():
    ok, why = cs.available()
    if not ok:
        pytest.fail(f"cgroup/systemd indisponível: {why}")


def test_scope_has_limits_and_kills_setsid_tree(tmp_path):
    _require_cgroup()
    unit = cs.unit_for("tree")
    log = tmp_path / "scope.log"
    p = cs.start_supervisor(
        ["sh", "-c", "setsid sleep 30 & sleep 30"],
        unit=unit, env=dict(os.environ), cwd=Path.cwd(), log_path=log)
    try:
        cg = cs.control_group(unit)
        assert cg is not None
        assert cg.name == unit
        lim = cs.limits(unit)
        assert lim.get("memory.max") == "8589934592"
        assert lim.get("pids.max") == "2048"
        assert lim.get("cpu.max", "").startswith("200000 ")
        assert cs.populated(unit) == 1
        procs = [int(x) for x in (cg / "cgroup.procs").read_text().split()]
        assert procs
        ok, evidence = cs.kill(unit)
        assert ok, evidence
        assert cs.active(unit) is False
        assert cs.control_group(unit) is None
        # O descendente setsid está no cgroup do scope e foi atingido.
        for pid in procs:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                continue
            try:
                state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
            except OSError:
                continue
            if state == "Z":
                continue
            raise AssertionError(f"processo sobreviveu ao cgroup.kill: {pid}")
    finally:
        cs.kill(unit)
        try:
            p.wait(timeout=2)
        except Exception:
            pass


def test_scope_identity_is_validated(tmp_path):
    _require_cgroup()
    assert cs.control_group("luna-job-invalido/../x.scope") is None
    assert cs.active("nao-e-uma-unit.scope") is False
    assert cs.unit_for("task/../../x").startswith("luna-job-")
    assert cs.unit_for("x").endswith(".scope")


def test_start_refuses_without_systemd(monkeypatch, tmp_path):
    monkeypatch.setattr(cs, "available", lambda: (False, "sem user manager"))
    with pytest.raises(cs.CgroupError):
        cs.start_supervisor(["true"], unit="luna-job-x.scope",
                            env=dict(os.environ), cwd=tmp_path,
                            log_path=tmp_path / "log")


def test_job_cancel_uses_unit_and_confirms(tmp_path):
    from agent.config import AgentConfig
    from agent.contracts import TaskState
    from agent.taskmanager import TaskManager
    from agent.jobs import JobManager, _proc_start_identity
    _require_cgroup()
    cfg = AgentConfig(state_root=tmp_path / "state").ensure()
    tm = TaskManager(cfg)
    ws = tmp_path / "workspace"; ws.mkdir()
    task = tm.create("cgroup cancel", working_directory=str(ws),
                     context={"job": 1})
    task.status = TaskState.RUNNING
    tm.store.save(task)
    unit = cs.unit_for(task.id)
    p = cs.start_supervisor(["sleep", "30"], unit=unit, env=dict(os.environ),
                            cwd=Path.cwd(), log_path=tmp_path / "log")
    try:
        lock = cfg.tasks_dir / f"{task.id}.worker"
        # o PID do cliente systemd-run é host; a unit é a identidade
        lock.write_text(f"{p.pid}:{_proc_start_identity(p.pid) or ''}:supervisor:{unit}")
        out = JobManager(cfg).cancel(task.id)
        assert out is not None and out.status == TaskState.CANCELLED
        assert cs.active(unit) is False
        assert not lock.exists()
    finally:
        cs.kill(unit)
        try:
            p.wait(timeout=2)
        except Exception:
            pass
