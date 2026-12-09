"""Testes de ingestão documental (`ai_documents`). stdlib unittest.

Offline: parsing do JSON Docling (stub), chunking, txt/md, rejeições. Integração
REAL: ingestão de .txt/.md contra Qdrant (sem docling) + ingestão de PDF/DOCX/XLSX
REAIS via docling (gated em `uvx`). Prova: parsing, chunking, metadata/proveniência,
retrieval, isolamento entre projetos, dedup (skip inalterado) e ausência de ghosts.
"""
import os
import shutil
import sys
import tempfile
import unittest
import urllib.request
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "fixtures"))
import make_fixtures  # noqa: E402

from agent.documents import (Block, DocError, DoclingParser, DocumentStore,  # noqa: E402
                             chunk_blocks)
from agent.knowledge import Scope  # noqa: E402

from _env import QDRANT  # noqa: E402  (mesma proteção do Qdrant persistente)
EMBED = os.environ.get("AI_EMBED_ENDPOINT", "http://127.0.0.1:11434/api/embed")


def _reachable(url: str, timeout: float = 3.0) -> bool:
    try:
        urllib.request.urlopen(url, timeout=timeout).read()
        return True
    except Exception:
        return False


from _env import RAG_UP as _QDRANT_UP, RAG_WHY as _RAG_WHY, have_bin  # noqa: E402

_DOCLING_UP = have_bin("uvx")
_DOCLING_WHY = "NOT AVAILABLE: uvx (docling) — pacote de conversão de documentos"


class TestOffline(unittest.TestCase):
    def test_from_docling_texts_and_tables(self):
        d = {"name": "doc",
             "texts": [{"text": "Alpha usa PostgreSQL.", "label": "text", "prov": [{"page_no": 1}]},
                       {"text": "Arquitectura", "label": "section_header", "prov": [{"page_no": 2}]}],
             "tables": [{"prov": [{"page_no": 3}], "data": {"grid": [
                 [{"text": "Componente"}, {"text": "Tecnologia"}],
                 [{"text": "BD"}, {"text": "PostgreSQL"}]]}}]}
        blocks, meta = DoclingParser._from_docling(d, Path("/x/doc.pdf"))
        self.assertEqual(meta["title"], "doc")
        self.assertEqual(blocks[0].page, 1)
        self.assertTrue(any(b.kind == "heading" and b.section == "Arquitectura" for b in blocks))
        tb = [b for b in blocks if b.kind == "table"][0]
        self.assertEqual(tb.page, 3)
        self.assertIn("Componente | Tecnologia", tb.text)
        self.assertIn("BD | PostgreSQL", tb.text)

    def test_chunk_isolates_tables(self):
        bs = [Block("a" * 400), Block("b" * 400), Block("[tabela] x", kind="table"), Block("c" * 100)]
        ch = chunk_blocks(bs, target=700)
        kinds = [c.kind for c in ch]
        self.assertIn("table", kinds)                      # tabela nunca se funde com texto
        self.assertTrue(any("[tabela]" in c.text for c in ch))

    def test_parse_text_md_headings(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "n.md"
            p.write_text("# Título\n\nParágrafo um.\n\nParágrafo dois.")
            blocks, meta = DoclingParser().parse(p)
        self.assertTrue(any(b.kind == "heading" for b in blocks))
        self.assertTrue(any("Parágrafo um" in b.text for b in blocks))

    def test_ingest_rejects_bad_input(self):
        st = DocumentStore(qdrant_url="http://127.0.0.1:9", embed_endpoint="http://127.0.0.1:9/x",
                           embed_model="bge-m3", state_dir=Path(tempfile.mkdtemp()), timeout=0.3,
                           allow_legacy=True)
        with self.assertRaises(DocError):
            st.ingest(Path("/nao/existe.pdf"), project_id="p")
        with tempfile.TemporaryDirectory() as td:
            bad = Path(td) / "x.exe"; bad.write_bytes(b"MZ")
            with self.assertRaises(DocError):
                st.ingest(bad, project_id="p")


@unittest.skipUnless(_QDRANT_UP, _RAG_WHY)
class TestTextIngestion(unittest.TestCase):
    """Ingestão real de texto (sem docling): retrieval, isolamento, dedup, ghosts."""

    @classmethod
    def setUpClass(cls):
        cls.coll = f"ai_doctest_{uuid.uuid4().hex[:8]}"
        cls.state = Path(tempfile.mkdtemp())
        cls.st = DocumentStore(qdrant_url=QDRANT, embed_endpoint=EMBED, embed_model="bge-m3",
                               state_dir=cls.state, collection=cls.coll, rerank_url="", top_k=6,
                               allow_legacy=True)
        cls.tmp = Path(tempfile.mkdtemp())

    @classmethod
    def tearDownClass(cls):
        for req in (urllib.request.Request(f"{QDRANT}/collections/{cls.coll}", method="DELETE"),):
            try:
                urllib.request.urlopen(req, timeout=5).read()
            except Exception:
                pass
        shutil.rmtree(cls.state, ignore_errors=True)
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def _write(self, name, text):
        p = self.tmp / name; p.write_text(text); return p

    def test_ingest_retrieve_provenance(self):
        p = self._write("alpha_db.md", "# Base de dados\n\nO projeto Alpha usa PostgreSQL em produção.")
        r = self.st.ingest(p, project_id="alpha", scope=Scope.PROJECT)
        self.assertEqual(r["state"], "READY")
        self.assertGreaterEqual(r["chunks"], 1)
        hits = self.st.search("que base de dados usa o alpha", project_id="alpha")
        self.assertTrue(any("PostgreSQL" in c.text for c in hits))
        prov = hits[0].provenance()
        self.assertIn("alpha_db.md", prov.get("source", "") + str(prov))

    def test_cross_project_isolation(self):
        self.st.ingest(self._write("a.md", "Alpha usa PostgreSQL."), project_id="iso_a")
        self.st.ingest(self._write("b.md", "Beta usa SQLite."), project_id="iso_b")
        a = self.st.search("base de dados", project_id="iso_a")
        b = self.st.search("base de dados", project_id="iso_b")
        self.assertTrue(any("PostgreSQL" in c.text for c in a))
        self.assertFalse(any("SQLite" in c.text for c in a))       # A não vê B
        self.assertTrue(any("SQLite" in c.text for c in b))
        self.assertFalse(any("PostgreSQL" in c.text for c in b))    # B não vê A

    def test_dedup_skips_unchanged(self):
        p = self._write("dup.md", "conteúdo estável para dedup")
        r1 = self.st.ingest(p, project_id="dd")
        r2 = self.st.ingest(p, project_id="dd")               # mesmo hash -> skip
        self.assertEqual(r1["state"], "READY")
        self.assertTrue(r2.get("skipped"))

    def test_reindex_on_change_no_ghosts(self):
        p = self._write("chg.md", "versão um: elefante roxo")
        r1 = self.st.ingest(p, project_id="cg")
        doc_id = r1["doc_id"]
        p.write_text("versão dois: girafa verde")             # muda conteúdo
        self.st.ingest(p, project_id="cg")
        hits = self.st.search("elefante roxo", project_id="cg")
        self.assertFalse(any("elefante" in c.text for c in hits))  # sem chunks fantasma da v1
        hits2 = self.st.search("girafa verde", project_id="cg")
        self.assertTrue(any("girafa" in c.text for c in hits2))

    def test_remove_no_ghost_chunks(self):
        p = self._write("rm.md", "documento único para remover totalmente zebra")
        r = self.st.ingest(p, project_id="rmp")
        self.assertTrue(self.st.remove(r["doc_id"], "rmp"))
        self.assertIsNone(self.st.inspect(r["doc_id"], "rmp"))
        hits = self.st.search("zebra", project_id="rmp")
        self.assertFalse(any("zebra" in c.text for c in hits))     # nenhum ghost sobra em Qdrant

    def test_status_counts(self):
        self.st.ingest(self._write("s1.md", "doc de estado alpha"), project_id="stp")
        s = self.st.status("stp")
        self.assertGreaterEqual(s["by_state"].get("READY", 0), 1)

    def test_section_secret_redacted(self):
        # regressão (verifier BLOQUEADOR): segredo num cabeçalho (section/title) é redigido
        p = self._write("leak.md", "# api_key: sk-ABCDEFGHIJ1234567890ABCD\n\ncorpo do documento pinguim")
        self.st.ingest(p, project_id="sec")
        hits = self.st.search("pinguim corpo", project_id="sec")
        blob = "".join(c.text + str(c.provenance()) for c in hits)
        self.assertNotIn("sk-ABCDEFGHIJ1234567890ABCD", blob)   # nem no texto nem na proveniência

    def test_reindex_force_recovers_lost_chunks(self):
        # regressão (verifier): reindex recupera mesmo com hash inalterado no manifesto
        import urllib.request as _u
        p = self._write("rec.md", "documento para recuperar hipopótamo")
        r = self.st.ingest(p, project_id="rec")
        # simula perda dos chunks no Qdrant (manifesto intacto)
        self.st._delete_chunks("rec", r["doc_id"])
        self.assertFalse(any("hipopótamo" in c.text for c in self.st.search("hipopótamo", project_id="rec")))
        res = self.st.reindex("rec")                              # force=True internamente
        self.assertTrue(any(x.get("state") == "READY" for x in res))
        self.assertTrue(any("hipopótamo" in c.text for c in self.st.search("hipopótamo", project_id="rec")))


@unittest.skipUnless(_QDRANT_UP and _DOCLING_UP,
                     "; ".join(x for x in (_RAG_WHY, "" if _DOCLING_UP else _DOCLING_WHY) if x))
class TestRealOfficeIngestion(unittest.TestCase):
    """PDF/DOCX/XLSX REAIS via Docling: parsing, metadata, retrieval, tabela."""

    @classmethod
    def setUpClass(cls):
        cls.coll = f"ai_officetest_{uuid.uuid4().hex[:8]}"
        cls.state = Path(tempfile.mkdtemp())
        cls.docs = Path(tempfile.mkdtemp())
        make_fixtures.make_pdf(cls.docs / "doc.pdf", "Alpha uses PostgreSQL as its database.")
        make_fixtures.make_docx(cls.docs / "doc.docx", ["Alpha uses FastAPI backend.", "Segunda linha."])
        make_fixtures.make_xlsx(cls.docs / "doc.xlsx",
                                [["Componente", "Tecnologia"], ["Base de dados", "PostgreSQL"], ["Backend", "FastAPI"]])
        cls.st = DocumentStore(qdrant_url=QDRANT, embed_endpoint=EMBED, embed_model="bge-m3",
                               state_dir=cls.state, collection=cls.coll, rerank_url="", top_k=8,
                               parse_timeout=300, allow_legacy=True)

    @classmethod
    def tearDownClass(cls):
        try:
            urllib.request.urlopen(urllib.request.Request(f"{QDRANT}/collections/{cls.coll}",
                                                          method="DELETE"), timeout=5).read()
        except Exception:
            pass
        shutil.rmtree(cls.state, ignore_errors=True)
        shutil.rmtree(cls.docs, ignore_errors=True)

    def test_pdf(self):
        r = self.st.ingest(self.docs / "doc.pdf", project_id="alpha")
        self.assertEqual(r["state"], "READY")
        hits = self.st.search("database technology", project_id="alpha")
        self.assertTrue(any("PostgreSQL" in c.text for c in hits))
        self.assertTrue(any(c.provenance().get("filename") == "doc.pdf" or "doc.pdf" in str(c.provenance())
                            for c in hits))

    def test_docx(self):
        r = self.st.ingest(self.docs / "doc.docx", project_id="alpha")
        self.assertEqual(r["state"], "READY")
        hits = self.st.search("backend framework", project_id="alpha")
        self.assertTrue(any("FastAPI" in c.text for c in hits))

    def test_xlsx_table_structure(self):
        r = self.st.ingest(self.docs / "doc.xlsx", project_id="alpha")
        self.assertEqual(r["state"], "READY")
        hits = self.st.search("componente tecnologia base de dados", project_id="alpha")
        # a estrutura da tabela é preservada (cabeçalho + linhas), não texto plano solto
        self.assertTrue(any("PostgreSQL" in c.text and "|" in c.text for c in hits))

    def test_docling_temp_is_cleaned(self):
        before = set(self.docs.glob("luna-docling-*"))
        r = self.st.ingest(self.docs / "doc.pdf", project_id="alpha")
        self.assertEqual(r["state"], "READY")
        self.assertEqual(set(self.docs.glob("luna-docling-*")), before)


if __name__ == "__main__":
    unittest.main()
