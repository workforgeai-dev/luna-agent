"""P1-C Fase 6: sectools através do proxy P1-B, sem rede direta."""
from __future__ import annotations

import socket
import threading
from pathlib import Path

from agent import runtime_exec
from agent.contracts import RiskLevel
from agent.sectools import SecToolDef, _run_sectool
from agent.tools import ToolContext


def _server():
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    srv.settimeout(5)
    port = srv.getsockname()[1]

    def serve():
        try:
            c, _ = srv.accept()
            c.recv(4096)
            c.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n"
                      b"Connection: close\r\n\r\nok")
            c.close()
        except OSError:
            pass

    threading.Thread(target=serve, daemon=True).start()
    return srv, port


def test_sectool_proxy_allows_only_authorized_loopback(tmp_path):
    srv, port = _server()
    url = f"http://127.0.0.1:{port}/"
    d = SecToolDef("web_probe", "curl", "WEB", "d", RiskLevel.EXTERNAL,
                   False, 20, {}, lambda a, c: ["-s", url])
    lid = runtime_exec.issue_lease(
        task_id="t", tool="web_probe", network="proxy", privileged=True,
        egress_hosts=("127.0.0.1",), egress_ports=(port,),
        allow_loopback=True, max_uses=4)
    ctx = ToolContext(tmp_path.resolve(), timeout=20)
    ctx.lease_id = lid
    ctx.task_id = "t"
    ctx.tool_name = "web_probe"
    ctx.args_hash = ""
    ctx.egress_hosts = ("127.0.0.1",)
    ctx.egress_ports = (port,)
    ctx.allow_loopback = True
    try:
        ok, out, err = _run_sectool(d, {}, ctx)
        assert ok, err
        assert "ok" in out
    finally:
        srv.close()


def test_sectool_without_allowlist_refused(tmp_path):
    d = SecToolDef("web_probe", "curl", "WEB", "d", RiskLevel.EXTERNAL,
                   False, 20, {}, lambda a, c: ["-s", "http://127.0.0.1:9/"])
    ctx = ToolContext(tmp_path.resolve(), timeout=20)
    ctx.egress_hosts = ()
    ok, _out, err = _run_sectool(d, {}, ctx)
    assert not ok
    assert "allowlist" in err.lower() or "egress" in err.lower()


def test_proxy_denies_unlisted_destination_and_does_not_fallback(tmp_path):
    from pathlib import Path
    srv, port = _server()
    lid = runtime_exec.issue_lease(
        task_id="t", tool="curl", network="proxy", privileged=True,
        egress_hosts=("example.com",), egress_ports=(port,), max_uses=2)
    try:
        r = runtime_exec.execute(runtime_exec.ExecutionRequest(
            argv=("curl", "-sS", "-f", f"http://127.0.0.1:{port}/"),
            cwd=Path(tmp_path), network="proxy",
            egress_hosts=("example.com",), egress_ports=(port,),
            lease_id=lid, task_id="t", tool="curl"))
        assert r.state != "OK"
    finally:
        srv.close()
