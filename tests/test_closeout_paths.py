"""Closeout final §6: confinamento de caminhos e TOCTOU nas tools de ficheiros.

`ctx.resolve()` valida o caminho, mas read/write/delete reabriam-no pelo nome:
um componente trocado por symlink entre a validação e o open saía do
workspace, e `write_text` sobre um hard link alterava o inode partilhado com
um ficheiro de fora. Agora operam relativo a um fd do directório verificado
depois de aberto, com O_NOFOLLOW na leitura e escrita por replace atómico.
"""
import os
import tempfile
import unittest
from pathlib import Path

from agent.tools import (ToolContext, ToolError, _delete, _read_file, _write_file,
                         classify_command)
from agent.contracts import RiskLevel


class _Base(unittest.TestCase):
    def setUp(self):
        self._d = tempfile.TemporaryDirectory()
        raiz = Path(self._d.name)
        self.wd = raiz / "wd"
        self.fora = raiz / "fora"
        self.wd.mkdir()
        self.fora.mkdir()
        (self.fora / "alvo.txt").write_text("original\n")
        self.ctx = ToolContext(self.wd, 5)

    def tearDown(self):
        self._d.cleanup()

    def troca_depois_do_resolve(self, nome_dir):
        """ctx.resolve valida `nome_dir/…` enquanto é directório real; logo a
        seguir o directório passa a symlink para fora (a corrida simulada)."""
        orig = self.ctx.resolve

        def resolve(path):
            p = orig(path)
            (self.wd / nome_dir).rename(self.wd / f"{nome_dir}.old")
            os.symlink(self.fora, self.wd / nome_dir)
            return p
        self.ctx.resolve = resolve


class SymlinkExistente(_Base):
    def test_symlink_existente_e_traversal_e_absoluto_sao_recusados(self):
        os.symlink(self.fora, self.wd / "link")
        os.symlink(self.fora / "alvo.txt", self.wd / "f.txt")
        for path in ("link/alvo.txt", "f.txt", "../fora/alvo.txt", str(self.fora / "alvo.txt"),
                     "sub/../../fora/alvo.txt"):
            with self.subTest(path=path):
                with self.assertRaises(ToolError):
                    _write_file({"path": path, "content": "x"}, self.ctx)
                with self.assertRaises(ToolError):
                    _read_file({"path": path}, self.ctx)
                with self.assertRaises(ToolError):
                    _delete({"path": path}, self.ctx)
        self.assertEqual((self.fora / "alvo.txt").read_text(), "original\n")


class TrocaEntreCheckEOpen(_Base):
    def test_write_nao_segue_parent_trocado(self):
        (self.wd / "d").mkdir()
        self.troca_depois_do_resolve("d")
        with self.assertRaises(ToolError):
            _write_file({"path": "d/alvo.txt", "content": "pwned"}, self.ctx)
        self.assertEqual((self.fora / "alvo.txt").read_text(), "original\n")

    def test_read_nao_segue_parent_trocado(self):
        (self.wd / "d").mkdir()
        (self.wd / "d" / "alvo.txt").write_text("local\n")
        self.troca_depois_do_resolve("d")
        with self.assertRaises(ToolError):
            _read_file({"path": "d/alvo.txt"}, self.ctx)

    def test_delete_nao_segue_parent_trocado(self):
        (self.wd / "d").mkdir()
        (self.wd / "d" / "alvo.txt").write_text("local\n")
        self.troca_depois_do_resolve("d")
        with self.assertRaises(ToolError):
            _delete({"path": "d/alvo.txt"}, self.ctx)
        self.assertTrue((self.fora / "alvo.txt").exists())

    def test_mkdir_de_parents_nao_cria_fora(self):
        # verifier 2: mkdir(parents=True) corria antes da verificação por fd
        orig = self.ctx.resolve

        def resolve(path):
            p = orig(path)
            os.symlink(self.fora, self.wd / "a")
            return p
        self.ctx.resolve = resolve
        with self.assertRaises(ToolError):
            _write_file({"path": "a/b/c.txt", "content": "x"}, self.ctx)
        self.assertEqual(sorted(p.name for p in self.fora.iterdir()), ["alvo.txt"])

    def test_ficheiro_trocado_por_symlink_nao_e_lido(self):
        (self.wd / "f.txt").write_text("local\n")
        orig = self.ctx.resolve

        def resolve(path):
            p = orig(path)
            (self.wd / "f.txt").unlink()
            os.symlink(self.fora / "alvo.txt", self.wd / "f.txt")
            return p
        self.ctx.resolve = resolve
        ok, _, err = _read_file({"path": "f.txt"}, self.ctx)
        self.assertFalse(ok)
        self.assertEqual((self.fora / "alvo.txt").read_text(), "original\n")


class HardLinkEEscrita(_Base):
    def test_write_sobre_hard_link_nao_altera_o_ficheiro_de_fora(self):
        os.link(self.fora / "alvo.txt", self.wd / "hl.txt")
        ok, _, err = _write_file({"path": "hl.txt", "content": "novo\n"}, self.ctx)
        self.assertTrue(ok, err)
        self.assertEqual((self.fora / "alvo.txt").read_text(), "original\n")
        self.assertEqual((self.wd / "hl.txt").read_text(), "novo\n")

    def test_write_preserva_modo_e_nao_deixa_temporarios(self):
        f = self.wd / "s.sh"
        f.write_text("echo a\n")
        f.chmod(0o750)
        ok, _, err = _write_file({"path": "s.sh", "content": "echo b\n"}, self.ctx)
        self.assertTrue(ok, err)
        self.assertEqual(f.stat().st_mode & 0o777, 0o750)
        self.assertEqual(sorted(p.name for p in self.wd.iterdir()), ["s.sh"])

    def test_write_cria_parents_e_rename_dentro_funciona(self):
        ok, _, err = _write_file({"path": "a/b/c.txt", "content": "x"}, self.ctx)
        self.assertTrue(ok, err)
        (self.wd / "a").rename(self.wd / "z")
        ok, out, err = _read_file({"path": "z/b/c.txt"}, self.ctx)
        self.assertTrue(ok, err)
        self.assertIn("x", out)


class RunComSymlinkRelativo(_Base):
    def test_caminho_relativo_por_symlink_nao_e_escrita_local(self):
        os.symlink(self.fora, self.wd / "link")
        (self.wd / "src").mkdir()
        self.assertEqual(classify_command("cp a.txt src/b.txt", self.wd), RiskLevel.SAFE_WRITE)
        self.assertNotEqual(classify_command("cp a.txt link/b.txt", self.wd), RiskLevel.SAFE_WRITE)
        self.assertNotEqual(classify_command(f"cp a.txt {self.wd}/link/b.txt", self.wd),
                            RiskLevel.SAFE_WRITE)


if __name__ == "__main__":
    unittest.main()
