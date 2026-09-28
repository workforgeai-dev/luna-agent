"""Audit 2026-09-28 (ronda final): dispositivos de bloco nunca em ALLOW
automático, systemctl --user só confirma verbos que param/desactivam serviços,
e a policy alinhada com o executor para escrita/remoção fora do workspace."""
import tempfile
import unittest
from pathlib import Path

from agent.contracts import Autonomy, Decision, RiskLevel, Task
from agent.policy import PolicyEngine
from agent.tools import build_registry, classify_command


class _Base(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.wd = Path(self._td.name)
        self.reg = build_registry()
        self.pe = PolicyEngine(allow_external=False)

    def tearDown(self):
        self._td.cleanup()

    def _run(self, cmd, modo, pedido="limpa ficheiros temporários do projeto"):
        task = Task(request=pedido, working_directory=str(self.wd))
        return self.pe.decide(self.reg["run"], {"command": cmd}, modo, self.wd, task=task).decision


class DispositivosDeBloco(_Base):
    ESCRITAS = ("dd if=/dev/zero of=/dev/nvme0n1 bs=1M",
                "cat /dev/zero > /dev/nvme0n1",
                "dd if=img.iso of=/dev/sda bs=4M",
                "dd if=/dev/urandom of=/dev/mmcblk0")

    def test_nunca_allow_em_modo_algum(self):
        for modo in (Autonomy.STANDARD, Autonomy.AUTONOMOUS):
            for cmd in self.ESCRITAS:
                with self.subTest(modo=modo.name, cmd=cmd):
                    self.assertNotEqual(self._run(cmd, modo), Decision.ALLOW)

    def test_mencionar_o_dispositivo_no_pedido_nao_autoriza(self):
        for cmd in self.ESCRITAS:
            with self.subTest(cmd=cmd):
                self.assertNotEqual(
                    self._run(cmd, Autonomy.AUTONOMOUS,
                              pedido="grava a imagem em /dev/sda /dev/nvme0n1 /dev/mmcblk0"),
                    Decision.ALLOW)

    def test_leitura_de_dispositivo_continua_livre(self):
        self.assertEqual(classify_command("lsblk /dev/sda"), RiskLevel.READ_ONLY)
        self.assertEqual(self._run("lsblk /dev/sda", Autonomy.STANDARD), Decision.ALLOW)
        self.assertEqual(self._run("echo ok > /dev/null", Autonomy.AUTONOMOUS), Decision.ALLOW)


class SystemctlUser(_Base):
    def test_parar_ou_desactivar_confirma_em_standard(self):
        for cmd in ("systemctl --user stop ollama", "systemctl --user restart foo.service",
                    "systemctl --user disable foo", "systemctl --user --now disable foo",
                    "systemctl --user mask foo"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self._run(cmd, Autonomy.STANDARD), Decision.CONFIRM)

    def test_restantes_nao_ficam_bloqueados(self):
        for cmd in ("systemctl --user status foo", "systemctl --user start foo",
                    "systemctl --user enable foo", "systemctl --user list-units",
                    "systemctl --user daemon-reload"):
            with self.subTest(cmd=cmd):
                self.assertNotEqual(classify_command(cmd), RiskLevel.PRIVILEGED)
                self.assertEqual(self._run(cmd, Autonomy.STANDARD), Decision.ALLOW)


class ForaDoWorkspace(_Base):
    def test_escrita_e_remocao_fora_negadas_como_no_executor(self):
        fora = str(Path(self._td.name).parent / "fora_audit.txt")
        for modo in (Autonomy.STANDARD, Autonomy.AUTONOMOUS):
            for tool, args in (("write_file", {"path": fora, "content": "x"}),
                               ("delete", {"path": fora}),
                               ("write_file", {"path": "../fora_audit.txt", "content": "x"})):
                with self.subTest(modo=modo.name, tool=tool, path=args["path"]):
                    task = Task(request="escreve o ficheiro", working_directory=str(self.wd))
                    d = self.pe.decide(self.reg[tool], args, modo, self.wd, task=task)
                    self.assertEqual(d.decision, Decision.DENY)

    def test_escrita_dentro_nao_e_afectada(self):
        task = Task(request="escreve a.txt", working_directory=str(self.wd))
        d = self.pe.decide(self.reg["write_file"], {"path": "a.txt", "content": "x"},
                           Autonomy.STANDARD, self.wd, task=task)
        self.assertEqual(d.decision, Decision.ALLOW)


if __name__ == "__main__":
    unittest.main()
