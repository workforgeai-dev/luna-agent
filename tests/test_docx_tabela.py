"""B3 alargado a documentos Word — «cria relatorio.docx com o título Vendas e
uma tabela com os dados de vendas.csv».

Antes: `.docx` não era entregável nem tinha régua; o §42 apanhava
relatorio.docx como derivado de vendas.csv e a task ficava INCOMPLETE mesmo
com o documento certo (bench opevo, caso doc_docx, VERIFICATION_GAP). Agora o
documento é lido com a stdlib (zip + XML, sem python-docx) para JSON canónico
e a tabela é comparada com a fonte ancorada no snapshot; o título é exigido
num estilo de título. Fora desta forma estrita, um alvo .docx fica UNPROVABLE.
"""
import io
import json
import os
import unittest
import zipfile

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

try:
    import docx
    _WHY = ""
except ImportError as e:  # sem python-docx não há doc_write; a régua corre à mesma
    docx = None
    _WHY = f"NOT AVAILABLE: {e}"

import agent.runtime as rt_mod                                  # noqa: E402
from agent.contracts import TaskState                            # noqa: E402
from agent.executive import content_obligations, content_rule_result  # noqa: E402
from agent.validation import _docx_texto                         # noqa: E402
from test_m362_completion import _Base                           # noqa: E402

_ORIG = (rt_mod.make_plan, rt_mod.next_action)


def tearDownModule():
    rt_mod.make_plan, rt_mod.next_action = _ORIG


CSV = b"item,valor\na,50\nb,150\nc,300\nd,99\n"
PEDIDO = ("cria um documento word relatorio.docx com o título Vendas e uma tabela "
          "com os dados de vendas.csv")
LINHAS = [["item", "valor"], ["a", "50"], ["b", "150"], ["c", "300"], ["d", "99"]]
W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
REGRA = "docx_table:csv+docx_title:vendas"


def _p(texto, estilo=""):
    ppr = f'<w:pPr><w:pStyle w:val="{estilo}"/></w:pPr>' if estilo else ""
    return f"<w:p>{ppr}<w:r><w:t>{texto}</w:t></w:r></w:p>"


def _tbl(linhas, tc_extra=""):
    return "<w:tbl><w:tblGrid/>" + "".join(
        "<w:tr>" + "".join(f"<w:tc>{tc_extra}{_p(c)}</w:tc>" for c in r) + "</w:tr>"
        for r in linhas) + "</w:tbl>"


def _docx(corpo: str, cabeca: str = "", rpr_do_titulo: str = "") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml",
                   f'{cabeca}<w:document xmlns:w="{W}"><w:body>{corpo}<w:sectPr/></w:body></w:document>')
        z.writestr("word/styles.xml", f'<w:styles xmlns:w="{W}">'
                   f'<w:style w:styleId="Title"><w:name w:val="Title"/>{rpr_do_titulo}</w:style>'
                   '<w:style w:styleId="Ttulo1"><w:name w:val="heading 1"/></w:style></w:styles>')
    return buf.getvalue()


def _lido(corpo: str) -> str:
    texto, motivo = _docx_texto(_docx(corpo))
    assert not motivo, motivo
    return texto


def _regra(regra: str, corpo: str, fonte: str = CSV.decode()):
    return content_rule_result(regra, _lido(corpo), "relatorio.docx", fonte)[0]


class Obrigacao(unittest.TestCase):

    def test_pedido_do_bench_da_tabela_e_titulo(self):
        self.assertEqual([{"target": "relatorio.docx", "rule": REGRA,
                           "text": "título «Vendas» e tabela de vendas.csv em relatorio.docx"}],
                         content_obligations(PEDIDO))

    def test_sem_titulo_so_tabela(self):
        self.assertEqual(["docx_table:tsv"], [o["rule"] for o in content_obligations(
            "escreve r.docx com uma tabela de dados.tsv")])

    def test_titulo_entre_aspas_com_varias_palavras(self):
        self.assertEqual(["docx_table:csv+docx_title:vendas_e_compras"],
                         [o["rule"] for o in content_obligations(
                             "cria r.docx com o título «Vendas e Compras» e uma tabela com os dados de v.csv.")])

    def test_resto_da_frase_por_cobrir_nao_tem_regra(self):
        for pedido in (PEDIDO + " e um gráfico de barras",
                       "cria r.docx com o título «C#» e uma tabela de v.csv",
                       "cria r.docx com uma tabela de v.json"):
            self.assertEqual([], content_obligations(pedido), pedido)

    def test_alvo_docx_nao_herda_reguas_de_texto(self):
        # «pelo menos 3 linhas» contaria a serialização JSON, não o documento
        self.assertEqual([], content_obligations("escreve r.docx com pelo menos 3 linhas"))


class Leitura(unittest.TestCase):

    def test_json_canonico_com_estilos_resolvidos(self):
        lido = json.loads(_lido(_p("Vendas", "Title") + _p("Resumo", "Ttulo1") + _tbl(LINHAS[:2])))
        self.assertEqual([["Title", "Vendas"], ["heading 1", "Resumo"]], lido["paragraphs"])
        self.assertEqual([[["item", "valor"], ["a", "50"]]], lido["tables"])

    def test_estruturas_sem_leitura_dao_motivo_nunca_levantam(self):
        casos = {
            "células fundidas": _tbl(LINHAS, '<w:tcPr><w:gridSpan w:val="2"/></w:tcPr>'),
            "aninhada": _tbl([["x"]]).replace("<w:tc>", "<w:tc>" + _tbl([["y"]]), 1),
            "controlo de conteúdo": f"<w:sdt><w:sdtContent>{_p('x')}</w:sdtContent></w:sdt>",
        }
        for nome, corpo in casos.items():
            texto, motivo = _docx_texto(_docx(corpo))
            self.assertEqual("", texto, nome)
            self.assertTrue(motivo, nome)
        for bruto in (b"nao e zip", _docx(_p("x"), '<!DOCTYPE d [<!ENTITY a "b">]>')):
            texto, motivo = _docx_texto(bruto)
            self.assertEqual("", texto)
            self.assertTrue(motivo)

    def test_texto_que_ninguem_ve_nao_e_lido(self):
        # verifier 2026-10-07: título em run oculto dava docx_title True
        oculto = '<w:p><w:pPr><w:pStyle w:val="Title"/></w:pPr><w:r><w:rPr>{}</w:rPr><w:t>Vendas</w:t></w:r></w:p>'
        for corpo in (oculto.format("<w:vanish/>"), oculto.format("<w:specVanish/>"),
                      f'<w:p><w:ins w:id="1"><w:r><w:t>Vendas</w:t></w:r></w:ins></w:p>',
                      _tbl(LINHAS).replace("<w:r>", '<w:r><w:rPr><w:vanish/></w:rPr>', 1)):
            texto, motivo = _docx_texto(_docx(corpo))
            self.assertEqual("", texto, corpo)
            self.assertIn("oculto", motivo)
        bruto = _docx(_p("Vendas", "Title"), rpr_do_titulo="<w:rPr><w:vanish/></w:rPr>")
        self.assertEqual("", _docx_texto(bruto)[0])

    def test_tamanho_declarado_no_zip_nao_limita_a_leitura(self):
        # verifier 2026-10-07: cabeçalho a dizer 100 B e 16 MB reais; o
        # z.read() descomprimia tudo antes de cortar ao tamanho declarado
        import tracemalloc
        from unittest import mock
        limite = 1 << 20
        honesto = _docx(_p("x" * (16 * limite)))
        forjado = bytearray(honesto)
        for assinatura, desvio in ((b"PK\x03\x04", 22), (b"PK\x01\x02", 24)):
            i = forjado.find(assinatura)
            forjado[i + desvio:i + desvio + 4] = (100).to_bytes(4, "little")
        with mock.patch("agent.validation._MAX_CONTENT_BYTES", limite):
            self.assertIn("limite", _docx_texto(honesto)[1])
            tracemalloc.start()
            try:
                texto, motivo = _docx_texto(bytes(forjado))
                pico = tracemalloc.get_traced_memory()[1]
            finally:
                tracemalloc.stop()
        self.assertEqual("", texto)
        self.assertTrue(motivo)
        self.assertLess(pico, 4 * limite)


class Regua(unittest.TestCase):

    def test_tabela_igual_prova(self):
        self.assertIs(True, _regra("docx_table:csv", _tbl(LINHAS)))
        # 150 como «150.0» é o mesmo número
        self.assertIs(True, _regra("docx_table:csv", _tbl(LINHAS[:2] + [["b", "150.0"]] + LINHAS[3:])))

    def test_tabela_diferente_refuta(self):
        self.assertIs(False, _regra("docx_table:csv", _tbl(LINHAS[:-1])))
        self.assertIs(False, _regra("docx_table:csv", _tbl(LINHAS[:-1] + [["d", "98"]])))
        self.assertIs(False, _regra("docx_table:csv", _p("sem tabela")))
        self.assertIs(False, _regra("docx_table:csv", _tbl(LINHAS[:2] + [["b"]] + LINHAS[3:])))

    def test_uma_das_tabelas_igual_prova(self):
        self.assertIs(True, _regra("docx_table:csv", _tbl([["x", "y"]]) + _tbl(LINHAS)))

    def test_celula_sem_regua_nao_decide(self):
        self.assertIsNone(_regra("docx_table:csv", _tbl(LINHAS[:1] + [["7", "50"]] + LINHAS[2:])))

    def test_fonte_nao_lida_nao_decide(self):
        self.assertIsNone(content_rule_result("docx_table:csv", _lido(_tbl(LINHAS)), "r.docx", None)[0])

    def test_titulo(self):
        self.assertIs(True, _regra("docx_title:vendas", _p("Vendas", "Title")))
        self.assertIs(True, _regra("docx_title:vendas", _p("vendas", "Ttulo1")))
        # o texto certo fora de um estilo de título, ou um título que só o contém
        self.assertIsNone(_regra("docx_title:vendas", _p("Vendas")))
        self.assertIsNone(_regra("docx_title:vendas", _p("Relatório de Vendas", "Title")))
        self.assertIs(False, _regra("docx_title:vendas", _p("Compras", "Title") + _p("texto")))


@unittest.skipUnless(docx, _WHY)
class DocWriteNoRuntime(_Base):
    """Runtime real (`AgentRuntime.run`), LLM scriptado, doc_write real."""

    def escreve(self, title, rows, ficheiros=None):
        acc = {"thought": "x", "tool": "doc_write", "args": {
            "path": "relatorio.docx", "title": title,
            "blocks": [{"type": "table", "header": rows[0], "rows": rows[1:]}]}}
        return self.corre(PEDIDO, [acc], ficheiros or {"vendas.csv": CSV})

    def checks(self, t):
        return [(c["check"], c["ok"]) for c in t.validation["checks"]]

    def test_documento_certo_completa(self):
        t = self.escreve("Vendas", LINHAS)
        self.assertEqual(TaskState.COMPLETED, t.status, self.resumo(t))
        self.assertIn((f"conteudo:relatorio.docx#{REGRA}", True), self.checks(t))

    def test_valor_errado_nao_completa(self):
        t = self.escreve("Vendas", LINHAS[:-1] + [["d", "98"]])
        self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))
        self.assertIn((f"conteudo:relatorio.docx#{REGRA}", False), self.checks(t))

    def test_sem_titulo_nao_completa(self):
        t = self.escreve("", LINHAS)
        self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))

    def test_fonte_reescrita_nao_prova(self):
        t = self.corre(PEDIDO, [{"thought": "w", "tool": "write_file",
                                 "args": {"path": "vendas.csv", "content": "item,valor\na,1\n"}},
                                {"thought": "x", "tool": "doc_write", "args": {
                                    "path": "relatorio.docx", "title": "Vendas",
                                    "blocks": [{"type": "table", "header": ["item", "valor"],
                                                "rows": [["a", "1"]]}]}}],
                       {"vendas.csv": CSV})
        self.assertNotEqual(TaskState.COMPLETED, t.status, self.resumo(t))
        self.assertIn("fonte alterada durante a task", " ".join(t.validation["limitations"]))


if __name__ == "__main__":
    unittest.main()
