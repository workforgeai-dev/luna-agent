"""Opevo 2026-10-06, bloco 2: polaridade M34.1 lida ao contrário.

1. Dupla negação ("confirma que nenhum teste falha", "não dão erro", "já não
   existe") era NEGATIVE: o pytest a PASSAR desmentia o critério e a task
   acabava FAILED; "apaga X e confirma que já não existe" ficava INCOMPLETE.
2. No negativo genuíno ("confirma que o teste test_a falha") o re-wrap
   `claim:validation:pytest` (M36.2) caía em pré-requisito com ok=False e o
   próprio pytest falhado bloqueava o critério: INCOMPLETE (já na base 13b9699).
"""
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

import agent.runtime as rt_mod                                   # noqa: E402
from agent import verification as V                              # noqa: E402
from agent.config import AgentConfig                             # noqa: E402
from agent.contracts import Task, TaskState                      # noqa: E402
from agent.runtime import AgentRuntime                           # noqa: E402

_ORIG = (rt_mod.make_plan, rt_mod.next_action)


def tearDownModule():
    rt_mod.make_plan, rt_mod.next_action = _ORIG


class Polaridade(unittest.TestCase):

    def test_dupla_negacao_e_estado_positivo(self):
        for texto in ("Corre o pytest e confirma que nenhum teste falha.",
                      "Corre os testes e confirma que não dão erro.",
                      "Corre os testes e confirma que não falham.",
                      "confirma que não há erros no log",
                      "Apaga lixo.tmp e confirma que já não existe.",
                      "o build não deve falhar",
                      "é esperado que não falhe",
                      "confirma que nunca falha",
                      "confirma que o teste não falha mais"):
            with self.subTest(texto):
                self.assertEqual("POSITIVE", V.criterion_polarity(texto)[0])
                self.assertEqual("", V.negative_clause(texto))

    def test_negativo_genuino_continua_negativo(self):
        for texto in ("Corre os testes e confirma que o teste test_x falha.",
                      "documenta no relatório que o ficheiro dados.csv não abre",
                      "o teste deve falhar",
                      "confirma que o servidor não responde",
                      "confirma que não há ligação à internet",
                      "confirma que o serviço não está activo",
                      "reporta a falha esperada do login",
                      "Mostra que a importação falhou e regista o erro.",
                      # qualificador desloca a negação: continua a haver falha
                      "confirma que o teste não falha sempre",
                      "confirma que o build não falha completamente",
                      "Confirma que o teste não falha silenciosamente, documentando sempre o erro"):
            with self.subTest(texto):
                self.assertEqual("NEGATIVE", V.criterion_polarity(texto)[0])

    def test_clausula_e_a_negativa_nao_a_dupla(self):
        texto = "confirma que não há erros no build e documenta que o teste test_x falha"
        self.assertEqual("documenta que o teste test_x falha", V.negative_clause(texto))


class Runtime(unittest.TestCase):
    """Runtime real (LLM scriptado) com um pytest real a passar ou a falhar."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wd = Path(self._tmp.name) / "wd"
        self.wd.mkdir()

    def corre(self, pedido, passa):
        (self.wd / "test_x.py").write_text(
            "def test_a():\n    assert %s\n" % ("True" if passa else "1 == 2"))
        cfg = AgentConfig(state_root=Path(self._tmp.name) / "state")
        cfg.mcp_enabled = False
        cfg.rag_enabled = False
        cfg = cfg.ensure()
        seq = [{"thought": "pytest", "tool": "run",
                "args": {"command": "python3 -m pytest -q test_x.py"}}]
        rt_mod.make_plan = lambda llm, request, context: ["passo"]
        rt_mod.next_action = lambda *a, **k: seq.pop(0) if seq else {"done": True, "result": "feito"}
        runtime = AgentRuntime(cfg, lambda step, decision: True)
        runtime.progress = lambda *a, **k: None
        return runtime.run(Task(request=pedido, working_directory=str(self.wd)))

    def test_nenhum_teste_falha(self):
        pedido = "Corre o pytest e confirma que nenhum teste falha."
        t = self.corre(pedido, passa=True)
        self.assertEqual(TaskState.COMPLETED, t.status, t.context.get("verification"))
        self.assertEqual("SUCCESS", V.outcome_class(t)["class"])
        t = self.corre(pedido, passa=False)
        self.assertEqual(TaskState.FAILED, t.status, t.context.get("verification"))

    def test_teste_falha_como_esperado(self):
        pedido = "Corre os testes e confirma que o teste test_a falha."
        t = self.corre(pedido, passa=False)
        self.assertEqual(TaskState.COMPLETED, t.status, t.context.get("verification"))
        self.assertEqual("EXPECTED_NEGATIVE_RESULT", V.outcome_class(t)["class"])
        t = self.corre(pedido, passa=True)
        self.assertEqual(TaskState.FAILED, t.status, t.context.get("verification"))


if __name__ == "__main__":
    unittest.main()
