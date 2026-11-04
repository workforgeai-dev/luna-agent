"""P1-C Fase 6: sectools através do proxy P1-B, sem rede direta."""
from __future__ import annotations

import socket
import threading
import time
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


def _run_curl(tmp_path, url, *, hosts, ports, allow_loopback, task="t", extra_lease=None):
    lid = runtime_exec.issue_lease(
        task_id=task, tool="curl", network="proxy", privileged=True,
        egress_hosts=tuple(hosts), egress_ports=tuple(ports),
        allow_loopback=allow_loopback, max_uses=2, **(extra_lease or {}))
    return runtime_exec.execute(runtime_exec.ExecutionRequest(
        argv=("curl", "-sS", "-f", url), cwd=Path(tmp_path),
        network="proxy", egress_hosts=tuple(hosts), egress_ports=tuple(ports),
        allow_loopback=allow_loopback, lease_id=lid, task_id=task, tool="curl"))


def test_loopback_allowlist_rejects_other_port_and_service(tmp_path):
    srv, port = _server()
    other, other_port = _server()
    try:
        assert _run_curl(tmp_path, f"http://127.0.0.1:{port}/",
                         hosts=("127.0.0.1",), ports=(port,),
                         allow_loopback=True).state == "OK"
        r = _run_curl(tmp_path, f"http://127.0.0.1:{other_port}/",
                      hosts=("127.0.0.1",), ports=(port,),
                      allow_loopback=True)
        assert r.state != "OK"
    finally:
        srv.close(); other.close()


def test_loopback_hostname_and_private_ip_policy(tmp_path):
    srv, port = _server()
    try:
        # hostname canónico local, allow_loopback explícito
        assert _run_curl(tmp_path, f"http://localhost:{port}/",
                         hosts=("localhost",), ports=(port,),
                         allow_loopback=True).state == "OK"
        # IP privado não é autorizado por allow_loopback
        r = _run_curl(tmp_path, "http://10.0.0.1:80/",
                      hosts=("10.0.0.1",), ports=(80,),
                      allow_loopback=True)
        assert r.state != "OK"
    finally:
        srv.close()


def test_lease_allowlist_mutation_and_task_reuse_refused(tmp_path):
    srv, port = _server()
    try:
        lid = runtime_exec.issue_lease(
            task_id="task-a", tool="curl", network="proxy", privileged=True,
            egress_hosts=("127.0.0.1",), egress_ports=(port,),
            allow_loopback=True, max_uses=2)
        # allowlist diferente
        r = runtime_exec.execute(runtime_exec.ExecutionRequest(
            argv=("curl", "-sS", f"http://127.0.0.1:{port}/"), cwd=Path(tmp_path),
            network="proxy", egress_hosts=("127.0.0.1",), egress_ports=(port + 1,),
            allow_loopback=True, lease_id=lid, task_id="task-a", tool="curl"))
        assert r.state == "SANDBOX_REFUSED"
        # outra task
        r = runtime_exec.execute(runtime_exec.ExecutionRequest(
            argv=("curl", "-sS", f"http://127.0.0.1:{port}/"), cwd=Path(tmp_path),
            network="proxy", egress_hosts=("127.0.0.1",), egress_ports=(port,),
            allow_loopback=True, lease_id=lid, task_id="task-b", tool="curl"))
        assert r.state == "SANDBOX_REFUSED"
    finally:
        srv.close()


def test_revoked_proxy_lease_refused(tmp_path):
    srv, port = _server()
    try:
        lid = runtime_exec.issue_lease(
            task_id="t", tool="curl", network="proxy", privileged=True,
            egress_hosts=("127.0.0.1",), egress_ports=(port,),
            allow_loopback=True, max_uses=2)
        runtime_exec.revoke_lease(lid)
        r = runtime_exec.execute(runtime_exec.ExecutionRequest(
            argv=("curl", "-sS", f"http://127.0.0.1:{port}/"), cwd=Path(tmp_path),
            network="proxy", egress_hosts=("127.0.0.1",), egress_ports=(port,),
            allow_loopback=True, lease_id=lid, task_id="t", tool="curl"))
        assert r.state == "SANDBOX_REFUSED"
    finally:
        srv.close()


def test_proxy_start_failure_blocks_spawn(tmp_path, monkeypatch):
    from agent.mcp import egress as eg
    def fail(self):
        raise OSError("proxy indisponível")
    monkeypatch.setattr(eg.EgressProxy, "start", fail)
    canary = tmp_path / "canary"
    lid = runtime_exec.issue_lease(
        task_id="t", tool="curl", network="proxy", privileged=True,
        egress_hosts=("example.com",), egress_ports=(80,), max_uses=2)
    r = runtime_exec.execute(runtime_exec.ExecutionRequest(
        argv=("sh", "-c", f"touch {canary}"), cwd=Path(tmp_path),
        network="proxy", egress_hosts=("example.com",), egress_ports=(80,),
        lease_id=lid, task_id="t", tool="curl"))
    assert r.state in ("SPAWN_ERROR", "SANDBOX_REFUSED")
    assert not canary.exists()


def _server6():
    srv = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("::1", 0)); srv.listen(1); srv.settimeout(5)
    port = srv.getsockname()[1]
    def serve():
        try:
            c, _ = srv.accept(); c.recv(4096)
            c.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n"
                      b"Connection: close\r\n\r\nok"); c.close()
        except OSError:
            pass
    threading.Thread(target=serve, daemon=True).start()
    return srv, port


def test_ipv6_loopback_authorized_and_other_port_refused(tmp_path):
    import pytest
    try:
        srv, port = _server6()
    except OSError as e:
        pytest.skip(f"IPv6 indisponível: {e}")
    other, other_port = _server6()
    try:
        r = _run_curl(tmp_path, f"http://[::1]:{port}/",
                      hosts=("::1",), ports=(port,), allow_loopback=True)
        assert r.state == "OK", (r.stderr, r.refusal_reason)
        r2 = _run_curl(tmp_path, f"http://[::1]:{other_port}/",
                       hosts=("::1",), ports=(port,), allow_loopback=True)
        assert r2.state != "OK"
    finally:
        srv.close(); other.close()


def test_ipv4_mapped_ipv6_and_invalid_ipv6_refused(tmp_path):
    # Representação mapeada não é automaticamente autorizada por prefixo;
    # a lease limita host/porta e o proxy valida o IP efetivo.
    r = _run_curl(tmp_path, "http://[::ffff:10.0.0.1]:80/",
                  hosts=("::ffff:10.0.0.1",), ports=(80,),
                  allow_loopback=True)
    assert r.state != "OK"
    r2 = _run_curl(tmp_path, "http://[::1/", hosts=("::1",), ports=(1,),
                   allow_loopback=True)
    assert r2.state != "OK"


def test_proxy_timeout_and_cleanup(tmp_path):
    srv = socket.socket(); srv.bind(("127.0.0.1", 0)); srv.listen(1)
    srv.settimeout(10); port = srv.getsockname()[1]
    def serve():
        try:
            c, _ = srv.accept(); time.sleep(3); c.close()
        except OSError:
            pass
    threading.Thread(target=serve, daemon=True).start()
    try:
        r = _run_curl(tmp_path, f"http://127.0.0.1:{port}/",
                      hosts=("127.0.0.1",), ports=(port,),
                      allow_loopback=True)
        # _run_curl usa timeout default 120; aqui testa-se o limite real
        # com um pedido curto através do executor.
        from agent import runtime_exec
        lid = runtime_exec.issue_lease(
            task_id="t", tool="curl", network="proxy", privileged=True,
            egress_hosts=("127.0.0.1",), egress_ports=(port,),
            allow_loopback=True, max_uses=2)
        rr = runtime_exec.execute(runtime_exec.ExecutionRequest(
            argv=("curl", "-sS", f"http://127.0.0.1:{port}/"),
            cwd=Path(tmp_path), network="proxy",
            egress_hosts=("127.0.0.1",), egress_ports=(port,),
            allow_loopback=True, lease_id=lid, task_id="t", tool="curl",
            timeout=1))
        assert rr.state in ("TIMEOUT", "EXIT_NONZERO")
    finally:
        srv.close()
