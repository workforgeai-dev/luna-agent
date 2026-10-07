"""`doc_read` sobre XLSX: as fórmulas vêm do openpyxl (o Docling devolve os
valores, não as expressões). O caminho era coberto por um `except Exception:
pass` que fazia um .xlsx ILEGÍVEL parecer um .xlsx sem fórmulas — a extracção
falhada ficava indistinguível de "não há fórmulas".

Contrato testado aqui: ausência da biblioteca é silenciosa (o Docling já deu
conteúdo útil); qualquer outro erro é DITO na saída. O Docling é substituído
por um duplo, para o teste não depender de `uvx` nem de rede.
"""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import agent.tools as T
from agent.documents import Block

try:
    import openpyxl
    _HAS_OPENPYXL = True
except ImportError:  # pragma: no cover
    _HAS_OPENPYXL = False

_DOCLING_OUT = ([Block(text="a", kind="table", page=1)], {})


def _ctx(tmp):
    return T.ToolContext(working_directory=Path(tmp))


def _xlsx_com_formula(tmp):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws["A1"], ws["A2"], ws["A3"] = "valor", 2, 3
    ws["A4"] = "=SUM(A2:A3)"
    p = Path(tmp) / "t.xlsx"
    wb.save(p)
    return p


@unittest.skipUnless(_HAS_OPENPYXL, "openpyxl não instalado")
class TestFormulasXlsx(unittest.TestCase):
    def test_formula_e_extraida_quando_openpyxl_existe(self):
        with tempfile.TemporaryDirectory() as tmp:
            _xlsx_com_formula(tmp)
            with mock.patch.object(T.DoclingParser, "parse", return_value=_DOCLING_OUT):
                ok, out, err = T._doc_read({"path": "t.xlsx"}, _ctx(tmp))
            self.assertTrue(ok, err)
            self.assertIn("[FÓRMULAS XLSX (openpyxl, não avaliadas)]", out)
            self.assertIn("A4==SUM(A2:A3)", out)

    def test_erro_de_leitura_e_dito_nao_engolido(self):
        """Um .xlsx que o openpyxl não consegue abrir deixa de ser silencioso."""
        with tempfile.TemporaryDirectory() as tmp:
            _xlsx_com_formula(tmp)
            with mock.patch.object(T.DoclingParser, "parse", return_value=_DOCLING_OUT), \
                 mock.patch("openpyxl.load_workbook", side_effect=ValueError("zip corrompido")):
                ok, out, err = T._doc_read({"path": "t.xlsx"}, _ctx(tmp))
            self.assertTrue(ok, err)          # o conteúdo do Docling continua a valer
            self.assertIn("[FÓRMULAS XLSX: não extraídas", out)
            self.assertIn("ValueError", out)
            self.assertIn("zip corrompido", out)
            self.assertNotIn("não avaliadas", out)

    def test_sem_openpyxl_degrada_em_silencio(self):
        """Ausência da biblioteca não é erro: o Docling já devolveu o conteúdo."""
        with tempfile.TemporaryDirectory() as tmp:
            _xlsx_com_formula(tmp)
            saved = sys.modules.get("openpyxl")
            sys.modules["openpyxl"] = None     # força ImportError no import local
            try:
                with mock.patch.object(T.DoclingParser, "parse", return_value=_DOCLING_OUT):
                    ok, out, err = T._doc_read({"path": "t.xlsx"}, _ctx(tmp))
            finally:
                if saved is None:
                    del sys.modules["openpyxl"]
                else:
                    sys.modules["openpyxl"] = saved
            self.assertTrue(ok, err)
            self.assertNotIn("FÓRMULAS XLSX", out)
            self.assertEqual(err, "")


if __name__ == "__main__":
    unittest.main()
