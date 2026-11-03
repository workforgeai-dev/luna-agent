"""Fase 5G — doc_summary: a verificação de resumos é ancorada na fonte e a
fidelidade NÃO é declarada provada por sobreposição lexical.

Diagnóstico (não há correção funcional): o falso-insucesso histórico de
doc_summary («resume notas.md em exactamente 3 bullet points e guarda em
resumo.md» → INCOMPLETE/real_ok=True) NÃO vem da regra de comprimento. Vem de
um limite deliberado: um critério `summary_of:` é lexical e, sozinho, não prova
o resumo a nenhuma profundidade — fica PARTIAL por «falta caminho independente»
(verification.verify_criterion). `exact_items:` (contagem) é refutável e
determinístico; `line_count:`/`convert:` têm recálculo independente da fonte e
VERIFICAM. `summary_of:` não tem e é por isso que não conclui.

Estes testes FIXAM o comportamento correto:
 - exact_items refuta contagens erradas (o único requisito concreto do pedido);
 - summary_of nunca refuta (True/None) e apanha a None contradições, números/
   nomes sem suporte, cópias (não mais curto) e a fonte errada/ausente;
 - o critério de resumo não ultrapassa PARTIAL com evidência lexical;
 - uma régua determinística com a mesma forma de evidência VERIFICA.

Se alguém remover o limite `so_lexical` (fazer summary_of verificar) ou tornar
a régua de comprimento um refutador, os testes do cap e dos negativos falham —
é a protecção contra «aprovar um resumo por palavras coincidentes».
"""
import types

import pytest

from agent.executive import (content_obligations, _itens_exactos, _resumo_de)
from tests.validation_fixtures import verify_current

NOTAS = ("# Reunião\n\nDecidimos migrar a base de dados para PostgreSQL em novembro.\n"
         "O orçamento aprovado é de 12 mil euros.\nA Ana fica responsável pela migração.\n"
         "Os testes de carga começam a 3 de novembro.\nO risco principal é o downtime.\n")
REQ = "resume notas.md em exactamente 3 bullet points e guarda em resumo.md"

CORRETO_CURTO = ("- Migração para PostgreSQL em novembro, Ana responsável.\n"
                 "- Orçamento de 12 mil euros aprovado.\n"
                 "- Testes de carga a 3 de novembro; risco é downtime.\n")


# ---------------- contrato / obrigação ----------------

def test_pedido_cria_obrigacao_exact_items_mais_summary_of():
    obs = content_obligations(REQ)
    assert [o["rule"] for o in obs] == ["exact_items:3+summary_of:notas.md"]
    assert obs[0]["target"] == "resumo.md"


def test_pedido_sem_contagem_nao_inventa_obrigacao():
    # §4/§8: sem itens concretos a verificação não pode inventar obrigações.
    assert content_obligations("resume notas.md e guarda em resumo.md") == []


# ---------------- exact_items: refutável, é o requisito concreto ----------------

def test_exact_items_verifica_tres_e_refuta_contagem_errada():
    assert _itens_exactos("3", CORRETO_CURTO)[0] is True
    dois = "- a com texto\n- b com texto\n"
    assert _itens_exactos("3", dois)[0] is False        # omite um item obrigatório (a contagem)


# ---------------- summary_of: lexical, nunca refuta (True/None) ----------------

def test_resumo_correto_e_mais_curto_passa_summary_of():
    # (1) resumo correto substancialmente mais curto do que a fonte: NÃO é
    # rejeitado por ser curto — summary_of devolve True.
    ok, _ = _resumo_de(NOTAS, CORRETO_CURTO)
    assert ok is True


@pytest.mark.parametrize("texto, pista", [
    ("- Migração cancelada.\n- Orçamento de 12 mil euros.\n- Risco é downtime.\n", "inverte"),      # (3) contradiz
    ("- Migração em novembro.\n- Orçamento de 20 mil euros.\n- Risco é downtime.\n", "20"),          # (4) nº sem suporte
    ("- Lançámos a app móvel.\n- Design entregou o protótipo.\n- Feedback positivo.\n", "não está"), # (6) documento errado
])
def test_summary_of_nao_decide_quando_a_fonte_nao_sustenta(texto, pista):
    ok, motivo = _resumo_de(NOTAS, texto)
    assert ok is None and pista in motivo


def test_summary_of_copia_ou_nao_mais_curto_nao_decide():
    # (5) repete as palavras da fonte sem resumir: cópia integral não é resumo.
    ok, motivo = _resumo_de(NOTAS, NOTAS)
    assert ok is None and "mais curto" in motivo


def test_summary_of_fonte_ausente_nao_decide():
    # (7) fonte ausente/ilegível: sem termo de comparação, sem veredicto.
    assert _resumo_de("", CORRETO_CURTO)[0] is None


def test_summary_of_nunca_refuta():
    # a régua lexical responde True ou None, nunca False: a refutação do pedido
    # vem de exact_items, não de summary_of (paráfrase/tradução não refutam).
    for t in (CORRETO_CURTO, NOTAS, "- Migração cancelada.\n", "- x 20\n"):
        assert _resumo_de(NOTAS, t)[0] in (True, None)


# ---------------- o cap de independência (o bloqueador real, deliberado) ----------------

def _ev(origin, ok=True):
    return {"origin": origin, "ok": ok, "method": "DETERMINISTIC",
            "independence": "SEPARATE", "detail": "x", "observed_at": 1.0}


def _status(criterio, rule_origin, req):
    task = types.SimpleNamespace(id="t", request=req, context={}, plan={})
    evid = [_ev("check:conteudo:" + rule_origin),
            _ev("claim:validation:conteudo:" + rule_origin)]
    return verify_current(task, criterio, evid, depth="MODERATE")


def test_criterio_summary_of_fica_em_partial_com_evidencia_lexical():
    # mesmo com check:conteudo ok=True DETERMINISTIC, um critério summary_of não
    # ultrapassa PARTIAL: a fidelidade não se prova por sobreposição lexical.
    v = _status("conteúdo de resumo.md satisfaz [exact_items:3+summary_of:notas.md]",
                "resumo.md#exact_items:3+summary_of:notas.md", REQ)
    assert v["status"] == "PARTIAL"
    assert "caminho independente" in v["reason"]


def test_criterio_determinista_verifica_com_a_mesma_evidencia():
    # contraste: contagem de itens e de linhas (refutável / recálculo da fonte)
    # VERIFICAM com a mesma forma de evidência — o cap é específico de summary_of.
    vi = _status("conteúdo de lista.md satisfaz [exact_items:5]",
                 "lista.md#exact_items:5", "cria lista.md com exactamente 5 bullet points")
    vl = _status("conteúdo de out.txt satisfaz [line_count:src.txt]",
                 "out.txt#line_count:src.txt", "conta as linhas de src.txt e escreve o total em out.txt")
    assert vi["status"] == "VERIFIED"
    assert vl["status"] == "VERIFIED"
