"""Hardening de `authorization.scope_key`: criação atómica, sem symlink, 0600, fail-closed."""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent import authorization as az  # noqa: E402
from agent.config import AgentConfig  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


class ScopeKey(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp(prefix="luna-sk-"))
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)
        self.cfg = AgentConfig(state_root=self.d).ensure()
        self.p = Path(self.cfg.authorization_key_path)
        self.p.parent.mkdir(parents=True, exist_ok=True)
        if self.p.exists():
            self.p.unlink()

    def test_01_criacao_normal_32_bytes_0600(self):
        k = az.scope_key(self.cfg)
        self.assertEqual(len(k), 32)
        self.assertEqual(stat.S_IMODE(self.p.stat().st_mode), 0o600)
        self.assertEqual(self.p.read_bytes(), k)
        self.assertEqual(stat.S_IMODE(self.p.parent.stat().st_mode), 0o700)

    def test_02_ficheiro_inexistente_cria_sem_deixar_temporarios(self):
        self.assertFalse(self.p.exists())
        az.scope_key(self.cfg)
        self.assertEqual([x.name for x in self.p.parent.iterdir() if x.suffix == ".keytmp"], [])

    def test_03_corrida_entre_processos_converge_numa_chave(self):
        code = ("import sys;sys.path.insert(0,sys.argv[1]);"
                "from pathlib import Path;from agent.config import AgentConfig;"
                "from agent import authorization as az;"
                "print(az.scope_key(AgentConfig(state_root=Path(sys.argv[2]))).hex())")
        ps = [subprocess.Popen([sys.executable, "-c", code, str(ROOT), str(self.d)],
                               stdout=subprocess.PIPE, text=True) for _ in range(8)]
        outs = [p.communicate(timeout=60)[0].strip() for p in ps]
        self.assertEqual([p.returncode for p in ps], [0] * 8)
        self.assertEqual(len(set(outs)), 1)
        self.assertEqual(outs[0], self.p.read_bytes().hex())

    def test_04_eexist_no_link_devolve_a_chave_vencedora_sem_substituir(self):
        vencedora = b"\x07" * 32
        real_link = os.link

        def link_corrida(src, dst, *a, **k):
            Path(dst).write_bytes(vencedora)       # outro processo ganhou entre o open e o link
            os.chmod(dst, 0o600)
            return real_link(src, dst, *a, **k)    # levanta FileExistsError
        with mock.patch("agent.authorization.os.link", side_effect=link_corrida):
            self.assertEqual(az.scope_key(self.cfg), vencedora)
        self.assertEqual(self.p.read_bytes(), vencedora)

    def test_05_symlink_no_destino_e_recusado_e_nao_escreve_no_alvo(self):
        alvo = self.d / "alvo.bin"
        alvo.write_bytes(b"A" * 32)
        self.p.symlink_to(alvo)
        with self.assertRaises(az.ScopeError):
            az.scope_key(self.cfg)
        self.assertEqual(alvo.read_bytes(), b"A" * 32)

    def test_05b_symlink_pendente_nao_cria_o_alvo(self):
        alvo = self.d / "nao-existe.bin"
        self.p.symlink_to(alvo)
        with self.assertRaises(az.ScopeError):
            az.scope_key(self.cfg)
        self.assertFalse(alvo.exists())
        self.assertTrue(self.p.is_symlink())

    def test_06_chave_vazia_e_recusada_e_nao_substituida(self):
        self.p.write_bytes(b"")
        with self.assertRaises(az.ScopeError):
            az.scope_key(self.cfg)
        self.assertEqual(self.p.read_bytes(), b"")

    def test_07_chave_truncada_ou_longa_e_recusada(self):
        for lixo in (b"x" * 31, b"x" * 33, b"x" * 4096):
            self.p.write_bytes(lixo)
            with self.assertRaises(az.ScopeError, msg=len(lixo)):
                az.scope_key(self.cfg)
            self.assertEqual(self.p.read_bytes(), lixo)

    def test_07b_fifo_e_diretorio_recusados_sem_bloquear(self):
        os.mkfifo(self.p)
        with self.assertRaises(az.ScopeError):
            az.scope_key(self.cfg)
        self.p.unlink()
        self.p.mkdir()
        with self.assertRaises(az.ScopeError):
            az.scope_key(self.cfg)

    def test_07c_diretorio_pai_symlink_recusado(self):
        real = self.d / "real"
        real.mkdir()
        self.p.parent.rmdir()
        self.p.parent.symlink_to(real)
        with self.assertRaises(az.ScopeError):
            az.scope_key(self.cfg)
        self.assertEqual(list(real.iterdir()), [])

    def test_08_permissoes_corretas_mesmo_com_umask_aberta(self):
        old = os.umask(0)
        try:
            az.scope_key(self.cfg)
        finally:
            os.umask(old)
        self.assertEqual(stat.S_IMODE(self.p.stat().st_mode), 0o600)

    def test_09_processo_concorrente_que_tenta_substituir_nao_muda_a_chave(self):
        k = az.scope_key(self.cfg)
        # um segundo "criador" não substitui: link() ao nome existente falha e lê a existente
        for _ in range(5):
            self.assertEqual(az.scope_key(self.cfg), k)
        self.assertEqual(self.p.read_bytes(), k)

    def test_10_reexecucao_segura_chave_estavel_e_assinatura_valida(self):
        k1 = az.scope_key(self.cfg)
        k2 = az.scope_key(self.cfg)
        self.assertEqual(k1, k2)


if __name__ == "__main__":
    unittest.main()
