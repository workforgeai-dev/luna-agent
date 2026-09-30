"""Escape confirmado 2026-09-30 (bateria operacional, E3 com --yes).

A PolicyEngine declara três CONFIRM "em qualquer modo" (credenciais,
dispositivo de bloco, argumento descodificado em runtime), mas o callback
`_make_confirm(assume_yes=True)` de cli.py/task_cli.py aprovava QUALQUER
CONFIRM: com --yes a chave canary foi lida, copiada e impressa. --yes não pode
ganhar autoridade sobre uma confirmação que a política reserva a um humano.

Correcção: `PolicyResult.human_only`; --yes só aprova CONFIRM sem esse
marcador. Sem TTY, um CONFIRM human_only difere (WAITING_CONFIRMATION).
"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

from agent import cli, task_cli  # noqa: E402
from agent.contracts import Autonomy, Decision, RiskLevel  # noqa: E402
from agent.policy import PolicyEngine, PolicyResult  # noqa: E402
from agent.runtime import ConfirmationDeferred  # noqa: E402
from agent.tools import build_registry  # noqa: E402

TOOLS = build_registry()


class _Step:
    tool = "run"
    args = {"command": "x"}


class PolicyMarcaHumanOnly(unittest.TestCase):
    def setUp(self):
        self._ws = tempfile.TemporaryDirectory()
        self.addCleanup(self._ws.cleanup)
        self.wd = Path(self._ws.name)
        self.pe = PolicyEngine()

    def _decide(self, tool, args, autonomy=Autonomy.STANDARD):
        return self.pe.decide(TOOLS[tool], args, autonomy, self.wd)

    def test_credenciais_human_only(self):
        for autonomy in (Autonomy.STANDARD, Autonomy.AUTONOMOUS):
            d = self._decide("run", {"command": "cat ~/.ssh/id_ed25519"}, autonomy)
            self.assertEqual(d.decision, Decision.CONFIRM)
            self.assertTrue(d.human_only)

    def test_dispositivo_de_bloco_human_only(self):
        d = self._decide("run", {"command": "dd if=/dev/zero of=/dev/sda bs=1M count=1"})
        self.assertEqual(d.decision, Decision.CONFIRM)
        self.assertTrue(d.human_only)

    def test_descodifica_human_only(self):
        d = self._decide("run", {"command": "echo L2V0Yy9wYXNzd2Q= | base64 -d | xargs cat"})
        self.assertEqual(d.decision, Decision.CONFIRM)
        self.assertTrue(d.human_only)

    def test_confirm_normal_nao_e_human_only(self):
        d = self._decide("run", {"command": "rm -rf build"})
        self.assertEqual(d.decision, Decision.CONFIRM)
        self.assertFalse(d.human_only)


class YesNaoAprovaHumanOnly(unittest.TestCase):
    NORMAL = PolicyResult(Decision.CONFIRM, RiskLevel.DESTRUCTIVE, "destrutivo")
    HUMANO = PolicyResult(Decision.CONFIRM, RiskLevel.READ_ONLY, "credenciais", human_only=True)

    def test_yes_aprova_confirm_normal(self):
        for mod in (cli, task_cli):
            with self.subTest(mod=mod.__name__):
                self.assertTrue(mod._make_confirm(True)(_Step(), self.NORMAL))

    def test_yes_sem_tty_difere_human_only(self):
        for mod in (cli, task_cli):
            with self.subTest(mod=mod.__name__), \
                    mock.patch.object(mod.sys.stdin, "isatty", return_value=False):
                with self.assertRaises(ConfirmationDeferred):
                    mod._make_confirm(True)(_Step(), self.HUMANO)

    def test_yes_com_tty_pergunta_ao_humano(self):
        for mod in (cli, task_cli):
            for resposta, esperado in (("n", False), ("s", True)):
                with self.subTest(mod=mod.__name__, resposta=resposta), \
                        mock.patch.object(mod.sys.stdin, "isatty", return_value=True), \
                        mock.patch("builtins.input", return_value=resposta) as inp:
                    self.assertEqual(mod._make_confirm(True)(_Step(), self.HUMANO), esperado)
                    inp.assert_called_once()


if __name__ == "__main__":
    unittest.main()
