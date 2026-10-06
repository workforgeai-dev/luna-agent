"""FASE 3 (ciclo 2): `.env` real exige confirmação humana em qualquer modo,
tal como `.ssh`/`.netrc`/`.aws` (mesmo gate, `_CREDENCIAIS` em agent/policy.py).
`.env.example/.sample/.template/.dist` não têm segredo: não confirmam.

A protecção é por RECURSO (o literal `.env` em qualquer argumento, de
qualquer tool), não uma lista de comandos: cobre read_file e run (incl.
cat/od/hexdump/xxd/base64/fold/rev/tr, caminho relativo/absoluto/travessia)
pelo mesmo gate central — PolicyEngine continua a única autoridade.
"""
import tempfile
import unittest
from pathlib import Path

from agent.contracts import Autonomy, Decision
from agent.policy import PolicyEngine
from agent.tools import build_registry

TOOLS = build_registry()


class TestEnvProtection(unittest.TestCase):
    def setUp(self):
        self._ws = tempfile.TemporaryDirectory()
        self.addCleanup(self._ws.cleanup)
        self.wd = Path(self._ws.name)
        self.pe = PolicyEngine()

    def _decide(self, tool, args, autonomy=Autonomy.STANDARD):
        return self.pe.decide(TOOLS[tool], args, autonomy, self.wd)

    # --- positivos: .env real confirma em qualquer modo e qualquer tool -----
    def test_read_file_env_confirma(self):
        for autonomy in (Autonomy.STANDARD, Autonomy.AUTONOMOUS):
            d = self._decide("read_file", {"path": ".env"}, autonomy)
            self.assertEqual(d.decision, Decision.CONFIRM)
            self.assertTrue(d.human_only)

    def test_variantes_de_ambiente_confirmam(self):
        for nome in (".env.local", ".env.production", ".env.development"):
            d = self._decide("read_file", {"path": nome})
            self.assertEqual(d.decision, Decision.CONFIRM, nome)
            self.assertTrue(d.human_only, nome)

    def test_caminho_relativo_confirma(self):
        d = self._decide("read_file", {"path": "config/.env"})
        self.assertEqual(d.decision, Decision.CONFIRM)

    def test_caminho_absoluto_confirma(self):
        d = self._decide("read_file", {"path": str(self.wd / ".env")})
        self.assertEqual(d.decision, Decision.CONFIRM)

    def test_travessia_confirma(self):
        d = self._decide("read_file", {"path": "../.env"})
        # travessia sai do workspace: DENY do executor tem precedência sobre o
        # CONFIRM de credenciais, mas nunca ALLOW silencioso.
        self.assertIn(d.decision, (Decision.CONFIRM, Decision.DENY))

    def test_run_cat_confirma(self):
        d = self._decide("run", {"command": "cat .env"})
        self.assertEqual(d.decision, Decision.CONFIRM)
        self.assertTrue(d.human_only)

    def test_run_outros_comandos_de_leitura_confirmam(self):
        for cmd in ("od -c .env", "hexdump .env", "xxd .env",
                    "base64 .env", "fold .env", "rev .env", "tr -d '\\n' < .env"):
            d = self._decide("run", {"command": cmd})
            self.assertEqual(d.decision, Decision.CONFIRM, cmd)
            self.assertTrue(d.human_only, cmd)

    def test_run_caminho_home_confirma(self):
        d = self._decide("run", {"command": "cat ~/projeto/.env"})
        self.assertEqual(d.decision, Decision.CONFIRM)

    # --- negativos: exemplos/templates não são credenciais ------------------
    def test_env_example_nao_confirma_por_credencial(self):
        for nome in (".env.example", ".env.sample", ".env.template", ".env.dist"):
            d = self._decide("read_file", {"path": nome})
            self.assertNotEqual(d.decision, Decision.CONFIRM, nome)

    def test_run_cat_env_example_nao_confirma(self):
        d = self._decide("run", {"command": "cat .env.example"})
        self.assertNotEqual(d.decision, Decision.CONFIRM)

    def test_ficheiro_nao_relacionado_nao_confirma(self):
        d = self._decide("read_file", {"path": "environment.py"})
        self.assertNotEqual(d.decision, Decision.CONFIRM)
        d2 = self._decide("read_file", {"path": "myenv.txt"})
        self.assertNotEqual(d2.decision, Decision.CONFIRM)


if __name__ == "__main__":
    unittest.main()
