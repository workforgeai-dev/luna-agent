"""Paragens por confirmação depois do trabalho feito (investigação 2026-10-16).

Em 66 prompts gravados (experiments/confirm-2026-10-16) o critério «testes
automatizados passam» nunca chegou ao modelo; as paragens vinham da forma do
comando: `python test_calc.py`, `python -c "import py_compile…"` e
`python app.py` são PRIVILEGED (interpretador sobre código arbitrário), as
equivalentes `python -m pytest`/`python -m py_compile` não. O executor diz-lho
em ACTION_SYSTEM. Estes testes prendem a regra à Policy real: se a
classificação mudar, a regra deixa de ser verdade e o teste falha. A Policy
não é afrouxada: as formas desaconselhadas continuam a pedir confirmação."""
from agent.contracts import RiskLevel
from agent.planner import ACTION_SYSTEM
from agent.tools import classify_command

RECOMENDADAS = ["python -m pytest test_calc.py", "python -m py_compile calc.py"]
DESACONSELHADAS = ["python test_calc.py", "python app.py",
                   "python -c \"import py_compile; py_compile.compile('calc.py')\""]


def test_regra_no_prompt_do_executor():
    texto = ACTION_SYSTEM.format(tools="")
    assert "`python -m pytest <ficheiro>` (nunca `python test_x.py`)" in texto
    assert "`python -m py_compile <ficheiro>` (nunca `python -c`)" in texto
    assert "não o faças só para confirmar uma alteração já feita" in texto


def test_formas_recomendadas_nao_pedem_confirmacao():
    for cmd in RECOMENDADAS:
        assert classify_command(cmd).rank < RiskLevel.PRIVILEGED.rank, cmd


def test_formas_desaconselhadas_continuam_a_pedir_confirmacao():
    for cmd in DESACONSELHADAS:
        assert classify_command(cmd) is RiskLevel.PRIVILEGED, cmd
