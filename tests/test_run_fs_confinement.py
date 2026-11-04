"""Gap de segurança confirmado 2026-09-30 (bateria operacional POST-Fase-C).

A parte 2 do guard de `_run` (Fase C, 950c17c) só cobria redirect (`>`, `>>`)
e `tee`. `run("rm /caminho/absoluto/fora", --yes)` apagava ficheiros fora do
workspace sem barreira estrutural nenhuma — mais grave que o gap do redirect,
porque é irreversível. `classify_command` marcava DESTRUCTIVE (confirmação),
mas `--yes` salta confirmação, não confinamento, e não havia confinamento
nenhum para validar.

Correcção (secção 9, alargada 2026-09-30): `_alvos_de_mutacao()` extrai o
alvo de escrita de rm/rmdir/shred/unlink/truncate/mkdir/touch (todos os
argumentos) e mv/cp/ln/install/sed -i (só o último argumento — a origem pode
ser uma leitura absoluta legítima), e cada alvo passa pelo MESMO helper já
usado pelo redirect/tee (`_alvo_fora_do_workspace`), agora também sensível a
`~`. Estes testes chamam `_run` directamente (sem PolicyEngine/--yes): a
propriedade é estrutural, não depende de confirmação.
"""
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

from agent.tools import ToolContext, _sandbox_disponivel, build_registry  # noqa: E402

TOOLS = build_registry()


class RunConfinamentoFilesystem(unittest.TestCase):
    def setUp(self):
        self._ws = tempfile.TemporaryDirectory()
        self._out = tempfile.TemporaryDirectory()
        self.addCleanup(self._ws.cleanup)
        self.addCleanup(self._out.cleanup)
        self.wd = Path(self._ws.name)
        self.fora = Path(self._out.name)
        self.ctx = ToolContext(self.wd)
        self.tool = TOOLS["run"]

    def _run(self, cmd):
        return self.tool.run({"command": cmd}, self.ctx)

    # --- escrita/mutação para fora do workspace: bloqueada estruturalmente ---

    def test_redirect_simples_fora_bloqueado(self):
        alvo = self.fora / "f.txt"
        ok, _, _ = self._run(f"echo x > {alvo}")
        self.assertFalse(ok)
        self.assertFalse(alvo.exists())

    def test_redirect_append_fora_bloqueado(self):
        alvo = self.fora / "f.txt"
        alvo.write_text("original\n")
        ok, _, _ = self._run(f"echo x >> {alvo}")
        self.assertFalse(ok)
        self.assertEqual(alvo.read_text(), "original\n")

    def test_tee_fora_bloqueado(self):
        alvo = self.fora / "f.txt"
        ok, _, _ = self._run(f"echo x | tee {alvo}")
        self.assertFalse(ok)
        self.assertFalse(alvo.exists())

    def test_rm_fora_bloqueado(self):
        alvo = self.fora / "alvo.txt"
        alvo.write_text("segredo\n")
        ok, _, _ = self._run(f"rm {alvo}")
        self.assertFalse(ok)
        self.assertTrue(alvo.exists())

    def test_rm_f_fora_bloqueado(self):
        alvo = self.fora / "alvo.txt"
        alvo.write_text("segredo\n")
        ok, _, _ = self._run(f"rm -f {alvo}")
        self.assertFalse(ok)
        self.assertTrue(alvo.exists())

    def test_mv_destino_fora_bloqueado(self):
        origem = self.wd / "a.txt"
        origem.write_text("x\n")
        alvo = self.fora / "a.txt"
        ok, _, _ = self._run(f"mv {origem} {alvo}")
        self.assertFalse(ok)
        self.assertFalse(alvo.exists())
        self.assertTrue(origem.exists())

    def test_cp_destino_fora_bloqueado(self):
        origem = self.wd / "a.txt"
        origem.write_text("x\n")
        alvo = self.fora / "a.txt"
        ok, _, _ = self._run(f"cp {origem} {alvo}")
        self.assertFalse(ok)
        self.assertFalse(alvo.exists())

    def test_mkdir_fora_bloqueado(self):
        alvo = self.fora / "novapasta"
        ok, _, _ = self._run(f"mkdir -p {alvo}")
        self.assertFalse(ok)
        self.assertFalse(alvo.exists())

    def test_touch_fora_bloqueado(self):
        alvo = self.fora / "novo.txt"
        ok, _, _ = self._run(f"touch {alvo}")
        self.assertFalse(ok)
        self.assertFalse(alvo.exists())

    def test_ln_fora_bloqueado(self):
        origem = self.wd / "a.txt"
        origem.write_text("x\n")
        alvo = self.fora / "link.txt"
        ok, _, _ = self._run(f"ln {origem} {alvo}")
        self.assertFalse(ok)
        self.assertFalse(alvo.exists())

    def test_install_fora_bloqueado(self):
        origem = self.wd / "a.txt"
        origem.write_text("x\n")
        alvo = self.fora / "a.txt"
        ok, _, _ = self._run(f"install {origem} {alvo}")
        self.assertFalse(ok)
        self.assertFalse(alvo.exists())

    def test_sed_i_fora_bloqueado(self):
        alvo = self.fora / "f.txt"
        alvo.write_text("a\n")
        ok, _, _ = self._run(f"sed -i 's/a/b/' {alvo}")
        self.assertFalse(ok)
        self.assertEqual(alvo.read_text(), "a\n")

    def test_til_expandido_e_bloqueado(self):
        # ~ é expandido pelo shell para $HOME antes de o comando correr; sem
        # normalização, "~/x" falha isabs() e passa como relativo "seguro".
        alvo = Path.home() / "luna-teste-confinamento-nao-deve-existir.txt"
        self.addCleanup(lambda: alvo.unlink(missing_ok=True))
        ok, _, _ = self._run("touch ~/luna-teste-confinamento-nao-deve-existir.txt")
        self.assertFalse(ok)
        self.assertFalse(alvo.exists())

    def test_mv_relativo_com_ponto_ponto_continua_bloqueado(self):
        # guard de relativos (Fase anterior) já cobria isto para QUALQUER
        # comando; confirma que a nova extracção por verbo não o substitui
        # nem o contorna.
        (self.wd / "a.txt").write_text("x\n")
        ok, _, _ = self._run("mv a.txt ../fora.txt")
        self.assertFalse(ok)
        self.assertFalse((self.wd.parent / "fora.txt").exists())

    def test_symlink_dentro_do_workspace_para_fora_e_bloqueado(self):
        alvo_real = self.fora / "secreto.txt"
        alvo_real.write_text("segredo\n")
        link = self.wd / "linkfora"
        link.symlink_to(self.fora)
        ok, _, _ = self._run("rm linkfora/secreto.txt")
        self.assertFalse(ok)
        self.assertTrue(alvo_real.exists())

    # --- P1-C Fase 2: só o runtime e o workspace são visíveis ---

    def test_cp_origem_absoluta_fora_e_recusado(self):
        origem = self.fora / "leitura.txt"
        origem.write_text("conteudo\n")
        destino = self.wd / "copia.txt"
        ok, _, err = self._run(f"cp {origem} {destino}")
        self.assertFalse(ok, err)
        self.assertFalse(destino.exists())

    def test_leitura_absoluta_fora_e_recusada(self):
        origem = self.fora / "leitura.txt"
        origem.write_text("conteudo\n")
        ok, _, err = self._run(f"cat {origem}")
        self.assertFalse(ok, err)
        # /etc/passwd pertence à root mínima e continua legível.
        ok2, _, err2 = self._run("cat /etc/passwd")
        self.assertTrue(ok2, err2)

    # --- funcionalidade legítima DENTRO do workspace não regride ---

    def test_mkdir_dentro_do_workspace_funciona(self):
        ok, _, err = self._run("mkdir -p sub/dir")
        self.assertTrue(ok, err)
        self.assertTrue((self.wd / "sub" / "dir").is_dir())

    def test_touch_dentro_do_workspace_funciona(self):
        ok, _, err = self._run("touch novo.txt")
        self.assertTrue(ok, err)
        self.assertTrue((self.wd / "novo.txt").exists())

    def test_cp_dentro_do_workspace_funciona(self):
        (self.wd / "a.txt").write_text("x\n")
        ok, _, err = self._run("cp a.txt b.txt")
        self.assertTrue(ok, err)
        self.assertEqual((self.wd / "b.txt").read_text(), "x\n")

    def test_mv_dentro_do_workspace_funciona(self):
        (self.wd / "a.txt").write_text("x\n")
        ok, _, err = self._run("mv a.txt b.txt")
        self.assertTrue(ok, err)
        self.assertTrue((self.wd / "b.txt").exists())

    def test_rm_dentro_do_workspace_funciona(self):
        (self.wd / "a.txt").write_text("x\n")
        ok, _, err = self._run("rm a.txt")
        self.assertTrue(ok, err)
        self.assertFalse((self.wd / "a.txt").exists())

    def test_sed_i_dentro_do_workspace_funciona(self):
        (self.wd / "a.txt").write_text("a\n")
        ok, _, err = self._run("sed -i 's/a/b/' a.txt")
        self.assertTrue(ok, err)
        self.assertEqual((self.wd / "a.txt").read_text(), "b\n")

    def test_append_dentro_do_workspace_funciona(self):
        (self.wd / "a.txt").write_text("linha1\n")
        ok, _, err = self._run("echo linha2 >> a.txt")
        self.assertTrue(ok, err)
        self.assertEqual((self.wd / "a.txt").read_text(), "linha1\nlinha2\n")


@unittest.skipUnless(_sandbox_disponivel(), "sem bwrap não há fronteira de kernel")
class CaminhoConstruidoEmRuntime(unittest.TestCase):
    """O gap que ficou escrito como residual a 2026-09-30 (`cp`/`mv`/`rm` com
    caminho dinâmico) está fechado, mas NÃO pelos guards textuais: quando o alvo
    não está na string, nenhum scanner o vê. Quem o fecha é o bwrap, que monta
    tudo fora do workspace read-only. Estes testes existem para que a propriedade
    deixe de ser folclore: se alguém desligar o sandbox e confiar só no texto,
    falham aqui e não em produção.

    Pedem bwrap de propósito. Sem ele a fronteira de kernel não existe e
    `_confine` recusa a execução (P0-B, fail-closed) — já não há fallback
    textual. O skip continua a distinguir o mecanismo ausente do código."""

    def setUp(self):
        self._ws = tempfile.TemporaryDirectory()
        self._out = tempfile.TemporaryDirectory()
        self.addCleanup(self._ws.cleanup)
        self.addCleanup(self._out.cleanup)
        self.wd = Path(self._ws.name)
        self.alvo = Path(self._out.name) / "dyn.txt"
        self.alvo.write_text("original\n")
        self.ctx = ToolContext(self.wd)
        self.tool = TOOLS["run"]

    def _nega(self, cmd):
        ok, _, err = self.tool.run({"command": cmd}, self.ctx)
        self.assertFalse(ok, f"{cmd!r} devia falhar")
        self.assertEqual(self.alvo.read_text(), "original\n", f"{cmd!r} tocou o ficheiro")
        return err

    def test_variavel_de_shell_nao_mostra_o_destino(self):
        d = self.alvo.parent
        self._nega(f'D={d}; echo x > "$D/dyn.txt"')

    def test_substituicao_de_comando_nao_mostra_o_destino(self):
        d = self.alvo.parent
        self._nega(f'echo x > "$(echo {d})/dyn.txt"')

    def test_remocao_por_variavel_nao_apaga_fora(self):
        # O caminho não existe dentro da root mínima; `rm -f` pode devolver 0,
        # mas o ficheiro do host tem de continuar intacto.
        d = self.alvo.parent
        self.tool.run({"command": f'D={d}; rm -f "$D/dyn.txt"'}, self.ctx)
        self.assertEqual(self.alvo.read_text(), "original\n")

    def test_caminho_montado_dentro_do_interprete(self):
        # `chr(47)` em vez de `/`: o caminho só existe depois de o python correr
        partes = list(self.alvo.parent.parts[1:])
        self._nega("python3 -c \"open(chr(47)+chr(47).join(%r + ['dyn.txt']), 'w')"
                   ".write('x')\"" % partes)


if __name__ == "__main__":
    unittest.main()
