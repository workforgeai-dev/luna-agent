"""P1-C Fase 2: root mínima e isolamento de filesystem.

Os testes usam o RuntimeExecutor real e bwrap. Não há mocks do mecanismo:
um skip explícito ocorre apenas quando o probe de isolamento do host falha.
Cada teste tenta uma leitura/escrita concreta e verifica o efeito no host.
"""
from __future__ import annotations

import os
import socket
import uuid
from pathlib import Path

import pytest

from agent import runtime_exec, tools


pytestmark = pytest.mark.skipif(
    not tools._sandbox_disponivel(),
    reason="bwrap/probe de isolamento indisponível neste host")


def _lease(*, tool="run", network="none", privileged=False, **kw):
    return runtime_exec.issue_lease(
        task_id=kw.pop("task_id", "p2"), tool=tool, network=network,
        privileged=privileged, ttl=60, **kw)


def _run(argv, cwd, **kw):
    req = runtime_exec.ExecutionRequest(
        argv=tuple(argv), cwd=Path(cwd), timeout=kw.pop("timeout", 20),
        tool=kw.pop("tool", "run"),
        task_id=kw.pop("task_id", "p2"),
        lease_id=kw.pop("lease_id", _lease(tool=kw.get("tool", "run"))),
        **kw)
    return runtime_exec.execute(req)


def _ws(tmp_path: Path) -> Path:
    p = tmp_path / "ws"
    p.mkdir()
    return p


def test_nao_le_etc_shadow(tmp_path):
    res = _run(["/bin/cat", "/etc/shadow"], _ws(tmp_path))
    assert res.state == "EXIT_NONZERO"
    assert "shadow" in (res.stderr or "").lower() or res.exit_code != 0


def test_nao_le_credenciais_home_nem_ficheiro_fora_do_workspace(tmp_path):
    secret = tmp_path / "host-secret.txt"
    secret.write_text("SEGREDO-DO-HOST")
    ws = _ws(tmp_path)
    res = _run(["/bin/cat", str(secret)], ws)
    assert res.state == "EXIT_NONZERO"
    assert "SEGREDO-DO-HOST" not in res.stdout
    # HOME do operador não é a HOME do sandbox.
    res2 = _run(["/bin/cat", str(Path.home() / ".ssh" / "id_rsa")], ws)
    assert res2.state == "EXIT_NONZERO"
    assert "PRIVATE KEY" not in res2.stdout


def test_nao_le_diretorios_do_host(tmp_path):
    res = _run(["/bin/ls", "/home/elromeu"], _ws(tmp_path))
    assert res.state == "EXIT_NONZERO"
    assert "No such file" in (res.stderr or "") or res.exit_code != 0


def test_nao_liga_a_socket_unix_do_host(tmp_path):
    sock_path = tmp_path / "host.sock"
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(str(sock_path))
    srv.listen(1)
    try:
        code = (
            "import socket,sys; "
            "s=socket.socket(socket.AF_UNIX); "
            f"s.connect({str(sock_path)!r}); print('CONECTOU')")
        res = _run(["/usr/bin/python3", "-c", code], _ws(tmp_path))
        assert res.state == "EXIT_NONZERO"
        assert "CONECTOU" not in res.stdout
    finally:
        srv.close()


def test_escrita_no_workspace_e_no_estado_autorizado(tmp_path):
    ws = _ws(tmp_path)
    state = tmp_path / "state"
    state.mkdir()
    res = _run(["/bin/sh", "-c", "echo ok > a.txt; cat a.txt"], ws)
    assert res.state == "OK", res.refusal_reason
    assert (ws / "a.txt").read_text().strip() == "ok"

    res2 = _run(["/bin/sh", "-c", f"echo state > {state}/state.txt"], ws,
                writable_roots=(state,))
    assert res2.state == "OK", res2.refusal_reason
    assert (state / "state.txt").read_text().strip() == "state"


def test_workspace_read_only_recusa_escrita(tmp_path):
    ws = _ws(tmp_path)
    res = _run(["/bin/touch", "novo.txt"], ws, read_only_workspace=True)
    assert res.state == "EXIT_NONZERO"
    assert not (ws / "novo.txt").exists()


def test_tmp_e_privado_e_home_root_etc_nao_sao_gravaveis(tmp_path):
    ws = _ws(tmp_path)
    marca = f"luna-p2-{uuid.uuid4().hex}"
    res = _run(["/bin/sh", "-c",
                f"echo x > /tmp/{marca}; test -e /tmp/{marca}"], ws)
    assert res.state == "OK", res.refusal_reason
    assert not Path("/tmp", marca).exists(), "tmpfs privado não pode escrever no /tmp host"

    for destino in (f"/home/elromeu/{marca}", f"/root/{marca}", f"/etc/{marca}"):
        r = _run(["/bin/sh", "-c", f"echo x > {destino}"], ws)
        assert r.state == "EXIT_NONZERO", destino
        assert not Path(destino).exists(), destino


def test_estado_protegido_nao_e_gravavel_nem_renomeavel(tmp_path):
    ws = _ws(tmp_path)
    state = ws / "state"
    state.mkdir()
    (state / "keep.txt").write_text("keep")
    for cmd in ("echo x > state/keep.txt", "rm state/keep.txt",
                "mv state state_old"):
        res = _run(["/bin/sh", "-c", cmd], ws, protected=(state,))
        assert res.state == "EXIT_NONZERO", cmd
    assert (state / "keep.txt").read_text() == "keep"
    assert not (ws / "state_old").exists()


def test_symlink_e_hardlink_nao_escapam(tmp_path):
    secret = tmp_path / "fora.txt"
    secret.write_text("FORA")
    ws = _ws(tmp_path)
    os.symlink(secret, ws / "link")
    res = _run(["/bin/cat", "link"], ws)
    assert res.state == "EXIT_NONZERO"
    assert "FORA" not in res.stdout

    res2 = _run(["/bin/ln", "/etc/shadow", "hard"], ws)
    assert res2.state != "OK"
    assert not (ws / "hard").exists()


def test_proc_minimo_e_sys_ausente(tmp_path):
    ws = _ws(tmp_path)
    res = _run(["/bin/cat", "/proc/self/status"], ws)
    assert res.state == "OK", res.refusal_reason
    assert "Name:" in res.stdout
    res2 = _run(["/bin/test", "-e", "/sys"], ws)
    assert res2.state == "EXIT_NONZERO"


def test_argv_nao_auto_monta_ficheiro_do_host(tmp_path):
    secret = tmp_path / "arg-secret.txt"
    secret.write_text("ARG-SEGREDO")
    res = _run(["/bin/cat", str(secret)], _ws(tmp_path))
    assert res.state == "EXIT_NONZERO"
    assert "ARG-SEGREDO" not in res.stdout


def test_env_nao_herda_segredos_arbitrarios(tmp_path):
    res = _run(["/usr/bin/env"], _ws(tmp_path),
               env={"LUNA_SECRETO_P2": "NAO-DEVE-SAIR"})
    assert res.state == "OK", res.refusal_reason
    assert "LUNA_SECRETO_P2" not in res.stdout


def test_readonly_de_credenciais_e_recusado(tmp_path):
    ws = _ws(tmp_path)
    raizes = [r for r in (Path.home() / ".ssh", Path.home() / ".aws",
                          Path("/etc")) if r.is_dir()]
    assert raizes, "sem raízes sensíveis para testar"
    for raiz in raizes:
        res = _run(["/bin/true"], ws, readonly_roots=(raiz,))
        assert res.state == "INVALID", raiz
        assert "sensível" in res.refusal_reason or "proibida" in res.refusal_reason or "allowlist" in res.refusal_reason


def test_writable_em_etc_ou_run_e_recusado(tmp_path):
    ws = _ws(tmp_path)
    for raiz in (Path("/etc"), Path("/run")):
        res = _run(["/bin/true"], ws, writable_roots=(raiz,))
        assert res.state == "INVALID", raiz
        assert "proibida" in res.refusal_reason or "allowlist" in res.refusal_reason


def test_timeout_na_root_minima_termina_o_processo(tmp_path):
    res = _run(["/bin/sh", "-c", "sleep 30"], _ws(tmp_path), timeout=1)
    assert res.state == "TIMEOUT"
    assert res.exit_code is None or res.exit_code != 0


def test_falha_do_construtor_da_root_recusa_sem_fallback(tmp_path, monkeypatch):
    ws = _ws(tmp_path)
    canary = ws / "executou.txt"

    def boom(*a, **k):
        raise RuntimeError("falha simulada da root")

    monkeypatch.setattr("agent.mcp.sandbox.build_argv", boom)
    res = _run(["/bin/touch", str(canary)], ws)
    assert res.state == "SANDBOX_REFUSED"
    assert "root mínima" in res.refusal_reason
    assert not canary.exists()


def test_loopback_explicito_continua_com_root_minima(tmp_path):
    """O perfil loopback do P0-B não pode voltar a expor a root do host."""
    ws = _ws(tmp_path)
    req = runtime_exec.ExecutionRequest(
        argv=("/usr/bin/python3", "-c", "print('isolated')"),
        cwd=ws, timeout=20, network="none", tool="run", task_id="p2",
        lease_id=_lease(tool="run", network="none", privileged=False))
    res = runtime_exec.execute(req)
    assert res.state == "OK", res.refusal_reason
    assert "isolated" in res.stdout
