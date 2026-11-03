"""M36.2 DATA: primeiro produtor real de `check:dados:*`.

Regressões escritas ANTES do patch. Contrato:

    pedido -> especificação DATA (fonte, operação, coluna) -> leitura
    determinística da fonte -> cálculo determinístico -> comparação
    determinística com a resposta -> `check:dados:<fonte>#<op>:<coluna>`

A especificação vem do PEDIDO, nunca da resposta nem de uma query do agente.
Veredicto tri-estado: True prova, False refuta, None não decide (limitação,
nunca check). Uma fonte é UMA raiz, por mais regras que se lhe apliquem: não
se duplica uma fonte para satisfazer HIGH. A profundidade DATA (STRICT) não é
alterada aqui; os testes de runtime registam o que ela produz com uma raiz.

Sem LLM (make_plan/next_action scriptados), RAG, memória, skills nem rede.
"""
import os
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

import agent.runtime as rt_mod                                   # noqa: E402
from agent import executive as ex                                # noqa: E402
from agent import validation as val                              # noqa: E402
from agent import verification as verif                          # noqa: E402
from agent.config import AgentConfig                             # noqa: E402
from agent.contracts import Task, TaskState                      # noqa: E402
from agent.routing import route                                  # noqa: E402
from agent.runtime import AgentRuntime                           # noqa: E402
from tests.validation_fixtures import current_validation          # noqa: E402

_ORIG = (rt_mod.make_plan, rt_mod.next_action)


def tearDownModule():
    rt_mod.make_plan, rt_mod.next_action = _ORIG


DATA = "cálculo/validação de dados confirmado de forma independente"
SOMA = "Soma a coluna preco de itens.csv e diz o total."
CSV = {"itens.csv": b"item,preco\ncaneta,12\nlivro,30\ncaderno,8\n"}      # soma 50, max 30
OUTROS = {"outros.csv": b"item,preco\nlapis,5\nborracha,15\n"}            # soma 20


def _fim(resposta: str) -> dict:
    return {"done": True, "result": resposta}


def _ev(origin: str, ok, method: str = "DETERMINISTIC") -> dict:
    return verif.Evidence(method=method, origin=origin,
                          independence=verif.independence_class(method, origin=origin),
                          ok=ok, detail="sintética", observed_at=time.time(),
                          verifier="teste").to_dict()


def _vc(ev: list) -> dict:
    task = Task(request="x", working_directory="/nonexistent")
    return verif.verify_criterion(task, DATA, current_validation(task, ev), depth="HIGH")


def _dados(check_ok=True, alvo="itens.csv#soma:preco") -> dict:
    return verif.evidence_from_check({"check": f"dados:{alvo}", "level": "content",
                                      "ok": check_ok, "ref": "abc"})


# ---------------------------------------------------------------------------
# Especificação: vem do pedido
# ---------------------------------------------------------------------------
class TestEspecificacao(unittest.TestCase):
    def _spec(self, pedido):
        return [(o["source"], o["op"], o["column"]) for o in ex.data_obligations(pedido)]

    def test_soma_de_coluna(self):
        self.assertEqual([("itens.csv", "soma", "preco")], self._spec(SOMA))

    def test_k_maior_preco(self):
        self.assertEqual([("vendas.csv", "max", "preço")],
                         self._spec("qual o maior preço em vendas.csv"))

    def test_k_somatorio(self):
        self.assertEqual([("vendas.csv", "soma", "preços")],
                         self._spec("somatório dos preços em vendas.csv"))

    def test_k_ingles(self):
        self.assertEqual([("sales.csv", "soma", "price")],
                         self._spec("sum of price column in sales.csv"))

    def test_k_pede_valor_sem_depender_do_lexico_antigo(self):
        for p in ("qual o maior preço em vendas.csv", "somatório dos preços em vendas.csv",
                  "sum of price column in sales.csv"):
            self.assertEqual("DATA", route(p).intent, p)
            self.assertTrue(ex.data_value_requested(p), p)

    def test_j_sem_valor_nao_ha_obrigacao(self):
        for p in ("lê os dados de itens.csv",
                  "Converte itens.csv para JSON e escreve o resultado em itens.json."):
            self.assertEqual([], ex.data_obligations(p), p)
            self.assertFalse(ex.data_value_requested(p), p)

    def test_d_operacao_nao_extraivel(self):
        for p in ("Calcula a média ponderada de preco em itens.csv.",
                  "Soma a coluna preco de itens.csv para a categoria livro.",
                  "Soma a coluna preco de itens.csv. Considera só os livros."):
            self.assertEqual([], ex.data_obligations(p), p)
            self.assertTrue(ex.data_value_requested(p), p)

    def test_entregavel_nao_e_fonte(self):
        self.assertEqual([], ex.data_obligations("escreve a soma de preco em resultado.csv"))


class TestFonteDesacoplada(unittest.TestCase):
    """Forma solta: op+coluna limpas, fonte nomeada noutro ponto do pedido.
    Só resolve com candidato único; nunca sobre a tabela errada."""
    def _spec(self, pedido):
        return [(o["source"], o["op"], o["column"]) for o in ex.data_obligations(pedido)]

    def test_fonte_antes_da_operacao(self):
        self.assertEqual(
            [("dados.csv", "soma", "valor")],
            self._spec("Le dados.csv e escreve em total.txt a soma da coluna valor."))

    def test_paraphrase_a_partir_de(self):
        self.assertEqual(
            [("vendas.csv", "soma", "preco")],
            self._spec("A partir de vendas.csv, calcula a soma da coluna preco."))

    def test_paraphrase_media_e_max(self):
        self.assertEqual([("folha.tsv", "media", "nota")],
                         self._spec("Le folha.tsv e grava em r.txt a media da coluna nota."))
        self.assertEqual([("stock.csv", "max", "qtd")],
                         self._spec("Usando stock.csv escreve em m.txt o maximo da coluna qtd."))

    def test_abstem_com_duas_fontes(self):
        self.assertEqual([], self._spec("Soma a coluna valor. Usa a.csv ou b.csv."))

    def test_abstem_coluna_posicional(self):
        self.assertEqual([], self._spec("Soma a segunda coluna. A fonte e dados.csv."))

    def test_sem_op_nao_extrai(self):
        self.assertEqual([], self._spec("Le dados.csv e escreve um resumo em resumo.txt."))
        self.assertEqual([], self._spec("Copia dados.csv para backup.csv."))

    def test_forma_contigua_continua_a_ganhar(self):
        # a forma estreita não regride: fonte contígua dá o mesmo resultado
        self.assertEqual([("itens.csv", "soma", "preco")],
                         self._spec("Soma a coluna preco de itens.csv."))

    def test_filtro_anula_a_forma_solta(self):
        self.assertEqual(
            [], self._spec("Le dados.csv e escreve a soma da coluna valor onde tipo=A."))


# ---------------------------------------------------------------------------
# Cálculo + comparação: tri-estado, sem comparação textual ingénua
# ---------------------------------------------------------------------------
class TestRegraDeValor(unittest.TestCase):
    FONTE = "item,preco\ncaneta,12\nlivro,30\ncaderno,8\n"

    def _r(self, resposta, op="soma", col="preco", fonte=None, ignorar=()):
        ok, _detalhe, _esperado = ex.data_rule_result(op, col, fonte or self.FONTE,
                                                      resposta, ignorar=ignorar)
        return ok

    def test_certo_errado_ausente(self):
        self.assertIs(True, self._r("O total é 50."))
        self.assertIs(False, self._r("O total é 75."))
        self.assertIsNone(self._r("Não consegui calcular."))

    def test_ambiguo_nunca_passa(self):
        self.assertIsNone(self._r("60 ou 50"))
        self.assertIsNone(self._r("50 ou 75"))

    def test_separadores(self):
        fonte = "item,valor\na,1000.25\nb,234.25\n"                      # 1234.5
        self.assertIs(True, self._r("1.234,5", col="valor", fonte=fonte))
        self.assertIs(True, self._r("1,234.50", col="valor", fonte=fonte))
        self.assertIs(True, self._r("1234,5", col="valor", fonte=fonte))
        self.assertIsNone(self._r("1.234", col="valor", fonte="item,valor\na,1234\n"))

    def test_percentagem_nao_decide(self):
        self.assertIsNone(self._r("50%"))

    def test_arredondamento_explicito(self):
        fonte = "i,x\na,10\nb,20\nc,20\n"                                 # média 16.666...
        self.assertIs(True, self._r("16,67", op="media", col="x", fonte=fonte))
        self.assertIs(True, self._r("16.7", op="media", col="x", fonte=fonte))
        self.assertIsNone(self._r("16.6", op="media", col="x", fonte=fonte))   # truncado?
        self.assertIs(False, self._r("18", op="media", col="x", fonte=fonte))

    def test_numeros_colados_a_nomes_nao_contam(self):
        self.assertIs(True, self._r("Em vendas2024 o total é 50."))

    def test_numeros_do_pedido_sao_ignorados(self):
        self.assertIsNone(self._r("Das 3 linhas, o total é 50."))
        self.assertIs(True, self._r("Das 3 linhas, o total é 50.", ignorar=("3",)))

    def test_coluna_com_acento_e_plural(self):
        self.assertIs(True, self._r("30", op="max", col="preços"))
        self.assertIs(True, self._r("30", op="max", col="preço"))

    def test_fonte_nao_decidivel(self):
        self.assertIsNone(self._r("50", col="inexistente"))
        self.assertIsNone(self._r("50", fonte="item,preco\na,12\nb,\n"))
        self.assertIsNone(self._r("50", fonte="item,preco\na,12\nb,abc\n"))


# ---------------------------------------------------------------------------
# Admissibilidade: uma fonte, uma raiz
# ---------------------------------------------------------------------------
class TestRaizes(unittest.TestCase):
    def test_e_duas_regras_mesma_fonte_uma_raiz(self):
        r = _vc([_dados(True, "itens.csv#soma:preco"), _dados(True, "itens.csv#max:preco")])
        self.assertEqual(1, r["independent_paths"])

    def test_f_duas_fontes_duas_raizes(self):
        r = _vc([_dados(True, "itens.csv#soma:preco"), _dados(True, "outros.csv#soma:preco")])
        self.assertEqual(2, r["independent_paths"])

    def test_g_claim_answer_nao_acrescenta(self):
        r = _vc([_dados(True), _ev("claim:answer:c1", True, "CROSS_SOURCE")])
        self.assertEqual(1, r["independent_paths"])

    def test_h_claim_tool_nao_acrescenta(self):
        r = _vc([_dados(True), _ev("claim:tool:run", True),
                 _ev("claim:tool:data_query", True)])
        self.assertEqual(1, r["independent_paths"])

    def test_i_pytest_py_compile_nao_provam_o_valor(self):
        r = _vc([_dados(True), _ev("check:pytest", True), _ev("check:py_compile", True)])
        self.assertEqual(1, r["independent_paths"])
        r = _vc([_ev("check:pytest", True), _ev("check:py_compile", True)])
        self.assertEqual(0, r["independent_paths"])
        self.assertNotEqual("VERIFIED", r["status"])

    def test_validacao_reembrulhada_e_a_mesma_raiz(self):
        r = _vc([_dados(True), _ev("claim:validation:dados:itens.csv#soma:preco", True)])
        self.assertEqual(1, r["independent_paths"])


# ---------------------------------------------------------------------------
# Autoridade: o pedido, não o critério persistido
# ---------------------------------------------------------------------------
class TestAutoridade(unittest.TestCase):
    def test_l_apagar_criterio_persistido_nao_apaga_obrigacao(self):
        for pedido in (SOMA, "qual o maior preço em vendas.csv",
                       "Calcula a média ponderada de preco em itens.csv."):
            t = Task(request=pedido, working_directory="/nonexistent")
            t.context["executive"] = {"success_criteria": [], "declared_criteria": []}
            self.assertIn(DATA, verif.required_criteria(t), pedido)

    def test_j_sem_valor_sem_obrigacao(self):
        t = Task(request="lê os dados de itens.csv", working_directory="/nonexistent")
        t.context["executive"] = {"success_criteria": [DATA], "declared_criteria": []}
        self.assertNotIn(DATA, verif.required_criteria(t))

    def test_rota_forcada_conta(self):
        t = Task(request="soma a coluna x de a.csv", working_directory="/nonexistent")
        t.context["forced_cap"] = "CODING"
        t.context["executive"] = {"success_criteria": [], "declared_criteria": []}
        self.assertNotIn(DATA, verif.required_criteria(t))


# ---------------------------------------------------------------------------
# Produtor em validation.py
# ---------------------------------------------------------------------------
class TestProdutor(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wd = Path(self._tmp.name)

    def _corre(self, pedido, resposta, ficheiros):
        for n, c in ficheiros.items():
            (self.wd / n).write_bytes(c)
        t = Task(request=pedido, working_directory=str(self.wd))
        t.result = resposta
        return val.data_checks(t, self.wd)

    def test_a_check_com_sha_da_fonte(self):
        checks, lim = self._corre(SOMA, "O total é 50.", CSV)
        self.assertEqual(1, len(checks), lim)
        c = checks[0]
        self.assertEqual("dados:itens.csv#soma:preco", c["check"])
        self.assertEqual("content", c["level"])
        self.assertIs(True, c["ok"])
        import hashlib
        self.assertEqual(hashlib.sha256(CSV["itens.csv"]).hexdigest()[:16], c["ref"])

    def test_b_resposta_errada_refuta(self):
        checks, _ = self._corre(SOMA, "O total é 75.", CSV)
        self.assertEqual([False], [c["ok"] for c in checks])

    def test_c_fonte_ausente_ou_ilegivel_so_limitacao(self):
        checks, lim = self._corre(SOMA, "O total é 50.", {})
        self.assertEqual([], checks)
        self.assertTrue(lim)
        checks, lim = self._corre(SOMA, "O total é 50.", {"itens.csv": b"\xff\xfe\x00\x81"})
        self.assertEqual([], checks)
        self.assertTrue(lim)

    def test_d_sem_especificacao_so_limitacao(self):
        checks, lim = self._corre("Calcula a média ponderada de preco em itens.csv.",
                                  "16", CSV)
        self.assertEqual([], checks)
        self.assertTrue(any("especifica" in l for l in lim), lim)

    def test_j_sem_valor_nada(self):
        self.assertEqual(([], []), self._corre("lê os dados de itens.csv", "ok", CSV))

    def test_e_duas_regras_mesma_fonte(self):
        pedido = ("Calcula a soma da coluna preco de itens.csv e o máximo da coluna "
                  "preco de itens.csv.")
        checks, lim = self._corre(pedido, "Soma 50, máximo 30.", CSV)
        self.assertEqual([True, True], [c["ok"] for c in checks], lim)
        raizes = {verif._origin_root(verif.evidence_from_check(c)["origin"]) for c in checks}
        self.assertEqual(1, len(raizes))

    def test_f_duas_fontes(self):
        pedido = "Soma a coluna preco de itens.csv e soma a coluna preco de outros.csv."
        checks, lim = self._corre(pedido, "50 e 20", {**CSV, **OUTROS})
        self.assertEqual([True, True], [c["ok"] for c in checks], lim)
        raizes = {verif._origin_root(verif.evidence_from_check(c)["origin"]) for c in checks}
        self.assertEqual(2, len(raizes))


# ---------------------------------------------------------------------------
# Runtime real: o que a profundidade actual faz com UMA raiz
# ---------------------------------------------------------------------------
class TestRuntime(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wd = Path(self._tmp.name) / "wd"
        self.wd.mkdir()

    def corre(self, pedido, actions, ficheiros=None) -> Task:
        for nome, conteudo in (ficheiros or {}).items():
            (self.wd / nome).write_bytes(conteudo)
        cfg = AgentConfig(state_root=Path(self._tmp.name) / "state")
        cfg.mcp_enabled = False
        cfg.rag_enabled = False
        cfg = cfg.ensure()
        seq = list(actions)
        rt_mod.make_plan = lambda llm, request, context: ["passo"]
        rt_mod.next_action = lambda *a, **k: seq.pop(0) if seq else _fim("fim")
        runtime = AgentRuntime(cfg, lambda step, decision: True)
        runtime.progress = lambda *a, **k: None
        return runtime.run(Task(request=pedido, working_directory=str(self.wd)))

    def data(self, t) -> dict:
        for r in (t.context.get("verification") or {}).get("results", {}).values():
            if r["criterion"] == DATA:
                return r
        self.fail(f"sem resultado DATA: status={t.status.value}")

    def dados(self, t):
        return [c for c in (t.validation or {}).get("checks", [])
                if c["check"].startswith("dados:")]

    def test_a_certo_uma_raiz_nunca_falha(self):
        t = self.corre(SOMA, [_fim("O total é 50.")], CSV)
        self.assertEqual([True], [c["ok"] for c in self.dados(t)])
        r = self.data(t)
        self.assertEqual(1, r["independent_paths"])
        self.assertIn(r["status"], ("VERIFIED", "PARTIAL"))
        self.assertIn(t.status, (TaskState.COMPLETED, TaskState.INCOMPLETE))

    def test_b_errado_refutado_nunca_concluido(self):
        t = self.corre(SOMA, [_fim("O total é 75.")], CSV)
        self.assertEqual([False], [c["ok"] for c in self.dados(t)])
        self.assertEqual("FAILED", self.data(t)["status"])
        self.assertNotEqual(TaskState.COMPLETED, t.status)

    def test_c_fonte_ausente_incompleta(self):
        t = self.corre("Soma a coluna preco de nada.csv e diz o total.",
                       [_fim("O total é 50.")])
        self.assertEqual([], self.dados(t))
        self.assertEqual(TaskState.INCOMPLETE, t.status)

    def test_d_sem_operacao_incompleta(self):
        t = self.corre("Calcula a média ponderada de preco em itens.csv.",
                       [_fim("16")], CSV)
        self.assertEqual([], self.dados(t))
        self.assertEqual(TaskState.INCOMPLETE, t.status)


if __name__ == "__main__":
    unittest.main()
