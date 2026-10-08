"""Escrita de documentos estruturados (Objectivo 4): doc_write (DOCX) e
sheet_write (XLSX). Ferramentas DEDICADAS e seguras, alternativa a `run`+python.

Prova, de forma hermética (sem rede, sem serviço): input estruturado, caminho
confinado, recusa de segredo ANTES de tocar o disco, neutralização de injecção
de fórmula (XLSX) e de caracteres de controlo inválidos (DOCX), verificação por
REABERTURA do ficheiro escrito, classe de transacção honesta e degradação clara
quando a biblioteca falta. stdlib unittest + openpyxl/python-docx locais.
"""
import sys
import tempfile
import unittest
from pathlib import Path

from agent import simulation as sim
from agent.tools import ToolContext, ToolError, build_registry

try:
    import openpyxl  # noqa: F401
    import docx  # noqa: F401
    _LIBS = True
    _WHY = ""
except ImportError as e:  # degradação honesta: sem libs, só os testes de recusa correm
    _LIBS = False
    _WHY = f"NOT AVAILABLE: {e}"


class _Base(unittest.TestCase):
    def setUp(self):
        self.reg = build_registry()
        self.td = tempfile.TemporaryDirectory()
        self.ctx = ToolContext(Path(self.td.name), 30)

    def tearDown(self):
        self.td.cleanup()

    def _p(self, rel):
        return Path(self.td.name) / rel


@unittest.skipUnless(_LIBS, _WHY)
class TestSheetWrite(_Base):
    def test_write_and_reopen_verify(self):
        spec = self.reg["sheet_write"]
        args = {"path": "out/dados.xlsx", "header": ["nome", "valor"],
                "rows": [["alfa", 1], ["beta", 2.5], ["ok", None]]}
        ok, out, err = spec.run(args, self.ctx)
        self.assertTrue(ok, err)
        self.assertTrue(self._p("out/dados.xlsx").is_file())
        v = spec.postcondition_verifier(args, self.ctx)
        self.assertTrue(v["ok"], v["detail"])
        wb = openpyxl.load_workbook(self._p("out/dados.xlsx"))
        ws = wb.active
        self.assertEqual(ws["A1"].value, "nome")
        self.assertEqual(ws["B2"].value, 1)
        self.assertEqual(ws["B3"].value, 2.5)

    def test_formula_injection_stored_as_text(self):
        spec = self.reg["sheet_write"]
        args = {"path": "f.xlsx",
                "rows": [["=cmd|' /C calc'!A0", "+SUM(1)"], ["-1+1", "@foo"], ["normal", 3]]}
        ok, out, err = spec.run(args, self.ctx)
        self.assertTrue(ok, err)
        wb = openpyxl.load_workbook(self._p("f.xlsx"))
        ws = wb.active
        for coord in ("A1", "B1", "A2", "B2"):
            self.assertEqual(ws[coord].data_type, "s",
                             f"{coord} devia ser TEXTO, não fórmula ({ws[coord].data_type})")
        self.assertTrue(ws["A1"].value.startswith("="))  # valor PRESERVADO, só não executa
        # o verificador confirma a neutralização e a fidelidade do valor
        self.assertTrue(spec.postcondition_verifier(args, self.ctx)["ok"])

    def test_sheet_name_custom_and_preserved(self):
        spec = self.reg["sheet_write"]
        args = {"path": "n.xlsx", "sheet_name": "Vendas", "rows": [["x", 1]]}
        self.assertTrue(spec.run(args, self.ctx)[0])
        wb = openpyxl.load_workbook(self._p("n.xlsx"))
        self.assertIn("Vendas", wb.sheetnames)

    def test_non_scalar_cell_rejected(self):
        spec = self.reg["sheet_write"]
        ok, out, err = spec.run({"path": "x.xlsx", "rows": [[{"a": 1}]]}, self.ctx)
        self.assertFalse(ok)
        self.assertIn("escalar", err)
        self.assertFalse(self._p("x.xlsx").exists())

    def test_verifier_detects_corrupted_file(self):
        spec = self.reg["sheet_write"]
        args = {"path": "c.xlsx", "rows": [["a", 1]]}
        self.assertTrue(spec.run(args, self.ctx)[0])
        # substitui o xlsx por lixo: a reabertura do verificador tem de falhar
        self.reg["write_file"].run({"path": "c.xlsx", "content": "não é um xlsx"}, self.ctx)
        v = spec.postcondition_verifier(args, self.ctx)
        self.assertFalse(v["ok"])

    def test_emits_structured(self):
        spec = self.reg["sheet_write"]
        spec.run({"path": "e.xlsx", "rows": [["a", 1], ["b", 2]]}, self.ctx)
        emitted = self.ctx.take_structured()
        self.assertEqual(emitted[0]["kind"], "sheet_write")
        self.assertEqual(emitted[0]["rows"], 2)


@unittest.skipUnless(_LIBS, _WHY)
class TestDocWrite(_Base):
    def test_write_blocks_and_reopen_verify(self):
        spec = self.reg["doc_write"]
        args = {"path": "out/rel.docx", "title": "Relatório",
                "blocks": [{"type": "heading", "text": "Introdução", "level": 1},
                           {"type": "paragraph", "text": "Corpo do texto."},
                           {"type": "bullet", "text": "Primeiro ponto"}]}
        ok, out, err = spec.run(args, self.ctx)
        self.assertTrue(ok, err)
        v = spec.postcondition_verifier(args, self.ctx)
        self.assertTrue(v["ok"], v["detail"])
        doc = docx.Document(self._p("out/rel.docx"))
        texts = [p.text for p in doc.paragraphs]
        for expected in ("Relatório", "Introdução", "Corpo do texto.", "Primeiro ponto"):
            self.assertIn(expected, texts)

    def test_content_split_into_paragraphs(self):
        spec = self.reg["doc_write"]
        args = {"path": "c.docx", "content": "Parágrafo A\n\nParágrafo B"}
        self.assertTrue(spec.run(args, self.ctx)[0])
        doc = docx.Document(self._p("c.docx"))
        texts = [p.text for p in doc.paragraphs]
        self.assertIn("Parágrafo A", texts)
        self.assertIn("Parágrafo B", texts)

    def test_control_chars_stripped(self):
        spec = self.reg["doc_write"]
        args = {"path": "ctrl.docx", "content": "antes\x00\x07depois"}
        ok, out, err = spec.run(args, self.ctx)
        self.assertTrue(ok, err)  # não rebenta com ValueError de XML
        doc = docx.Document(self._p("ctrl.docx"))
        self.assertIn("antesdepois", [p.text for p in doc.paragraphs])

    def test_unknown_block_type_rejected(self):
        spec = self.reg["doc_write"]
        ok, out, err = spec.run({"path": "b.docx", "blocks": [{"type": "code", "text": "x"}]}, self.ctx)
        self.assertFalse(ok)
        self.assertIn("desconhecido", err)

    def test_table_block_written_and_verified(self):
        # bench opevo doc_docx: sem bloco de tabela o modelo caía em `run`+python
        spec = self.reg["doc_write"]
        args = {"path": "rel.docx", "title": "Vendas",
                "blocks": [{"type": "table", "header": ["item", "valor"],
                            "rows": [["a", 50], ["b", 150.5], ["c"]]}]}
        ok, out, err = spec.run(args, self.ctx)
        self.assertTrue(ok, err)
        v = spec.postcondition_verifier(args, self.ctx)
        self.assertTrue(v["ok"], v["detail"])
        doc = docx.Document(self._p("rel.docx"))
        self.assertEqual([["item", "valor"], ["a", "50"], ["b", "150.5"], ["c", ""]],
                         [[c.text for c in r.cells] for r in doc.tables[0].rows])

    def test_table_verifier_detects_divergence(self):
        spec = self.reg["doc_write"]
        args = {"path": "t.docx", "blocks": [{"type": "table", "rows": [["a", "1"]]}]}
        self.assertTrue(spec.run(args, self.ctx)[0])
        outro = dict(args, blocks=[{"type": "table", "rows": [["a", "2"]]}])
        self.assertFalse(spec.postcondition_verifier(outro, self.ctx)["ok"])

    def test_table_invalid_rows_rejected(self):
        spec = self.reg["doc_write"]
        for bloco in ({"type": "table"}, {"type": "table", "rows": "a,b"},
                      {"type": "table", "rows": [[]]}):
            self.assertFalse(spec.run({"path": "x.docx", "blocks": [bloco]}, self.ctx)[0], bloco)

    def test_table_secret_rejected(self):
        spec = self.reg["doc_write"]
        ok, _, err = spec.run({"path": "s.docx", "blocks": [{"type": "table", "rows": [
            ["k", "AKIAIOSFODNN7EXAMPLE"]]}]}, self.ctx)
        self.assertFalse(ok)
        self.assertFalse(self._p("s.docx").exists())


@unittest.skipUnless(_LIBS, _WHY)
class TestSecurityShared(_Base):
    def test_path_confinement(self):
        self.assertFalse(self.reg["sheet_write"].run({"path": "../e.xlsx", "rows": [[1]]}, self.ctx)[0])
        self.assertFalse(self.reg["doc_write"].run({"path": "/etc/e.docx", "content": "x"}, self.ctx)[0])

    def test_extension_validation(self):
        self.assertIn("só escreve .xlsx",
                      self.reg["sheet_write"].run({"path": "a.txt", "rows": [[1]]}, self.ctx)[2])
        self.assertIn("só escreve .docx",
                      self.reg["doc_write"].run({"path": "a.pdf", "content": "x"}, self.ctx)[2])

    def test_path_em_falta_diz_que_falta_o_path(self):
        # bench 08a58f6 ops_log: sem `path`, «só escreve .docx» levou o modelo a
        # repetir a mesma chamada a julgar que a extensão estava errada.
        for tool, args in (("doc_write", {"content": "x"}), ("sheet_write", {"rows": [[1]]})):
            err = self.reg[tool].run(args, self.ctx)[2]
            self.assertIn("sem `path`", err, tool)
            self.assertIn("sem `path`", self.reg[tool].preview(args, self.ctx).warnings[0], tool)

    def test_secret_rejected_before_write(self):
        sw = self.reg["sheet_write"]
        ok, out, err = sw.run({"path": "s.xlsx", "rows": [["chave", "AKIA" + "I" * 16]]}, self.ctx)
        self.assertFalse(ok)
        self.assertIn("segredo", err)
        self.assertFalse(self._p("s.xlsx").exists())
        dw = self.reg["doc_write"]
        ok, out, err = dw.run(
            {"path": "s.docx",
             "content": "aws_secret_access_key = wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"}, self.ctx)
        self.assertFalse(ok)
        self.assertIn("segredo", err)
        self.assertFalse(self._p("s.docx").exists())

    def test_transaction_class_honest(self):
        sw = self.reg["sheet_write"]
        args = {"path": "t.xlsx", "rows": [["a", 1]]}
        # NOVO: apagar desfaz -> REVERSIBLE
        self.assertEqual(sim.classify_transaction(sw, args, self.ctx),
                         sim.TransactionClass.REVERSIBLE)
        self.assertTrue(sw.run(args, self.ctx)[0])
        # EXISTENTE: binário, sem restauro por texto -> NON_TRANSACTIONAL
        self.assertEqual(sim.classify_transaction(sw, args, self.ctx),
                         sim.TransactionClass.NON_TRANSACTIONAL)

    def test_preview_blocks_secret(self):
        spec = self.reg["sheet_write"]
        r = spec.preview({"path": "p.xlsx", "rows": [["AKIA" + "I" * 16]]}, self.ctx)
        self.assertFalse(r.ok)
        self.assertFalse(self._p("p.xlsx").exists())


class TestMissingLibDegradation(_Base):
    """Sem openpyxl/python-docx: erro claro e accionável, nunca um stub nem um
    crash — a degradação honesta exigida pelo brief."""

    def test_sheet_write_without_openpyxl(self):
        spec = self.reg["sheet_write"]
        saved = sys.modules.get("openpyxl", _MISSING := object())
        sys.modules["openpyxl"] = None  # força ImportError no `import openpyxl`
        try:
            ok, out, err = spec.run({"path": "a.xlsx", "rows": [[1]]}, self.ctx)
        finally:
            if saved is _MISSING:
                del sys.modules["openpyxl"]
            else:
                sys.modules["openpyxl"] = saved
        self.assertFalse(ok)
        self.assertIn("openpyxl não instalado", err)

    def test_doc_write_without_python_docx(self):
        spec = self.reg["doc_write"]
        saved = sys.modules.get("docx", _MISSING := object())
        sys.modules["docx"] = None
        try:
            ok, out, err = spec.run({"path": "a.docx", "content": "x"}, self.ctx)
        finally:
            if saved is _MISSING:
                del sys.modules["docx"]
            else:
                sys.modules["docx"] = saved
        self.assertFalse(ok)
        self.assertIn("python-docx não instalado", err)


if __name__ == "__main__":
    unittest.main()
