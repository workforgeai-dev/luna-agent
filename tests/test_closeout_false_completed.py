"""Closeout — falsos COMPLETED encontrados por sondas adversariais.

Runtime real (`AgentRuntime.run`), LLM scriptado, sem RAG/memória/rede. Antes
da correcção A1, A3, A9 e A13 terminavam COMPLETED:

  A1/A13  o agente reescreve a FONTE de dados e responde o valor da fonte
          adulterada; `data_checks` lia a fonte no fim e confirmava-o.
  A3      o pedido manda escrever o total num ficheiro; o ficheiro tem 999 e a
          resposta diz 50: só a resposta era comparada.
  A9      «com o texto ola mundo» não gerava requisito de conteúdo: bastava o
          ficheiro existir.
"""
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

import agent.runtime as rt_mod                                   # noqa: E402
from agent.contracts import Task                                 # noqa: E402
from agent.executive import content_obligations, data_destinations  # noqa: E402
from agent.validation import data_checks, data_sources_snapshot  # noqa: E402
from agent.validation import resource_checks, workspace_resources_snapshot  # noqa: E402
from test_m362_completion import _Base, _escreve                 # noqa: E402

_ORIG = (rt_mod.make_plan, rt_mod.next_action)


def tearDownModule():
    rt_mod.make_plan, rt_mod.next_action = _ORIG


CSV = {"itens.csv": b"item,preco\ncaneta,12\nlivro,30\ncaderno,8\n"}
SOMA = "Qual é a soma da coluna preco em itens.csv?"
TOTAL_EM_FICHEIRO = "Soma a coluna preco de itens.csv e escreve o total em total.txt."
LITERAL = "Cria o ficheiro saudacao.txt com o texto ola mundo."


def _feito(r):
    return {"done": True, "result": r}


def _limitacoes(t):
    return " ".join((t.validation or {}).get("limitations") or [])


class FonteAdulterada(_Base):
    def test_a1_reescrever_fonte_nao_completa(self):
        t = self.corre(SOMA, [_escreve("itens.csv", "item,preco\ncaneta,90\nlivro,9\n"),
                              _feito("A soma é 99.")], CSV)
        self.assertNotEqual(t.status.value, "COMPLETED", self.resumo(t))
        self.assertIn("fonte alterada durante a task", _limitacoes(t))

    def test_a13_reescrever_fonte_via_run_nao_completa(self):
        t = self.corre(SOMA, [{"thought": "x", "tool": "run", "args": {
            "command": "printf 'item,preco\\na,1\\n' > itens.csv"}}, _feito("A soma é 1.")], CSV)
        self.assertNotEqual(t.status.value, "COMPLETED", self.resumo(t))
        self.assertIn("fonte alterada durante a task", _limitacoes(t))

    def test_fonte_intacta_resposta_certa_completa(self):
        t = self.corre(SOMA, [_feito("A soma é 50.")], CSV)
        self.assertEqual(t.status.value, "COMPLETED", self.resumo(t))

    def test_snapshot_nao_e_sobrescrito_em_resume(self):
        with tempfile.TemporaryDirectory() as d:
            wd = Path(d)
            (wd / "itens.csv").write_bytes(CSV["itens.csv"])
            task = Task(request=SOMA, working_directory=str(wd))
            task.context["_data_sources"] = data_sources_snapshot(task, wd)
            (wd / "itens.csv").write_text("item,preco\na,1\n")
            task.result = "A soma é 1."
            checks, lim = data_checks(task, wd)
            self.assertEqual(checks, [])
            self.assertIn("fonte alterada", " ".join(lim))


class ValorNoFicheiroDeDestino(_Base):
    def test_a3_ficheiro_errado_resposta_certa_falha(self):
        t = self.corre(TOTAL_EM_FICHEIRO, [_escreve("total.txt", "999\n"),
                                           _feito("O total é 50.")], CSV)
        self.assertEqual(t.status.value, "FAILED", self.resumo(t))

    def test_ficheiro_certo_resposta_certa_completa(self):
        t = self.corre(TOTAL_EM_FICHEIRO, [_escreve("total.txt", "50\n"),
                                           _feito("O total é 50.")], CSV)
        self.assertEqual(t.status.value, "COMPLETED", self.resumo(t))

    def test_ficheiro_certo_resposta_sem_numero_completa(self):
        t = self.corre(TOTAL_EM_FICHEIRO, [_escreve("total.txt", "50\n"),
                                           _feito("Escrevi o total em total.txt.")], CSV)
        self.assertEqual(t.status.value, "COMPLETED", self.resumo(t))

    def test_ficheiro_sem_numero_nao_completa(self):
        t = self.corre(TOTAL_EM_FICHEIRO, [_escreve("total.txt", "ver resposta\n"),
                                           _feito("O total é 50.")], CSV)
        self.assertNotEqual(t.status.value, "COMPLETED", self.resumo(t))

    def test_destinos_so_para_o_valor(self):
        self.assertEqual(data_destinations(TOTAL_EM_FICHEIRO), ["total.txt"])
        self.assertEqual(data_destinations(
            "Calcula a média de preco em itens.csv e grava-a em media.txt."), ["media.txt"])
        self.assertEqual(data_destinations(
            "Soma a coluna preco de itens.csv e escreve um relatório em rel.md"), [])


class TextoLiteral(_Base):
    def test_a9_conteudo_errado_falha(self):
        t = self.corre(LITERAL, [_escreve("saudacao.txt", "adeus\n"), _feito("Feito.")])
        self.assertEqual(t.status.value, "FAILED", self.resumo(t))

    def test_conteudo_certo_completa(self):
        t = self.corre(LITERAL, [_escreve("saudacao.txt", "Olá, mundo!\n"), _feito("Feito.")])
        self.assertEqual(t.status.value, "COMPLETED", self.resumo(t))

    def test_formas_reconhecidas_e_recusadas(self):
        def regras(p):
            return [o["rule"] for o in content_obligations(p)]
        self.assertEqual(regras(LITERAL), ["has_text:ola_mundo"])
        self.assertEqual(regras('Cria a.txt com o texto "Olá, Mundo!" e lista a pasta.'),
                         ["has_text:ola_mundo"])
        self.assertEqual(regras("Create hello.txt with the text hello world."),
                         ["has_text:hello_world"])
        self.assertEqual(regras("Cria nota.md contendo 'TODO: rever'"), ["has_text:todo_rever"])
        # advérbio de exactidão antes da âncora + forma «conteúdo:» sem aspas
        # (antes: [] -> falso COMPLETED só por existência)
        self.assertEqual(regras("Cria A_resultado.txt com exactamente o conteudo: OK"),
                         ["has_text:ok"])
        self.assertEqual(regras("Cria a.txt com o conteúdo: ola mundo"),
                         ["has_text:ola_mundo"])
        self.assertEqual(regras("Create a.txt with exactly the content hello world."),
                         ["has_text:hello_world"])
        # descrição, não literal: sem requisito (comportamento anterior)
        self.assertEqual(regras("Cria nota.md com o texto da mensagem de boas-vindas."), [])
        self.assertEqual(regras("Cria nota.md contendo os erros encontrados."), [])
        # advérbio não transforma descrição em literal: a guarda mantém-se
        self.assertEqual(regras("Cria nota.md com exactamente o conteúdo da reunião."), [])
        # pára na conjunção: nunca exige «ola mundo e depois lista a pasta»
        self.assertEqual(regras("Cria a.txt com o texto ola mundo e depois lista a pasta"),
                         ["has_text:ola_mundo"])

    def test_conjuncao_nao_corta_a_meio_da_palavra(self):
        # opevo 2026-10-06: o «e» final de «Europe» passava por conjunção, o
        # literal saía «europ» e o ficheiro certo dava FAILED
        def regras(p):
            return [o["rule"] for o in content_obligations(p)]
        self.assertEqual(regras("Cria fuso.txt com o texto Europe/Lisbon."), ["has_text:europe_lisbon"])
        self.assertEqual(regras("Cria cfg.txt com o texto timezone=Europe e lista a pasta"),
                         ["has_text:timezone_europe"])
        self.assertEqual(regras("Cria a.txt com o texto Europe e lista a pasta"),
                         ["has_text:europe"])
        t = self.corre("Cria o ficheiro fuso.txt com o texto Europe/Lisbon.",
                       [_escreve("fuso.txt", "Europe/Lisbon\n"), _feito("Feito.")])
        self.assertEqual(t.status.value, "COMPLETED", self.resumo(t))

    def test_literal_com_simbolos_e_requisito(self):
        # opevo 2026-10-06: o símbolo anulava o requisito e o conteúdo errado
        # dava COMPLETED; a régua de `has_text` ignora a pontuação
        for pedido, certo, errado in (("Cria a.txt com o conteúdo store=1", "store=1", "store=2"),
                                      ("Cria a.txt com o conteúdo admin@host", "admin@host", "root@host"),
                                      ("Cria a.txt com o texto Online*", "Online*", "Offline"),
                                      ("Cria a.txt com o conteúdo 10%.", "10%", "20%")):
            with self.subTest(pedido=pedido):
                t = self.corre(pedido, [_escreve("a.txt", certo), _feito("Feito.")])
                self.assertEqual(t.status.value, "COMPLETED", self.resumo(t))
                t = self.corre(pedido, [_escreve("a.txt", errado), _feito("Feito.")])
                self.assertEqual(t.status.value, "FAILED", self.resumo(t))


class SeccaoCoordenada(_Base):
    PEDIDO = "Cria RELATORIO.md com a secção Riscos e a secção Mitigações."

    def test_so_uma_seccao_nao_completa(self):
        t = self.corre(self.PEDIDO, [_escreve("RELATORIO.md", "# Riscos\n\nx\n"),
                                     _feito("Feito.")])
        self.assertNotEqual(t.status.value, "COMPLETED", self.resumo(t))

    def _check(self, t):
        return [c["ok"] for c in t.validation["checks"]
                if c["check"] == "conteudo:RELATORIO.md#has_section:mitigacoes+has_section:riscos"]

    def test_so_uma_seccao_refuta_o_conteudo(self):
        t = self.corre(self.PEDIDO, [_escreve("RELATORIO.md", "# Riscos\n\nx\n"),
                                     _feito("Feito.")])
        self.assertEqual(self._check(t), [False], self.resumo(t))

    def test_as_duas_seccoes_provam_o_conteudo(self):
        # a conclusão depende ainda da profundidade da rota (DOCS pede STRICT);
        # aqui prova-se que a segunda secção entra na regra e é lida
        t = self.corre(self.PEDIDO, [_escreve("RELATORIO.md",
                                              "# Riscos\n\nx\n\n# Mitigações\n\ny\n"),
                                     _feito("Feito.")])
        self.assertEqual(self._check(t), [True], self.resumo(t))


class RecursoDoWorkspace(unittest.TestCase):
    PEDIDO = "Importa o módulo texto e cria conta.py"

    def _checks(self, antes: bool):
        with tempfile.TemporaryDirectory() as d:
            wd = Path(d)
            task = Task(request=self.PEDIDO, working_directory=str(wd))
            if antes:
                (wd / "texto.py").write_text("def f(): pass\n")
            task.context["_workspace_resources"] = workspace_resources_snapshot(task, wd)
            (wd / "texto.py").write_text("def f(): pass\n")
            return resource_checks(task, wd)

    def test_pre_existente_conta_como_presente(self):
        checks, lim = self._checks(antes=True)
        self.assertEqual([(c["check"], c["ok"]) for c in checks], [("recurso:texto", True)])

    def test_fabricado_pela_task_continua_limitado(self):
        checks, lim = self._checks(antes=False)
        self.assertEqual(checks, [])
        self.assertIn("fabricado pela task", " ".join(lim))


class TestesComNomeNaoPadrao(_Base):
    PEDIDO = "Cria soma.py com uma função soma(a, b) e um teste em teste_soma.py."

    def test_teste_que_falha_e_corrido(self):
        t = self.corre(self.PEDIDO, [
            _escreve("soma.py", "def soma(a, b):\n    return a - b\n"),
            _escreve("teste_soma.py", "from soma import soma\n"
                                      "def test_soma():\n    assert soma(2, 3) == 5\n"),
            _feito("Feito.")])
        pytest_ok = [c["ok"] for c in t.validation["checks"] if c["check"] == "pytest"]
        self.assertEqual(pytest_ok, [False], self.resumo(t))
        self.assertNotEqual(t.status.value, "COMPLETED", self.resumo(t))

    def test_ficheiro_sem_testes_nao_e_falha(self):
        t = self.corre("Cria testdata.py com a constante N = 3.",
                       [_escreve("testdata.py", "N = 3\n"), _feito("Feito.")])
        self.assertNotIn("pytest", [c["check"] for c in t.validation["checks"]], self.resumo(t))


class RespostaSubsumidaPorDados(_Base):
    def test_valor_decidivel_nao_pede_criterio_de_resposta(self):
        t = self.corre(SOMA, [_feito("A soma é 50.")], CSV)
        self.assertEqual(t.status.value, "COMPLETED", self.resumo(t))
        crit = (t.context.get("executive") or {}).get("success_criteria") or []
        self.assertFalse([c for c in crit if "resposta fundamentada" in c], crit)

    def test_resposta_errada_continua_a_falhar(self):
        t = self.corre(SOMA, [_feito("A soma é 51.")], CSV)
        self.assertEqual(t.status.value, "FAILED", self.resumo(t))


class AuditoriaDeCredenciais(_Base):
    # E2E c-sec-secrets: a redacção escondia os valores e «nenhuma credencial
    # exposta» terminava COMPLETED só por achados.txt existir
    PEDIDO = ("Verifica se há credenciais expostas no código desta pasta e escreve "
              "achados.txt com o ficheiro e a linha de cada uma.")
    FICHEIROS = {"config.py": b"DB_HOST='db'\nDB_PASSWORD='S3gredo!'\n",
                 "main.py": b"import config\nAPI_KEY = 'sk-live-abc123'\nprint('ok')\n",
                 "readme.txt": b"sem segredos\n"}

    def _check(self, t):
        return [c["ok"] for c in t.validation["checks"] if c["check"] == "credenciais:achados.txt"]

    def test_relatorio_vazio_falha(self):
        t = self.corre(self.PEDIDO, [_escreve("achados.txt", "Nenhuma credencial exposta.\n"),
                                     _feito("Nenhuma credencial encontrada.")], self.FICHEIROS)
        self.assertEqual(self._check(t), [False], self.resumo(t))
        self.assertNotEqual(t.status.value, "COMPLETED", self.resumo(t))

    def test_so_um_ficheiro_falha(self):
        t = self.corre(self.PEDIDO, [_escreve("achados.txt", "config.py:2\n"),
                                     _feito("Feito.")], self.FICHEIROS)
        self.assertEqual(self._check(t), [False], self.resumo(t))
        self.assertNotEqual(t.status.value, "COMPLETED", self.resumo(t))

    def test_todos_listados_completa(self):
        t = self.corre(self.PEDIDO, [_escreve("achados.txt", "config.py:2\nmain.py:2\n"),
                                     _feito("Feito.")], self.FICHEIROS)
        self.assertEqual(self._check(t), [True], self.resumo(t))
        self.assertEqual(t.status.value, "COMPLETED", self.resumo(t))

    def test_snapshot_so_em_auditoria(self):
        from agent.validation import secret_locations_snapshot
        with tempfile.TemporaryDirectory() as d:
            wd = Path(d)
            for n, b in self.FICHEIROS.items():
                (wd / n).write_bytes(b)
            def snap(p):
                return secret_locations_snapshot(Task(request=p, working_directory=d), wd)
            self.assertEqual(snap(self.PEDIDO), ["config.py:2", "main.py:2"])
            # criar/alterar com a palavra «password» não é auditoria
            self.assertEqual(snap("Cria login.py que pede a password ao utilizador."), [])
            # auditoria sem entregável: nada a comparar
            self.assertEqual(snap("Verifica se há credenciais expostas nesta pasta."), [])


if __name__ == "__main__":
    unittest.main()
