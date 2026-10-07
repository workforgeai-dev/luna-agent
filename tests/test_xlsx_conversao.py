"""B3 alargado a folhas de cálculo — «converte vendas.csv para vendas.xlsx».

Antes: `.xlsx` não era entregável e o par csv->xlsx não tinha régua; o §42
apanhava vendas.xlsx como derivado de vendas.csv e a task ficava INCOMPLETE
mesmo com a conversão exacta (bench opevo, caso doc_xlsx). Agora a folha é
lida (valores, sem fórmulas) e comparada com a fonte ancorada no snapshot:
igual completa, diferente refuta, ambígua fica sem veredicto (INCOMPLETE).

Runtime real (`AgentRuntime.run`), LLM scriptado, sem RAG/memória/rede.
"""
import io
import os
import sys
import unittest
from unittest import mock

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

try:
    import openpyxl
    _WHY = ""
except ImportError as e:  # degradação honesta: sem lib, só correm a régua e a limitação
    openpyxl = None
    _WHY = f"NOT AVAILABLE: {e}"

import agent.runtime as rt_mod                                  # noqa: E402
from agent.contracts import TaskState                            # noqa: E402
from agent.executive import content_obligations, content_rule_result  # noqa: E402
from agent.validation import _xlsx_texto                         # noqa: E402
from test_m362_completion import _Base                           # noqa: E402

_ORIG = (rt_mod.make_plan, rt_mod.next_action)


def tearDownModule():
    rt_mod.make_plan, rt_mod.next_action = _ORIG


CSV = b"data,produto,valor\n2026-01-05,cafe,150.50\n2026-01-06,cha,98\n"
PEDIDO = "converte vendas.csv para vendas.xlsx"
CAB = ["data", "produto", "valor"]


def _folha(header, rows):
    return {"thought": "x", "tool": "sheet_write",
            "args": {"path": "vendas.xlsx", "header": header, "rows": rows}}


def _xlsx(*folhas) -> bytes:
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for i, linhas in enumerate(folhas):
        ws = wb.create_sheet(f"F{i}")
        for r in linhas:
            ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


@unittest.skipUnless(openpyxl, _WHY)
class ConversaoXlsx(_Base):

    def conv(self, header, rows):
        return self.corre(PEDIDO, [_folha(header, rows)], {"vendas.csv": CSV})

    def checks(self, t):
        return [(c["check"], c["ok"]) for c in t.validation["checks"]]

    def test_1_conversao_exacta_completa(self):
        t = self.conv(CAB, [["2026-01-05", "cafe", 150.5], ["2026-01-06", "cha", 98]])
        self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))
        self.assertIn(("conteudo:vendas.xlsx#convert:csv_xlsx", True), self.checks(t))

    def test_1b_numeros_como_texto_tambem_completam(self):
        t = self.conv(CAB, [["2026-01-05", "cafe", "150.50"], ["2026-01-06", "cha", "98"]])
        self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_2_valor_errado_refuta(self):
        t = self.conv(CAB, [["2026-01-05", "cafe", 150.5], ["2026-01-06", "cha", 99]])
        self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))
        self.assertIn(("conteudo:vendas.xlsx#convert:csv_xlsx", False), self.checks(t))

    def test_3_registo_em_falta_refuta(self):
        t = self.conv(CAB, [["2026-01-05", "cafe", 150.5]])
        self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))
        self.assertIn(("conteudo:vendas.xlsx#convert:csv_xlsx", False), self.checks(t))

    def test_4_sem_cabecalho_refuta(self):
        t = self.conv(None, [["2026-01-05", "cafe", 150.5], ["2026-01-06", "cha", 98]])
        self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_5_ambiguo_fica_incomplete_nao_failed(self):
        # «cafe» -> 7: um lado numérico e o outro não, sem régua
        t = self.conv(CAB, [["2026-01-05", 7, 150.5], ["2026-01-06", "cha", 98]])
        self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))
        self.assertNotIn(("conteudo:vendas.xlsx#convert:csv_xlsx", True), self.checks(t))

    def test_6_texto_com_forma_de_formula_fica_sem_veredicto(self):
        t = self.conv(CAB, [["2026-01-05", "=cafe", 150.5], ["2026-01-06", "cha", 98]])
        self.assertEqual(TaskState.INCOMPLETE, t.status, self.resumo(t))
        self.assertIn("fórmula", " ".join(t.validation["limitations"]))

    def test_7_fonte_reescrita_nao_prova(self):
        t = self.corre(PEDIDO, [{"thought": "w", "tool": "write_file",
                                 "args": {"path": "vendas.csv", "content": "a\n1\n"}},
                                _folha(["a"], [[1]])], {"vendas.csv": CSV})
        self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))
        self.assertIn("fonte alterada durante a task", " ".join(t.validation["limitations"]))


@unittest.skipUnless(openpyxl, _WHY)
class LeituraDaFolha(unittest.TestCase):

    def test_tsv_canonico_sem_vazios_no_fim(self):
        texto, motivo = _xlsx_texto(_xlsx([["a", "b", None], [1, 2.5, None], [None, None, None]]))
        self.assertEqual(("a\tb\n1\t2.5\n", ""), (texto, motivo))

    def test_tipos_sem_leitura_canonica_dao_motivo(self):
        import datetime
        for valor in (True, datetime.datetime(2026, 1, 5), "=SUM(A1:A2)"):
            texto, motivo = _xlsx_texto(_xlsx([["a"], [valor]]))
            self.assertEqual("", texto, valor)
            self.assertTrue(motivo, valor)

    def test_varias_folhas_com_dados_dao_motivo(self):
        self.assertIn("2 folhas", _xlsx_texto(_xlsx([["a"], [1]], [["b"], [2]]))[1])

    def test_bytes_invalidos_dao_motivo_nunca_levantam(self):
        self.assertIn("ilegível", _xlsx_texto(b"isto nao e um zip")[1])

    def test_descompressao_acima_do_limite_da_motivo(self):
        import zipfile
        buf = io.BytesIO(_xlsx([["a"], [1]]))
        with zipfile.ZipFile(buf, "a", zipfile.ZIP_DEFLATED) as z:
            z.writestr("xl/bomba.bin", b"\0" * (8 << 20))
        with mock.patch("agent.validation._MAX_ZIP_DESCOMPRIMIDO", 4 << 20):
            self.assertIn("limite de descompressão", _xlsx_texto(buf.getvalue())[1])


class SemBiblioteca(unittest.TestCase):

    def test_openpyxl_ausente_e_limitacao_nunca_refutacao(self):
        with mock.patch.dict(sys.modules, {"openpyxl": None}):
            self.assertEqual(("", "openpyxl indisponível: xlsx não lido"),
                             _xlsx_texto(b"qualquer"))

    def test_obrigacao_e_regra(self):
        self.assertEqual([{"target": "vendas.xlsx", "rule": "convert:csv_xlsx",
                           "text": "conversão de vendas.csv em vendas.xlsx"}],
                         content_obligations(PEDIDO))
        fonte = "a,b\n1,x\n"
        self.assertTrue(content_rule_result("convert:csv_xlsx", "a\tb\n1\tx\n", "v.xlsx", fonte)[0])
        self.assertIs(False, content_rule_result("convert:csv_xlsx", "a\tb\n2\tx\n", "v.xlsx", fonte)[0])
        self.assertIsNone(content_rule_result("convert:csv_xlsx", "a\tb\n1\t3\n", "v.xlsx", fonte)[0])

    def test_zero_a_esquerda_perdido_nunca_prova(self):
        fonte = "cp,v\n0612,150.50\n"
        self.assertIsNone(content_rule_result("convert:csv_xlsx", "cp\tv\n612\t150.5\n", "v.xlsx", fonte)[0])
        self.assertTrue(content_rule_result("convert:csv_xlsx", "cp\tv\n0612\t150.5\n", "v.xlsx", fonte)[0])


if __name__ == "__main__":
    unittest.main()
