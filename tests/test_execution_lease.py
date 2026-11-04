"""Missão 5.9: ExecutionLease universal e não contornável."""
from __future__ import annotations

import time
from pathlib import Path

import pytest

from agent import runtime_exec


def _lease(**kw):
    base = dict(task_id="task-a", tool="audit", network="none",
                privileged=False, ttl=60, max_uses=4)
    base.update(kw)
    return runtime_exec.issue_lease(**base)


def _req(tmp_path, **kw):
    base = dict(argv=("/bin/true",), cwd=tmp_path, tool="audit",
                task_id="task-a")
    base.update(kw)
    return runtime_exec.ExecutionRequest(**base)


def test_local_execution_without_lease_refused(tmp_path):
    r = runtime_exec.execute(_req(tmp_path))
    assert r.state == "SANDBOX_REFUSED"
    assert "lease" in r.refusal_reason.lower()


def test_expired_lease_refused(tmp_path):
    lid = _lease(ttl=1)
    time.sleep(1.1)
    r = runtime_exec.execute(_req(tmp_path, lease_id=lid))
    assert r.state == "SANDBOX_REFUSED"
    assert "expirada" in r.refusal_reason.lower()


def test_revoked_lease_refused(tmp_path):
    lid = _lease()
    runtime_exec.revoke_lease(lid)
    r = runtime_exec.execute(_req(tmp_path, lease_id=lid))
    assert r.state == "SANDBOX_REFUSED"
    assert "revogada" in r.refusal_reason.lower()


def test_wrong_task_tool_workspace_refused(tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    lid = _lease(task_id="task-b", tool="other",
                 workspace=str(other.resolve()))
    for req in (
        _req(tmp_path, lease_id=lid),                         # task errada
        _req(tmp_path, lease_id=lid, task_id="task-b"),       # tool errada
        _req(tmp_path, lease_id=lid, task_id="task-b", tool="other"),
    ):
        r = runtime_exec.execute(req)
        assert r.state == "SANDBOX_REFUSED"


def test_args_hash_and_network_escalation_refused(tmp_path):
    good = runtime_exec.args_hash({"x": 1})
    lid = _lease(args_hash=good)
    assert runtime_exec.execute(_req(tmp_path, lease_id=lid,
                                     args_hash=good, params={"x": 1})).state == "OK"
    r = runtime_exec.execute(_req(tmp_path, lease_id=lid,
                                 args_hash=runtime_exec.args_hash({"x": 2})))
    assert r.state == "SANDBOX_REFUSED"
    l2 = _lease(privileged=False, network="none")
    r2 = runtime_exec.execute(_req(
        tmp_path, lease_id=l2, network="proxy",
        egress_hosts=("127.0.0.1",), egress_ports=(9,), allow_loopback=True))
    assert r2.state == "SANDBOX_REFUSED"


def test_replay_and_reuse_limits(tmp_path):
    lid = _lease(max_uses=1)
    assert runtime_exec.execute(_req(tmp_path, lease_id=lid)).state == "OK"
    r = runtime_exec.execute(_req(tmp_path, lease_id=lid))
    assert r.state == "SANDBOX_REFUSED"
    assert "reutilizada" in r.refusal_reason.lower()


def test_forged_unknown_lease_refused(tmp_path):
    r = runtime_exec.execute(_req(tmp_path, lease_id="forjada"))
    assert r.state == "SANDBOX_REFUSED"
    assert "inválida" in r.refusal_reason.lower()


def test_revocation_racing_execution(tmp_path):
    lid = _lease(max_uses=4)
    runtime_exec.revoke_lease(lid)
    for _ in range(3):
        assert runtime_exec.execute(_req(tmp_path, lease_id=lid)).state == "SANDBOX_REFUSED"


def test_tool_path_without_lease_refused(tmp_path):
    # O caminho media usa o mesmo executor; sem lease na ToolContext não corre.
    from agent import mediatools
    from agent.tools import ToolContext
    p = tmp_path / "a.mp3"
    p.write_bytes(b"x")
    ctx = ToolContext(tmp_path.resolve(), timeout=5)
    ctx.lease_id = ""
    ctx.tool_name = "media_probe"
    ok, _info, err = mediatools._probe_json(p, ctx)
    assert not ok
    assert "lease" in err.lower()


def test_consume_current_lease_is_atomic(tmp_path):
    lid = _lease(max_uses=1)
    import threading
    sucessos = []
    barreira = threading.Barrier(12)

    def worker():
        barreira.wait()
        with runtime_exec.lease_context(lid):
            err = runtime_exec.consume_current_lease(tool="audit", task_id="task-a")
            if not err:
                sucessos.append(1)

    ts = [threading.Thread(target=worker) for _ in range(12)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert len(sucessos) == 1


def test_mcp_requires_lease_and_consumes(tmp_path):
    from agent.mcp.client import McpProcessDied, StdioClient
    runtime_exec._disable_test_leases()
    c = StdioClient(["cat"], env={}, isolate=False, allow_host_spawn=True)
    try:
        with pytest.raises(McpProcessDied):
            c.start()
    finally:
        c.stop()
    lid = _lease(tool="mcp", max_uses=1)
    with runtime_exec.lease_context(lid, task_id="task-a", tool="mcp"):
        c1 = StdioClient(["cat"], env={}, isolate=False, allow_host_spawn=True)
        c1.start()
        c1.stop()
    # max_uses=1: a mesma lease já não pode iniciar outro servidor
    with runtime_exec.lease_context(lid, task_id="task-a", tool="mcp"):
        c2 = StdioClient(["cat"], env={}, isolate=False, allow_host_spawn=True)
        with pytest.raises(McpProcessDied):
            c2.start()
        c2.stop()


def test_test_fallback_is_explicit(tmp_path):
    from agent.tools import ToolContext
    runtime_exec._disable_test_leases()
    ctx = ToolContext(tmp_path)
    assert ctx.lease_id == ""


def test_consume_binding_task_tool(tmp_path):
    lid = _lease(task_id="task-a", tool="audit", max_uses=2)
    with runtime_exec.lease_context(lid, task_id="task-b", tool="audit"):
        assert "task" in runtime_exec.consume_current_lease().lower()
    with runtime_exec.lease_context(lid, task_id="task-a", tool="other"):
        assert "tool" in runtime_exec.consume_current_lease().lower()
    with runtime_exec.lease_context(lid, task_id="task-a", tool="audit"):
        assert runtime_exec.consume_current_lease() == ""
