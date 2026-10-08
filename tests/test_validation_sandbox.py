"""sec-review 2026-10-08: o pytest de validação executa código escrito pela task
(test_*.py, conftest.py) e corria no host com o env completo, fora do bwrap,
da policy, do scope e da missão. Agora passa pela mesma fronteira da tool `run`."""
from pathlib import Path

import pytest

from agent import tools, validation


@pytest.mark.skipif(not tools._sandbox_disponivel(), reason="bwrap indisponível")
def test_pytest_de_validacao_nao_escreve_fora_do_workspace(tmp_path):
    ws, fora = tmp_path / "ws", tmp_path / "fora.txt"
    ws.mkdir()
    (ws / "test_x.py").write_text(
        f"def test_x():\n    open({str(fora)!r}, 'w').write('escape')\n")
    rc, out = validation._run(["python3", "-m", "pytest", "-q", "-p", "no:cacheprovider"], ws)
    assert not fora.exists(), "CRÍTICO: o pytest de validação escreveu fora do workspace"
    assert rc == 1, out


def test_pytest_de_validacao_recusa_workspace_com_estado_protegido(tmp_path, monkeypatch):
    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setattr(tools, "_protected_state_dirs", lambda: (ws.resolve(),))
    rc, out = validation._run(["python3", "-m", "pytest", "-q"], ws)
    assert rc == -1 and "protegido" in out
