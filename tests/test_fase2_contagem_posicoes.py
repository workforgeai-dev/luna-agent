"""Fase 2B (2026-10-13): contagem exacta noutras posições.

`escreve exatamente 3 frutos em frutos.txt` (contagem ANTES do destino) e
`cria frutos.txt com 3 frutos exatamente` (advérbio DEPOIS) só davam o
entregável: um ficheiro com um fruto fechava COMPLETED.

Contrato de contagem (o mesmo nas três posições):
- itens/bullets/tópicos/marcadores: `exact_items:N`, linhas de lista com
  marcador (`-`, `*`, `1.`...), decidível;
- `pelo menos N linhas`: `min_lines:N`, decidível;
- `exatamente N` de outra coisa (frutos, linhas, palavras, menções): requisito
  sem regra (UNPROVABLE): um fruto por linha não é garantia nenhuma
  («pera e uva» numa linha), por isso nem o trabalho certo fecha COMPLETED;
- `N frutos` sem advérbio: descrição, não condição (como antes)."""
import os

import pytest

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

import agent.runtime as rt_mod                                    # noqa: E402
from agent.contracts import TaskState                             # noqa: E402
from agent.executive import content_rule, declared_requirements   # noqa: E402
from test_kernel_qa import _RuntimeBase, escreve, fim             # noqa: E402

_ORIG = (rt_mod.make_plan, rt_mod.next_action)
TRES = "- maçã\n- banana\n- pera\n"


def tearDownModule():
    rt_mod.make_plan, rt_mod.next_action = _ORIG


def _conteudo(pedido):
    return [(r["target"], r["text"], content_rule(r)) for r in declared_requirements(pedido)
            if r["kind"] == "content"]


@pytest.mark.parametrize("pedido,esperado", [
    ("escreve exatamente 3 frutos em frutos.txt", [("frutos.txt", "com exatamente 3 frutos", "")]),
    ("cria frutos.txt com 3 frutos exatamente", [("frutos.txt", "com 3 frutos exatamente", "")]),
    ("cria frutos.txt com exatamente 3 frutos", [("frutos.txt", "com exatamente 3 frutos", "")]),
    ("escreve uma lista de exatamente três frutos no ficheiro frutos.txt",
     [("frutos.txt", "com exatamente três frutos", "")]),
    ("escreve exatamente 3 itens em lista.md", [("lista.md", "com exatamente 3 itens", "exact_items:3")]),
    ("cria lista.md com 3 itens exatamente", [("lista.md", "com 3 itens exatamente", "exact_items:3")]),
    ("write exactly 3 items to list.md", [("list.md", "com exactly 3 items", "exact_items:3")]),
    ("escreve 3 itens em lista.md", [("lista.md", "com 3 itens", "exact_items:3")]),
    ("escreve pelo menos 3 linhas em a.txt", [("a.txt", "com pelo menos 3 linhas", "min_lines:3")]),
    ("escreve pelo menos 3 itens em lista.md", []),          # sem advérbio nem régua: como antes
    ("escreve exatamente 3 linhas em a.txt", [("a.txt", "com exatamente 3 linhas", "exact_lines:3")]),
    ("cria a.txt com 3 linhas exatamente", [("a.txt", "com 3 linhas exatamente", "exact_lines:3")]),
    # verifier 2026-10-13: substantivo de 2 palavras, «num ficheiro», «só», vírgula
    ("escreve 3 bullet points em notas.md", [("notas.md", "com 3 bullet points", "exact_items:3")]),
    ("escreve exatamente 3 nomes de frutos num ficheiro frutos.txt",
     [("frutos.txt", "com exatamente 3 nomes de frutos", "")]),
    ("escreve só 3 itens em notas.md", [("notas.md", "com só 3 itens", "exact_items:3")]),
    ("escreve 3 itens, em notas.md", [("notas.md", "com 3 itens", "exact_items:3")]),
    ("escreve exatamente 3 frutos em frutos.txt e 2 legumes em legumes.txt",
     [("frutos.txt", "com exatamente 3 frutos", "")]),
])
def test_contagem_em_qualquer_posicao(pedido, esperado):
    assert _conteudo(pedido) == esperado


@pytest.mark.parametrize("pedido", [
    "escreve 3 frutos em frutos.txt",                         # sem advérbio: descrição
    "escreve 3 linhas em a.txt", "guarda 2 linhas em a.txt",   # sem advérbio nem régua: como antes (verifier)
    "escreve 3 linhas sobre gatos em a.txt",
    "cria frutos.txt com 3 frutos",
    "não escrevas exatamente 3 frutos em f.txt e cria g.txt",  # negado
    "lê exatamente 3 linhas de a.txt e escreve-as em b.txt",   # a contagem é da fonte
])
def test_sem_obrigacao_de_contagem(pedido):
    assert _conteudo(pedido) == []


def test_fonte_e_destino_como_no_head():
    # a contagem de um resumo de outra fonte fica como estava (r: E2E opevo)
    assert _conteudo("escreve em resumo.md um resumo de notas.md em 3 bullets") == [
        ("resumo.md", "resumo de notas.md em 3 itens em resumo.md", "exact_items:3+summary_of:notas.md")]


def test_linhas_exactas():
    from agent.executive import content_rule_result as r
    assert r("exact_lines:3", "a\nb\nc\n")[0] is True and r("exact_lines:3", "a\nb\nc")[0] is True
    assert r("exact_lines:3", "a\nb\n")[0] is False and r("exact_lines:3", "a\nb\nc\nd\n")[0] is False
    assert r("exact_lines:3", "")[0] is False
    assert r("exact_lines:3", "a\n\nb\nc\n")[0] is None       # linha em branco: 3 ou 4?
    assert r("exact_lines:3", "a\n\n\n")[0] is None
    assert r("exact_lines:3", "a\r\nb\r\nc\r\n")[0] is True
    for sep in ("\v", "\f", "\x85", "\u2028", "\r"):                  # verifier r2: só «\n» separa
        assert r("exact_lines:3", f"um{sep}dois\ntres\n")[0] is None, repr(sep)


class Runtime(_RuntimeBase):
    def test_frutos_nunca_concluem(self):
        for pedido in ("escreve exatamente 3 frutos em frutos.txt", "cria frutos.txt com 3 frutos exatamente"):
            for conteudo in ("maçã\n", "maçã\nbanana\npera\n", "maçã\nbanana\npera e uva\n"):
                self.caso(pedido, [escreve("frutos.txt", conteudo), fim("Feito.")], TaskState.INCOMPLETE)

    def test_itens_provam_e_refutam(self):
        for pedido in ("escreve exatamente 3 itens em lista.md", "cria lista.md com 3 itens exatamente",
                       "escreve 3 itens em lista.md"):
            self.caso(pedido, [escreve("lista.md", "- maçã\n"), fim("Feito.")], TaskState.FAILED)
            self.caso(pedido, [escreve("lista.md", TRES + "- uva\n"), fim("Feito.")], TaskState.FAILED)
            self.caso(pedido, [escreve("lista.md", TRES), fim("Feito.")], TaskState.COMPLETED)

    def test_linhas(self):
        self.caso("escreve 3 linhas em a.txt", [escreve("a.txt", "x\ny\nz\n"), fim("Feito.")], TaskState.COMPLETED)
        for p in ("escreve exatamente 3 linhas em a.txt", "cria a.txt com exatamente 3 linhas"):
            self.caso(p, [escreve("a.txt", "x\ny\nz\n"), fim("Feito.")], TaskState.COMPLETED)
            self.caso(p, [escreve("a.txt", "x\n"), fim("Feito.")], TaskState.FAILED)
