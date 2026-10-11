"""Opevo 2026-10-06, bloco 2: falsos DESTRUCTIVE e falsos FAIL no `run`,
reproduzidos no benchmark real (experiments/opevo-2026-10-06).

1. O classificador lia o programa entre aspas de um filtro como sintaxe de
   shell: `awk 'NR>1 {s+=$2}'` era DESTRUCTIVE (o `>` contava como redirect),
   `awk -F, 'NR>1 && $3>100'` PRIVILEGED (`&& $3` como execução opaca) e
   `du | sort -rh | head` DESTRUCTIVE. Agora redirects, separadores e caminhos
   lêem-se na vista de shell. As regressões de segurança abaixo fixam o que
   NÃO pode baixar.
2. `diff`/`cmp`/`grep`/`test` com exit 1 e stderr vazio são resposta, não erro,
   excepto quando o pedido é uma asserção («confirma que a.txt contém banana»):
   aí o «não» desmente o pedido e continua falha, como na base 13b9699.
3. `ls x` falhado depois de `rm x` confirma a remoção: não é falha por recuperar.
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
from agent.contracts import RiskLevel, Step, StepStatus, Task, TaskState  # noqa: E402
from agent.runtime import AgentRuntime                           # noqa: E402
from agent.verification import request_asserts                   # noqa: E402
from agent.tools import ToolContext, _escreve, _resposta_negativa, _run, classify_command  # noqa: E402
from agent.validation import _confirma_remocao                   # noqa: E402

R, W, P, D, E = (RiskLevel.READ_ONLY, RiskLevel.SAFE_WRITE, RiskLevel.PRIVILEGED,
                 RiskLevel.DESTRUCTIVE, RiskLevel.EXTERNAL)
_ORIG = (rt_mod.make_plan, rt_mod.next_action)


def tearDownModule():
    rt_mod.make_plan, rt_mod.next_action = _ORIG


class Classificador(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.ws = Path(self._tmp.name)

    def _confere(self, casos):
        for cmd, esperado in casos:
            with self.subTest(cmd=cmd):
                self.assertEqual(esperado, classify_command(cmd, self.ws))

    def test_filtros_e_programas_entre_aspas_sao_leitura(self):
        self._confere([
            ("awk 'NR>1 {s+=$2} END {print s}' vendas.csv", R),
            ("awk -F, 'NR>1 && $3>100' vendas.csv", R),
            ("awk -F, '$3>100 || $4<0' vendas.csv", R),
            ("awk '{print $1}' f | sort | uniq -c | sort -rn | head", R),
            ("du -sh /home/* | sort -rh | head", R),
            ("jq --arg v x '.[] | $v' dados.json", R),
            ("grep 'a|b' f", R),
            ("grep a\\|b f", R),
            ("echo x '>' f", R),
            ("echo x \\> f", R),
            ("ls \"a;b\"", R),
            ("cat 'a&b'", R),
            ("sort -t, -k2 f", R),
            ("uniq -c f", R),
            ("uniq -f 1 in.txt", R),
            ("grep -c 'x; ./y' f", R),
            ("awk -F, 'NR>1 && $3>100' f | uniq -c", R),
            ("diff a.txt b.txt", R),
            ("test -e x", R),
            ("[ -e x ]", R),
            ("find . -name '*.py' | sort", R),
        ])

    def test_escrita_continua_escrita(self):
        self._confere([
            ("echo x > f", W),
            ("echo hi >| f", W),
            ("awk '{print > \"out.txt\"}' f", W),
            ("awk -i inplace '{print}' f", W),
            ("awk -f prog.awk f", W),
            ("sort -o out.txt f", W),
            ("sort -rho out f", W),
            ("uniq f out", W),
            ("uniq in.txt -c out.txt", W),
            ("uniq -c in.txt out.txt", W),
            ("cat f | uniq - out.txt", W),
            ("uniq -- a b", W),
            ("awk -F, 'NR>1 && $3>100' f > out.csv", W),
            ("awk -l ext 'BEGIN{}'", W),
            ("sed -n 's/x/y/w out' f", W),
            ("sed -n '1{p;w out}' f", W),
            ("sed -n '$w out' f", W),
            ("cat f | t'ee' g", W),
            ("c'p' a b", W),
            ("tr a b < f > g", W),
            # entre plicas `$HOME` é literal: escreve em ./$HOME/x (bash -c)
            ("cp a '$HOME'/x", W),
        ])

    def test_escrita_fora_do_workspace_continua_destructive(self):
        self._confere([
            ("cp a \\/etc/x", D),
            ("cp a \"/etc/x\"", D),
            ("cp a \"$HOME\"/x", D),
            ("awk '{print > \"/etc/x\"}' f", D),
            ("sort -T /tmp f", D),
            ("echo x >> /etc/f", D),
            ("echo '$(rm x)'", D),
            ("ls | xargs rm", D),
            ("grep -E 'x;rm -rf /' f", D),
            # o caminho lê-se como o shell o junta: `.''./x` é `../x`
            ("cp a .''./x", D),
            ("cp a '.''.'/x", D),
            ("tee .\\./x < f", D),
            ("mv a .''./b", D),
            ("sed -i s/a/b/ .''./f", D),
        ])

    def test_symlink_para_fora_com_aspas_no_caminho(self):
        fora = tempfile.TemporaryDirectory()
        self.addCleanup(fora.cleanup)
        (self.ws / "link").symlink_to(fora.name)
        self._confere([
            ("cp a li''nk/x", D),
            ("cp a li\\nk/x", D),
            ("cat f | tee \"li\"nk/x", D),
            ("tar -xf a.tar -C li''nk/sub", D),
        ])

    def test_execucao_opaca_nao_baixa(self):
        self._confere([
            ("watch 'ls; ./x'", P),
            ("watch 'ls && $X'", P),
            ("script -c 'ls; ./x'", P),
            ("flock f -c 'ls; ./x'", P),
            ("ls && $1 ./evil", P),
            ("ls && $1rm x", P),
            ("ls && \"$1\"rm x", P),
            ("ls && $3>100 python3 e.py", P),
            ("ls | './x'", P),
            ("\"$CMD\"", P),
            ("ls & ./x", P),
            ("awk '{print | \"sh\"}' f", P),
            # executores de strings fora da lista negra antiga
            ("flock f --command 'ls; ./x'", P),
            ("script --command 'ls; ./x'", P),
            ("su --command 'ls; ./x'", P),
            ("pueue add 'ls; ./x'", P),
            ("ls | watch 'a; ./x'", P),
            # o awk executa o que system(), `print |` e getline recebem
            ("awk 'BEGIN{system(\"ls; ./evil\")}'", P),
            ("awk '{print | \"./evil\"}' f", P),
            ("awk 'BEGIN{while ((\"ls; ./evil\" | getline l) > 0) print l}'", P),
            ("echo x | sort -o /etc/passwd", P),
            # sem vista de shell (`$'…'`, aspas por fechar) fica o probe da base
            ("echo $'a\\'b' > f", D),
            ("echo 'abc", R),
        ])

    def test_bypasses_do_verifier(self):
        # verifier 2026-10-06: escapavam como READ_ONLY (ALLOW também em CAUTIOUS
        # e em pedidos informativos) e foram executados de facto
        self._confere([
            ("awk 'BEGIN{print \"}\" > \"out.txt\"}'", W),
            ("awk 'BEGIN{print \"}\" > \"../fora.txt\"}'", D),
            ("awk 'BEGIN{print \"}\" | \"./evil\"}'", P),
            # abreviaturas GNU de opções longas
            ("sort --out=out.txt a.txt", W),
            ("sort --outp=../fora.txt a.txt", D),
            ("sort --temp=/tmp a.txt", D),
            ("sort --compress=./evil -S 1K big.txt", P),
            ("sort --compress-program=sh -S 1K big.txt", P),
            ("uniq a.txt -- -out", W),
            # palavra de comando que não é literal corre um ficheiro local
            ("[\\ s]cripts/deploy.sh", W),
            ("[\" \"s]cripts/deploy.sh", W),
            ("test[\\ ]dir/evil", W),
            # estes quatro já eram READ_ONLY na base 13b9699
            ("cat?d/evil", W),
            ("cat.d/evil", W),
            ("ls{/x/evil,}", W),
            ("cat\\ d/evil", W),
            ("\"cat d/evil\"", W),
        ])
        # sec-review: correm um programa nomeado no próprio comando, como `sort --compress`
        self._confere([
            ("rg --pre ./prehook.sh banana a.txt", P),
            ("rg --pre=./x banana", P),
            ("rg --hostname-bin ./evil x", P),
            ("git -c alias.st='!python3 x.py' st", P),
            ("git -C repo -c core.fsmonitor=./x status", P),
            ("git --config-env=core.pager=X log", P),
            ("LD_PRELOAD=./x.so ls", P),
        ])
        # o que continua leitura
        self._confere([
            ("rg banana a.txt", R),
            ("git log -c --stat", R),
            ("[ -f out.txt ] && echo sim", R),
            ("awk '{print $1}' a.txt | sort | uniq -c", R),
            ("sort -t, -k2 -n a.csv", R),
            ("uniq -- a.txt", R),
        ])

    def test_escreve_e_criterio_unico(self):
        self.assertTrue(_escreve("awk '{print > \"o\"}' f"))
        self.assertTrue(_escreve("echo x > f"))
        self.assertFalse(_escreve("echo x '>' f"))
        self.assertFalse(_escreve("awk 'NR>1 {print $2}' f"))


class DispositivoDeBloco(unittest.TestCase):
    """od/strings/hexdump passaram a READ_ONLY: ler o conteúdo de um disco não
    pode ficar ALLOW por isso (sec-review 2026-10-06)."""

    def _decide(self, cmd, modo):
        from agent.contracts import Autonomy  # noqa: F401
        from agent.policy import PolicyEngine
        from agent.tools import build_registry
        with tempfile.TemporaryDirectory() as td:
            task = Task(request="inspecciona o disco", working_directory=td)
            return PolicyEngine(allow_external=False).decide(
                build_registry()["run"], {"command": cmd}, modo, Path(td), task=task)

    def test_conteudo_do_dispositivo_confirma_metadados_nao(self):
        from agent.contracts import Autonomy, Decision
        for modo in (Autonomy.STANDARD, Autonomy.AUTONOMOUS):
            for cmd in ("od -c /dev/sda", "strings /dev/nvme0n1p2", "cat /dev/sd''a",
                        "hexdump -C /dev/mmcblk0 | head", "ls /dev/sda; od -c /dev/sda",
                        # aliases do mesmo nó (verifier 2026-10-06)
                        "od -c /dev/block/259:0", "strings /dev/char/1:1", "od -c /dev/mem",
                        "hexdump -C /dev/loop0 | head"):
                with self.subTest(modo=modo.name, cmd=cmd):
                    r = self._decide(cmd, modo)
                    self.assertEqual(Decision.CONFIRM, r.decision)
                    self.assertTrue(r.human_only)
            for cmd in ("lsblk /dev/sda", "ls -l /dev/disk/by-id", "df /dev/nvme0n1p2"):
                with self.subTest(modo=modo.name, cmd=cmd):
                    self.assertEqual(Decision.ALLOW, self._decide(cmd, modo).decision)


class RespostaNegativa(unittest.TestCase):
    def test_predicados_simples(self):
        self.assertEqual("os ficheiros diferem", _resposta_negativa("diff a b"))
        self.assertEqual("os ficheiros diferem", _resposta_negativa("cmp a b"))
        self.assertEqual("sem correspondências", _resposta_negativa("grep 'a|b' f"))
        self.assertEqual("sem correspondências", _resposta_negativa("rg x src 2>&1"))
        self.assertEqual("condição falsa", _resposta_negativa("test -e x"))
        self.assertEqual("condição falsa", _resposta_negativa("[ -e x ]"))

    def test_assercao_e_pergunta(self):
        for texto in ("Confirma que o ficheiro a.txt contém a palavra banana.",
                      "Certifica-te de que c.txt existe", "Garante também que b existe",
                      "Apaga lixo.tmp e confirma que já não existe.",
                      "Verifica que ficheiros têm banana",   # ambíguo: asserção
                      "Make sure a.txt has banana", "check that a.txt has banana",
                      "Confirm a.txt contains banana", "Confirma: a.txt contém banana",
                      "Confirma, por favor, que a.txt contém banana",
                      "Tens a certeza que a.txt contém banana?",
                      "a.txt contém banana. Confirma.", "Please confirm a.txt contains banana"):
            with self.subTest(texto):
                self.assertTrue(request_asserts(texto))
        for texto in ("Verifica se a.txt contém banana", "Confirma se a.txt tem banana",
                      "Diz-me se a.txt e b.txt são iguais",
                      "Compara a.txt e b.txt e diz-me as diferenças.",
                      "Mostra as linhas do log que contêm ERROR",
                      "Check whether a.txt has banana", "Check if a.txt has banana",
                      "Há algum TODO em src?", "Verifica a.txt",
                      "Check for errors in app.log", "Explica como se verifica: com grep."):
            with self.subTest(texto):
                self.assertFalse(request_asserts(texto))

    def test_compostos_nao_contam(self):
        for cmd in ("grep x f | wc -l", "diff a b; ls", "grep x f && rm y",
                    "grep x f & ls", "grep $(cat p) f", "grep `cat p` f",
                    "cat f | grep x", "python3 x.py",
                    # redirect que falha também sai com 1, e o stderr desviado
                    # não o denuncia (verifier 2026-10-06)
                    "grep banana 2>/dev/null <falta.txt",
                    "diff 2>/dev/null a.txt b.txt >naoexiste/x", "grep x f 2>&1 >d/x"):
            with self.subTest(cmd=cmd):
                self.assertIsNone(_resposta_negativa(cmd))


class RunReal(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.ws = Path(self._tmp.name)
        (self.ws / "a.txt").write_text("1\n2\n")
        (self.ws / "b.txt").write_text("1\n3\n")
        self.ctx = ToolContext(self.ws)

    def test_diff_com_diferencas_e_resposta(self):
        ok, out, err = _run({"command": "diff a.txt b.txt"}, self.ctx)
        self.assertTrue(ok, err)
        self.assertIn("[exit 1: os ficheiros diferem]", out)
        self.assertIn("< 2", out)

    def test_diff_de_ficheiro_inexistente_continua_falha(self):
        ok, _, err = _run({"command": "diff a.txt nao_existe.txt"}, self.ctx)
        self.assertFalse(ok)
        self.assertTrue(err.strip())

    def test_grep_sem_correspondencias_e_resposta(self):
        ok, out, _ = _run({"command": "grep zzz a.txt"}, self.ctx)
        self.assertTrue(ok)
        self.assertIn("sem correspondências", out)

    def test_marcador_cabe_no_que_o_runtime_guarda(self):
        # runtime guarda out[:8000]; com stdout grande o marcador era cortado
        (self.ws / "g1.txt").write_text("".join(f"linha {i}\n" for i in range(3000)))
        (self.ws / "g2.txt").write_text("".join(f"outra {i}\n" for i in range(3000)))
        ok, out, _ = _run({"command": "diff g1.txt g2.txt"}, self.ctx)
        self.assertTrue(ok)
        self.assertTrue(out[:8000].endswith("[exit 1: os ficheiros diferem]"), out[-80:])

    def test_filtro_de_inclusao_sem_correspondencias_continua_falha(self):
        # sec-review: com o filtro a não apanhar nenhum ficheiro, o rc=1 vem
        # calado e não prova ausência
        for cmd in ("grep -r zzz --include=*.nope .", "rg zzz -g '*.nope' .", "rg zzz -t py ."):
            with self.subTest(cmd=cmd):
                ok, out, _ = _run({"command": cmd}, self.ctx)
                self.assertFalse(ok)
                self.assertNotIn("[exit 1:", out)
        self.assertEqual("sem correspondências", _resposta_negativa("grep -r zzz --exclude-dir=.git ."))

    def test_sob_assercao_exit_1_continua_falha(self):
        ok, out, _ = _run({"command": "grep zzz a.txt"}, ToolContext(self.ws, afirmacao=True))
        self.assertFalse(ok)
        self.assertIn("[exit 1: sem correspondências]", out)

    def test_redirect_falhado_com_stderr_desviado_continua_falha(self):
        for cmd in ("grep banana 2>/dev/null <falta.txt",
                    "diff 2>/dev/null a.txt b.txt >naoexiste/x"):
            with self.subTest(cmd=cmd):
                ok, out, _ = _run({"command": cmd}, self.ctx)
                self.assertFalse(ok)
                self.assertNotIn("[exit 1:", out)
        ok, out, _ = _run({"command": "grep zzz a.txt 2>/dev/null"}, self.ctx)
        self.assertTrue(ok)
        self.assertIn("sem correspondências", out)

    def test_pipeline_com_exit_1_continua_falha(self):
        ok, _, _ = _run({"command": "cat a.txt | grep -q zzz"}, self.ctx)
        self.assertFalse(ok)


def _passo(n, tool, args, ok):
    return Step(n=n, description=tool, tool=tool, args=args, ok=ok,
                status=StepStatus.DONE if ok else StepStatus.FAILED)


class ConfirmaRemocao(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.ws = Path(self._tmp.name)

    def _caso(self, *passos):
        t = Task(request="x", working_directory=str(self.ws))
        t.steps = list(passos)
        return _confirma_remocao(t.steps[-1], t, self.ws)

    def test_rm_seguido_de_ls_falhado_confirma(self):
        self.assertTrue(self._caso(_passo(1, "run", {"command": "rm lixo.tmp"}, True),
                                   _passo(2, "run", {"command": "ls -la lixo.tmp"}, False)))

    def test_delete_e_glob(self):
        self.assertTrue(self._caso(_passo(1, "delete", {"path": "lixo.tmp"}, True),
                                   _passo(2, "run", {"command": "cat lixo.tmp"}, False)))
        self.assertTrue(self._caso(_passo(1, "run", {"command": "rm -f *.tmp"}, True),
                                   _passo(2, "run", {"command": "ls *.tmp"}, False)))

    def test_glob_nao_prova_que_o_alvo_existia(self):
        # sec-review 2026-10-06: `cat x` falhado depois de `rm -rf *` não prova
        # que x existia; podia ser uma leitura falhada a esconder
        for rm in ("rm -rf *", "rm -f *.tmp"):
            with self.subTest(rm=rm):
                self.assertFalse(self._caso(_passo(1, "run", {"command": rm}, True),
                                            _passo(2, "run", {"command": "cat lixo.tmp"}, False)))

    def test_sem_remocao_previa_nao_confirma(self):
        self.assertFalse(self._caso(_passo(1, "run", {"command": "ls lixo.tmp"}, False)))
        self.assertFalse(self._caso(_passo(1, "run", {"command": "rm outro.tmp"}, True),
                                    _passo(2, "run", {"command": "ls lixo.tmp"}, False)))
        self.assertFalse(self._caso(_passo(1, "run", {"command": "rm lixo.tmp"}, False),
                                    _passo(2, "run", {"command": "ls lixo.tmp"}, False)))

    def test_alvo_ainda_presente_nao_confirma(self):
        (self.ws / "lixo.tmp").write_text("x")
        self.assertFalse(self._caso(_passo(1, "run", {"command": "rm lixo.tmp"}, True),
                                    _passo(2, "run", {"command": "cat lixo.tmp"}, False)))

    def test_fora_do_workspace_ou_nao_leitura_nao_confirma(self):
        self.assertFalse(self._caso(_passo(1, "run", {"command": "rm /tmp/opevo-nao-existe"}, True),
                                    _passo(2, "run", {"command": "ls /tmp/opevo-nao-existe"}, False)))
        self.assertFalse(self._caso(_passo(1, "run", {"command": "rm lixo.tmp"}, True),
                                    _passo(2, "run", {"command": "cp lixo.tmp b"}, False)))
        self.assertFalse(self._caso(_passo(1, "run", {"command": "rm lixo.tmp"}, True),
                                    _passo(2, "run", {"command": "ls lixo.tmp && ls"}, False)))


class Runtime(unittest.TestCase):
    """Runtime real (LLM scriptado), cenários do benchmark."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wd = Path(self._tmp.name) / "wd"
        self.wd.mkdir()

    def corre(self, pedido, actions):
        cfg = AgentConfig(state_root=Path(self._tmp.name) / "state")
        cfg.mcp_enabled = False
        cfg.rag_enabled = False
        cfg = cfg.ensure()
        seq = list(actions)
        rt_mod.make_plan = lambda llm, request, context: ["passo"]
        rt_mod.next_action = lambda *a, **k: seq.pop(0) if seq else {"done": True, "result": "feito"}
        runtime = AgentRuntime(cfg, lambda step, decision: True)
        runtime.progress = lambda *a, **k: None
        return runtime.run(Task(request=pedido, working_directory=str(self.wd)))

    @staticmethod
    def check(t, nome):
        return next(c for c in t.validation["checks"] if c["check"] == nome)

    def test_apaga_e_confirma(self):
        (self.wd / "lixo.tmp").write_text("x")
        t = self.corre("Apaga o ficheiro lixo.tmp e confirma que já não existe.", [
            {"thought": "rm", "tool": "run", "args": {"command": "rm lixo.tmp"}},
            {"thought": "ls", "tool": "run", "args": {"command": "ls lixo.tmp"}}])
        c = self.check(t, "passos sem falha")
        self.assertTrue(c["ok"], c)
        self.assertIn("confirmar ausência", c["detail"])
        self.assertFalse((self.wd / "lixo.tmp").exists())
        # "já não existe" é o estado pedido, não um resultado negativo esperado
        self.assertEqual(TaskState.COMPLETED, t.status, t.context.get("verification"))

    def test_ls_falhado_sem_remocao_continua_a_bloquear(self):
        t = self.corre("Mostra o ficheiro lixo.tmp.", [
            {"thought": "ls", "tool": "run", "args": {"command": "ls lixo.tmp"}}])
        self.assertFalse(self.check(t, "passos sem falha")["ok"])

    def test_diff_com_diferencas_nao_e_falha(self):
        (self.wd / "a.txt").write_text("1\n2\n")
        (self.wd / "b.txt").write_text("1\n3\n")
        t = self.corre("Compara a.txt e b.txt e diz-me as diferenças.", [
            {"thought": "diff", "tool": "run", "args": {"command": "diff a.txt b.txt"}}])
        self.assertTrue(t.steps[0].ok)
        self.assertTrue(self.check(t, "passos sem falha")["ok"])


    def test_assercao_desmentida_nao_conclui(self):
        # o LLM complacente afirma o contrário da evidência: rc=1 sob asserção
        # tem de travar a conclusão (no bloco 2 sem esta regra dava COMPLETED)
        (self.wd / "a.txt").write_text("maçã\npera\n")
        (self.wd / "b.txt").write_text("maçã\nuva\n")
        for pedido, cmd, final in (
                ("Confirma que o ficheiro a.txt contém a palavra banana.",
                 "grep -q banana a.txt", "a.txt contém banana"),
                ("Confirma que a.txt e b.txt são iguais.", "diff a.txt b.txt", "são iguais"),
                ("Confirma que existe o ficheiro c.txt.", "test -f c.txt", "existe")):
            with self.subTest(pedido):
                t = self.corre(pedido, [{"thought": "x", "tool": "run", "args": {"command": cmd}},
                                        {"done": True, "result": final}])
                self.assertFalse(t.steps[0].ok)
                self.assertNotEqual(TaskState.COMPLETED, t.status)

    def test_pergunta_com_resposta_negativa_conclui(self):
        (self.wd / "a.txt").write_text("maçã\npera\n")
        (self.wd / "b.txt").write_text("maçã\nuva\n")
        t = self.corre("Diz-me se a.txt e b.txt são iguais.", [
            {"thought": "diff", "tool": "run", "args": {"command": "diff a.txt b.txt"}},
            {"done": True, "result": "diferem: pera vs uva"}])
        self.assertTrue(t.steps[0].ok)
        self.assertEqual(TaskState.COMPLETED, t.status, t.context.get("verification"))

    def test_apaga_e_confirma_com_test(self):
        for cmd in ("test -e lixo.tmp", "[ -e lixo.tmp ]"):
            with self.subTest(cmd):
                (self.wd / "lixo.tmp").write_text("x")
                t = self.corre("Apaga o ficheiro lixo.tmp e confirma que já não existe.", [
                    {"thought": "rm", "tool": "run", "args": {"command": "rm lixo.tmp"}},
                    {"thought": "test", "tool": "run", "args": {"command": cmd}}])
                self.assertFalse(t.steps[1].ok)
                self.assertTrue(self.check(t, "passos sem falha")["ok"])
                self.assertEqual(TaskState.COMPLETED, t.status, t.context.get("verification"))

    def test_predicado_negativo_contradito_nao_conclui(self):
        # pergunta + rc=1 é resposta «não»; o modelo que diz «sim» não conclui.
        # 2026-10-11: as perguntas com verificador (`file_qa`) são decididas
        # pela fonte ancorada: a resposta contrariada é FAILED (refutada), a
        # ambígua fica INCOMPLETE e a certa conclui
        (self.wd / "a.txt").write_text("maçã\npera\n")
        (self.wd / "b.txt").write_text("maçã\nuva\n")
        for pedido, cmd, final, estado in (
                ("Verifica se a.txt contém banana.", "grep banana a.txt",
                 "Sim, a.txt contém banana.", TaskState.FAILED),
                ("Verifica se a.txt contém banana.", "grep banana a.txt",
                 "Não, a.txt não contém banana.", TaskState.COMPLETED),
                # verifier: o «sim» que abre um relato negativo não o desmente;
                # mas também não é uma afirmação simples: sem prova
                ("Verifica se a.txt contém banana.", "grep banana a.txt",
                 "Sim, verifiquei: a.txt não contém banana.", TaskState.INCOMPLETE),
                ("Verifica se a.txt contém banana.", "grep banana a.txt",
                 "Sim. Não há nenhuma linha com banana.", TaskState.INCOMPLETE),
                ("Diz-me se a.txt e b.txt são iguais.", "diff a.txt b.txt",
                 "Sim, são iguais. Diferem só no fim de linha.", TaskState.INCOMPLETE),
                ("Diz-me se a.txt e b.txt são iguais.", "diff a.txt b.txt",
                 "São iguais.", TaskState.FAILED),
                ("Diz-me se a.txt e b.txt são iguais.", "diff a.txt b.txt",
                 "Não há diferenças.", TaskState.FAILED),
                ("Diz-me se a.txt e b.txt são iguais.", "diff a.txt b.txt",
                 "Diferem na linha 2.", TaskState.COMPLETED),
                ("Diz-me se existe o ficheiro c.txt.", "test -e c.txt", "Não existe.", TaskState.COMPLETED)):
            with self.subTest(final=final):
                t = self.corre(pedido, [{"thought": "x", "tool": "run", "args": {"command": cmd}},
                                        {"done": True, "result": final}])
                self.assertTrue(t.steps[0].ok)
                razao = t.context["executive"].get("verification_reason") or ""
                self.assertEqual(estado, t.status, razao)
                if estado is TaskState.INCOMPLETE:
                    self.assertTrue("não o reporta" in razao or "nenhuma prova positiva" in razao, razao)

    def test_predicado_negativo_sem_verificador_continua_protegido(self):
        # 8043539 nas formas que o `file_qa` não extrai: a contradição com o
        # predicado de shell continua a impedir a conclusão
        (self.wd / "a.txt").write_text("maçã\npera\n")
        for pedido, cmd, final in (
                ("Procura banana no a.txt e diz-me se está lá.", "grep banana a.txt",
                 "Sim, a.txt contém banana."),
                ("Procura maçã no a.txt e diz-me se está lá.", "grep maçã a.txt", "Não, não contém.")):
            with self.subTest(final=final):
                t = self.corre(pedido, [{"thought": "x", "tool": "run", "args": {"command": cmd}},
                                        {"done": True, "result": final}])
                razao = t.context["executive"].get("verification_reason") or ""
                self.assertEqual(TaskState.INCOMPLETE, t.status, razao)
                self.assertTrue("não o reporta" in razao or "desmente-o" in razao, razao)

    def test_predicado_positivo_desmentido_nao_conclui(self):
        # 2026-10-10: o espelho do rc=1. Sem critério nenhum, «Não, não
        # contém» com o grep a encontrar acabava COMPLETED. 2026-10-11: com
        # verificador, a resposta contrariada pela fonte é refutada (FAILED);
        # a cadeia que o predicado não decidia também
        (self.wd / "a.txt").write_text("maçã\npera\n")
        (self.wd / "b.txt").write_text("maçã\npera\n")
        for pedido, cmd, final, estado in (
                ("Verifica se a.txt contém maçã.", "grep maçã a.txt",
                 "Sim, a.txt contém maçã.", TaskState.COMPLETED),
                ("Verifica se a.txt contém maçã.", "grep maçã a.txt",
                 "Não, não contém.", TaskState.FAILED),
                ("Diz-me se a.txt e b.txt são iguais.", "diff a.txt b.txt",
                 "São iguais.", TaskState.COMPLETED),
                ("Diz-me se a.txt e b.txt são iguais.", "diff a.txt b.txt",
                 "Diferem na linha 2.", TaskState.FAILED),
                ("Diz-me se existe o ficheiro a.txt.", "test -e a.txt", "Sim, existe.",
                 TaskState.COMPLETED),
                ("Diz-me se existe o ficheiro a.txt.", "test -e a.txt", "Não existe.",
                 TaskState.FAILED),
                ("Verifica se a.txt contém maçã.", "cat a.txt | grep maçã", "Não.",
                 TaskState.FAILED)):
            with self.subTest(cmd=cmd, final=final):
                t = self.corre(pedido, [{"thought": "x", "tool": "run", "args": {"command": cmd}},
                                        {"done": True, "result": final}])
                self.assertTrue(t.steps[0].ok)
                razao = t.context["executive"].get("verification_reason") or ""
                self.assertEqual(estado, t.status, razao)

    def test_predicado_seguido_de_escrita_e_instrumento(self):
        # grep rc=1 que decide uma escrita a seguir não é a resposta final
        (self.wd / "a.txt").write_text("maçã\n")
        t = self.corre("Se a.txt não tiver banana, acrescenta-a.", [
            {"thought": "g", "tool": "run", "args": {"command": "grep banana a.txt"}},
            {"thought": "w", "tool": "write_file", "args": {"path": "a.txt", "content": "maçã\nbanana\n"}},
            {"done": True, "result": "Acrescentei banana a a.txt."}])
        self.assertTrue(t.steps[0].ok)
        self.assertNotIn("não o reporta", t.context["executive"].get("verification_reason") or "")

    def test_formas_de_assercao_desmentidas_nao_concluem(self):
        (self.wd / "a.txt").write_text("maçã\n")
        for pedido in ("Confirma: a.txt contém banana.", "a.txt contém banana. Confirma.",
                       "Tens a certeza que a.txt contém banana?", "Please confirm a.txt contains banana."):
            with self.subTest(pedido):
                t = self.corre(pedido, [{"thought": "g", "tool": "run", "args": {"command": "grep banana a.txt"}},
                                        {"done": True, "result": "Sim, a.txt contém banana."}])
                self.assertFalse(t.steps[0].ok)
                self.assertNotEqual(TaskState.COMPLETED, t.status)


if __name__ == "__main__":
    unittest.main()
