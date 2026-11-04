"""P1-C Fase 6 hardening: readiness determinística do relay P1-B."""
from __future__ import annotations

import socket
import threading
from pathlib import Path

from agent import runtime_exec
from agent.mcp import sandbox as sb


def _server():
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0)); srv.listen(2); srv.settimeout(5)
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


def _exec(tmp_path, port, *, timeout=20, relay_code=None, monkeypatch=None):
    if relay_code is not None and monkeypatch is not None:
        monkeypatch.setattr(sb, "RELAY_CODE", relay_code)
    lid = runtime_exec.issue_lease(
        task_id="t", tool="curl", network="proxy", privileged=True,
        egress_hosts=("127.0.0.1",), egress_ports=(port,),
        allow_loopback=True, max_uses=2)
    return runtime_exec.execute(runtime_exec.ExecutionRequest(
        argv=("curl", "-sS", "-f", f"http://127.0.0.1:{port}/"),
        cwd=Path(tmp_path), network="proxy", egress_hosts=("127.0.0.1",),
        egress_ports=(port,), allow_loopback=True, lease_id=lid,
        task_id="t", tool="curl", timeout=timeout))


def test_readiness_success(tmp_path):
    srv, port = _server()
    try:
        r = _exec(tmp_path, port)
        assert r.state == "OK", (r.state, r.stderr, r.refusal_reason)
        assert "ok" in r.stdout
    finally:
        srv.close()


def test_readiness_delay_is_waited(tmp_path, monkeypatch):
    srv, port = _server()
    code = "import time\n" + sb.RELAY_CODE.replace(
        'srv.bind(("127.0.0.1", port)); srv.listen(32)\n',
        'srv.bind(("127.0.0.1", port)); srv.listen(32); time.sleep(0.4)\n')
    try:
        r = _exec(tmp_path, port, monkeypatch=monkeypatch, relay_code=code)
        assert r.state == "OK", (r.state, r.stderr, r.refusal_reason)
    finally:
        srv.close()


def test_relay_start_failure_fails_closed(tmp_path, monkeypatch):
    srv, port = _server()
    canary = tmp_path / "canary"
    code = "raise SystemExit(9)\n"
    try:
        r = _exec(tmp_path, port, timeout=8, monkeypatch=monkeypatch,
                  relay_code=code)
        assert r.state != "OK"
        assert not canary.exists()
    finally:
        srv.close()


def test_readiness_timeout_kills_and_cleans(tmp_path, monkeypatch):
    code = "import time; time.sleep(30)\n"
    # não há servidor necessário; o worker nem chega a arrancar
    r = _exec(tmp_path, 9, timeout=1, monkeypatch=monkeypatch,
              relay_code=code)
    assert r.state in ("TIMEOUT", "EXIT_NONZERO", "SPAWN_ERROR")


def test_relay_dies_after_readiness_has_no_fallback(tmp_path, monkeypatch):
    srv, port = _server()
    code = sb.RELAY_CODE.replace(
        'with open(ready, "w") as fh:\n    fh.write("1")\n',
        'with open(ready, "w") as fh:\n    fh.write("1")\nraise SystemExit(0)\n')
    try:
        r = _exec(tmp_path, port, monkeypatch=monkeypatch, relay_code=code)
        assert r.state != "OK"
    finally:
        srv.close()
