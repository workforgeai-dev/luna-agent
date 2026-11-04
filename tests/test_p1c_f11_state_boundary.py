"""F1.1: a fronteira do state root não depende de `protected` do chamador."""

from __future__ import annotations

from pathlib import Path

import pytest

from agent import runtime_exec, tools
from agent.config import AgentConfig
from agent.mcp.sandbox import SandboxError, build_argv


def _state(tmp_path: Path) -> tuple[Path, Path, Path, Path]:
    state = tmp_path / "custom-state"
    auth = state / "authorization"
    p1 = state / "projects" / "p1"
    p2 = state / "projects" / "p2"
    auth.mkdir(parents=True)
    p1.mkdir(parents=True)
    p2.mkdir(parents=True)
    (state / "tasks").mkdir()
    (state / "checkpoints").mkdir()
    (auth / "scope.key").write_text("SYNTHETIC-F11-MARKER\n")
    (p1 / "local.txt").write_text("P1-LOCAL\n")
    (p2 / "secret.txt").write_text("P2-SECRET\n")
    return state, auth, p1, p2


def _prepare(tmp_path: Path, monkeypatch) -> tuple[Path, Path, Path, Path]:
    state, auth, p1, p2 = _state(tmp_path)
    AgentConfig(state_root=state).ensure()
    monkeypatch.setenv("AI_WORKSPACE_ROOTS", str(tmp_path))
    monkeypatch.delenv("AI_STATE", raising=False)
    return state, auth, p1, p2


def _run(argv, cwd, protected=()):
    lease = runtime_exec.issue_lease(
        task_id="f11", tool="f11", network="none", privileged=False, ttl=60, max_uses=1
    )
    return runtime_exec.execute(
        runtime_exec.ExecutionRequest(
            argv=tuple(argv),
            cwd=Path(cwd),
            timeout=15,
            tool="f11",
            task_id="f11",
            lease_id=lease,
            purpose="f11",
            protected=tuple(protected),
        )
    )


def test_runtime_empty_protected_refuses_ancestor_and_equal_state(
    tmp_path, monkeypatch
):
    state, _auth, _p1, _p2 = _prepare(tmp_path, monkeypatch)
    for cwd, argv in (
        (tmp_path, ["/bin/cat", "custom-state/authorization/scope.key"]),
        (state, ["/bin/cat", "authorization/scope.key"]),
    ):
        res = _run(argv, cwd, protected=())
        assert res.state in ("INVALID", "SANDBOX_REFUSED"), (
            cwd,
            res.state,
            res.refusal_reason,
        )
        assert "SYNTHETIC-F11-MARKER" not in res.stdout


def test_runtime_empty_protected_writeback_does_not_touch_state(tmp_path, monkeypatch):
    _state, auth, _p1, _p2 = _prepare(tmp_path, monkeypatch)
    res = _run(
        ["/bin/sh", "-c", "echo PWNED > custom-state/authorization/scope.key"],
        tmp_path,
        protected=(),
    )
    assert res.state in ("INVALID", "SANDBOX_REFUSED", "EXIT_NONZERO"), res.state
    assert (auth / "scope.key").read_text() == "SYNTHETIC-F11-MARKER\n"


def test_build_argv_direct_without_private_copy_or_protected_fails_closed(
    tmp_path, monkeypatch
):
    state, _auth, _p1, _p2 = _prepare(tmp_path, monkeypatch)
    with pytest.raises(SandboxError):
        build_argv(
            ["/bin/cat", "custom-state/authorization/scope.key"],
            cwd=tmp_path,
            protected=(),
            auto_mount_args=False,
        )
    with pytest.raises(SandboxError):
        build_argv(["/bin/true"], cwd=state, protected=(), auto_mount_args=False)


def test_build_argv_allows_legitimate_project_with_private_copy(tmp_path, monkeypatch):
    from agent.mcp.workspace import WorkspaceSandbox

    state, _auth, p1, _p2 = _prepare(tmp_path, monkeypatch)
    ws = WorkspaceSandbox.create(p1, "ro", roots=(tmp_path,), exclude=(state,))
    try:
        argv = build_argv(
            ["/bin/true"],
            cwd=p1,
            workspace_source=ws.root,
            protected=(),
            auto_mount_args=False,
        )
        assert argv
        ro_sources = [
            argv[i + 1]
            for i, arg in enumerate(argv)
            if arg == "--ro-bind" and i + 1 < len(argv)
        ]
        assert "/" not in ro_sources
    finally:
        ws.close(sync=False)


def test_legacy_bwrap_base_has_no_host_root_bind():
    argv = tools._bwrap_base("bwrap")
    assert "--ro-bind" in argv
    assert not any(arg == "/" for arg in argv)
    assert argv.count("--ro-bind") >= 1


def test_legacy_sandbox_argv_refuses_state_root_directly(tmp_path, monkeypatch):
    state, _auth, _p1, _p2 = _prepare(tmp_path, monkeypatch)
    assert tools._sandbox_argv("true", state) is None
    sbox, reason = tools._confine("true", state, ())
    assert sbox is None
    assert reason


def test_custom_state_project_is_allowed_but_other_project_is_not(
    tmp_path, monkeypatch
):
    _state_root, _auth, p1, p2 = _prepare(tmp_path, monkeypatch)
    res = _run(["/bin/cat", "local.txt"], p1)
    assert res.state == "OK", res.refusal_reason
    assert res.stdout == "P1-LOCAL\n"
    for arg in ("../p2/secret.txt", str(p2 / "secret.txt")):
        res = _run(["/bin/cat", arg], p1)
        assert "P2-SECRET" not in res.stdout, (arg, res.state, res.refusal_reason)


def test_multiple_registered_state_roots_are_all_enforced(tmp_path, monkeypatch):
    first = tmp_path / "state-one"
    second = tmp_path / "state-two"
    for root in (first, second):
        (root / "authorization").mkdir(parents=True)
        (root / "authorization" / "scope.key").write_text("SYNTHETIC-MULTI\n")
        AgentConfig(state_root=root).ensure()
    monkeypatch.setenv("AI_WORKSPACE_ROOTS", str(tmp_path))
    monkeypatch.delenv("AI_STATE", raising=False)
    for cwd, arg in (
        (tmp_path / "state-one", "authorization/scope.key"),
        (tmp_path / "state-two", "authorization/scope.key"),
    ):
        res = _run(["/bin/cat", arg], cwd, protected=())
        assert res.state in ("INVALID", "SANDBOX_REFUSED"), (
            cwd,
            res.state,
            res.refusal_reason,
        )
        assert "SYNTHETIC-MULTI" not in res.stdout


def test_empty_protected_symlink_and_dotdot_are_refused(tmp_path, monkeypatch):
    state, _auth, _p1, _p2 = _prepare(tmp_path, monkeypatch)
    link = tmp_path / "state-link"
    link.symlink_to(state, target_is_directory=True)
    for cwd in (link, tmp_path / "custom-state" / ".." / "custom-state"):
        res = _run(["/bin/cat", "authorization/scope.key"], cwd, protected=())
        assert res.state in ("INVALID", "SANDBOX_REFUSED"), (
            cwd,
            res.state,
            res.refusal_reason,
        )
        assert "SYNTHETIC-F11-MARKER" not in res.stdout


def test_empty_protected_descendant_is_refused(tmp_path, monkeypatch):
    state, _auth, _p1, _p2 = _prepare(tmp_path, monkeypatch)
    res = _run(
        ["/bin/cat", "../authorization/scope.key"], state / "tasks", protected=()
    )
    assert res.state in ("INVALID", "SANDBOX_REFUSED"), res.refusal_reason
    assert "SYNTHETIC-F11-MARKER" not in res.stdout


def test_auto_mount_argument_in_state_root_is_refused(tmp_path, monkeypatch):
    _state, auth, p1, _p2 = _prepare(tmp_path, monkeypatch)
    with pytest.raises(SandboxError):
        build_argv(
            ["/bin/cat", str(auth / "scope.key")],
            cwd=p1,
            protected=(),
            auto_mount_args=True,
        )
