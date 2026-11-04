"""P1-C P0 remediation: supervisor de jobs, lease, read-only e recuperação."""
from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from agent import runtime_exec
from agent.config import AgentConfig
from agent.contracts import TaskState
from agent.jobs import (JobManager, _read_lock, _read_unit, _worker_alive,
                        _proc_start_identity)
from agent import cgroup_supervisor as cg
from agent.taskmanager import TaskManager


def test_privileged_execution_requires_lease(tmp_path):
    res = runtime_exec.execute(runtime_exec.ExecutionRequest(
        argv=("/bin/true",), cwd=tmp_path, network="proxy",
        egress_hosts=("127.0.0.1",), egress_ports=(9,), tool="audit"))
    assert res.state == "SANDBOX_REFUSED"
    assert "lease" in res.refusal_reason.lower()


def test_lease_expiry_and_revocation(tmp_path):
    lease = runtime_exec.issue_lease(task_id="t", tool="audit",
                                     network="proxy", privileged=True, ttl=1,
                                     egress_hosts=("127.0.0.1",), egress_ports=(9,),
                                     allow_loopback=True)
    req = runtime_exec.ExecutionRequest(
        argv=("/bin/true",), cwd=tmp_path, network="proxy",
        egress_hosts=("127.0.0.1",), egress_ports=(9,), allow_loopback=True,
        tool="audit", task_id="t", lease_id=lease)
    assert runtime_exec.execute(req).state == "OK"
    runtime_exec.revoke_lease(lease)
    assert runtime_exec.execute(req).state == "SANDBOX_REFUSED"


def _lease(task="t", tool="audit", network="none"):
    return runtime_exec.issue_lease(task_id=task, tool=tool, network=network,
                                    privileged=(network != "none"), ttl=60)


def test_read_only_blocks_workspace_write(tmp_path):
    canary = tmp_path / "canary"
    res = runtime_exec.execute(runtime_exec.ExecutionRequest(
        argv=("sh", "-c", f"touch {canary}"), cwd=tmp_path,
        read_only_workspace=True, tool="audit", lease_id=_lease()))
    assert res.exit_code != 0
    assert not canary.exists()


def test_protected_state_mount_is_ro(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    canary = state / "canary"
    res = runtime_exec.execute(runtime_exec.ExecutionRequest(
        argv=("sh", "-c", f"touch {canary}"), cwd=tmp_path,
        protected=(state,), tool="audit", lease_id=_lease()))
    assert res.exit_code != 0
    assert not canary.exists()


def test_run_mark_preserves_task_identity(tmp_path):
    res = runtime_exec.execute(runtime_exec.ExecutionRequest(
        command="printf '%s' \"$LUNA_RUN\"", cwd=tmp_path,
        run_mark="task-abcd", tool="run", lease_id=_lease(tool="run")))
    assert res.state == "OK"
    assert res.stdout.startswith("task-abcd/")


def test_job_supervisor_uses_host_pid_and_cleans_lock(tmp_path, monkeypatch):
    # state real temporário, mas PYTHONPATH garante que o worker importa agent.
    repo = Path(__file__).resolve().parents[1]
    monkeypatch.setenv("PYTHONPATH", str(repo))
    cfg = AgentConfig(state_root=tmp_path / "state").ensure()
    tm = TaskManager(cfg)
    ws = tmp_path / "workspace"; ws.mkdir()
    task = tm.create("job terminal", working_directory=str(ws),
                     context={"job": 1})
    task.status = TaskState.COMPLETED
    tm.store.save(task)
    jm = JobManager(cfg)
    assert jm._spawn_worker_env(task.id, {}) is True
    lock = cfg.tasks_dir / f"{task.id}.worker"
    assert lock.is_file()
    pid, identity = _read_lock(lock)
    unit = _read_unit(lock)
    assert pid > 1
    assert unit.startswith("luna-job-")
    assert _worker_alive(pid, identity, unit=unit)
    assert cg.active(unit)
    assert cg.control_group(unit) is not None
    assert cg.limits(unit).get("memory.max") == "8589934592"
    deadline = time.time() + 60
    while lock.exists() and time.time() < deadline:
        time.sleep(0.1)
    assert not lock.exists()
    assert tm.get(task.id).status == TaskState.COMPLETED


def test_job_supervisor_refuses_without_sandbox(tmp_path, monkeypatch):
    from agent import tools
    monkeypatch.setattr(tools, "_SANDBOX_PROBE", False)
    monkeypatch.setattr(tools, "_SANDBOX_PROBE_REASON", "teste sem sandbox")
    cfg = AgentConfig(state_root=tmp_path / "state").ensure()
    jm = JobManager(cfg)
    assert jm._spawn_worker_env("missing", {}) is False


def test_job_cancel_terminates_host_worker_and_confirms(tmp_path):
    import signal
    import subprocess
    cfg = AgentConfig(state_root=tmp_path / "state").ensure()
    tm = TaskManager(cfg)
    ws = tmp_path / "workspace"; ws.mkdir()
    task = tm.create("cancelável", working_directory=str(ws),
                     context={"job": 1})
    task.status = TaskState.RUNNING
    tm.store.save(task)
    proc = subprocess.Popen(["sleep", "30"])
    lock = cfg.tasks_dir / f"{task.id}.worker"
    lock.write_text(f"{proc.pid}:{_proc_start_identity(proc.pid) or ''}:supervisor")
    jm = JobManager(cfg)
    try:
        out = jm.cancel(task.id)
        assert out is not None
        assert out.status == TaskState.CANCELLED
        proc.wait(timeout=3)
        assert proc.returncode is not None
        assert not lock.exists()
    finally:
        try:
            os.kill(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
