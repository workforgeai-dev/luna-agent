"""Fase 3 (2026-10-12): contagem exacta de uma coisa qualquer.

«cria frutos.txt com exatamente 3 frutos» não deixava requisito de conteúdo:
`_ESTRUTURA_EXIGIDA` só conhecia nomes fechados (linhas, itens, secções…), e um
ficheiro com 2 frutos dava COMPLETED. Contrato: «exatamente/exactly/precisamente
N <palavra>» é um sítio de obrigação; sem régua que o meça (só `exact_items`
tem), o requisito é UNPROVABLE e a task fica INCOMPLETE. Sem advérbio
(«app.py com 2 funções») fica como antes: é descrição, não contagem exigida.
Sonda: experiments/fase3-2026-10-12/p_exacto.py."""
import os

import pytest

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

import agent.runtime as rt_mod                                   # noqa: E402
from agent.contracts import TaskState                            # noqa: E402
from agent.executive import content_rule, declared_requirements  # noqa: E402
from test_kernel_qa import _RuntimeBase, escreve, fim            # noqa: E402

_ORIG = (rt_mod.make_plan, rt_mod.next_action)


def tearDownModule():
    rt_mod.make_plan, rt_mod.next_action = _ORIG


def _conteudo(pedido):
    return [r for r in declared_requirements(pedido) if r["kind"] == "content"]


@pytest.mark.parametrize("pedido", [
    "cria frutos.txt com exatamente 3 frutos", "create fruits.txt with exactly 3 fruits",
    "cria a.txt com precisamente 5 nomes de cidades", "cria a.txt com exactamente três frutos",
    "escreve nomes.md com exatamente 10 nomes",
])
def test_contagem_exacta_sem_regua_e_requisito_sem_prova(pedido):
    reqs = _conteudo(pedido)
    assert reqs and all(content_rule(r) == "" for r in reqs), reqs


@pytest.mark.parametrize("pedido, regra", [
    # a régua que existe continua a decidir
    ("cria notas.md com exatamente 3 itens", "exact_items:3"),
    ("cria notas.md com exactly 3 bullet points", "exact_items:3"),
    ("cria a.txt com pelo menos 3 linhas", "min_lines:3"),
    # a contagem depois de um literal sem aspas pode ser parte dele: como antes (verifier)
    ("cria a.txt com o texto: isto é um teste que corre exatamente 3 vezes por dia", "has_text:isto_e_um_teste"),
    ("cria a.txt com o conteúdo: exactly 2 cats and exactly 3 dogs", "has_text:exactly_2_cats"),
])
def test_regua_existente_cobre_o_sitio(pedido, regra):
    assert [content_rule(r) for r in _conteudo(pedido)] == [regra]


@pytest.mark.parametrize("pedido", [
    # a excepção do literal só vale na mesma cláusula e sem aspas (verifier r2)
    "cria a.txt com o texto olá. a.txt com exatamente 3 frutos", "cria a.txt com exatamente 3 frutos. a.txt com o texto olá",
    'cria a.txt com o texto "olá"; deve ter exatamente 3 frutos', 'cria a.txt com o texto "olá" e com exatamente 3 frutos',
])
def test_contagem_fora_do_literal_conta(pedido):
    reqs = _conteudo(pedido)
    assert reqs and all(content_rule(r) == "" for r in reqs), reqs


@pytest.mark.parametrize("pedido", [
    # sem advérbio é descrição: como antes
    "cria app.py com 2 funções", "cria frutos.txt com 3 frutos",
    # o advérbio não está colado a uma contagem
    "cria a.txt com exatamente o que pediste", "cria a.txt exatamente como o b.txt",
])
def test_sem_contagem_exacta_como_antes(pedido):
    assert not _conteudo(pedido)


@pytest.mark.parametrize("pedido, alvo", [
    # a contagem colada a uma FONTE não é atribuída à fonte (verifier)
    ("escreve em resumo.md um resumo de notas.md com exatamente 3 frases", "notas.md"),
    ("cria b.txt a partir de a.txt, exatamente 3 frutos", "a.txt"),
])
def test_contagem_na_fonte_fica_por_decidir(pedido, alvo):
    reqs = [r for r in _conteudo(pedido) if r["target"] == alvo]
    assert reqs and all(r["text"].endswith("(alvo por decidir)") for r in reqs), reqs


class Runtime(_RuntimeBase):
    def test_contagem_exacta_nunca_conclui(self):
        # antes: 2 frutos → COMPLETED
        for c in ("maçã\npera\n", "maçã\npera\nkiwi\n"):
            self.caso("cria frutos.txt com exatamente 3 frutos", [escreve("frutos.txt", c), fim("Criei.")],
                      TaskState.INCOMPLETE)
        self.caso("create fruits.txt with exactly 3 fruits", [escreve("fruits.txt", "apple\n"), fim("Done.")],
                  TaskState.INCOMPLETE)

    def test_itens_exactos_como_antes(self):
        p = "cria notas.md com exatamente 3 itens"
        self.caso(p, [escreve("notas.md", "- a\n- b\n- c\n"), fim("Criei.")], TaskState.COMPLETED)
        self.caso(p, [escreve("notas.md", "- a\n- b\n"), fim("Criei.")], TaskState.FAILED)

    def test_literal_com_contagem_como_antes(self):
        p = "cria a.txt com o texto: isto é um teste que corre exatamente 3 vezes por dia"
        self.caso(p, [escreve("a.txt", "isto é um teste que corre exatamente 3 vezes por dia\n"), fim("Criei.")],
                  TaskState.COMPLETED)

    def test_sem_adverbio_como_antes(self):
        self.caso("cria app.py com 2 funções", [escreve("app.py", "def a():\n    pass\n"), fim("Criei.")],
                  TaskState.COMPLETED)
