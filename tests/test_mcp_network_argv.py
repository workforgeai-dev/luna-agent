"""Regressão: o argv que o wrapper de rede executa tem de ser o executável
que o sandbox realmente disponibiliza (o mesmo do caminho `network=false`).

Antes: `build_argv` resolvia o symlink do interpretador, mas o wrapper de rede
fazia `execvpe` do `self.argv` original (`LUNA_MCP_ARGV`). Um interpretador
dentro de um venv (`<repo>/.venv/bin/python`, invisível no root mínimo) falhava
só com `network=true` (FileNotFoundError, rc=1). Estes testes criam um venv
real e descartável, para não dependerem de como o pytest foi lançado.
"""
import json
import socket
import subprocess
import sys
from pathlib import Path

import pytest

import test_p1ab_sandbox as p1
from agent.mcp import McpManager, McpRegistry
from agent.mcp.sandbox import Mount

@pytest.fixture()
def venv_python(tmp_path):
    d = tmp_path / "venv"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(d)],
                   check=True, capture_output=True, timeout=60)
    py = d / "bin" / "python"
    assert py.is_symlink() or py.exists()
    return str(py)


def _registry(tmp, command, *, network, egress=None):
    spec = {"command": command, "enabled": True, "network": network,
            "risk_profile": "EXTERNAL_CAPABLE" if network else "TRUSTED_LOCAL",
            "workspace_mode": "rw"}
    if egress is not None:
        spec["egress"] = egress
    p = tmp / "registry.json"
    p.write_text(json.dumps({"servers": {"p1": spec}}))
    return McpRegistry(overlay_path=p)


@pytest.mark.parametrize("network", [False, True])
def test_interpretador_de_venv_arranca_com_e_sem_rede(tmp_path, venv_python, network):
    ws = tmp_path / "ws"
    ws.mkdir()
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    try:
        egress = {"hosts": ["localhost"], "ports": [srv.getsockname()[1]]} if network else None
        reg = _registry(tmp_path, [venv_python, str(p1._script(tmp_path))],
                        network=network, egress=egress)
        mgr = p1._mgr(tmp_path, ws, reg, allow_private=True)
        try:
            ok, out, err = p1._invoke(mgr, "env")
            assert ok, err
            assert ("HTTP_PROXY=http://127.0.0.1:18080" in out) is network
        finally:
            mgr.shutdown_all()
    finally:
        srv.close()


def test_executavel_inexistente_com_rede_falha_fechado(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    try:
        reg = _registry(tmp_path, ["/nao/existe/python", str(p1._script(tmp_path))],
                        network=True,
                        egress={"hosts": ["localhost"], "ports": [srv.getsockname()[1]]})
        mgr = p1._mgr(tmp_path, ws, reg, allow_private=True)
        try:
            ok, out, err = p1._invoke(mgr, "env")
            assert not ok and out == ""
            assert "McpProcessDied" in err
        finally:
            mgr.shutdown_all()
    finally:
        srv.close()


# -- unidade: o comando efetivo ---------------------------------------------

def test_effective_command_resolve_symlink_de_venv(venv_python):
    from agent.mcp.sandbox import effective_command
    cmd = effective_command([venv_python, "-c", "pass"], ())
    assert cmd[1:] == ["-c", "pass"]
    assert cmd[0] == str(Path(venv_python).resolve())
    assert cmd[0].startswith("/usr/")


def test_effective_command_preserva_path_sob_mount_explicito(venv_python):
    from agent.mcp.sandbox import effective_command
    venv_root = Path(venv_python).parents[1]
    cmd = effective_command([venv_python, "x"], (Mount(venv_root, str(venv_root), "ro"),))
    assert cmd[0] == str(Path(venv_python).absolute())


def test_effective_command_nao_altera_a_entrada(venv_python):
    from agent.mcp.sandbox import effective_command
    original = [venv_python, "a", "b"]
    effective_command(original, ())
    assert original == [venv_python, "a", "b"]


def test_effective_command_executavel_inexistente_fica_intacto():
    from agent.mcp.sandbox import effective_command
    assert effective_command(["/nao/existe/python", "x"], ()) == ["/nao/existe/python", "x"]
