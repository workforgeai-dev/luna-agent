"""Audit 2026-09-28: o caminho de LEITURA documental respeita a identidade e a
versão do manifesto (A4). Chunks de versões antigas sobreviventes, de documentos
não-READY ou de documentos já removidos do manifesto nunca voltam como
resultado; chunks de outros projetos (GLOBAL partilhado) passam intactos."""
import tempfile
import unittest
from pathlib import Path

from agent.documents import DocumentStore, READY, FAILED, INDEXING
from agent.knowledge import Chunk, Scope


class _ReaderFalso:
    def __init__(self, chunks):
        self.chunks = chunks

    def search(self, query, **kw):
        return list(self.chunks)


def _chunk(doc_id, versao, i=0, project_id="p1", texto="conteudo"):
    return Chunk(text=texto, doc_id=doc_id, chunk_id=f"{versao}:{i}",
                 project_id=project_id, scope=Scope.PROJECT, collection="c")


class VersaoActivaNaLeitura(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.st = DocumentStore(qdrant_url="http://127.0.0.1:9",
                                embed_endpoint="http://127.0.0.1:9/x",
                                embed_model="bge-m3", state_dir=Path(self._td.name),
                                collection="c", timeout=0.3)

    def tearDown(self):
        self._td.cleanup()

    def _manifesto(self, **entradas):
        self.st._save_manifest("p1", {"documents": entradas})

    def test_versao_antiga_sobrevivente_nao_volta(self):
        self._manifesto(d1={"document_id": "d1", "version": "v2", "state": READY})
        self.st.reader = _ReaderFalso([_chunk("d1", "v1", texto="antigo"),
                                       _chunk("d1", "v2", texto="actual")])
        r = self.st.search("q", project_id="p1")
        self.assertEqual([c.text for c in r], ["actual"])

    def test_documento_removido_do_manifesto_nao_volta(self):
        self._manifesto()                                   # manifesto vazio
        self.st.reader = _ReaderFalso([_chunk("d1", "v1")])
        self.assertEqual(self.st.search("q", project_id="p1"), [])

    def test_documento_nao_ready_nao_volta(self):
        for estado in (FAILED, INDEXING):
            with self.subTest(estado=estado):
                self._manifesto(d1={"document_id": "d1", "version": "v1", "state": estado})
                self.st.reader = _ReaderFalso([_chunk("d1", "v1")])
                self.assertEqual(self.st.search("q", project_id="p1"), [])

    def test_documento_de_outro_projeto_passa_intacto(self):
        self._manifesto()
        c = _chunk("dg", "v1", project_id="outro")
        c.scope = Scope.GLOBAL
        self.st.reader = _ReaderFalso([c])
        self.assertEqual(len(self.st.search("q", project_id="p1")), 1)

    def test_recall_usa_o_mesmo_filtro(self):
        self._manifesto(d1={"document_id": "d1", "version": "v2", "state": READY})
        self.st.reader = _ReaderFalso([_chunk("d1", "v1")])
        self.assertEqual(self.st.recall("q", project_id="p1"), [])

    def test_sem_chunk_id_nao_se_descarta_por_versao(self):
        """Conservador: sem versão no chunk_id não há motivo determinístico para
        excluir um chunk de um documento READY."""
        self._manifesto(d1={"document_id": "d1", "version": "v2", "state": READY})
        c = _chunk("d1", "v2"); c.chunk_id = ""
        self.st.reader = _ReaderFalso([c])
        self.assertEqual(len(self.st.search("q", project_id="p1")), 1)


if __name__ == "__main__":
    unittest.main()
