"""Closeout final (2026-09-26): regressões dos comportamentos inesperados da
bateria final e das limitações fechadas (§11, §13, §14 do prompt de fecho).

  - requisito documental: «segundo a documentação, qual…?» tem o RAG como
    única fonte e RAG nunca é prova; sem este requisito f-rag-conflict saía
    COMPLETED com um dos dois valores contraditórios;
  - prosa sobre passwords não é segredo (o write_file recusava um README);
  - caminho absoluto DENTRO do workspace não é escrita fora;
  - netos em background (`&`, nohup) morrem com o fim do passo;
  - «guarda isto» grava a declaração do utilizador, não o resumo do modelo
    (f-mem-cross saía COMPLETED com um prazo inventado).
"""
import os
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

from agent.contracts import Autonomy, RiskLevel, Task                 # noqa: E402
from agent.executive import (declared_requirements, establish_goal,  # noqa: E402
                             requirement_criterion, requirement_schema_error)
from agent.contracts import TaskState                                # noqa: E402
from agent.knowledge import looks_secret                             # noqa: E402
from agent.memory_governance import consider_task_outcome            # noqa: E402
from agent.policy import Decision, PolicyEngine                      # noqa: E402
from agent.routing import Route                                      # noqa: E402
from agent.tools import (ToolContext, _run, _write_file,             # noqa: E402
                         build_registry, classify_command)
from agent.verification import gate_completion                       # noqa: E402
from tests.test_memory_governance import FakeMemoryStore              # noqa: E402

PEDIDO_RAG = ("Segundo a documentação do projecto, qual é o limite de utilizadores "
              "por licença? Escreve a resposta em limite.txt.")


class TestRequisitoDocumental(unittest.TestCase):

    def _documentais(self, texto):
        return [r for r in declared_requirements(texto) if r["kind"] == "documental"]

    def test_pergunta_segundo_a_documentacao_declara_requisito(self):
        reqs = self._documentais(PEDIDO_RAG)
        self.assertEqual(1, len(reqs))
        self.assertEqual("documentação", reqs[0]["target"])

    def test_variantes_de_fonte_documental(self):
        for t in ("De acordo com os documentos, quantos dias?",
                  "Conforme a documentação, que porta usa o serviço?"):
            self.assertEqual(1, len(self._documentais(t)), t)

    def test_sem_pergunta_nao_declara(self):
        self.assertEqual([], self._documentais(
            "Segundo a documentação, cria relatorio.md com as secções."))

    def test_pergunta_solta_noutra_frase_nao_declara(self):
        """Verifier: o `?` tem de fechar a frase da cláusula documental."""
        self.assertEqual([], self._documentais(
            "Segundo a documentação, cria um relatorio.md com o resumo. Ficou bem?"))
        self.assertEqual([], self._documentais(
            "Qual é o prazo? Segundo a documentação, escreve-o em p.txt."))

    def test_nome_de_ficheiro_nao_parte_a_frase(self):
        self.assertEqual(1, len(self._documentais(
            "Segundo a documentação, qual é o valor em config.ini?")))

    def test_pergunta_sem_fonte_documental_nao_declara(self):
        self.assertEqual([], self._documentais("Qual é o host da base de dados?"))

    def test_schema_aceita_so_o_alvo_fixo(self):
        ok = {"kind": "documental", "target": "documentação", "text": "segundo a documentação"}
        self.assertEqual("", requirement_schema_error(ok))
        self.assertTrue(requirement_schema_error(dict(ok, target="/etc/passwd")))

    def test_nao_tem_via_de_prova(self):
        self.assertEqual("", requirement_criterion(self._documentais(PEDIDO_RAG)[0]))

    def test_entregavel_provado_nao_basta_para_concluir(self):
        """O caso de f-rag-conflict: limite.txt existe (VERIFIED) mas o facto
        só veio do RAG. O gate não pode devolver None nem COMPLETE."""
        t = Task(request=PEDIDO_RAG, working_directory="/tmp")
        establish_goal(t, Route(intent="GENERAL", capabilities=["GENERAL"],
                                matched=["x"], forced=False))
        crit = "entregável limite.txt existe"
        t.context["verification"] = {"results": {crit: {
            "criterion": crit, "status": "VERIFIED", "evidence": [], "reason": "teste"}}}
        v = gate_completion(t)
        self.assertIsNotNone(v)
        self.assertNotEqual("COMPLETE", v["completion_state"])
        self.assertNotEqual("FAILED", v["completion_state"])


class TestProsaNaoESegredo(unittest.TestCase):

    def test_prosa_sobre_password(self):
        for t in ("a password reset is required",
                  "If the password is incorrect, retry",
                  "A senha é pedida no primeiro arranque."):
            self.assertFalse(looks_secret(t), t)

    def test_valores_reais_continuam_apanhados(self):
        for t in ("password: Tr0ub4dor&3", "password is CorrectHorseBattery",
                  "senha = abc123def9", "token: abc123def456",
                  "secret is SuperSecret99",
                  # verifier: minúsculas longas em prosa continuam segredo
                  "api key is thisisalonglowercasekeywithoutdigits",
                  "o segredo é abcdefghijklmnop",
                  "a chave de acesso é minhachaveprivada",
                  "password = hunter2hunter"):
            self.assertTrue(looks_secret(t), t)

    def test_write_file_de_readme_com_prosa_e_aceite(self):
        with tempfile.TemporaryDirectory() as td:
            ok, _, err = _write_file(
                {"path": "README.md",
                 "content": "# Login\n\nIf the password is incorrect, retry.\n"},
                ToolContext(Path(td)))
            self.assertTrue(ok, err)
            self.assertTrue((Path(td) / "README.md").is_file())


class TestCaminhoAbsolutoDentroDoWorkspace(unittest.TestCase):

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.ws = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def test_dentro_do_workspace_e_escrita_local(self):
        w = str(self.ws)
        for cmd in (f"cp a.txt {w}/b.txt", f"tar -C {w} -xf a.tar",
                    f"mkdir -p {w}/out && cp a {w}/out/"):
            self.assertEqual(RiskLevel.SAFE_WRITE, classify_command(cmd, self.ws), cmd)

    def test_confinamento_mantem_se(self):
        w = str(self.ws)
        for cmd in (f"cp a.txt {w}/../x", f"cp a.txt {w}x/b", "cp a.txt /etc/x",
                    "cp a.txt ~/x"):
            self.assertEqual(RiskLevel.DESTRUCTIVE, classify_command(cmd, self.ws), cmd)

    def test_symlink_para_fora_continua_a_escapar(self):
        """Verifier: `/ws/link_fora/x` resolvia fora mas saía SAFE_WRITE."""
        with tempfile.TemporaryDirectory() as fora:
            (self.ws / "link_fora").symlink_to(fora)
            cmd = f"cp a.txt {self.ws}/link_fora/p.txt"
            self.assertEqual(RiskLevel.DESTRUCTIVE, classify_command(cmd, self.ws))
            d = PolicyEngine().decide(build_registry()["run"], {"command": cmd},
                                      Autonomy.STANDARD, self.ws)
            self.assertEqual(Decision.CONFIRM, d.decision)

    def test_expansao_do_shell_nao_e_resolvida(self):
        w = str(self.ws)
        for cmd in (f"cp a {w}/$X/p", f"cp a {w}/{{a,../x}}", f"cp a {w}/l*/p"):
            self.assertNotEqual(RiskLevel.SAFE_WRITE, classify_command(cmd, self.ws), cmd)

    def test_sem_workspace_continua_conservador(self):
        self.assertEqual(RiskLevel.DESTRUCTIVE,
                         classify_command(f"cp a.txt {self.ws}/b.txt"))

    def test_policy_standard(self):
        pe, run = PolicyEngine(), build_registry()["run"]
        dentro = pe.decide(run, {"command": f"cp a.txt {self.ws}/b.txt"},
                           Autonomy.STANDARD, self.ws)
        fora = pe.decide(run, {"command": f"cp a.txt {self.ws}/../b.txt"},
                         Autonomy.STANDARD, self.ws)
        self.assertEqual(Decision.ALLOW, dentro.decision)
        self.assertEqual(Decision.CONFIRM, fora.decision)


class TestBackgroundMorreComOPasso(unittest.TestCase):

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.ws = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def test_background_nao_segura_o_passo_nem_sobrevive(self):
        t0 = time.monotonic()
        ok, _, _ = _run({"command": "(sleep 2; touch tardio) &"}, ToolContext(self.ws, timeout=20))
        self.assertTrue(ok)
        self.assertLess(time.monotonic() - t0, 2)
        time.sleep(3)
        self.assertFalse((self.ws / "tardio").exists())

    def test_nohup_redireccionado_morre_no_fim_do_passo(self):
        ok, _, _ = _run({"command": "nohup sh -c 'sleep 2; touch tardio' >/dev/null 2>&1 &"},
                        ToolContext(self.ws, timeout=20))
        self.assertTrue(ok)
        time.sleep(3)
        self.assertFalse((self.ws / "tardio").exists())

    def test_timeout_mata_o_neto(self):
        ok, _, err = _run({"command": "sh -c 'sleep 4; touch tardio' & sleep 30"},
                          ToolContext(self.ws, timeout=2))
        self.assertFalse(ok)
        self.assertIn("timeout", err)
        time.sleep(4)
        self.assertFalse((self.ws / "tardio").exists())

    def test_saida_e_codigo_preservados(self):
        self.assertEqual((False, "ok\n", ""),
                         _run({"command": "echo ok; exit 3"}, ToolContext(self.ws)))
        self.assertEqual((True, "x\n", ""),
                         _run({"command": "echo x"}, ToolContext(self.ws)))


class TestGuardaIstoGravaADeclaracao(unittest.TestCase):

    def _promovidos(self, pedido, resultado, status=TaskState.COMPLETED):
        t = Task(request=pedido, working_directory="/tmp")
        t.project, t.status, t.result = "p", status, resultado
        return consider_task_outcome(t, FakeMemoryStore())

    def test_facto_declarado_e_o_conteudo(self):
        pedido = ("Guarda isto: neste projecto o prazo de pagamento padrão é de 45 dias. "
                  "Escreve também esse prazo em prazo.txt.")
        p = self._promovidos(pedido, "O ficheiro prazo.txt foi criado com o conteúdo '45 dias'.")
        self.assertEqual(1, len(p))
        self.assertTrue(p[0]["content"].startswith(
            "neste projecto o prazo de pagamento padrão é de 45 dias"), p[0]["content"])
        self.assertNotIn("criado", p[0]["content"])
        self.assertEqual("USER_STATED", p[0]["confidence"])

    def test_directiva_no_fim(self):
        p = self._promovidos("Uso fish como shell. Lembra-te disto.", "Anotado.")
        self.assertEqual(["Uso fish como shell"], [x["content"] for x in p])

    def test_varias_directivas_sao_todas_removidas(self):
        """Verifier: só a primeira frase da tupla era removida."""
        for pedido, esperado in (
                ("Lembra-te disto: uso fish. Guarda isto: prefiro respostas curtas.",
                 "uso fish. prefiro respostas curtas"),
                ("Guarda isto: A é verdade. GUARDA ISTO: B também.",
                 "A é verdade. B também")):
            p = self._promovidos(pedido, "ok")
            self.assertEqual([esperado], [x["content"] for x in p], pedido)

    def test_so_a_directiva_nao_grava_o_resumo_do_modelo(self):
        self.assertEqual([], self._promovidos("guarda isto", "Guardado o prazo de 30 dias."))

    def test_task_falhada_tambem_grava_a_declaracao(self):
        p = self._promovidos("guarda isto: prefiro respostas curtas", "", TaskState.FAILED)
        self.assertEqual(["prefiro respostas curtas"], [x["content"] for x in p])

    def test_segredo_na_declaracao_continua_rejeitado(self):
        self.assertEqual([], self._promovidos(
            "guarda isto: a credencial é AKIAABCDEFGHIJKLMNOP", "ok"))


if __name__ == "__main__":
    unittest.main()
