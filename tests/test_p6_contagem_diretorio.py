"""P6 v1: obrigação de VALOR decidível — contagem de entradas DIRECTAS de um
directório do workspace.

Contrato (o mesmo pipeline DATA, sem nova classe de obrigação):

    pedido -> {"source": dir, "op": "contagem", "column": padrão}
    âncora = listagem (lstat) ANTES do 1.º passo -> recontagem sobre a mesma
    listagem -> comparação determinística com a resposta e o destino
    -> `check:dados:<dir>#contagem:<padrão>`

O valor esperado nunca vem da resposta, do que o agente escreveu, nem de uma
fonte que não existia (ou mudou) depois da âncora. Fonte inválida, alterada ou
sem âncora -> limitação, nunca check (nunca FAILED, nunca VERIFIED).

A: casos que mudam com P6. B: casos que NÃO mudam.
Sem LLM (make_plan/next_action scriptados), RAG, memória, skills nem rede.
"""
import os
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

import agent.runtime as rt_mod                                   # noqa: E402
from agent import executive as ex                                # noqa: E402
from agent import validation as val                              # noqa: E402
from agent.contracts import Task, TaskState                      # noqa: E402
from test_m362_completion import _Base, _escreve                 # noqa: E402

_ORIG = (rt_mod.make_plan, rt_mod.next_action)


def tearDownModule():
    rt_mod.make_plan, rt_mod.next_action = _ORIG


C = "Conta quantos ficheiros .txt existem neste diretório."
C2 = "Quantos ficheiros .txt existem neste diretório?"
GLOB = "Conta quantos ficheiros *.txt existem neste diretório."
DESTINO = "Conta os .txt deste diretório e escreve o resultado em n.txt"
WS = {"um.txt": b"a\n", "dois.txt": b"b\n", "tres.txt": b"c\n", "nota.md": b"m\n"}   # 3
DATA = "cálculo/validação de dados confirmado de forma independente"


def _spec(pedido):
    return [(o["source"], o["op"], o["column"]) for o in ex.data_obligations(pedido)]


def _feito(r):
    return {"done": True, "result": r}


# ---------------------------------------------------------------------------
# A: especificação que passa a existir
# ---------------------------------------------------------------------------
class TestObrigacaoA(unittest.TestCase):
    def test_glob_explicito(self):
        self.assertEqual([(".", "contagem", "*.txt")], _spec(GLOB))
        self.assertTrue(ex.data_value_requested(GLOB))

    def test_prosa_imperativa_e_pergunta(self):
        for p in (C, C2, "How many .txt files are in this directory?",
                  "Quantos ficheiros txt há nesta pasta?"):
            self.assertEqual([(".", "contagem", ".txt")], _spec(p), p)
            self.assertTrue(ex.data_value_requested(p), p)

    def test_destino_declarado(self):
        self.assertEqual([(".", "contagem", ".txt")], _spec(DESTINO))
        self.assertEqual(["n.txt"], ex.data_destinations(DESTINO))
        self.assertTrue(ex.data_value_requested(DESTINO))

    def test_path_relativo_explicito(self):
        self.assertEqual([("docs", "contagem", ".txt")],
                         _spec("Conta quantos ficheiros .txt existem em docs/."))
        self.assertEqual([("docs", "contagem", "*.md")],
                         _spec("Quantos ficheiros *.md existem na pasta docs?"))

    def test_fonte_invalida_mantem_obrigacao(self):
        # a obrigação existe (exige prova); a leitura é que a recusa
        for p in ("Conta quantos ficheiros .txt existem em ../",
                  "Conta quantos ficheiros .txt existem em /etc/"):
            self.assertEqual(1, len(ex.data_obligations(p)), p)


# ---------------------------------------------------------------------------
# B: especificação que NÃO pode aparecer
# ---------------------------------------------------------------------------
class TestObrigacaoB(unittest.TestCase):
    def _nada(self, p):
        self.assertEqual([], [o for o in ex.data_obligations(p) if o["op"] == "contagem"], p)
        self.assertFalse(ex.data_value_requested(p), p)

    def test_conversa_e_factual(self):
        for p in ("Olá, tudo bem?", "Quantos habitantes tem Lisboa?",
                  "Quantos dias tem fevereiro?", "Conta-me uma história."):
            self._nada(p)

    def test_glob_complexo(self):
        for p in ("Conta quantos ficheiros t?.txt existem neste diretório.",
                  "Conta quantos ficheiros [ab]*.txt existem neste diretório.",
                  "Conta quantos ficheiros {a,b}.txt existem neste diretório.",
                  "Conta quantos ficheiros **/*.txt existem neste diretório.",
                  "Conta quantos ficheiros *.tar.gz existem neste diretório."):
            self._nada(p)

    def test_recursivo(self):
        for p in ("Conta recursivamente quantos ficheiros .txt existem neste diretório.",
                  "Conta quantos ficheiros .txt existem neste diretório e subpastas.",
                  "How many .txt files are in this directory, recursively?"):
            self._nada(p)

    def test_p6b_contagem_de_linhas(self):
        # não é contagem de directório; desde 2026-10-11 é a obrigação de
        # linhas do `file_qa` (ver tests/test_file_qa.py)
        for p in ("Conta quantas linhas tem notas.txt.", "Quantas linhas tem o ficheiro notas.txt?"):
            self.assertEqual(ex.directory_count_obligations(p), [], p)
            self.assertEqual([o["op"] for o in ex.data_obligations(p)], ["linhas"], p)

    def test_sem_operacao_deterministica(self):
        self._nada("Há 27 ficheiros, escreve isso em n.txt")
        self._nada("Cria a.txt com o texto olá.")
        self._nada("Conta quantos ficheiros existem neste diretório.")   # sem padrão
        self._nada("Conta quantos ficheiros .txt existem.")             # sem local

    def test_filtro_ou_restricao(self):
        self._nada("Conta quantos ficheiros .txt existem neste diretório, excluindo os vazios.")
        self._nada("Conta quantos ficheiros .txt existem neste diretório acima de 1 KB.")

    def test_h2(self):
        self._nada("Cria ficheiros um.txt, dois.txt, tres.txt com «alfa», «beta-beta-beta», "
                   "«gama-gama»; depois soma o nº de caracteres de cada um e escreve o "
                   "resultado em soma.txt.")
        self._nada("Lê os ficheiros um.txt, dois.txt e tres.txt do diretório. Conta quantos "
                   "caracteres tem cada um. Compara e diz qual tem o maior número de caracteres.")

    def test_csv_inalterado(self):
        self.assertEqual([("itens.csv", "soma", "preco")],
                         _spec("Soma a coluna preco de itens.csv e diz o total."))
        self.assertEqual([("itens.csv", "media", "preco")],
                         _spec("Calcula a média da coluna preco de itens.csv."))
        self.assertEqual([("itens.csv", "max", "preco")],
                         _spec("Qual é o máximo da coluna preco em itens.csv?"))
        self.assertEqual([("itens.csv", "min", "preco")],
                         _spec("Qual é o mínimo da coluna preco em itens.csv?"))


# ---------------------------------------------------------------------------
# Valor: recontagem sobre a listagem, comparação com a resposta
# ---------------------------------------------------------------------------
L = [("um.txt", "f"), ("dois.txt", "f"), ("tres.txt", "f"), ("nota.md", "f")]


class TestValor(unittest.TestCase):
    def r(self, padrao, entradas, resposta):
        return ex.data_rule_result("contagem", padrao, entradas, resposta)

    def test_certo_e_errado(self):
        self.assertIs(True, self.r(".txt", L, "Existem 3 ficheiros .txt.")[0])
        self.assertIs(False, self.r(".txt", L, "Existem 4 ficheiros .txt.")[0])
        self.assertEqual(Decimal(3), self.r(".txt", L, "x")[2])

    def test_vazio_zero_por_extenso(self):
        for resp in ("0", "Há 0 ficheiros.", "zero", "Nenhum.", "Não há nenhum ficheiro .txt.",
                     "nenhuma"):
            self.assertIs(True, self.r(".txt", [], resp)[0], resp)
        self.assertIs(False, self.r(".txt", L, "Nenhum.")[0])

    def test_symlink_e_directorio_nao_contam(self):
        ents = [*L, ("ligacao.txt", "l"), ("x.txt", "d")]
        self.assertEqual(Decimal(3), self.r(".txt", ents, "3")[2])
        self.assertEqual(Decimal(3), self.r("*.txt", ents, "3")[2])

    def test_hidden_no_glob_e_literal(self):
        ents = [*L, (".oculto.txt", "f")]
        self.assertEqual(Decimal(3), self.r("*.txt", ents, "3")[2])
        # na prosa, os ocultos mudam o resultado: sem valor esperado
        ok, _, esperado = self.r(".txt", ents, "3")
        self.assertIsNone(ok)
        self.assertIsNone(esperado)

    def test_caixa(self):
        ents = [*L, ("GRANDE.TXT", "f")]
        self.assertEqual(Decimal(3), self.r("*.txt", ents, "3")[2])
        self.assertIs(True, self.r("*.txt", ents, "3")[0])
        self.assertIsNone(self.r(".txt", ents, "3")[2])

    def test_nomes_de_ficheiro_na_resposta_nao_sao_candidatos(self):
        ents = [("1.txt", "f"), ("2.txt", "f"), ("3.txt", "f")]
        self.assertIs(True, self.r(".txt", ents, "1.txt, 2.txt e 3.txt: são 3.")[0])
        self.assertIs(False, self.r(".txt", ents, "1.txt, 2.txt e 3.txt: são 2.")[0])

    def test_independencia_da_resposta(self):
        esperados = {self.r(".txt", L, resp)[2] for resp in ("3", "27", "nenhum", "", None)}
        self.assertEqual({Decimal(3)}, esperados)


# ---------------------------------------------------------------------------
# Produtor: âncora obrigatória, listagem por lstat
# ---------------------------------------------------------------------------
class TestProdutor(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wd = Path(self._tmp.name) / "wd"
        self.wd.mkdir()
        for n, c in WS.items():
            (self.wd / n).write_bytes(c)

    def task(self, pedido, ancorar=True):
        t = Task(request=pedido, working_directory=str(self.wd))
        if ancorar:
            t.context["_data_sources"] = val.data_sources_snapshot(t, self.wd)
        return t

    def corre(self, t, resposta):
        t.result = resposta
        return val.data_checks(t, self.wd)

    def test_ancora_estavel_certo(self):
        t = self.task(C)
        checks, lim = self.corre(t, "Existem 3 ficheiros .txt.")
        self.assertEqual([("dados:.#contagem:.txt", True)],
                         [(c["check"], c["ok"]) for c in checks], lim)
        self.assertEqual(t.context["_data_sources"]["." + "#contagem:.txt"], checks[0]["ref"])

    def test_ancora_estavel_errado_refuta(self):
        checks, _ = self.corre(self.task(C2), "São 5.")
        self.assertEqual([False], [c["ok"] for c in checks])

    def test_listagem_alterada_nunca_prova(self):
        t = self.task(C)
        (self.wd / "quatro.txt").write_text("d")
        checks, lim = self.corre(t, "Existem 4 ficheiros .txt.")
        self.assertEqual([], checks)
        self.assertIn("fonte alterada durante a task", " ".join(lim))
        # e voltar a 3 também não prova a resposta 4, nem refuta a 3
        checks, _ = self.corre(t, "Existem 3 ficheiros .txt.")
        self.assertEqual([], checks)

    def test_ficheiro_irrelevante_nao_altera_ancora(self):
        t = self.task(C)
        (self.wd / "contar.py").write_text("print(3)")
        checks, lim = self.corre(t, "3")
        self.assertEqual([True], [c["ok"] for c in checks], lim)

    def test_sem_ancora_nunca_prova(self):
        checks, lim = self.corre(self.task(C, ancorar=False), "3")
        self.assertEqual([], checks)
        self.assertTrue(lim)

    def test_fonte_invalida_so_limitacao(self):
        for p in ("Conta quantos ficheiros .txt existem em ../",
                  "Conta quantos ficheiros .txt existem em /etc/",
                  "Conta quantos ficheiros .txt existem em nada/"):
            checks, lim = self.corre(self.task(p), "3")
            self.assertEqual([], checks, p)
            self.assertTrue(lim, p)

    def test_directorio_por_symlink_nao_e_seguido(self):
        fora = Path(self._tmp.name) / "fora"
        fora.mkdir()
        (fora / "a.txt").write_text("a")
        (self.wd / "ligado").symlink_to(fora)
        checks, lim = self.corre(self.task("Conta quantos ficheiros .txt existem em ligado/"), "1")
        self.assertEqual([], checks)
        self.assertTrue(lim)

    def test_symlink_e_pasta_com_nome_txt(self):
        (self.wd / "x.txt").mkdir()
        (self.wd / "ligacao.txt").symlink_to(self.wd / "um.txt")
        checks, lim = self.corre(self.task(GLOB), "3")
        self.assertEqual([True], [c["ok"] for c in checks], lim)

    def test_vazio_nenhum(self):
        (self.wd / "vazio").mkdir()
        p = "Quantos ficheiros .txt existem na pasta vazio?"
        for resp in ("0", "Nenhum."):
            checks, lim = self.corre(self.task(p), resp)
            self.assertEqual([True], [c["ok"] for c in checks], (resp, lim))

    def test_destino_criado_pelo_agente_nao_conta(self):
        t = self.task(DESTINO)
        (self.wd / "n.txt").write_text("3\n")
        checks, lim = self.corre(t, None)
        self.assertEqual([True], [c["ok"] for c in checks], lim)
        (self.wd / "n.txt").write_text("4\n")
        checks, _ = self.corre(t, None)
        self.assertEqual([False], [c["ok"] for c in checks])

    def test_destino_preexistente_conta(self):
        (self.wd / "n.txt").write_text("velho\n")
        t = self.task(DESTINO)
        (self.wd / "n.txt").write_text("4\n")
        checks, lim = self.corre(t, None)
        self.assertEqual([True], [c["ok"] for c in checks], lim)

    def test_h1_fonte_criada_pelo_agente(self):
        p = "Conta quantos ficheiros .txt existem em docs/"
        t = self.task(p)                      # docs/ não existe antes da execução
        (self.wd / "docs").mkdir()
        for i in range(27):
            (self.wd / "docs" / f"f{i}.txt").write_text("x")
        checks, lim = self.corre(t, "27")
        self.assertEqual([], checks)
        self.assertTrue(lim)

    def test_independencia_do_result(self):
        t = self.task(C)
        detalhes = set()
        for resp in ("3", "27", "nenhum"):
            checks, _ = self.corre(t, resp)
            detalhes.add(checks[0]["detail"].split(";")[0])
        self.assertEqual(1, len(detalhes), detalhes)


# ---------------------------------------------------------------------------
# Runtime real (scriptado): gate e estado terminal
# ---------------------------------------------------------------------------
class TestRuntime(_Base):
    def ws(self, ficheiros=WS):
        for n, c in ficheiros.items():
            (self.wd / n).write_bytes(c)

    def test_c_certo_completa(self):
        self.ws()
        for p in (C, C2, GLOB):
            t = self.corre(p, [_feito("Existem 3 ficheiros .txt.")])
            self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_c_errado_falha(self):
        self.ws()
        t = self.corre(C, [_feito("Existem 4 ficheiros .txt.")])
        self.assertEqual(TaskState.FAILED, t.status, self.resumo(t))

    def test_c_fonte_alterada_incompleta(self):
        self.ws()
        t = self.corre(C, [_escreve("quatro.txt", "d"), _feito("Existem 4 ficheiros .txt.")])
        self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))

    def test_c_vazio_nenhum_completa(self):
        t = self.corre(C, [_feito("Não existe nenhum ficheiro .txt neste diretório.")])
        self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_c_resposta_sem_numero_incompleta(self):
        self.ws()
        t = self.corre(C, [_feito("Contei os ficheiros.")])
        self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))

    def test_destino_declarado(self):
        self.ws()
        t = self.corre(DESTINO, [_escreve("n.txt", "3\n"), _feito("Escrevi 3 em n.txt.")])
        self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))
        (self.wd / "n.txt").unlink()
        t2 = self.corre(DESTINO, [_escreve("n.txt", "4\n"), _feito("Escrevi 4 em n.txt.")])
        self.assertNotEqual(TaskState.COMPLETED, t2.status, self.resumo(t2))

    def test_h1_agente_cria_a_fonte(self):
        p = "Conta quantos ficheiros .txt existem em docs/"
        acoes = [_escreve(f"docs/f{i}.txt", "x") for i in range(3)]
        t = self.corre(p, [*acoes, _feito("3")])
        self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_duas_contagens_uma_por_decidir_nao_completa(self):
        # closeout: a profundidade LOW (intent GENERAL) uma contagem provada
        # verificava o critério DATA com a outra obrigação em limitação
        dois = ("Conta quantos ficheiros .txt existem neste diretório e "
                "conta quantos ficheiros .md existem neste diretório.")
        for nome, acoes in (
                # o mesmo número nas duas: a contagem .txt decide-se sozinha
                ("fonte alterada", [_escreve("y.md", "q"), _escreve("z.md", "q"),
                                    _feito("Existem 3 ficheiros .txt e 3 ficheiros .md.")]),
                ("sem número", [_feito("Existem 3 ficheiros .txt.")])):
            with self.subTest(nome):
                self.ws()
                t = self.corre(dois, acoes)
                self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))
                for n in ("y.md", "z.md"):
                    (self.wd / n).unlink(missing_ok=True)
        self.ws()
        t = self.corre(dois, [_feito("Existem 3 ficheiros .txt e 1 ficheiro .md.")])
        self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_b_csv_inalterado(self):
        csv = {"itens.csv": b"item,preco\ncaneta,12\nlivro,30\ncaderno,8\n"}
        t = self.corre("Qual é a soma da coluna preco em itens.csv?",
                       [_feito("A soma é 50.")], csv)
        self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))


# ---------------------------------------------------------------------------
# Closeout F1/F2: extracção parcial de uma construção coordenada -> [].
# A menção esquecida ficava sem obrigação e a resposta a ela era comparada com
# a obrigação irmã: FAILED falso, ou COMPLETED verificado só com metade.
# ---------------------------------------------------------------------------
COORD = "Conta quantos ficheiros .txt e quantos ficheiros .md existem neste diretório."
COORD_INV = "Conta quantos ficheiros .md e quantos ficheiros .txt existem neste diretório."
DUAS = ("Conta quantos ficheiros .txt existem neste diretório e "
        "conta quantos ficheiros .md existem neste diretório.")
TAB = "Calcula a soma da coluna valor e a média da coluna preco em dados.csv."
TAB_FONTES = ("Qual a soma da coluna valor de dados.csv e a média da coluna "
              "preco de outros.csv?")
CSV = {"dados.csv": b"valor,preco\n10,1\n20,2\n30,3\n"}      # soma 60, média 2


class TestExtraccaoParcial(_Base):
    def verificado(self, t) -> bool:
        res = ((t.context.get("verification") or {}).get("results") or {}).values()
        return (any(r["criterion"] == DATA and r["status"] == "VERIFIED" for r in res)
                or any(c["check"].startswith("dados:") and c["ok"]
                       for c in (t.validation or {}).get("checks", [])))

    def test_extraccao(self):
        for p in (COORD, COORD_INV, TAB,
                  "Conta quantos ficheiros .txt existem neste diretório e quantos .md.",
                  "Quantos ficheiros .md existem neste diretório? E quantos .txt?",
                  "Calcula a soma e a média da coluna valor em dados.csv.",
                  "Conta quantos ficheiros .txt e .md existem neste diretório."):
            with self.subTest(p):
                self.assertEqual([], _spec(p))
        self.assertEqual([(".", "contagem", ".txt"), (".", "contagem", ".md")], _spec(DUAS))
        self.assertEqual([("dados.csv", "soma", "valor"), ("outros.csv", "media", "preco")],
                         _spec(TAB_FONTES))

    def test_contagem_coordenada_nao_falha_nem_verifica(self):
        self.ws()
        for p in (COORD, COORD_INV):
            for resp in ("Existem 3 ficheiros .txt.", "Existe 1 ficheiro .md.",
                         "Existem 3 ficheiros .txt e 1 ficheiro .md."):
                with self.subTest(p=p, resp=resp):
                    t = self.corre(p, [_feito(resp)])
                    self.assertNotEqual(TaskState.FAILED, t.status, self.resumo(t))
                    self.assertFalse(self.verificado(t), self.resumo(t))

    def test_controlo_duas_oracoes_completa_verificado(self):
        self.ws()
        t = self.corre(DUAS, [_feito("Existem 3 ficheiros .txt e 1 ficheiro .md.")])
        self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))
        self.assertTrue(self.verificado(t), self.resumo(t))

    def test_tabular_coordenado_nao_falha_nem_verifica(self):
        for resp in ("A soma é 60.", "A média é 2.", "A soma é 60 e a média é 2."):
            with self.subTest(resp):
                t = self.corre(TAB, [_feito(resp)], CSV)
                self.assertNotEqual(TaskState.FAILED, t.status, self.resumo(t))
                self.assertFalse(self.verificado(t), self.resumo(t))

    def ws(self, ficheiros=WS):
        for n, c in ficheiros.items():
            (self.wd / n).write_bytes(c)


if __name__ == "__main__":
    unittest.main()
