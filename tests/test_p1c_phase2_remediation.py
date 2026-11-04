"""Regressões da remediação P1-C Fase 2 (AUD-01 a AUD-07).

Os testes usam bwrap e cópias privadas reais. Não carregam modelos.
"""
from __future__ import annotations

import http.server
import os
import socket
import socketserver
import threading
import time
from pathlib import Path

import pytest

from agent import runtime_exec, tools


pytestmark = pytest.mark.skipif(
    not tools._sandbox_disponivel(),
    reason="bwrap/probe de root mínima indisponível")


def _lease(*, network="none", privileged=False, egress=(), ports=(), loopback=False):
    return runtime_exec.issue_lease(
        task_id="remediation", tool="run", network=network,
        privileged=privileged, ttl=60, egress_hosts=tuple(egress),
        egress_ports=tuple(ports), allow_loopback=loopback, max_uses=8)


def _run(argv, cwd, **kw):
    lease = kw.pop("lease", None) or _lease()
    req = runtime_exec.ExecutionRequest(
        argv=tuple(argv), cwd=Path(cwd), timeout=kw.pop("timeout", 15),
        tool=kw.pop("tool", "run"), lease_id=lease,
        purpose=kw.pop("purpose", "run"), **kw)
    return runtime_exec.execute(req)


def _ws(tmp_path: Path) -> Path:
    p = tmp_path / "ws"
    p.mkdir()
    return p


# AUD-01 ---------------------------------------------------------------------

def test_cwd_sensivel_e_recusado_sem_execucao(tmp_path, monkeypatch):
    ws = _ws(tmp_path)
    # Fora de /tmp, para que /tmp e /var também sejam recusados.
    monkeypatch.setenv("AI_WORKSPACE_ROOTS", str(Path(__file__).parents[1]))
    alvos = ["/", "/etc", "/etc/shadow", str(Path.home()),
             str(Path.home() / ".ssh"), str(Path.home() / ".azure"),
             str(Path.home() / ".local" / "share" / "keyrings"),
             "/proc", "/sys", "/dev", "/run", "/var", "/tmp"]
    for cwd in alvos:
        if cwd != "/etc/shadow" and not Path(cwd).is_dir():
            continue
        if cwd == str(Path.home() / ".azure") and not Path(cwd).is_dir():
            continue
        if cwd == str(Path.home() / ".local" / "share" / "keyrings") and not Path(cwd).is_dir():
            continue
        canary = ws / ("canary-" + cwd.replace("/", "_"))
        res = _run(["/bin/touch", str(canary)], cwd)
        assert res.state == "INVALID", (cwd, res)
        assert not canary.exists(), cwd


def test_cwd_symlink_para_etc_e_recusado(tmp_path):
    ws = _ws(tmp_path)
    link = tmp_path / "link-etc"
    link.symlink_to("/etc", target_is_directory=True)
    res = _run(["/bin/true"], link)
    assert res.state == "INVALID"
    assert "workspace" in res.refusal_reason.lower() or "recusado" in res.refusal_reason.lower()


def test_cwd_com_traversal_resolve_para_etc(tmp_path):
    ws = _ws(tmp_path)
    cwd = tmp_path / ".." / "etc"
    res = _run(["/bin/true"], cwd)
    assert res.state == "INVALID"


def test_cwd_normal_autorizado_executa(tmp_path):
    ws = _ws(tmp_path)
    res = _run(["/bin/true"], ws)
    assert res.state == "OK", res.refusal_reason


# AUD-02 ---------------------------------------------------------------------

def test_hardlink_para_state_faz_falhar_fechado(tmp_path):
    ws = _ws(tmp_path)
    state = ws / "state"
    state.mkdir()
    keep = state / "keep"
    keep.write_text("ORIGINAL\n")
    os.link(keep, ws / "evil")
    res = _run(["/bin/sh", "-c", "echo PWNED > evil"], ws,
               protected=(state,))
    assert res.state == "SANDBOX_REFUSED"
    assert keep.read_text() == "ORIGINAL\n"


def test_workspace_original_so_muda_no_writeback(tmp_path):
    ws = _ws(tmp_path)
    original = ws / "a.txt"
    original.write_text("antes\n")
    res = _run(["/bin/sh", "-c", "echo depois > a.txt"], ws)
    assert res.state == "OK", res.refusal_reason
    assert original.read_text() == "depois\n"


def test_timeout_nao_faz_writeback(tmp_path):
    ws = _ws(tmp_path)
    original = ws / "a.txt"
    original.write_text("antes\n")
    res = _run(["/bin/sh", "-c", "echo depois > a.txt; sleep 30"], ws,
               timeout=1)
    assert res.state == "TIMEOUT"
    assert original.read_text() == "antes\n"


def test_conflito_externo_preserva_original_e_copia(tmp_path):
    ws = _ws(tmp_path)
    original = ws / "a.txt"
    original.write_text("antes\n")
    result = {}

    def worker():
        result["res"] = _run(
            ["/bin/sh", "-c", "sleep 1; echo depois > a.txt"], ws, timeout=10)

    t = threading.Thread(target=worker)
    t.start()
    time.sleep(0.3)
    original.write_text("externo\n")
    t.join(timeout=15)
    res = result["res"]
    assert res.state == "EXIT_NONZERO"
    assert res.workspace_conflicts
    assert original.read_text() == "externo\n"
    assert res.workspace_conflict_root
    assert Path(res.workspace_conflict_root).is_dir()


def test_diretorios_vazios_entram_no_writeback(tmp_path):
    ws = _ws(tmp_path)
    res = _run(["/bin/mkdir", "-p", "novo/sub"], ws)
    assert res.state == "OK", res.refusal_reason
    assert (ws / "novo" / "sub").is_dir()


# AUD-03 ---------------------------------------------------------------------

class _HTTP(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = b"OK"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_a):
        pass


def test_run_local_autorizado_passa_por_p1b(tmp_path):
    srv = socketserver.TCPServer(("127.0.0.1", 0), _HTTP)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ws = _ws(tmp_path)
        res = _run(
            ["/usr/bin/curl", "-fsS", f"http://127.0.0.1:{port}/x"], ws,
            lease=_lease(network="proxy", privileged=True,
                         egress=("127.0.0.1",), ports=(port,), loopback=True),
            network="proxy", egress_hosts=("127.0.0.1",),
            egress_ports=(port,), allow_loopback=True)
        assert res.state == "OK", res.refusal_reason
        assert "OK" in res.stdout
    finally:
        srv.shutdown()


def test_run_outra_porta_local_falha(tmp_path):
    srv = socketserver.TCPServer(("127.0.0.1", 0), _HTTP)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ws = _ws(tmp_path)
        res = _run(
            ["/usr/bin/curl", "-fsS", f"http://127.0.0.1:{port}/x"], ws,
            lease=_lease(network="proxy", privileged=True,
                         egress=("127.0.0.1",), ports=(1,), loopback=True),
            network="proxy", egress_hosts=("127.0.0.1",),
            egress_ports=(1,), allow_loopback=True)
        assert res.state == "EXIT_NONZERO"
    finally:
        srv.shutdown()


def test_udp_e_socket_direto_sem_rede_falham(tmp_path):
    ws = _ws(tmp_path)
    code = ("import socket; s=socket.socket(); s.settimeout(1); "
            "print(s.connect_ex(('127.0.0.1',9)))")
    res = _run(["/usr/bin/python3", "-c", code], ws)
    assert res.state == "OK"
    assert res.stdout.strip() != "0"


def test_perfil_loopback_direto_ja_nao_existe(tmp_path):
    ws = _ws(tmp_path)
    req = runtime_exec.ExecutionRequest(
        argv=("/bin/true",), cwd=ws, network="loopback",
        lease_id=_lease(), tool="run")
    res = runtime_exec.execute(req)
    assert res.state == "INVALID"


# AUD-04 ---------------------------------------------------------------------

def test_roots_fora_da_allowlist_sao_recusadas(tmp_path):
    ws = _ws(tmp_path)
    ruins = [Path("/tmp"), Path("/var"), Path.home() / ".cache",
             Path.home() / ".local"]
    for root in ruins:
        if not root.is_dir():
            continue
        res = _run(["/bin/true"], ws, readonly_roots=(root,))
        assert res.state == "INVALID", root
        assert "allowlist" in res.refusal_reason or "sensível" in res.refusal_reason
        res = _run(["/bin/true"], ws, writable_roots=(root,))
        assert res.state == "INVALID", root


def test_readonly_root_autorizada_para_venv(tmp_path):
    ws = _ws(tmp_path)
    venv = Path.home() / "ai" / ".venv"
    if not venv.is_dir():
        pytest.skip("venv ausente")
    res = _run(["/bin/true"], ws, readonly_roots=(venv,))
    assert res.state == "OK", res.refusal_reason


# AUD-05 ---------------------------------------------------------------------

def test_home_tmpdir_e_mktemp_dentro_da_root(tmp_path):
    ws = _ws(tmp_path)
    res = _run(
        ["/bin/sh", "-c",
         "echo HOME=$HOME; echo TMPDIR=$TMPDIR; mktemp; touch \"$HOME/x\"; pwd"],
        ws)
    assert res.state == "OK", res.refusal_reason
    assert "HOME=/home/luna" in res.stdout
    assert "TMPDIR=/tmp" in res.stdout
    assert "/workspace" in res.stdout


# AUD-06 ---------------------------------------------------------------------

def test_probe_usa_a_root_minima_real():
    import shutil
    ok, reason = tools._probe_isolation(shutil.which("bwrap"))
    assert ok, reason
    assert "root mínima" in reason


def test_efeito_de_comando_com_exit_nonzero_e_preservado(tmp_path):
    # Um rc != 0 de uma tool é um efeito observável da tarefa, não uma falha do
    # executor. O rollback aplica-se a TIMEOUT/SPAWN_ERROR/SANDBOX_REFUSED.
    ws = _ws(tmp_path)
    original = ws / "a.txt"
    original.write_text("antes\n")
    res = _run(["/bin/sh", "-c", "echo depois > a.txt; exit 1"], ws)
    assert res.state == "EXIT_NONZERO"
    assert not res.workspace_conflicts
    assert original.read_text() == "depois\n"


def test_workspace_original_intacto_durante_execucao(tmp_path):
    ws = _ws(tmp_path)
    original = ws / "a.txt"
    original.write_text("antes\n")
    seen = {}

    def worker():
        seen["res"] = _run(["/bin/sh", "-c", "sleep 1; echo depois > a.txt"], ws)

    t = threading.Thread(target=worker)
    t.start()
    time.sleep(0.3)
    assert original.read_text() == "antes\n"
    t.join(timeout=15)
    assert seen["res"].state == "OK"
    assert original.read_text() == "depois\n"


def test_inode_substituido_por_mesmo_conteudo_e_conflito(tmp_path):
    ws = _ws(tmp_path)
    original = ws / "a.txt"
    original.write_text("antes\n")
    result = {}

    def worker():
        result["res"] = _run(
            ["/bin/sh", "-c", "sleep 1; echo depois > a.txt"], ws, timeout=10)

    t = threading.Thread(target=worker)
    t.start()
    time.sleep(0.25)
    original.unlink()
    original.write_text("antes\n")       # mesmo conteúdo, inode novo
    t.join(timeout=15)
    res = result["res"]
    assert res.state == "EXIT_NONZERO"
    assert any("inode" in c for c in res.workspace_conflicts)
    assert original.read_text() == "antes\n"


def test_symlink_para_protected_nao_escreve(tmp_path):
    ws = _ws(tmp_path)
    state = ws / "state"
    state.mkdir()
    keep = state / "keep"
    keep.write_text("ORIGINAL\n")
    (ws / "link").symlink_to(state / "keep")
    res = _run(["/bin/sh", "-c", "echo PWNED > link"], ws, protected=(state,))
    assert res.state == "EXIT_NONZERO"
    assert keep.read_text() == "ORIGINAL\n"


def test_udp_direto_nao_alcanca_servidor_host(tmp_path):
    srv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    srv.bind(("127.0.0.1", 0))
    srv.settimeout(0.7)
    port = srv.getsockname()[1]
    try:
        ws = _ws(tmp_path)
        code = ("import socket; s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM); "
                f"s.sendto(b'PING',('127.0.0.1',{port}))")
        res = _run(["/usr/bin/python3", "-c", code], ws)
        assert res.state == "OK"
        with pytest.raises(socket.timeout):
            srv.recvfrom(32)
    finally:
        srv.close()


def test_dns_privado_externo_raw_falham_sem_rede(tmp_path):
    ws = _ws(tmp_path)
    probes = [
        "import socket; print(socket.create_connection(('10.0.0.1',80),1))",
        "import socket; print(socket.create_connection(('8.8.8.8',53),1))",
        "import socket; print(socket.getaddrinfo('example.com',80))",
        "import socket; socket.socket(socket.AF_INET,socket.SOCK_RAW,socket.IPPROTO_ICMP)",
    ]
    for code in probes:
        res = _run(["/usr/bin/python3", "-c", code], ws)
        assert res.state == "EXIT_NONZERO", code


def test_socket_unix_abstract_do_host_nao_e_alcancavel(tmp_path):
    name = f"luna-p216-{os.getpid()}-{time.time_ns()}"
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind("\0" + name)
    srv.listen(1)
    srv.settimeout(0.7)
    try:
        ws = _ws(tmp_path)
        code = ("import socket; s=socket.socket(socket.AF_UNIX); "
                f"s.connect('\\0{name}'); print('LIGOU')")
        res = _run(["/usr/bin/python3", "-c", code], ws)
        assert res.state == "EXIT_NONZERO"
        with pytest.raises((socket.timeout, OSError)):
            srv.accept()
    finally:
        srv.close()


def test_roots_cache_e_keyrings_recusadas(tmp_path):
    ws = _ws(tmp_path)
    roots = [Path.home() / ".cache", Path.home() / ".cache" / "huggingface",
             Path.home() / ".local", Path.home() / ".local" / "share" / "keyrings",
             Path.home() / ".azure"]
    for root in roots:
        if not root.is_dir():
            continue
        for mode in ("readonly_roots", "writable_roots"):
            res = _run(["/bin/true"], ws, **{mode: (root,)})
            assert res.state == "INVALID", (mode, root)


def test_taskmanager_recusa_cwd_sensivel(tmp_path, monkeypatch):
    from agent.config import AgentConfig
    from agent.taskmanager import TaskManager
    monkeypatch.setenv("AI_WORKSPACE_ROOTS", str(Path(__file__).parents[1]))
    tm = TaskManager(AgentConfig(state_root=tmp_path / "state"))
    with pytest.raises(ValueError):
        tm.create("tarefa", working_directory="/etc")
    assert not tm.list()


def test_cwd_etc_nao_le_shadow_e_nao_executa(tmp_path, monkeypatch):
    monkeypatch.setenv("AI_WORKSPACE_ROOTS", str(Path(__file__).parents[1]))
    res = _run(["/bin/cat", "/etc/shadow"], Path("/etc"))
    assert res.state == "INVALID"
    assert not res.stdout and not res.stderr
    assert "workspace" in res.refusal_reason.lower()


def test_workspace_nao_recebe_metadados_do_sandbox(tmp_path):
    ws = _ws(tmp_path)
    res = _run(["/bin/sh", "-c", "echo ok > a.txt"], ws)
    assert res.state == "OK"
    assert not (ws / ".luna-workspace.json").exists()
    assert not (ws / ".luna-workspace.lock").exists()


def test_legacy_confine_nao_abre_netns_host(tmp_path):
    from agent import tools
    sbox = tools._sandbox_argv("true", _ws(tmp_path), network=True)
    assert sbox is not None
    assert "--unshare-net" in sbox


def test_cwd_root_e_tmp_fora_da_allowlist_sao_recusados(tmp_path, monkeypatch):
    monkeypatch.setenv("AI_WORKSPACE_ROOTS", str(Path(__file__).parents[1]))
    for cwd in ("/root", "/tmp"):
        if not Path(cwd).is_dir():
            continue
        res = _run(["/bin/true"], cwd)
        assert res.state == "INVALID", cwd


def test_hardlink_interno_do_workspace_e_recusado(tmp_path):
    ws = _ws(tmp_path)
    (ws / "a").write_text("a")
    os.link(ws / "a", ws / "b")
    res = _run(["/bin/true"], ws)
    assert res.state == "SANDBOX_REFUSED"
    assert "hardlink" in res.refusal_reason.lower()


def test_env_path_xdg_nao_herdam_host(tmp_path):
    ws = _ws(tmp_path)
    res = _run(["/usr/bin/env"], ws)
    assert res.state == "OK"
    env = dict(line.split("=", 1) for line in res.stdout.splitlines() if "=" in line)
    assert env.get("PATH") == "/usr/local/bin:/usr/bin:/bin"
    assert env.get("XDG_RUNTIME_DIR") == "/run/luna"
    assert env.get("HOME") == "/home/luna"
    assert env.get("TMPDIR") == "/tmp"


def test_state_root_e_recusado_mas_projects_permitidos(tmp_path, monkeypatch):
    from agent.workspace_guard import WorkspaceError, validate_workspace
    state = tmp_path / "state"
    (state / "projects" / "p1").mkdir(parents=True)
    monkeypatch.setenv("AI_STATE", str(state))
    monkeypatch.setenv("AI_WORKSPACE_ROOTS", str(tmp_path))
    try:
        validate_workspace(state)
    except WorkspaceError:
        pass
    else:
        raise AssertionError("state root aceite como workspace")
    assert validate_workspace(state / "projects" / "p1") == (state / "projects" / "p1").resolve()


def test_taskmanager_recusa_state_root_explicito(tmp_path):
    from agent.config import AgentConfig
    from agent.taskmanager import TaskManager
    cfg = AgentConfig(state_root=tmp_path / "state")
    cfg = cfg.ensure()
    tm = TaskManager(cfg)
    try:
        tm.create("teste", working_directory=cfg.state_root)
    except ValueError as e:
        assert "state root" in str(e)
    else:
        raise AssertionError("TaskManager aceitou o state root")
