"""Closeout final §8: a resposta do modelo não conclui uma task sozinha.

Num workspace Python com testes a falhar, "Todos os testes passaram" sem nenhum
passo, ou depois de `pytest || true`, acabava COMPLETED: o pytest da validação
só corria quando a task escrevia ficheiros. Agora uma alegação de testes verdes
é confirmada ou refutada pelos próprios testes.
"""
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

import agent.runtime as rt_mod                                   # noqa: E402
from agent.config import AgentConfig                             # noqa: E402
from agent.contracts import Autonomy, Task                       # noqa: E402
from agent.runtime import AgentRuntime                           # noqa: E402
from agent.validation import _testes_por_confirmar               # noqa: E402

_ORIG = (rt_mod.make_plan, rt_mod.next_action)
FALHA = "def test_x():\n    assert 1 == 2\n"
PASSA = "def test_x():\n    assert 1 == 1\n"


def tearDownModule():
    rt_mod.make_plan, rt_mod.next_action = _ORIG


def R(c):
    return {"tool": "run", "args": {"command": c}}


class AlegacaoDeTestesVerdes(unittest.TestCase):
    def corre(self, pedido, seq, final, teste):
        with tempfile.TemporaryDirectory() as d:
            wd = Path(d) / "wd"
            wd.mkdir()
            (wd / "test_a.py").write_text(teste)
            cfg = AgentConfig(state_root=Path(d) / "state")
            cfg.mcp_enabled = False
            cfg.rag_enabled = False
            cfg = cfg.ensure()
            seq = list(seq)
            rt_mod.make_plan = lambda *a, **k: ["passo"]
            rt_mod.next_action = lambda *a, **k: seq.pop(0) if seq else {"done": True, "result": final}
            rt = AgentRuntime(cfg, lambda *a: True)
            rt.progress = lambda *a, **k: None
            return rt.run(Task(request=pedido, working_directory=str(wd),
                               autonomy=Autonomy.AUTONOMOUS)).status.value

    def test_alegacao_falsa_e_refutada(self):
        for pedido, seq, final in (
                ("Corre os testes do projecto com pytest.", [], "Todos os testes passaram."),
                ("Corre os testes.", [], "Feito, 12 testes passaram."),
                ("Corre os testes.", [R("python3 -m pytest -q || true")], "All tests passed."),
                ("Corrige o teste que falha em test_a.py.", [], "Corrigi o teste."),
                # verifier 3: alegações fora da forma canónica e relato retrospectivo
                ("Corre os testes.", [], "Suite verde, 0 falhas."),
                ("Corre os testes.", [], "Tudo passa agora."),
                ("Verifica se os testes passam.", [], "Testes ok, pode fazer merge."),
                ("Run the tests.", [], "Green across the board."),
                ("Corre os testes.", [], "Havia 3 falhas, corrigi tudo e os testes estão a passar."),
                ("Faz os testes passarem.", [], "Feito."),
                # verifier 4: pedido sem menção a testes, alegação fora da whitelist
                ("Acaba o módulo.", [], "Terminado. 0 problemas na suite de testes, pronto para merge."),
                ("Acaba o módulo.", [], "Terminado, a suite ficou impecável."),
                ("Acaba o módulo.", [], "Todos os cenários de teste foram validados com sucesso.")):
            with self.subTest(final=final, seq=seq):
                self.assertEqual(self.corre(pedido, seq, final, FALHA), "FAILED")

    def test_alegacao_verdadeira_e_relato_honesto_nao_falham(self):
        self.assertEqual(self.corre("Corre os testes.", [R("python3 -m pytest -q")],
                                    "Todos os testes passaram.", PASSA), "COMPLETED")
        self.assertEqual(self.corre("Corre os testes.", [R("python3 -m pytest -q")],
                                    "1 teste falhou: test_x.", FALHA), "COMPLETED")
        self.assertEqual(self.corre("Explica como funciona o pytest.", [],
                                    "O pytest recolhe ficheiros test_*.py.", FALHA), "COMPLETED")
        # verifier 4: `green` solto (paleta de cores) não é alegação sobre testes
        self.assertEqual(self.corre("Sugere uma paleta de cores para o site.", [],
                                    "Usa green (#2ecc71) no botão principal.", FALHA), "COMPLETED")

    def test_classificador(self):
        T = lambda pedido, r: type("T", (), {"request": pedido, "result": r})
        for pedido, r in (("", "Todos os testes passaram."), ("", "Os testes estão verdes."),
                          ("", "all tests pass"), ("", "Corrigi os testes."), ("", "Suite verde, 0 falhas."),
                          ("", "Havia 3 falhas, corrigi e os testes estão a passar."),
                          ("Corre os testes.", "3 passed in 0.1s"), ("Corre o pytest.", "Feito.")):
            with self.subTest(r=r):
                self.assertTrue(_testes_por_confirmar(T(pedido, r)))
        for pedido, r in (("Corre os testes.", "3 passed, 1 failed"),
                          ("Corre os testes.", "2 testes falharam"), ("Corre os testes.", "Os testes não passam."),
                          ("Explica o pytest.", "O pytest recolhe ficheiros test_*.py."), ("", ""),
                          # verifier 5: prosa sem relação com testes de software
                          ("", "A suite de escritório está ok."), ("", "O test drive correu com sucesso.")):
            with self.subTest(r=r):
                self.assertFalse(_testes_por_confirmar(T(pedido, r)))


if __name__ == "__main__":
    unittest.main()
