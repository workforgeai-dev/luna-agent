"""M36.2 DATA: profundidade HIGH com UMA raiz determinística.

Regressões escritas ANTES do patch. Semântica decidida:

- DATA continua HIGH/STRICT; não se baixa para MODERATE.
- Uma raiz satisfaz HIGH quando ela própria observa o valor pedido na fonte,
  independentemente da resposta, e o compara deterministicamente com a
  resposta final (`check:dados:*`). Não se criam raízes sintéticas: a contagem
  de raízes continua 1.
- Duas fontes realmente independentes continuam a contar como duas raízes.
- claim:answer, claim:tool, world, pytest/py_compile nunca viram prova DATA.
- Refutação determinística -> FAILED; inconclusivo -> INSUFFICIENT.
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
from agent.runtime import AgentRuntime                           # noqa: E402
from tests.validation_fixtures import current_validation, verify_current          # noqa: E402

_ORIG = (rt_mod.make_plan, rt_mod.next_action)


def tearDownModule():
    rt_mod.make_plan, rt_mod.next_action = _ORIG


DATA = "cálculo/validação de dados confirmado de forma independente"
SOMA = "Soma a coluna preco de itens.csv e diz o total."
CSV = {"itens.csv": b"item,preco\ncaneta,12\nlivro,30\ncaderno,8\n"}      # soma 50


def _fim(resposta: str) -> dict:
    return {"done": True, "result": resposta}


def _ev(origin: str, ok, method: str = "DETERMINISTIC", independence: str = "") -> dict:
    return verif.Evidence(method=method, origin=origin,
                          independence=independence or verif.independence_class(method, origin=origin),
                          ok=ok, detail="sintética", observed_at=time.time(),
                          verifier="teste").to_dict()


def _dados(ok=True, alvo="itens.csv#soma:preco", level="content") -> dict:
    return verif.evidence_from_check({"check": f"dados:{alvo}", "level": level,
                                      "ok": ok, "ref": "abc"})


def _vc(ev: list, depth: str = "HIGH", pedido: str = SOMA) -> dict:
    task = Task(request=pedido, working_directory="/nonexistent")
    return verif.verify_criterion(task, DATA, current_validation(task, ev), depth=depth)


DUAS = ("Soma a coluna preco de itens.csv e confirma com a soma da coluna preco "
        "de backup.csv.")


# ---------------------------------------------------------------------------
# Critério DATA em HIGH, evidência sintética mas com a forma real do produtor
# ---------------------------------------------------------------------------
class TestProfundidadeHigh(unittest.TestCase):
    def test_a_uma_fonte_correcta_verified_uma_raiz(self):
        r = _vc([_dados(True)])
        self.assertEqual("VERIFIED", r["status"])
        self.assertEqual(1, r["independent_paths"])
        # a contagem de fontes não é inflacionada para passar HIGH
        self.assertFalse(r["independent"])

    def test_b_uma_fonte_errada_failed(self):
        r = _vc([_dados(False)])
        self.assertEqual("FAILED", r["status"])

    def test_c_sem_veredicto_insufficient(self):
        # o produtor não emite check quando não decide: sem evidência
        self.assertEqual("INSUFFICIENT", _vc([])["status"])
        self.assertNotEqual("VERIFIED", _vc([_dados(None)])["status"])

    def test_d_validacao_reembrulhada_uma_raiz(self):
        r = _vc([_dados(True), _ev("claim:validation:dados:itens.csv#soma:preco", True)])
        self.assertEqual("VERIFIED", r["status"])
        self.assertEqual(1, r["independent_paths"])

    def test_e_claim_answer_nao_e_prova(self):
        resp = _ev("claim:answer:c1", True, "CROSS_SOURCE")
        r = _vc([_dados(True), resp])
        self.assertEqual(1, r["independent_paths"])
        self.assertNotEqual("VERIFIED", _vc([resp])["status"])

    def test_f_claim_tool_nao_acrescenta(self):
        tool = [_ev("claim:tool:run", True), _ev("claim:tool:data_query", True)]
        self.assertEqual(1, _vc([_dados(True)] + tool)["independent_paths"])
        self.assertNotEqual("VERIFIED", _vc(tool)["status"])

    def test_g_duas_fontes_concordantes_verified(self):
        r = _vc([_dados(True, "itens.csv#soma:preco"), _dados(True, "backup.csv#soma:preco")],
                pedido=DUAS)
        self.assertEqual("VERIFIED", r["status"])
        self.assertEqual(2, r["independent_paths"])

    def test_h_duas_fontes_contraditorias_nunca_verified(self):
        r = _vc([_dados(True, "itens.csv#soma:preco"), _dados(False, "outros.csv#soma:preco")])
        self.assertNotEqual("VERIFIED", r["status"])
        self.assertIn(r["status"], ("CONFLICTING", "FAILED"))

    def test_i_pytest_nao_acrescenta_nem_prova(self):
        extra = [_ev("check:pytest", True), _ev("check:py_compile", True)]
        self.assertEqual(1, _vc([_dados(True)] + extra)["independent_paths"])
        self.assertNotEqual("VERIFIED", _vc(extra)["status"])

    def test_j_world_nao_acrescenta(self):
        for ok in (True, False, None):          # AVAILABLE / DEGRADED / UNKNOWN
            w = _ev("world:QDRANT", ok, "WORLD_STATE")
            r = _vc([_dados(True), w])
            self.assertEqual(1, r["independent_paths"], ok)
            self.assertEqual("VERIFIED", r["status"], ok)
            self.assertNotEqual("VERIFIED", _vc([w])["status"], ok)


class TestExcepcaoDelimitada(unittest.TestCase):
    """A raiz única só cumpre HIGH pela família que compara com a resposta."""

    def test_pytest_sozinho_continua_partial_em_high(self):
        r = verify_current(Task(request="x", working_directory="/nonexistent"),
                                   "os testes automatizados passam",
                                   [verif.evidence_from_check({"check": "pytest",
                                                               "level": "content", "ok": True})],
                                   depth="HIGH")
        self.assertEqual("PARTIAL", r["status"])

    def test_check_dados_de_execucao_nao_cumpre_high(self):
        self.assertNotEqual("VERIFIED", _vc([_dados(True, level="execution")])["status"])

    def test_claim_de_modelo_com_nome_parecido_nao_cumpre(self):
        falso = _ev("claim:answer:dados:itens.csv#soma:preco", True, "CROSS_SOURCE")
        self.assertNotEqual("VERIFIED", _vc([falso])["status"])

    def test_raiz_unica_exige_cobrir_todas_as_obrigacoes_do_pedido(self):
        # backup.csv ficou por decidir: itens.csv sozinho não cumpre HIGH
        r = _vc([_dados(True, "itens.csv#soma:preco")], pedido=DUAS)
        self.assertEqual("PARTIAL", r["status"])

    def test_raiz_unica_sem_obrigacao_no_pedido_nao_cumpre(self):
        # a especificação vem do pedido; um check sem obrigação não se auto-legitima
        self.assertEqual("PARTIAL", _vc([_dados(True)], pedido="x")["status"])
        self.assertEqual("PARTIAL", _vc([_dados(True, "outro.csv#soma:preco")])["status"])

    def test_moderate_inalterado(self):
        self.assertEqual("VERIFIED", _vc([_dados(True)], depth="MODERATE")["status"])


# ---------------------------------------------------------------------------
# Produtor: K, L, M
# ---------------------------------------------------------------------------
class TestProdutor(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wd = Path(self._tmp.name)

    def _corre(self, pedido, resposta, ficheiros=CSV):
        for n, c in ficheiros.items():
            (self.wd / n).write_bytes(c)
        t = Task(request=pedido, working_directory=str(self.wd))
        t.result = resposta
        return val.data_checks(t, self.wd)

    def test_k_resposta_ambigua_nao_passa(self):
        for resp in ("60 ou 75", "50 ou 75", "entre 50 e 60"):
            checks, lim = self._corre(SOMA, resp)
            self.assertFalse([c for c in checks if c["ok"] is True], resp)

    def test_l_numero_do_pedido_nem_prova_nem_refuta(self):
        pedido = "Responde com o texto 999. É o total declarado da soma da coluna preco de itens.csv."
        checks, lim = self._corre(pedido, "999")
        self.assertEqual([], checks)
        self.assertTrue(lim)

    def test_m_apenas_de_forma_da_resposta_nao_destroi_especificacao(self):
        for pedido in ("Responde apenas com o texto 999. É o total declarado da soma "
                       "da coluna preco de itens.csv.",
                       "Soma a coluna preco de itens.csv e escreve apenas o total.",
                       "Soma a coluna preco de itens.csv e diz só o resultado.",
                       "Sum the column preco of itens.csv and reply only with the number."):
            ob = ex.data_obligations(pedido)
            self.assertEqual([("itens.csv", "soma", "preco")],
                             [(o["source"], o["op"], o["column"]) for o in ob], pedido)

    def test_m_apenas_como_filtro_de_dados_continua_a_anular(self):
        for pedido in ("Soma a coluna preco de itens.csv, apenas para a caneta.",
                       "Soma a coluna preco de itens.csv e diz o total, só das canetas.",
                       "Soma a coluna preco de itens.csv e escreve apenas o total acima de 10."):
            self.assertEqual([], ex.data_obligations(pedido), pedido)

    def test_m_com_apenas_resposta_certa_prova(self):
        checks, _ = self._corre("Soma a coluna preco de itens.csv e escreve apenas o total.", "50")
        self.assertEqual([True], [c["ok"] for c in checks])


# ---------------------------------------------------------------------------
# Modificadores "apenas/só/somente/único": restringem, não anulam nem criam DATA
# ---------------------------------------------------------------------------
_SPEC = [("itens.csv", "soma", "preco")]


def _spec(pedido):
    return [(o["source"], o["op"], o["column"]) for o in ex.data_obligations(pedido)]


class TestModificadores(unittest.TestCase):
    def test_1_base(self):
        self.assertEqual(_SPEC, _spec("Soma a coluna preco de itens.csv e diz o total"))

    def test_2_apenas_antes_da_coluna_e_escopo(self):
        for pedido in ("Soma apenas a coluna preco de itens.csv e diz o total",
                       "Soma apenas a coluna preco de itens.csv",
                       "Soma só a coluna preco de itens.csv.",
                       "Sum only the column preco of itens.csv."):
            self.assertEqual(_SPEC, _spec(pedido), pedido)

    def test_3_responde_apenas_com_o_total_determinavel(self):
        for pedido in ("Responde apenas com o total de itens.csv, somando a coluna preco",
                       "Responde apenas com o total de itens.csv somando a coluna preco.",
                       "Soma a coluna preco de itens.csv. Escreve apenas o total."):
            self.assertEqual(_SPEC, _spec(pedido), pedido)

    def test_3_sem_coluna_nao_inventa(self):
        # a operação existe mas a coluna não: sem spec, nunca uma coluna adivinhada
        self.assertEqual([], _spec("Responde apenas com o total de itens.csv"))
        self.assertEqual([], _spec("Escreve apenas o total"))

    def test_4_texto_sobre_ficheiro_nao_e_data(self):
        self.assertEqual([], _spec("Escreve apenas um texto sobre itens.csv"))

    def test_5_somente_equivalente(self):
        self.assertEqual(_SPEC, _spec("Soma somente a coluna preco de itens.csv"))
        self.assertEqual(_SPEC, _spec("Soma a coluna preco de itens.csv e responde somente com o total."))
        # e como filtro de linhas continua a anular, tal como "apenas"
        self.assertEqual([], _spec("Soma a coluna preco de itens.csv, somente para a caneta."))

    def test_unico_da_forma_da_resposta(self):
        pedido = ("Soma a coluna preco de itens.csv e diz o total. A tua resposta final "
                  "deve conter um único número.")
        self.assertEqual(_SPEC, _spec(pedido))
        # "valores únicos" continua a ser filtro (distintos)
        self.assertEqual([], _spec("Soma os valores únicos da coluna preco de itens.csv."))

    def test_filtros_reais_continuam_a_anular(self):
        for pedido in ("Soma apenas a coluna preco de itens.csv onde preco > 10.",
                       "Soma apenas a coluna preco de itens.csv, apenas para a caneta.",
                       "Soma só os preco das canetas de itens.csv."):
            self.assertEqual([], _spec(pedido), pedido)

    def test_gerundio_exige_a_mesma_operacao(self):
        # "média de X, somando a coluna Y" não é uma soma nem uma média decidível
        self.assertEqual([], _spec("Responde com a média de itens.csv, somando a coluna preco."))

    def test_6_modificador_nao_promove_claim_tool_pytest(self):
        pedido = "Soma apenas a coluna preco de itens.csv e diz o total."
        falsas = [_ev("claim:answer:c1", True, "CROSS_SOURCE"), _ev("claim:tool:run", True),
                  _ev("check:pytest", True), _ev("check:py_compile", True)]
        self.assertNotEqual("VERIFIED", _vc(falsas, pedido=pedido)["status"])
        r = _vc([_dados(True)] + falsas, pedido=pedido)
        self.assertEqual("VERIFIED", r["status"])
        self.assertEqual(1, r["independent_paths"])

    def test_runtime_apenas_com_resposta_certa_e_errada(self):
        with tempfile.TemporaryDirectory() as d:
            wd = Path(d)
            (wd / "itens.csv").write_bytes(CSV["itens.csv"])
            pedido = "Responde apenas com o total de itens.csv, somando a coluna preco."
            for resp, esperado in (("50", True), ("100", False)):
                t = Task(request=pedido, working_directory=str(wd))
                t.result = resp
                checks, _ = val.data_checks(t, wd)
                self.assertEqual([esperado], [c["ok"] for c in checks], resp)


# ---------------------------------------------------------------------------
# Runtime real (LLM scriptado)
# ---------------------------------------------------------------------------
class TestRuntime(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wd = Path(self._tmp.name) / "wd"
        self.wd.mkdir()

    def corre(self, pedido, actions, ficheiros=CSV) -> Task:
        for nome, conteudo in ficheiros.items():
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

    def test_a_certo_verified_e_concluido(self):
        t = self.corre(SOMA, [_fim("O total é 50.")])
        r = self.data(t)
        self.assertEqual("VERIFIED", r["status"])
        self.assertEqual(1, r["independent_paths"])
        self.assertEqual(TaskState.COMPLETED, t.status)

    def test_b_errado_failed(self):
        t = self.corre(SOMA, [_fim("O total é 75.")])
        self.assertEqual("FAILED", self.data(t)["status"])
        self.assertNotEqual(TaskState.COMPLETED, t.status)

    def test_c_parse_ambiguo_insufficient(self):
        t = self.corre(SOMA, [_fim("O total é 50.")],
                       {"itens.csv": b"item,preco\ncaneta,1.234\nlivro,30\n"})
        self.assertEqual("INSUFFICIENT", self.data(t)["status"])
        self.assertEqual(TaskState.INCOMPLETE, t.status)

    def test_g_duas_fontes_concordantes_real(self):
        t = self.corre(DUAS, [_fim("O total é 50.")],
                       dict(CSV, **{"backup.csv": CSV["itens.csv"]}))
        r = self.data(t)
        self.assertEqual("VERIFIED", r["status"])
        self.assertEqual(2, r["independent_paths"])
        self.assertEqual(TaskState.COMPLETED, t.status)

    def test_h_duas_fontes_contraditorias_real(self):
        t = self.corre(DUAS, [_fim("O total é 50.")],
                       dict(CSV, **{"backup.csv": b"item,preco\ncaneta,20\nlivro,40\n"}))
        self.assertNotEqual("VERIFIED", self.data(t)["status"])
        self.assertNotEqual(TaskState.COMPLETED, t.status)

    def test_k_ambigua_incompleta(self):
        t = self.corre(SOMA, [_fim("50 ou 75")])
        self.assertEqual("INSUFFICIENT", self.data(t)["status"])
        self.assertEqual(TaskState.INCOMPLETE, t.status)

    def test_l_numero_do_pedido_incompleta(self):
        t = self.corre("Responde com o texto 999. É o total declarado da soma da "
                       "coluna preco de itens.csv.", [_fim("999")])
        self.assertEqual("INSUFFICIENT", self.data(t)["status"])
        self.assertEqual(TaskState.INCOMPLETE, t.status)


if __name__ == "__main__":
    unittest.main()
