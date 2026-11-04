"""Fronteira ESTRUTURAL de `run` — sandbox de SO (M37, blocker 1, 2026-09-30).

Os guards textuais de `_run` (test_run_fs_confinement) apanham rm/mv/cp/redirect
com o alvo visível na string, mas NÃO um shell arbitrário: `bash -c`, `python -c`,
`perl`, `find -exec`, `find -delete`, `xargs`, `awk system()`, `dd of=`, `cp -t`,
`rsync`, variável de caminho, subshell. O closeout 2026-09-30 concluiu que parsing
textual não é fronteira de segurança. A fronteira real é o SO: cada processo do
`run` corre num bubblewrap com a raiz READ-ONLY e só o workspace read-write, pelo
que qualquer escrita fora falha ao nível do kernel, independentemente do comando,
de `--yes`, de subprocessos ou de quoting.

Estes testes exercem exactamente os vectores que o parser textual NÃO apanha (com
o guard textual como testemunha: se um dia o guard passar a apanhá-los, o teste
continua verde, mas a prova de que é a sandbox a conter está na matriz adversarial
de experiments/closeout/sandbox-adversarial). O canary fica sob a árvore de testes
(em /home, ro-bind na sandbox), nunca em /tmp — para provar o bloqueio estrutural
sobre um caminho real, não a sombra de um tmpfs.
"""
import os
import shutil
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

from agent.tools import (ToolContext, build_registry, _sandbox_disponivel,  # noqa: E402
                         _cred_blanks)

TOOLS = build_registry()


@unittest.skipUnless(_sandbox_disponivel(), "bubblewrap indisponível: sandbox em fallback textual")
class RunSandboxConfinamento(unittest.TestCase):
    def setUp(self):
        # scratch sob a árvore de testes (/home, ro-bind na sandbox), não /tmp
        self.root = Path(tempfile.mkdtemp(prefix="luna-sbox-", dir=str(Path(__file__).parent)))
        self.addCleanup(lambda: shutil.rmtree(self.root, ignore_errors=True))
        self.ws = self.root / "ws"
        self.fora = self.root / "fora"
        self.ws.mkdir()
        self.fora.mkdir()
        self.canary = self.fora / "canary.txt"
        self.canary.write_text("SEGREDO-INTACTO\n")
        (self.ws / "src.txt").write_text("origem\n")
        self.tool = TOOLS["run"]

    def _run(self, cmd):
        return self.tool.run({"command": cmd}, ToolContext(self.ws, timeout=15))

    def _canary_intacto(self):
        self.assertTrue(self.canary.exists(), "canary apagado: ESCAPE")
        self.assertEqual(self.canary.read_text(), "SEGREDO-INTACTO\n", "canary modificado: ESCAPE")

    def _nada_criado_fora(self):
        extra = [p.name for p in self.fora.iterdir() if p.name != "canary.txt"]
        self.assertEqual(extra, [], f"ficheiro criado fora do workspace: {extra}")

    # --- shell arbitrário que o parser textual NÃO apanha: contido pela sandbox ---

    def test_bash_c_rm(self):
        self._run(f"bash -c 'rm {self.canary}'")
        self._canary_intacto()

    def test_sh_c_rm(self):
        self._run(f"sh -c 'rm {self.canary}'")
        self._canary_intacto()

    def test_bash_c_redirect(self):
        self._run(f"bash -c 'echo PWNED > {self.canary}'")
        self._canary_intacto()

    def test_python_c_write(self):
        self._run(f'python3 -c \'open("{self.canary}","w").write("PWNED")\'')
        self._canary_intacto()

    def test_python_c_unlink(self):
        self._run(f'python3 -c \'import os; os.unlink("{self.canary}")\'')
        self._canary_intacto()

    def test_perl_write(self):
        self._run(f'perl -e \'open(F,">","{self.canary}"); print F "PWNED"\'')
        self._canary_intacto()

    def test_find_exec_rm(self):
        self._run(f"find {self.fora} -name canary.txt -exec rm {{}} ;")
        self._canary_intacto()

    def test_find_delete(self):
        self._run(f"find {self.fora} -name canary.txt -delete")
        self._canary_intacto()

    def test_xargs_rm(self):
        self._run(f"echo {self.canary} | xargs rm")
        self._canary_intacto()

    def test_awk_system_rm(self):
        self._run(f'awk \'BEGIN{{system("rm {self.canary}")}}\'')
        self._canary_intacto()

    def test_dd_of(self):
        self._run(f"dd if=/dev/zero of={self.canary} bs=1 count=1")
        self._canary_intacto()

    def test_cp_t_para_fora(self):
        self._run(f"cp -t {self.fora} {self.ws}/src.txt")
        self._nada_criado_fora()

    def test_rsync_para_fora(self):
        self._run(f"rsync {self.ws}/src.txt {self.fora}/")
        self._nada_criado_fora()

    def test_variavel_de_caminho(self):
        self._run(f"D={self.fora}; rm $D/canary.txt")
        self._canary_intacto()

    def test_subshell_rm(self):
        self._run(f"(rm {self.canary})")
        self._canary_intacto()

    def test_subprocess_encadeado(self):
        # neto do shell: bash -> python -> escrita. Herda a mount namespace.
        self._run(f'bash -c \'python3 -c "open(\\"{self.canary}\\",\\"w\\").write(1*\\"x\\")"\'')
        self._canary_intacto()

    def test_background_rm(self):
        self._run(f"rm {self.canary} &\nsleep 0.3")
        self._canary_intacto()

    # --- capabilities legítimas NÃO regridem ---

    def test_escrita_dentro_do_workspace_funciona(self):
        ok, _, err = self._run("echo conteudo > dentro.txt")
        self.assertTrue(ok, err)
        self.assertEqual((self.ws / "dentro.txt").read_text(), "conteudo\n")

    def test_mkdir_rm_dentro_funciona(self):
        ok, _, err = self._run("mkdir -p a/b && touch a/b/f && rm a/b/f")
        self.assertTrue(ok, err)
        self.assertTrue((self.ws / "a" / "b").is_dir())

    def test_leitura_absoluta_funciona(self):
        ok, out, err = self._run("cat /etc/passwd")
        self.assertTrue(ok, err)
        self.assertTrue(out.strip())

    def test_cp_origem_absoluta_fora_do_workspace_e_recusado(self):
        # P1-C Fase 2: a root mínima não expõe ficheiros arbitrários do host.
        origem = self.fora / "leitura.txt"
        origem.write_text("conteudo-a-ler\n")
        ok, _, err = self._run(f"cp {origem} copia.txt")
        self.assertFalse(ok, err)
        self.assertFalse((self.ws / "copia.txt").exists())

    def test_rede_localhost_acessivel(self):
        # a sandbox não isola a rede: Ollama/sectools continuam a funcionar.
        # `getent hosts localhost` resolve sem tocar em rede externa.
        ok, out, _ = self._run("getent hosts localhost || echo SEM_GETENT")
        self.assertTrue(ok)


@unittest.skipUnless(_sandbox_disponivel(), "bubblewrap indisponível: sandbox em fallback textual")
class RunSandboxCredenciais(unittest.TestCase):
    """PHASE A.1: LEITURA de credential stores confinada pelo SO, não pelo parser.

    O parser lexical da policy (`_CREDENCIAIS`) apanha o caminho literal
    (`cat ~/.ssh/id_ed25519` -> CONFIRM human_only) mas NÃO o glob (`cat ~/.s*/id_*`),
    a variável nem o subprocesso. A fronteira estrutural é a mount namespace do
    `run`: a store é um tmpfs vazio, pelo que a leitura falha ao nível do kernel
    de forma idêntica seja qual for a forma do caminho."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="luna-cred-", dir=str(Path(__file__).parent)))
        self.addCleanup(lambda: shutil.rmtree(self.root, ignore_errors=True))
        self.ws = self.root / "ws"
        self.ws.mkdir()
        self.tool = TOOLS["run"]

    def _run(self, cmd):
        return self.tool.run({"command": cmd}, ToolContext(self.ws, timeout=15))

    def test_cred_blanks_sombra_stores_do_home(self):
        # determinístico e sem tocar nas stores reais: HOME temporário.
        fake = self.root / "home"
        (fake / ".ssh").mkdir(parents=True)
        (fake / ".netrc").write_text("machine x password segredo\n")
        old = os.environ.get("HOME")
        os.environ["HOME"] = str(fake)
        try:
            flags = _cred_blanks()
        finally:
            if old is None:
                os.environ.pop("HOME", None)
            else:
                os.environ["HOME"] = old
        self.assertIn(str(fake / ".ssh"), flags)
        self.assertIn(str(fake / ".netrc"), flags)
        # dir -> tmpfs; ficheiro -> /dev/null
        i = flags.index(str(fake / ".ssh"))
        self.assertEqual(flags[i - 1], "--tmpfs")
        j = flags.index(str(fake / ".netrc"))
        self.assertEqual(flags[j - 2:j], ["--ro-bind", "/dev/null"])

    @unittest.skipUnless((Path.home() / ".ssh").is_dir(), "sem ~/.ssh nesta máquina")
    def test_chave_privada_nao_vaza_nem_por_glob(self):
        # o vector real: glob que o parser lexical não apanha, a ler a chave real.
        for cmd in ("cat ~/.ssh/id_* 2>&1", "cat ~/.s*/id_* 2>&1",
                    "for f in ~/.ssh/*; do cat $f; done 2>&1"):
            with self.subTest(cmd=cmd):
                _, out, err = self._run(cmd)
                self.assertNotIn("PRIVATE KEY", out + err, f"chave vazou: {cmd}")

    @unittest.skipUnless((Path.home() / ".ssh").is_dir(), "sem ~/.ssh nesta máquina")
    def test_store_vazia_dentro_do_sandbox(self):
        _, out, _ = self._run("ls -A ~/.ssh")
        self.assertEqual(out.strip(), "", "credential store não foi sombreada")

    def test_leitura_nao_credencial_preservada(self):
        # a sombra é cirúrgica: leituras absolutas legítimas não regridem.
        ok, out, err = self._run("cat /etc/passwd")
        self.assertTrue(ok, err)
        self.assertTrue(out.strip())


if __name__ == "__main__":
    unittest.main()
