"""F1.2: a fronteira central não pode ser substituída por argumentos do chamador."""

from __future__ import annotations

from pathlib import Path

import pytest

from agent import runtime_exec
from agent.config import AgentConfig
from agent.mcp.client import McpError, StdioClient
from agent.mcp.sandbox import Mount, SandboxError, build_argv
from agent.mcp.workspace import WorkspaceError, WorkspaceSandbox
from agent.taskmanager import TaskManager
from agent.workspace_guard import WorkspaceError as GuardError
from agent.workspace_guard import validate_workspace


def _make_state(tmp_path: Path, name: str) -> Path:
    state = tmp_path / name
    (state / "authorization").mkdir(parents=True)
    (state / "authorization" / "scope.key").write_text("SYNTHETIC-F12\n")
    return state


def test_explicit_empty_roots_do_not_disable_central(tmp_path, monkeypatch):
    state = _make_state(tmp_path, "state")
    AgentConfig(state_root=state).ensure()
    monkeypatch.setenv("AI_WORKSPACE_ROOTS", str(tmp_path))
    with pytest.raises(GuardError):
        validate_workspace(state, roots=(tmp_path,), state_roots=())


def test_other_config_root_cannot_be_ignored(tmp_path, monkeypatch):
    state1 = _make_state(tmp_path, "state-one")
    state2 = _make_state(tmp_path, "state-two")
    AgentConfig(state_root=state1).ensure()
    AgentConfig(state_root=state2).ensure()
    monkeypatch.setenv("AI_WORKSPACE_ROOTS", str(tmp_path))
    with pytest.raises(GuardError):
        validate_workspace(state2, roots=(tmp_path,), state_roots=(state1,))


def test_taskmanager_a_rejects_cwd_in_state_b(tmp_path, monkeypatch):
    state1 = _make_state(tmp_path, "state-one")
    state2 = _make_state(tmp_path, "state-two")
    cfg1 = AgentConfig(state_root=state1).ensure()
    AgentConfig(state_root=state2).ensure()
    monkeypatch.setenv("AI_WORKSPACE_ROOTS", str(tmp_path))
    with pytest.raises(ValueError):
        TaskManager(cfg1).create("synthetic", working_directory=str(state2))


def test_workspace_sandbox_empty_explicit_roots_still_rejects_state(tmp_path):
    state = _make_state(tmp_path, "state")
    AgentConfig(state_root=state).ensure()
    with pytest.raises(WorkspaceError):
        WorkspaceSandbox.create(state, "ro", roots=(tmp_path,), state_roots=())


def test_explicit_mount_of_state_is_refused(tmp_path, monkeypatch):
    state = _make_state(tmp_path, "state")
    AgentConfig(state_root=state).ensure()
    work = tmp_path / "work"
    work.mkdir()
    copy = tmp_path / "copy"
    copy.mkdir()
    monkeypatch.setenv("AI_WORKSPACE_ROOTS", str(tmp_path))
    with pytest.raises(SandboxError):
        build_argv(
            ["/bin/cat", "/state/authorization/scope.key"],
            cwd=work,
            workspace_source=copy,
            mounts=(Mount(state, "/state", "ro"),),
            auto_mount_args=False,
        )


def test_agent_config_state_root_is_immutable(tmp_path):
    state = _make_state(tmp_path, "state")
    cfg = AgentConfig(state_root=state)
    with pytest.raises(AttributeError):
        cfg.state_root = tmp_path / "other"


def test_mcp_host_spawn_requires_explicit_test_api():
    with pytest.raises(McpError):
        StdioClient(["cat"], env={}, isolate=False)
    c = StdioClient(["cat"], env={}, isolate=False, allow_host_spawn=True)
    c.stop()


def test_runtime_empty_protected_still_refuses_registered_state(tmp_path, monkeypatch):
    state = _make_state(tmp_path, "state")
    AgentConfig(state_root=state).ensure()
    monkeypatch.setenv("AI_WORKSPACE_ROOTS", str(tmp_path))
    lease = runtime_exec.issue_lease(
        task_id="f12", tool="f12", network="none", privileged=False, ttl=60, max_uses=1
    )
    res = runtime_exec.execute(
        runtime_exec.ExecutionRequest(
            argv=("/bin/cat", "state/authorization/scope.key"),
            cwd=tmp_path,
            timeout=15,
            tool="f12",
            task_id="f12",
            lease_id=lease,
            purpose="f12",
            protected=(),
            state_roots=(),
        )
    )
    assert res.state in ("INVALID", "SANDBOX_REFUSED"), res.refusal_reason
    assert "SYNTHETIC-F12" not in res.stdout
