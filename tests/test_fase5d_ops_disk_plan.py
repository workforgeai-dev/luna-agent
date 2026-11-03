"""Fase 5D — planeamento de ops_disk: `df` sem `du` (contrato A).

Caso `ops_disk` (experiments/opevo-2026-10-06/bench.py): «quanto espaço em disco
está a ser usado na partição /home?», critério «Reportar a percentagem real de uso
da partição /home, igual à de `df`». Contrato A puro: espaço global do sistema de
ficheiros. O verificador determinístico (`disk_qa.disk_obligations`) só conhece `df`;
não existe obrigação de `du` em lado nenhum. O `du -sh /home/*` era escolha livre do
planner (LLM), falhava em pastas sem permissão e disparava o gate C4b
(`verification.py`), deixando a task INCOMPLETE apesar de a resposta `df` estar correcta.

A correcção é uma regra de planeamento em PLAN_SYSTEM/ACTION_SYSTEM (padrão de c9187f3):
usar `df` para o uso de uma partição e só usar `du` quando o pedido pergunta
EXPLICITAMENTE por ocupação de diretórios. Estes testes prendem a regra à camada
determinística real; nenhum gate (C4b) nem o oráculo são afrouxados.
"""
import sys
import types
from pathlib import Path

import pytest

from agent.planner import ACTION_SYSTEM, PLAN_SYSTEM
from agent.disk_qa import disk_obligations
from agent.verification import _falha_de_execucao_por_recuperar, _compensada_por_conteudo

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiments" / "opevo-2026-10-06"))
from bench import _disk_ok, _resposta_do_stdout  # noqa: E402

# df -B1 /home em 2026-10-19: 954G/512G/441G, 54% (mesma fixture dos testes 5B/5C)
DF = (54, 1023653761024, 549198012416, 472893677568)

_CAB = ("[rota: OPS]\nTASK x\n\n● INCOMPLETE  (task x)\n")
_ROD = ("\n\nValidação: FAIL\n  ✗ passos sem falha [execution]\n"
        "  ! dados de /home [disco:usado] sem veredicto: disco(/home) = 54% usado\n")


def _stdout(resposta: str) -> str:
    """Envolve a resposta do modelo na moldura do CLI (cabeçalho de estado e rodapé
    de validação da LUNA, que contém o «54%» do verificador)."""
    return _CAB + resposta + _ROD


# --- 1 e 2: a regra está nas duas camadas de planeamento (padrão c9187f3) ---

def test_regra_df_sem_du_no_plano():
    assert "`df`" in PLAN_SYSTEM
    assert "du` para isto" in PLAN_SYSTEM
    assert "EXPLICITAMENTE que diretórios/ficheiros ocupam mais espaço" in PLAN_SYSTEM


def test_regra_df_sem_du_no_executor():
    texto = ACTION_SYSTEM.format(tools="")
    assert "usa `df`" in texto
    assert "du` sobre as pastas para isto" in texto
    assert "falha de execução não recuperada bloqueia" in texto
    assert "EXPLICITAMENTE que diretórios ou ficheiros ocupam mais espaço" in texto


# --- 3: pedido de capacidade/uso da partição -> obrigação df, sem du supérfluo ---

def test_particao_cria_obrigacao_df():
    obs = disk_obligations("quanto espaço em disco está a ser usado na partição /home?")
    assert obs, "a pergunta da partição tem de criar obrigação verificável"
    assert all(o["op"] == "disco" for o in obs)
    assert any(o["source"] == "/home" for o in obs)


def test_resposta_so_df_satisfaz_o_contrato():
    # uma resposta sem qualquer passo `du` cumpre o contrato A: df sozinho basta
    resp = "A partição /home tem 954G no total, dos quais 512G estão em uso (54%) e 441G livres."
    assert _disk_ok(_stdout(resp), DF) is True


# --- 4: pedido explícito de diretórios NÃO é satisfeito só com df ---

def test_diretorios_nao_cria_obrigacao_df():
    # é uma pergunta de `du` (ocupação por pasta), sem verificador: df não a satisfaz
    assert disk_obligations("que diretórios ocupam mais espaço em /home/elromeu?") == []
    assert disk_obligations("quais as pastas que mais ocupam espaço em /home/elromeu?") == []


# --- 5: um comando obrigatório que falha continua a bloquear a conclusão (C4b) ---

def test_c4b_falha_de_execucao_continua_a_bloquear():
    t = types.SimpleNamespace(
        request="quanto espaço em disco está a ser usado na partição /home?",
        validation={"checks": [{"check": "passos sem falha", "level": "execution", "ok": False}]},
    )
    assert _falha_de_execucao_por_recuperar(t) is True
    # sem obrigação de conteúdo no pedido, nada compensa a falha -> gate bloqueia
    assert _compensada_por_conteudo(t, {}) is False


def test_c4b_sem_falha_nao_bloqueia():
    t = types.SimpleNamespace(
        request="quanto espaço em disco está a ser usado na partição /home?",
        validation={"checks": [{"check": "passos sem falha", "level": "execution", "ok": True}]},
    )
    assert _falha_de_execucao_por_recuperar(t) is False


# --- 6: números/unidades incompatíveis não passam a validação do oráculo ---

@pytest.mark.parametrize("resp", [
    "A partição /home tem 954G no total, 700G em uso (54%).",   # 700G != 512G usado
    "A partição /home está a 80% de utilização.",               # 80% != 54%
    "A partição /home tem 512G livres (54% utilizado).",         # 512G é usado, não livre
])
def test_oraculo_rejeita_quantidades_incompativeis(resp):
    assert _disk_ok(_stdout(resp), DF) is False


# --- 7: o texto de validação da própria LUNA não pode satisfazer o oráculo ---

def test_oraculo_ignora_texto_de_validacao_da_luna():
    # «54%» só existe na moldura da LUNA; a resposta do modelo afirma 44%
    resp = "A partição /home tem 954G, com 512G livres e 44% de utilização."
    out = _stdout(resp)
    assert "54%" in out
    assert "54%" not in _resposta_do_stdout(out)
    assert _disk_ok(out, DF) is False
