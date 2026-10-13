"""Fase 2E (2026-10-13): fonte não é destino, e a criação não desaparece.

`cria a partir de /tmp/x.txt` não dava requisito nenhum (um `run("true")`
concluía), e `cria a partir de x.txt` fazia da FONTE o entregável (o agente que
a escrevesse, ou a mera existência dela, provava a criação). Sem destino lido,
fica um requisito `ambiguous` «destino por nomear»: INCOMPLETE, nunca
COMPLETED. Com um destino a sério tudo fica como antes (fonte = derivação)."""
import os

import pytest

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

import agent.runtime as rt_mod                                    # noqa: E402
from agent.contracts import TaskState                             # noqa: E402
from agent.executive import declared_requirements                 # noqa: E402
from test_kernel_qa import _RuntimeBase, escreve, fim, run        # noqa: E402

_ORIG = (rt_mod.make_plan, rt_mod.next_action)


def tearDownModule():
    rt_mod.make_plan, rt_mod.next_action = _ORIG


def _req(pedido):
    return [(r["kind"], r["target"]) for r in declared_requirements(pedido)]


@pytest.mark.parametrize("pedido,fonte", [
    ("cria a partir de /tmp/x.txt", "/tmp/x.txt"),
    ("cria a partir de x.txt", "x.txt"),
    ("gera um relatório a partir de notas.txt", "notas.txt"),
    ("cria um resumo de notas.txt", "notas.txt"),
    ("create a report based on data.csv", "data.csv"),
])
def test_so_fonte_fica_destino_por_nomear(pedido, fonte):
    assert _req(pedido) == [("ambiguous", f"destino por nomear (o pedido só nomeia {fonte})")]


@pytest.mark.parametrize("pedido,esperado", [
    # com destino: como no HEAD (a fonte entra e a derivação decide)
    ("cria b.txt a partir de a.txt", [("deliverable", "b.txt"), ("deliverable", "a.txt")]),
    ("cria resumo.md a partir de /tmp/x.txt", [("deliverable", "resumo.md")]),
    ('cria "meu y.md" a partir de x.txt', [("ambiguous", "meu y.md")]),
    # o mesmo nome é fonte e destino: é destino
    ("cria a partir de a.txt e escreve em a.txt", [("deliverable", "a.txt")]),
    # sem verbo de criação não há obrigação de criar
    ("resume /tmp/x.txt", []),
    ("lê notas.txt", []),
])
def test_com_destino_ou_sem_criacao_como_antes(pedido, esperado):
    assert _req(pedido) == esperado


class Runtime(_RuntimeBase):
    def test_sem_destino_nunca_conclui(self):
        for pedido, ficheiros in (("cria a partir de /tmp/x.txt", {}),
                                  ("gera um relatório a partir de /var/log/syslog.log", {}),
                                  ("cria a partir de x.txt", {"x.txt": "dados\n"}),
                                  ("gera um relatório a partir de notas.txt", {"notas.txt": "dados\n"})):
            self.caso(pedido, [run("true"), fim("Feito: está tudo bem.")], TaskState.INCOMPLETE, ficheiros)

    def test_escrever_a_fonte_nao_prova_a_criacao(self):
        # a fonte não existia e o agente inventou-a: antes x.txt era o entregável
        self.caso("cria a partir de x.txt", [escreve("x.txt", "inventado\n"), fim("Criei.")], TaskState.INCOMPLETE)

    def test_destino_nomeado_continua_a_provar(self):
        self.caso("cria saida.md a partir de notas.txt", [escreve("saida.md", "dados\n"), fim("Criei saida.md.")],
                  TaskState.INCOMPLETE, {"notas.txt": "dados\n"})   # derivado: como no HEAD
        self.caso("cria saida.md com o texto olá", [escreve("saida.md", "olá\n"), fim("Criei.")],
                  TaskState.COMPLETED)
