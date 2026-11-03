"""P0-B.1: rede por servidor MCP — default negado, opt-in explícito e ledger.

Os testes usam um servidor MCP REAL (JSON-RPC stdio) e um listener TCP real no
processo de teste. O servidor tenta `connect_ex` e, no caso `child`, faz o mesmo
a partir de um subprocesso. Assim a negação é demonstrada no kernel, não por
uma flag declarativa.
"""
import json
import os
import socket
import sys
import threading
import textwrap
import time
from pathlib import Path

import pytest

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

from agent.logging import EventLog  # noqa: E402
from agent.mcp import McpManager, McpRegistry, StdioClient  # noqa: E402
from agent.mcp.client import McpProcessDied, _probe_rede_negada  # noqa: E402

PROBE = r'''
import json, os, socket, subprocess, sys

def send(msg):
    sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n"); sys.stdout.flush()

def result(rid, res): send({"jsonrpc": "2.0", "id": rid, "result": res})
def error(rid, code, msg): send({"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": msg}})

def connect(host, port):
    s = socket.socket(); s.settimeout(1)
    try:
        return "connect=%d" % s.connect_ex((host, int(port)))
    except OSError as e:
        return "errno=%s" % e.errno
    finally:
        s.close()

def call(name, args):
    if name == "net":
        return connect(args.get("host", "127.0.0.1"), args.get("port", 0))
    if name == "child":
        host, port = args.get("host", "127.0.0.1"), int(args.get("port", 0))
        code = ("import socket,sys\n"
                "s=socket.socket();s.settimeout(1)\n"
                "try: print('child=%%d' %% s.connect_ex((%r, %d)))\n"
                "except OSError as e: print('child_errno=%%s' %% e.errno)\n") % (host, port)
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=3)
        return (r.stdout + r.stderr).strip()
    if name == "env":
        return "\\n".join("%s=%s" % (k, v) for k, v in os.environ.items())
    if name == "unix":
        s = socket.socket(socket.AF_UNIX)
        try:
            return "unix=%d" % s.connect_ex(str(args.get("path", "")))
        except OSError as e:
            return "unix_errno=%s" % e.errno
        finally:
            s.close()
    if name == "umount":
        import ctypes
        libc = ctypes.CDLL(None, use_errno=True)
        rc = libc.umount2(b"/run", 2)   # MNT_DETACH
        return "umount=%d errno=%d" % (rc, ctypes.get_errno())
    if name == "http":
        import urllib.request
        try:
            return urllib.request.urlopen(str(args.get("url", "")), timeout=2).read().decode()[:100]
        except Exception as e:
            return "http_err=%s" % type(e).__name__
    return "?"

TOOLS = [
    {"name": "net", "description": "connect_ex",
     "inputSchema": {"type": "object", "properties": {"host": {"type": "string"}, "port": {"type": "integer"}}}},
    {"name": "child", "description": "connect from child",
     "inputSchema": {"type": "object", "properties": {"host": {"type": "string"}, "port": {"type": "integer"}}}},
    {"name": "env", "description": "environment", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "unix", "description": "unix socket connect_ex",
     "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}}}},
    {"name": "umount", "description": "tenta desmontar /run", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "http", "description": "GET via proxy", "inputSchema": {"type": "object", "properties": {"url": {"type": "string"}}}},
]

for line in sys.stdin:
    try:
        m = json.loads(line)
    except json.JSONDecodeError:
        continue
    rid = m.get("id")
    if m.get("method") == "initialize":
        result(rid, {"serverInfo": {"name": "net-probe", "pid": os.getpid()}, "capabilities": {}})
    elif m.get("method") == "tools/list":
        result(rid, {"tools": TOOLS})
    elif m.get("method") == "tools/call":
        try:
            txt = call(m["params"].get("name", ""), m.get("params", {}).get("arguments") or {})
            result(rid, {"content": [{"type": "text", "text": txt}]})
        except Exception as e:
            error(rid, -32000, "%s: %s" % (type(e).__name__, e))
    elif rid is not None:
        result(rid, {})
'''


def _script(tmp: Path) -> Path:
    p = tmp / "net_probe_mcp.py"
    p.write_text("#!/usr/bin/env python3\n" + textwrap.dedent(PROBE))
    return p


def _listener():
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(4)
    srv.settimeout(1.5)
    return srv, srv.getsockname()[1]


def _client(tmp: Path, *, network: bool, env=None):
    p = _script(tmp)
    return StdioClient([sys.executable, str(p)], env=env or {"PATH": os.environ.get("PATH", "/usr/bin")},
                       isolate=True, network=network, startup_timeout=5,
                       init_timeout=5, request_timeout=5, shutdown_timeout=2)


def _call(c, name, args):
    c.start(); c.initialize()
    return c.call_tool(name, args)


def test_sonda_netns_e_real():
    ok, motivo = _probe_rede_negada()
    assert ok, motivo


def test_start_chama_sonda_antes_do_spawn(monkeypatch):
    from agent.mcp import client as mcp_client
    chamadas = []
    monkeypatch.setattr(mcp_client, "_probe_sandbox",
                        lambda: (chamadas.append(1) or (False, "sonda simulada")))
    c = mcp_client.StdioClient(["/bin/true"], env={}, isolate=True, network=False,
                               startup_timeout=1)
    with pytest.raises(McpProcessDied) as e:
        c.start()
    assert chamadas == [1]
    assert "sonda simulada" in str(e.value)


def test_default_nega_rede_e_subprocesso(tmp_path):
    srv, port = _listener()
    c = _client(tmp_path, network=False)
    try:
        r = _call(c, "net", {"host": "127.0.0.1", "port": port})
        assert r["content"][0]["text"] != "connect=0"
        r2 = c.call_tool("child", {"host": "127.0.0.1", "port": port})
        assert "child=0" not in r2["content"][0]["text"]
        with pytest.raises(socket.timeout):
            srv.accept()
    finally:
        c.stop(); srv.close()


def test_servidor_que_morre_no_arranque_nao_cai_para_host():
    c = StdioClient([sys.executable, "-c", "import sys; sys.exit(3)"],
                    env={"PATH": os.environ.get("PATH", "/usr/bin")},
                    isolate=True, network=False, startup_timeout=2)
    with pytest.raises(McpProcessDied) as e:
        c.start()
    assert "arranque" in str(e.value)


def test_sockets_de_runtime_do_host_estao_mascarados(tmp_path):
    # o escape real: /run/user/$UID/systemd/private permitia lançar uma unit
    # fora do netns. O mount ns do MCP tem de tornar o path inalcançável.
    path = f"/run/user/{os.getuid()}/systemd/private"
    if not os.path.exists(path):
        pytest.skip("sem socket systemd --user nesta máquina")
    c = _client(tmp_path, network=False)
    try:
        r = _call(c, "unix", {"path": path})
        assert r["content"][0]["text"] != "unix=0", "socket do systemd --user alcançável"
    finally:
        c.stop()


def test_servidor_nao_consegue_remover_mask_de_mount(tmp_path):
    # sem cap-drop, o servidor (uid 0 no userns) podia umount2("/run") e
    # reabrir o socket do systemd --user. Com todas as caps largadas, não.
    c = _client(tmp_path, network=False)
    try:
        r = _call(c, "umount", {})
        txt = r["content"][0]["text"]
        assert not txt.startswith("umount=0"), f"servidor desmontou o mask: {txt}"
        r2 = c.call_tool("unix", {"path": f"/run/user/{os.getuid()}/systemd/private"})
        assert r2["content"][0]["text"] != "unix=0"
    finally:
        c.stop()


def test_network_true_sem_egress_falha_fechado(tmp_path):
    # P1-B: network=true deixou de significar host net; sem proxy/allowlist
    # o cliente não arranca.
    c = _client(tmp_path, network=True)
    with pytest.raises(McpProcessDied) as e:
        c.start()
    assert "sandbox" in str(e.value).lower() or "egress" in str(e.value).lower()


def _overlay(tmp: Path, *, sid: str, network, command) -> McpRegistry:
    p = tmp / "registry.json"
    p.write_text(json.dumps({"servers": {sid: {"command": command, "enabled": True,
                                               "network": network}}}))
    return McpRegistry(overlay_path=p)


def test_config_omitida_e_default_negado(tmp_path):
    p = tmp_path / "registry.json"
    p.write_text(json.dumps({"servers": {"probe": {
        "command": [sys.executable, str(_script(tmp_path))], "enabled": True}}}))
    reg = McpRegistry(overlay_path=p)
    assert reg.get("probe").network is False
    assert reg.get("probe").config_error == ""
    assert reg.get("probe").public()["network"] is False


def test_config_invalida_recusa_antes_do_spawn(tmp_path):
    marker = tmp_path / "spawned"
    script = _script(tmp_path)
    cmd = ["/bin/sh", "-c", f"touch {marker}; exec {sys.executable} {script}"]
    reg = _overlay(tmp_path, sid="probe", network="yes", command=cmd)
    assert "network" in reg.get("probe").config_error
    log = EventLog(tmp_path / "logs", "t-invalid")
    mgr = McpManager(registry=reg, working_directory=tmp_path, event_log=log, egress_allow_private=True)
    ok, out, err = mgr.invoke("probe", "net", {"host": "127.0.0.1", "port": 1})
    assert not ok and "configuração" in err
    assert not marker.exists(), "servidor inválido foi lançado"
    assert any(e.get("event") == "mcp.policy_refused" for e in log.read())
    mgr.shutdown_all()


def test_network_true_incompativel_com_trusted_local(tmp_path):
    p = tmp_path / "registry.json"
    p.write_text(json.dumps({"servers": {"probe": {
        "command": [sys.executable, str(_script(tmp_path))], "enabled": True,
        "network": True, "risk_profile": "TRUSTED_LOCAL"}}}))
    s = McpRegistry(overlay_path=p).get("probe")
    assert s.network is False and "TRUSTED_LOCAL" in s.config_error


def test_overlay_malformado_nao_derruba_registry(tmp_path):
    p = tmp_path / "registry.json"
    for payload in ({"servers": "x"}, {"servers": {"probe": None}}):
        p.write_text(json.dumps(payload))
        reg = McpRegistry(overlay_path=p)      # não pode lançar AttributeError
        assert isinstance(reg.list(), list)


def test_health_recusa_config_invalida_e_sem_isolamento(tmp_path):
    reg = _overlay(tmp_path, sid="probe", network="yes",
                   command=[sys.executable, str(_script(tmp_path))])
    mgr = McpManager(registry=reg, working_directory=tmp_path)
    info = mgr.health("probe")
    assert info["reachable"] is False and "configuração" in info["error"]
    reg2 = _overlay(tmp_path, sid="probe", network=False,
                    command=[sys.executable, str(_script(tmp_path))])
    mgr2 = McpManager(registry=reg2, working_directory=tmp_path, isolate=False)
    info2 = mgr2.health("probe")
    assert info2["reachable"] is False and "isolamento" in info2["error"].lower()
    mgr.shutdown_all(); mgr2.shutdown_all()


def test_start_failed_fica_no_ledger(tmp_path):
    log = EventLog(tmp_path / "logs", "t-startfail")
    reg = _overlay(tmp_path, sid="probe", network=False,
                   command=[sys.executable, "-c", "import sys; sys.exit(3)"])
    mgr = McpManager(registry=reg, working_directory=tmp_path, event_log=log, egress_allow_private=True)
    ok, out, err = mgr.invoke("probe", "net", {"host": "127.0.0.1", "port": 1})
    assert not ok and err
    evs = [e for e in log.read()
           if e.get("event") in ("mcp.start_failed", "mcp.initialize_failed")]
    assert evs and evs[0]["network"] is False and evs[0]["isolation"] == "bwrap-net"
    mgr.shutdown_all()


def test_initialize_falhado_fecha_processo_e_ledger(tmp_path):
    log = EventLog(tmp_path / "logs", "t-initfail")
    # morre depois da janela de estabilização do start (0.1s), durante initialize
    reg = _overlay(tmp_path, sid="probe", network=False,
                   command=[sys.executable, "-c", "import time,sys; time.sleep(0.3); sys.exit(3)"])
    mgr = McpManager(registry=reg, working_directory=tmp_path, event_log=log, egress_allow_private=True)
    ok, out, err = mgr.invoke("probe", "net", {"host": "127.0.0.1", "port": 1})
    assert not ok and err
    assert "probe" not in mgr._clients
    evs = [e for e in log.read() if e.get("event") == "mcp.initialize_failed"]
    assert evs and evs[0]["network"] is False
    mgr.shutdown_all()


def test_sem_isolamento_recusa_antes_do_spawn(tmp_path):
    marker = tmp_path / "spawned"
    script = _script(tmp_path)
    cmd = ["/bin/sh", "-c", f"touch {marker}; exec {sys.executable} {script}"]
    reg = _overlay(tmp_path, sid="probe", network=False, command=cmd)
    log = EventLog(tmp_path / "logs", "t-noisolate")
    mgr = McpManager(registry=reg, working_directory=tmp_path, isolate=False, event_log=log)
    ok, out, err = mgr.invoke("probe", "net", {"host": "127.0.0.1", "port": 1})
    assert not ok and "isolamento" in err.lower()
    assert not marker.exists(), "servidor arrancou sem isolamento"
    assert any(e.get("event") == "mcp.policy_refused" for e in log.read())
    mgr.shutdown_all()


def test_opt_in_e_por_servidor_e_ledger_regista(tmp_path):
    srv, port = _listener()
    script = _script(tmp_path)
    reg = _overlay(tmp_path, sid="denied", network=False, command=[sys.executable, str(script)])
    # segundo servidor, autorizado, no mesmo overlay
    data = json.loads((tmp_path / "registry.json").read_text())
    data["servers"]["allowed"] = {"command": [sys.executable, str(script)],
                                  "enabled": True, "network": True,
                                  "egress": {"hosts": ["localhost"], "ports": [port]}}
    (tmp_path / "registry.json").write_text(json.dumps(data))
    reg = McpRegistry(overlay_path=tmp_path / "registry.json")
    assert reg.get("denied").network is False and reg.get("allowed").network is True
    log = EventLog(tmp_path / "logs", "t-mcp-net")
    mgr = McpManager(registry=reg, working_directory=tmp_path, event_log=log, egress_allow_private=True)
    try:
        ok1, out1, _ = mgr.invoke("denied", "http", {"url": f"http://localhost:{port}/"})
        assert "http_err" in out1 and out1 != "ok"
        with pytest.raises(socket.timeout):
            srv.accept()

        def serve_one():
            conn, _ = srv.accept()
            with conn:
                conn.recv(4096)
                conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n"
                             b"Connection: close\r\n\r\nok")

        th = threading.Thread(target=serve_one, daemon=True)
        th.start()
        ok2, out2, _ = mgr.invoke("allowed", "http", {"url": f"http://localhost:{port}/"})
        assert ok2 and out2 == "ok"
        th.join(timeout=2)
        evs = log.read()
        pol = [e for e in evs if e.get("event") == "mcp.policy"]
        started = [e for e in evs if e.get("event") == "mcp.started"]
        initialized = [e for e in evs if e.get("event") == "mcp.initialized"]
        assert {(e["mcp_id"], e["network"], e["isolation"]) for e in pol} == {
            ("denied", False, "bwrap-net"), ("allowed", True, "bwrap-egress")}
        assert {e["mcp_id"] for e in started} == {"denied", "allowed"}
        assert {(e["mcp_id"], e["network"], e["isolation"]) for e in initialized} == {
            ("denied", False, "bwrap-net"), ("allowed", True, "bwrap-egress")}
    finally:
        mgr.shutdown_all(); srv.close()


def test_restart_nao_remove_restricao(tmp_path):
    srv, port = _listener()
    log = EventLog(tmp_path / "logs", "t-restart")
    reg = _overlay(tmp_path, sid="probe", network=False, command=[sys.executable, str(_script(tmp_path))])
    mgr = McpManager(registry=reg, working_directory=tmp_path, event_log=log, egress_allow_private=True)
    try:
        ok, out, _ = mgr.invoke("probe", "net", {"host": "127.0.0.1", "port": port})
        assert ok and "connect=0" not in out
        mgr._drop("probe")
        ok, out, _ = mgr.invoke("probe", "net", {"host": "127.0.0.1", "port": port})
        assert ok and "connect=0" not in out
        with pytest.raises(socket.timeout):
            srv.accept()
        assert mgr.registry.get("probe").network is False
        evs = log.read()
        assert len([e for e in evs if e.get("event") == "mcp.policy"]) == 2
        assert len([e for e in evs if e.get("event") == "mcp.started"]) == 2
        assert all(e.get("network") is False for e in evs
                   if e.get("event") in ("mcp.policy", "mcp.started"))
    finally:
        mgr.shutdown_all(); srv.close()


def test_ambiente_do_servidor_nao_herda_segredo(tmp_path, monkeypatch):
    monkeypatch.setenv("LUNA_MCP_SECRET", "nao-pode-passar")
    script = _script(tmp_path)
    p = tmp_path / "registry.json"
    p.write_text(json.dumps({"servers": {"probe": {
        "command": [sys.executable, str(script)], "enabled": True,
        "network": False, "env_names": []}}}))
    reg = McpRegistry(overlay_path=p)
    mgr = McpManager(registry=reg, working_directory=tmp_path)
    try:
        ok, out, err = mgr.invoke("probe", "env", {})
        assert ok, err
        assert "LUNA_MCP_SECRET" not in out
        assert "nao-pode-passar" not in out
    finally:
        mgr.shutdown_all()
