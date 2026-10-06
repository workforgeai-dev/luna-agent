"""X4 — Herança de Operação em Follow-up.

"faz o mesmo para b.txt com o texto dois", depois de um turno anterior que
apagou linhas de a.txt, deve herdar a OPERAÇÃO e a INTENÇÃO da Task anterior,
mas deixar o alvo/argumentos do pedido actual substituir os do anterior — sem
DSL/parser de operação: a composição é textual, a substituição fica a cargo do
mesmo planeador (LLM) que já resolve toda a restante intenção em texto livre.

A detecção e a composição são puras e determinísticas (agent/continuity), tal
como X3. Os testes provam COMPORTAMENTO (o que é herdado, quando se pergunta,
quando NUNCA se inventa um antecedente), não apenas parsing de strings.
"""
from __future__ import annotations

import builtins
import sys
import unittest
from unittest import mock

from agent import cli, continuity
from agent.contracts import Task, TaskState


def _task(request="trabalho", *, project="proj", title="", id="",
          status=TaskState.COMPLETED, created_at=1000.0, updated_at=None):
    t = Task(request=request, working_directory="/tmp", project=project,
             title=title, status=status)
    if id:
        t.id = id
    t.created_at = created_at
    t.updated_at = updated_at
    return t


class FakeTM:
    def __init__(self, tasks):
        self._tasks = tasks

    def list(self, **kw):
        return list(self._tasks)


# --------------------------------------------------------------------------- #
# agent.continuity.operation_followup — unidade pura
# --------------------------------------------------------------------------- #
class TestOperationFollowupPuro(unittest.TestCase):
    def test_followup_positivo_herda_a_operacao_anterior(self):
        anterior = _task("apaga as linhas de a.txt com o texto um",
                         created_at=1000.0)
        res = continuity.operation_followup(
            "agora faz o mesmo para b.txt com o texto dois", [anterior])
        self.assertEqual(res.status, "resolved")
        self.assertIn("apaga as linhas de a.txt com o texto um", res.request)
        self.assertIn("agora faz o mesmo para b.txt com o texto dois", res.request)

    def test_followup_com_target_diferente_preserva_o_novo_alvo(self):
        anterior = _task("apaga as linhas de a.txt com o texto um")
        res = continuity.operation_followup(
            "faz o mesmo para relatorio.csv", [anterior])
        self.assertEqual(res.status, "resolved")
        self.assertIn("relatorio.csv", res.request)
        self.assertIn("a.txt", res.request)   # antecedente continua presente p/ o planeador

    def test_followup_com_argumento_diferente_preserva_o_novo_argumento(self):
        anterior = _task("apaga as linhas de a.txt com o texto um")
        res = continuity.operation_followup(
            "faz o mesmo para a.txt com o texto dois", [anterior])
        self.assertEqual(res.status, "resolved")
        self.assertIn("texto dois", res.request)

    def test_followup_sem_target_ainda_assim_herda_a_operacao(self):
        anterior = _task("apaga as linhas de a.txt com o texto um")
        res = continuity.operation_followup("faz o mesmo outra vez", [anterior])
        self.assertEqual(res.status, "resolved")
        self.assertIn("a.txt", res.request)

    def test_followup_ambiguo_pede_clarificacao(self):
        t1 = _task("apaga linhas de a.txt", project="cobra", created_at=1000.0)
        t2 = _task("apaga linhas de x.txt", project="mangusto", created_at=2000.0)
        res = continuity.operation_followup(
            "faz o mesmo que fizeste no projeto cobra ou no projeto mangusto",
            [t1, t2])
        self.assertEqual(res.status, "ambiguous")
        self.assertEqual(len(res.candidates), 2)
        self.assertTrue(res.question)

    def test_followup_depois_de_tarefa_de_tipo_diferente_ainda_herda(self):
        anterior = _task("resume notas.md em 3 bullets", project="docs")
        res = continuity.operation_followup(
            "faz o mesmo para outras-notas.md", [anterior])
        self.assertEqual(res.status, "resolved")
        self.assertIn("resume notas.md em 3 bullets", res.request)

    def test_sem_marcador_nao_herda_pedido_novo_e_independente(self):
        anterior = _task("apaga as linhas de a.txt com o texto um")
        res = continuity.operation_followup(
            "lista os ficheiros da pasta actual", [anterior])
        self.assertIsNone(res)

    def test_sem_antecedente_nao_inventa(self):
        res = continuity.operation_followup("faz o mesmo para b.txt", [])
        self.assertIsNone(res)

    def test_pedido_vazio_nao_dispara(self):
        self.assertIsNone(continuity.operation_followup("   ", [_task()]))


# --------------------------------------------------------------------------- #
# cli._maybe_followup_operation — integração (TTY / sem TTY)
# --------------------------------------------------------------------------- #
class TestMaybeFollowupOperationCLI(unittest.TestCase):
    def test_resolve_automatico_sem_interacao(self):
        tm = FakeTM([_task("apaga as linhas de a.txt com o texto um")])
        out = cli._maybe_followup_operation(
            "agora faz o mesmo para b.txt com o texto dois", tm)
        self.assertIsNotNone(out)
        self.assertIn("a.txt", out)
        self.assertIn("b.txt", out)

    def test_sem_marcador_devolve_none(self):
        tm = FakeTM([_task("apaga as linhas de a.txt com o texto um")])
        out = cli._maybe_followup_operation("qual é a hora em Lisboa?", tm)
        self.assertIsNone(out)

    def test_ambiguo_sem_tty_nao_escolhe_em_silencio(self):
        t1 = _task("apaga linhas de a.txt", project="cobra")
        t2 = _task("apaga linhas de x.txt", project="mangusto")
        tm = FakeTM([t1, t2])
        with mock.patch.object(sys.stdin, "isatty", return_value=False), \
             mock.patch.object(sys.stdout, "isatty", return_value=False):
            out = cli._maybe_followup_operation(
                "faz o mesmo que fizeste no projeto cobra ou no projeto mangusto", tm)
        self.assertIsNone(out)

    def test_ambiguo_com_tty_resolve_pela_resposta(self):
        t1 = _task("apaga linhas de a.txt", project="cobra", id="t-cobra")
        t2 = _task("apaga linhas de x.txt", project="mangusto", id="t-mangusto")
        tm = FakeTM([t1, t2])
        with mock.patch.object(sys.stdin, "isatty", return_value=True), \
             mock.patch.object(sys.stdout, "isatty", return_value=True), \
             mock.patch.object(builtins, "input", return_value="cobra"):
            out = cli._maybe_followup_operation(
                "faz o mesmo que fizeste no projeto cobra ou no projeto mangusto", tm)
        self.assertIsNotNone(out)
        self.assertIn("apaga linhas de a.txt", out)


if __name__ == "__main__":
    unittest.main()
