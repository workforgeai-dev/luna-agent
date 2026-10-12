"""Fase 3 (2026-10-12): nomes de ficheiro que começam por letra não ASCII.

`_FICHEIRO_NOMEADO` e `_NOME_REMOVIVEL` exigiam a 1.ª letra em `[A-Za-z0-9_]`:
«cria Índice.md com o texto olá» não tinha entregável nenhum e um run vazio
dava COMPLETED; «apaga Índice.md» não tinha requisito de remoção."""
import os

import pytest

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

import agent.runtime as rt_mod                                   # noqa: E402
from agent.contracts import TaskState                            # noqa: E402
from agent.executive import declared_deliverables, declared_requirements  # noqa: E402
from test_kernel_qa import _RuntimeBase, escreve, fim, run       # noqa: E402

_ORIG = (rt_mod.make_plan, rt_mod.next_action)


def tearDownModule():
    rt_mod.make_plan, rt_mod.next_action = _ORIG


@pytest.mark.parametrize("pedido, entregaveis", [
    ("cria Índice.md com o texto olá", ["Índice.md"]),
    ("cria ÉPOCA.md e Ómega.txt", ["ÉPOCA.md", "Ómega.txt"]),
    ("cria índice.md", ["índice.md"]),
    ("cria résumé.md", ["résumé.md"]),        # já funcionava
    # NFD (macOS, alguns IME): o diacrítico combinante não parte o nome (verifier)
    ("cria I\u0301ndice.md com olá", ["I\u0301ndice.md"]),
])
def test_entregavel_com_inicial_nao_ascii(pedido, entregaveis):
    assert declared_deliverables(pedido) == entregaveis


@pytest.mark.parametrize("pedido, regra", [
    # fonte com inicial não ASCII tem a mesma régua que a ASCII (verifier)
    ("ordena Ádados.txt alfabeticamente e grava em b.txt", "sorted:asc-lex"),
    ("converte Ádados.csv para b.json", "convert:csv_json"),
    ("cria b.txt com o número de linhas de Ádados.txt", "line_count:Ádados.txt"),
])
def test_fonte_com_inicial_nao_ascii(pedido, regra):
    from agent.executive import content_rule
    assert [content_rule(r) for r in declared_requirements(pedido) if r["kind"] == "content"] == [regra]


def test_remocao_nfd():
    assert [(r["kind"], r["target"]) for r in declared_requirements("apaga I\u0301ndice.md")] == [
        ("removal", "I\u0301ndice.md")]


def test_remocao_com_inicial_nao_ascii():
    assert [(r["kind"], r["target"]) for r in declared_requirements("apaga Índice.md")] == [("removal", "Índice.md")]


class Runtime(_RuntimeBase):
    P = "cria Índice.md com o texto olá"

    def test_nome_acentuado(self):
        # antes: run vazio → COMPLETED; agora o entregável falta
        self.caso(self.P, [run("true"), fim("Criei.")], TaskState.FAILED)
        self.caso(self.P, [escreve("Índice.md", "olá\n"), fim("Criei.")], TaskState.COMPLETED)
        self.caso(self.P, [escreve("Índice.md", "adeus\n"), fim("Criei.")], TaskState.FAILED)

    def test_remocao_nfd_contra_ficheiro_nfc(self):
        # auditoria final: o lexists do nome exacto em bytes dava COMPLETED com o ficheiro lá
        self.caso("apaga I\u0301ndice.md", [run("true"), fim("Apaguei.")], TaskState.FAILED, {"Índice.md": "x\n"})
        self.caso("apaga Índice.md", [run("true"), fim("Apaguei.")], TaskState.FAILED, {"I\u0301ndice.md": "x\n"})
        self.caso("apaga I\u0301ndice.md", [run("rm Índice.md"), fim("Apaguei.")], TaskState.COMPLETED,
                  {"Índice.md": "x\n"})

    def test_remocao_acentuada(self):
        self.caso("apaga Índice.md", [run("rm Índice.md"), fim("Apaguei.")], TaskState.COMPLETED,
                  {"Índice.md": "x\n"})
        self.caso("apaga Índice.md", [run("true"), fim("Apaguei.")], TaskState.FAILED, {"Índice.md": "x\n"})
