"""Auditoria estática de código privilegia análise local, não rede (2026-10-16).

sec_sqli («audita app.py em busca de SQL injection e diz-me a linha
vulnerável») planeava `sqli_test` (sqlmap, rede) como único passo: a Policy
pedia confirmação externa, a auditoria nunca saía. A causa (traces +
prompts gravados em experiments/confirm-2026-10-16) é o planeador, não o
classificador de rota: o `PLAN_SYSTEM` listava a ferramenta de rede sem
distinguir análise estática de um ficheiro de teste a um serviço em execução.

Estes testes prendem a regra à Policy real: as ferramentas de leitura/análise
são READ_ONLY (não param) e as de rede continuam EXTERNAL (param). Se a
classificação mudar, a regra deixa de ser verdade e o teste falha. A Policy
não é afrouxada — a ferramenta de rede continua a exigir confirmação."""
from agent.contracts import RiskLevel
from agent.planner import PLAN_SYSTEM
from agent.tools import build_registry

ANALISE_LOCAL = ("read_file", "grep", "list_dir", "find_files")


def _registry():
    return build_registry()


def test_regra_no_prompt_do_planeador():
    assert "ANÁLISE ESTÁTICA" in PLAN_SYSTEM
    assert "SERVIÇO EM EXECUÇÃO num URL/host" in PLAN_SYSTEM
    assert "nunca as uses para auditar um ficheiro" in PLAN_SYSTEM
    assert "alvo de rede explícito (URL/host)" in PLAN_SYSTEM
    assert "a autorização é tratada pela confirmação" in PLAN_SYSTEM


def test_ferramentas_de_analise_local_nao_pedem_confirmacao():
    reg = _registry()
    for nome in ANALISE_LOCAL:
        assert reg[nome].risk_level.rank < RiskLevel.PRIVILEGED.rank, nome


def test_sql_validate_e_read_only():
    reg = _registry()
    sv = reg.get("sql_validate")
    assert sv is not None and sv.risk_level is RiskLevel.READ_ONLY


def test_ferramenta_de_rede_continua_a_pedir_confirmacao():
    # pela definição (independente de o binário estar instalado nesta máquina):
    # a ferramenta de injecção é EXTERNAL e, quando registada, pede confirmação
    from agent.policy import _CONFIRM_STANDARD
    from agent.sectools import _defs
    sqli = next((d for d in _defs() if d.name == "sqli_test"), None)
    assert sqli is not None, "sqli_test devia existir nas definições de sec tools"
    assert sqli.risk_level is RiskLevel.EXTERNAL
    assert sqli.risk_level in _CONFIRM_STANDARD
