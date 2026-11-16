"""Regressão: o `run` sandboxed consegue executar o interpretador do próprio
venv do LUNA (`sys.executable`) com a semântica do venv, sem alargar a
superfície: o venv entra READ-ONLY, só se estiver na allowlist interna, e o
resto do repositório/HOME continua invisível.

Antes: a root mínima não tinha o venv; `{sys.executable} -m pytest` dava rc=127
dentro do sandbox, e os guards/exit codes testados nunca eram exercitados.
"""
import re
import sys
from pathlib import Path

import pytest

from agent import runtime_exec
from agent.tools import ToolContext, _run, _sandbox_disponivel

EM_VENV = sys.prefix != sys.base_prefix
RAIZ = Path(__file__).resolve().parent.parent
pytestmark = pytest.mark.skipif(not _sandbox_disponivel(), reason="sem bwrap")
precisa_venv = pytest.mark.skipif(not EM_VENV, reason="pytest não corre num venv")


def _sh(tmp_path, cmd):
    return _run({"command": cmd}, ToolContext(tmp_path, 60))


@precisa_venv
def test_interpretador_do_venv_corre_com_semantica_de_venv(tmp_path):
    ok, out, err = _sh(tmp_path, f'{sys.executable} -c "import sys; print(sys.prefix)"')
    assert ok, err
    assert out.strip() == sys.prefix


@precisa_venv
def test_dependencias_do_venv_resolvem_dentro_do_sandbox(tmp_path):
    ok, out, err = _sh(tmp_path, f'{sys.executable} -c "import pytest; print(pytest.__version__)"')
    assert ok, err
    assert out.strip() == pytest.__version__


@precisa_venv
@pytest.mark.parametrize("corpo,rc", [("def test_x():\n    assert 1 == 2\n", 1),
                                      ("import modulo_que_nao_existe_de_todo\n", 2),
                                      ("# sem testes\n", 5)])
def test_exit_codes_do_pytest_sao_preservados(tmp_path, corpo, rc):
    (tmp_path / "test_x.py").write_text(corpo)
    _ok, out, _err = _sh(tmp_path, f"{sys.executable} -m pytest -q -p no:cacheprovider test_x.py; echo rc=$?")
    assert out.strip().splitlines()[-1] == f"rc={rc}"


@precisa_venv
def test_venv_e_read_only(tmp_path):
    _ok, out, _err = _sh(tmp_path, f"touch {sys.prefix}/pwn 2>&1; echo rc=$?")
    assert "rc=0" not in out
    assert not (Path(sys.prefix) / "pwn").exists()


@precisa_venv
def test_so_o_venv_e_exposto_nao_o_repositorio_nem_a_home(tmp_path):
    cmd = (f"ls {RAIZ}/agent 2>&1 | head -1; "
           f"ls {Path.home()} 2>&1 | head -3; "
           f"ls {RAIZ}/.git 2>&1 | head -1; echo done")
    _ok, out, _err = _sh(tmp_path, cmd)
    assert "__init__.py" not in out and "config.py" not in out
    assert "Documentos" not in out and ".ssh" not in out
    assert "HEAD" not in out


@precisa_venv
def test_continua_sem_rede_e_sem_credenciais(tmp_path):
    """O interpretador corre (marcador afirmativo) e o connect() falha: sem rede."""
    _ok, out, _err = _sh(tmp_path, f'{sys.executable} -c "import socket; '
                                  f's=socket.socket(); s.settimeout(1); '
                                  f'print(\'REDE=\' + str(s.connect_ex((\'1.1.1.1\',53))))"')
    m = re.search(r"REDE=(-?\d+)", out)
    assert m, f"o interpretador não correu dentro do sandbox: {out!r}"
    assert m.group(1) != "0"


# -- unidade: a política de montagem ----------------------------------------

def _req(tmp_path, purpose="run"):
    return runtime_exec.ExecutionRequest(command="true", cwd=tmp_path, purpose=purpose)


@precisa_venv
def test_helper_monta_o_venv_ro_para_run(tmp_path):
    ms = runtime_exec._runtime_venv_mounts(_req(tmp_path))
    assert [(str(m.source), m.dest, m.mode) for m in ms] == [
        (str(Path(sys.prefix).resolve()), str(Path(sys.prefix).resolve()), "ro")]


@precisa_venv
def test_helper_nao_monta_para_outros_propositos(tmp_path):
    assert runtime_exec._runtime_venv_mounts(_req(tmp_path, purpose="docling")) == ()


def test_helper_fora_da_allowlist_nao_monta(tmp_path, monkeypatch):
    fora = tmp_path / "outro-venv"
    fora.mkdir()
    monkeypatch.setattr(sys, "prefix", str(fora))
    monkeypatch.setattr(sys, "base_prefix", "/usr")
    assert runtime_exec._runtime_venv_mounts(_req(tmp_path)) == ()


def test_helper_sem_venv_nao_monta(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "prefix", sys.base_prefix)
    assert runtime_exec._runtime_venv_mounts(_req(tmp_path)) == ()


@precisa_venv
def test_helper_recusa_venv_em_estado_protegido(tmp_path):
    req = runtime_exec.ExecutionRequest(command="true", cwd=tmp_path, purpose="run",
                                        protected=(Path(sys.prefix).resolve(),))
    assert runtime_exec._runtime_venv_mounts(req) == ()
