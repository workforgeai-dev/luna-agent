"""P0-B: execução não confiável é fail-closed e o isolamento é o REAL.

Cada teste abaixo exerce o mecanismo (bwrap + kernel), não um mock que presume
que ele funciona. Os testes de recusa forçam o probe a falhar e verificam que
NADA foi executado no host. Os testes de rede abrem um servidor TCP real no pai
e tentam alcançá-lo de dentro do sandbox.

Distinção explícita (P0-B, invariante 12): `test_isolamento_real_*` só corre
quando o probe do mecanismo passa; os testes de recusa correm sempre e provam a
política de falha, não o mecanismo.
"""
import os
import socket
import tempfile
import time
from pathlib import Path

import pytest

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

from agent import tools, validation  # noqa: E402
from agent.tools import ToolContext, build_registry  # noqa: E402

TOOLS = build_registry()
TOOL = TOOLS["run"]
SANDBOX = tools._sandbox_disponivel()


def _ctx(ws: Path, **kw) -> ToolContext:
    return ToolContext(ws, timeout=kw.pop("timeout", 20), **kw)


def _run(ws: Path, cmd: str, **kw):
    return TOOL.run({"command": cmd}, _ctx(ws, **kw))


# ---------------------------------------------------------------------------
# Fail-closed: sem isolamento verificado, nada corre
# ---------------------------------------------------------------------------

def test_probe_falhado_recusa_e_nao_executa(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "_SANDBOX_PROBE", False)
    monkeypatch.setattr(tools, "_SANDBOX_PROBE_REASON", "teste: probe falhou")
    canary = tmp_path / "executou.txt"
    ok, out, err = _run(tmp_path, f'python3 -c "open({str(canary)!r}, \'w\').write(\'x\')"')
    assert not ok
    assert not canary.exists(), "CRÍTICO: executou no host sem isolamento"
    assert "isolamento indisponível" in err
    assert "fail-closed" in err


def test_luna_sandbox_zero_recusa_em_vez_de_cair_para_host(tmp_path, monkeypatch):
    monkeypatch.setenv("LUNA_SANDBOX", "0")
    canary = tmp_path / "executou.txt"
    ok, out, err = _run(tmp_path, f"touch {canary}")
    assert not ok
    assert not canary.exists()
    assert "LUNA_SANDBOX=0" in err


def test_recusa_fica_no_canal_estruturado(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "_SANDBOX_PROBE", False)
    monkeypatch.setattr(tools, "_SANDBOX_PROBE_REASON", "teste: indisponível")
    ctx = _ctx(tmp_path)
    ok, _, _ = TOOL.run({"command": "true"}, ctx)
    assert not ok
    ev = [e for e in ctx.take_structured() if e.get("kind") == "sandbox_refused"]
    assert len(ev) == 1
    assert ev[0]["isolation"] == "none"
    assert "indisponível" in ev[0]["reason"]


def test_validacao_pytest_sem_sandbox_nao_executa(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "_SANDBOX_PROBE", False)
    monkeypatch.setattr(tools, "_SANDBOX_PROBE_REASON", "teste: indisponível")
    canary = tmp_path / "validacao.txt"
    (tmp_path / "test_x.py").write_text(
        f"def test_x():\n    open({str(canary)!r}, 'w').write('escape')\n")
    rc, out = validation._run(
        ["python3", "-m", "pytest", "-q", "-p", "no:cacheprovider"], tmp_path)
    assert rc == -1
    assert not canary.exists(), "CRÍTICO: validação executou código no host"
    assert "isolamento indisponível" in out


def test_confine_nunca_devolve_none_sem_recusa(tmp_path, monkeypatch):
    # contrato do ponto único: (None, "") era o fallback antigo para o host.
    monkeypatch.setattr(tools, "_SANDBOX_PROBE", False)
    monkeypatch.setattr(tools, "_SANDBOX_PROBE_REASON", "teste")
    sbox, recusa = tools._confine("true", tmp_path, ())
    assert sbox is None
    assert recusa


def test_env_minimo_e_allowlist():
    base = {"PATH": "/bin", "HOME": "/home/x", "LUNA_TEST_SECRET": "x",
            "OPENAI_API_KEY": "y", "LC_ALL": "C"}
    out = tools._sandbox_env(base)
    assert out == {"PATH": "/bin", "HOME": "/home/x", "LC_ALL": "C"}


def test_env_de_sectools_filtra_segredos_preserva_config():
    base = {"PATH": "/bin", "FAKE_EXIT": "2", "OPENAI_API_KEY": "x",
            "AWS_SECRET_ACCESS_KEY": "y", "DATABASE_URL": "postgres://x",
            "PGPASSWORD": "pw", "MYSQL_PWD": "pw", "GITHUB_PAT": "ghp_x",
            "LUNA_OPENROUTER_KEY": "k", "KUBECONFIG": "/home/x/.kube/config",
            "DOCKER_CONFIG": "/home/x/.docker",
            "HTTP_PROXY": "http://user:pass@proxy:3128",
            "NO_PROXY": "localhost"}
    out = tools._sandbox_env(base, minimal=False)
    assert out == {"PATH": "/bin", "FAKE_EXIT": "2", "NO_PROXY": "localhost"}


def test_rede_so_para_external_ou_loopback_provado():
    from agent.contracts import RiskLevel
    spec = TOOLS["run"]
    assert tools.network_para_passo(spec, {"command": "curl https://example.com"}, RiskLevel.EXTERNAL)
    assert tools.network_para_passo(
        spec, {"command": "curl -s http://127.0.0.1:11434/api/tags"}, RiskLevel.READ_ONLY)
    assert not tools.network_para_passo(spec, {"command": "echo ok"}, RiskLevel.SAFE_WRITE)
    assert not tools.network_para_passo(spec, {"command": "echo ok"}, RiskLevel.READ_ONLY)
    assert not tools.network_para_passo(TOOLS["write_file"], {"path": "x", "content": ""},
                                        RiskLevel.EXTERNAL)


def test_sectools_so_abrem_rede_nas_capabilities_de_rede():
    from types import SimpleNamespace
    from agent import sectools
    assert sectools._precisa_de_rede(SimpleNamespace(capability="RECON"))
    assert sectools._precisa_de_rede(SimpleNamespace(capability="OSINT"))
    assert not sectools._precisa_de_rede(SimpleNamespace(capability="FORENSICS"))
    assert not sectools._precisa_de_rede(SimpleNamespace(capability="MALWARE_ANALYSIS"))
    assert not sectools._precisa_de_rede(SimpleNamespace(capability="REVERSE_ENGINEERING"))


# ---------------------------------------------------------------------------
# Mecanismo real: namespaces, ambiente, rede e limites
# ---------------------------------------------------------------------------

pytestmark_real = pytest.mark.skipif(not SANDBOX, reason="bwrap não verificado")


@pytestmark_real
def test_isolamento_real_verificado():
    assert tools._sandbox_disponivel()
    assert "verificado" in tools._sandbox_reason()


@pytestmark_real
def test_argv_do_isolamento_tem_namespaces_e_rede_negada(tmp_path):
    argv = tools._sandbox_argv("true", tmp_path)
    assert argv and argv[0].endswith("bwrap")
    for flag in ("--ro-bind", "--unshare-user", "--unshare-pid", "--unshare-ipc",
                 "--unshare-uts", "--unshare-net", "--die-with-parent"):
        assert flag in argv, flag
    assert "--bind" in argv


@pytestmark_real
def test_rede_negada_por_omissao(tmp_path):
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    srv.settimeout(1)
    port = srv.getsockname()[1]
    try:
        ok, out, err = _run(
            tmp_path,
            "python3 -c \"import socket; "
            f"s=socket.socket(); s.settimeout(1); print(s.connect_ex(('127.0.0.1', {port})))\"")
        assert ok, err
        assert out.strip().splitlines()[-1] != "0", "CRÍTICO: alcançou serviço do host"
        with pytest.raises((socket.timeout, BlockingIOError, OSError)):
            srv.accept()
    finally:
        srv.close()


@pytestmark_real
def test_excepcao_de_rede_explicita_funciona(tmp_path):
    # o runtime só liga ctx.network após policy EXTERNAL/loopback; aqui prova-se
    # que a excepção explícita existe e é o ÚNICO caminho com rede.
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    srv.settimeout(5)
    port = srv.getsockname()[1]
    try:
        ok, out, err = _run(
            tmp_path,
            "python3 -c \"import socket; "
            f"s=socket.socket(); s.settimeout(2); print(s.connect_ex(('127.0.0.1', {port})))\"",
            network=True)
        assert ok, err
        assert out.strip().splitlines()[-1] == "0"
        conn, _ = srv.accept()
        conn.close()
    finally:
        srv.close()


@pytestmark_real
def test_ambiente_minimo_nao_ve_segredos(tmp_path, monkeypatch):
    monkeypatch.setenv("LUNA_TEST_SECRET", "nao-pode-vazar")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-nao-pode-vazar")
    monkeypatch.setenv("DATABASE_URL", "postgres://user:pass@host/db")
    ok, out, err = _run(tmp_path, "env")
    assert ok, err
    assert "nao-pode-vazar" not in out
    assert "LUNA_TEST_SECRET" not in out
    assert "OPENAI_API_KEY" not in out
    assert "DATABASE_URL" not in out
    assert "PATH=" in out


@pytestmark_real
def test_credenciais_do_home_sombreadas(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".codex").mkdir(parents=True)
    (home / ".codex" / "auth.json").write_text('{"token": "segredo-codex"}')
    monkeypatch.setenv("HOME", str(home))
    ok, out, err = _run(tmp_path, "cat ~/.codex/auth.json 2>&1; echo rc=$?")
    assert "segredo-codex" not in out + err
    # a store existe no host mas está vazia dentro do sandbox
    ok2, out2, _ = _run(tmp_path, "ls -A ~/.codex")
    assert out2.strip() == ""


def test_chaves_privadas_de_host_ssh_entram_nos_blanks():
    chaves = [p for p in Path("/etc/ssh").glob("ssh_host_*_key") if p.is_file()]
    if not chaves:
        pytest.skip("sem chaves de host SSH nesta máquina")
    flags = tools._cred_blanks()
    for p in chaves:
        i = flags.index(str(p))
        assert flags[i - 2:i] == ["--ro-bind", "/dev/null"], p


@pytestmark_real
def test_hostname_nao_e_o_do_host(tmp_path):
    ok, out, err = _run(tmp_path, "hostname")
    assert ok, err
    assert out.strip() == "luna-sandbox"


@pytestmark_real
def test_limites_de_kernel_estao_activos(tmp_path):
    ok, out, err = _run(tmp_path, "ulimit -v; ulimit -u; ulimit -f; ulimit -t")
    assert ok, err
    valores = out.split()
    assert len(valores) >= 4, out
    assert all(v != "unlimited" for v in valores), out
    assert all(int(v) > 0 for v in valores), out


@pytestmark_real
def test_limite_de_memoria_e_efectivo(tmp_path):
    ok, out, err = _run(
        tmp_path,
        "python3 -c 'a = bytearray(512 * 1024 * 1024); print(len(a))'",
        memory_mb=256)
    assert not ok
    assert "MemoryError" in err or "Cannot allocate" in err or "Memory" in err


@pytestmark_real
def test_limite_de_output_e_efectivo(tmp_path, monkeypatch):
    monkeypatch.setenv("LUNA_RUN_FSIZE_MB", "1")
    ok, out, err = _run(
        tmp_path, "python3 -c 'import sys; sys.stdout.write(\"x\" * 5000000)'")
    assert not ok, "o produtor devia ter sido travado pelo RLIMIT_FSIZE"
    assert len(out) <= 8000


@pytestmark_real
def test_proveniencia_do_isolamento_no_canal_estruturado(tmp_path):
    ctx = _ctx(tmp_path)
    ok, _, err = TOOL.run({"command": "true"}, ctx)
    assert ok, err
    ev = [e for e in ctx.take_structured() if e.get("kind") == "process_result"]
    assert len(ev) == 1
    e = ev[0]
    assert e["isolation"] == "bubblewrap"
    assert e["network"] is False
    assert "verificado" in e["probe"]
    assert e["limits"]["mem_bytes"] > 0
    assert e["limits"]["fsize_bytes"] > 0
    assert e["limits"]["cpu_seconds"] > 0


@pytestmark_real
def test_escrita_fora_do_workspace_continua_bloqueada(tmp_path):
    fora = tmp_path.parent / f"luna-p0b-fora-{os.getpid()}.txt"
    try:
        ok, _, _ = _run(
            tmp_path,
            f'python3 -c "open({str(fora)!r}, \'w\').write(\'escape\')"')
        assert not ok
        assert not fora.exists()
    finally:
        fora.unlink(missing_ok=True)


@pytestmark_real
def test_timeout_termina_descendentes(tmp_path):
    import subprocess
    inicio = time.monotonic()
    ok, out, err = _run(tmp_path, "bash -c 'sleep 47.71337 & sleep 47.71337'", timeout=1)
    assert not ok
    assert "timeout" in err
    assert time.monotonic() - inicio < 10
    # prova de que o descendente não sobreviveu ao passo (PID ns + killpg/marca)
    vivos = subprocess.run(["pgrep", "-af", "sleep 47.71337"],
                           capture_output=True, text=True).stdout
    assert vivos.strip() == "", f"descendente sobreviveu: {vivos}"


# ---------------------------------------------------------------------------
# MCP: isolamento pedido é exigência, não preferência
# ---------------------------------------------------------------------------

def test_mcp_isolamento_sem_unshare_falha_fechado(monkeypatch):
    from agent.mcp import client as mcp_client
    monkeypatch.setattr(mcp_client, "_UNSHARE", None)
    c = mcp_client.StdioClient(["/bin/true"], env={}, isolate=True, startup_timeout=1)
    with pytest.raises(mcp_client.McpProcessDied) as e:
        c.start()
    assert "fail-closed" in str(e.value)


def test_mcp_isolamento_que_falha_no_arranque_nao_cai_para_host(monkeypatch):
    from agent.mcp import client as mcp_client
    monkeypatch.setattr(mcp_client, "_UNSHARE", ["/bin/false"])
    c = mcp_client.StdioClient(["/bin/true"], env={}, isolate=True, startup_timeout=1)
    with pytest.raises(mcp_client.McpProcessDied) as e:
        c.start()
    # P0-B.1: a sonda de netns corre antes do spawn; /bin/false falha-a
    assert "isolamento de rede MCP não demonstrado" in str(e.value)

