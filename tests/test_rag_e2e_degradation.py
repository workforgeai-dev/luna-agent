"""E2E da camada RAG: recuperação real vs degradação honesta.

Objectivo 2 do bloco de conclusão. Prova, contra a infra REAL local, as três
situações que o LUNA tem de distinguir sem nunca fabricar recall:

  1. CORPUS DISPONÍVEL -> recuperação real, com proveniência e dentro da valla
     anti-injection (colecção efémera, criada e apagada; só corre com Qdrant+embed
     de pé). Prova que a maquinaria RAG funciona ponta-a-ponta.

  2. CORPUS INDISPONÍVEL, servidor VIVO, colecção AUSENTE -> vazio honesto
     (available=True, n=0, bloco vazio). É o estado EXACTO do bloqueador actual:
     o Qdrant 6333 responde mas `kb_hybrid` (o corpus) vive no UM790 e não está
     local. "Não há conhecimento" nunca pode virar conhecimento inventado.

  3. SERVIDOR EM BAIXO -> `KnowledgeUnavailable` na camada de busca e degradação
     honesta na camada de contexto (available=False, bloco vazio). "Não sei se há
     conhecimento" é diferente de "sei que não há"; ambos são honestos, nenhum
     fabrica.

Distinção 2 vs 3 é o coração do contrato: servidor vivo + colecção ausente é
vazio legítimo; servidor em baixo é indisponibilidade. Confundi-los faz um
projecto novo parecer infra em baixo, ou infra em baixo parecer corpus vazio.
"""
import json
import unittest
import urllib.error
import urllib.request
import uuid
from pathlib import Path

from agent.context import (UNTRUSTED_BEGIN, UNTRUSTED_END, ContextProvider)
from agent.knowledge import KnowledgeUnavailable, QdrantKnowledge
from agent.qstore import QdrantWriter

from _env import QDRANT, EMBED, RAG_UP, RAG_WHY  # noqa: E402

EMBED_MODEL = "bge-m3"
# Documento com conteúdo topicamente recuperável (denso bge-m3) + um sentinela
# inequívoco para a asserção. O sentinela viaja no texto recuperado; a query
# bate no conteúdo semântico, não no sentinela.
_SSRF_DOC = ("Server-Side Request Forgery (SSRF) permite a um atacante forçar o "
             "servidor a emitir pedidos HTTP para destinos internos que ele próprio "
             "não alcançaria. Sentinela-E2E: ZZXSSRFPROOF42.")
_DISTRACTOR = ("A convenção de commits do projecto segue o formato Conventional "
               "Commits com tipos feat, fix e docs. Sentinela-E2E: YYQCOMMITS99.")
_QUERY = "explica o ataque de server side request forgery contra alvos internos"


def _delete_collection(name: str) -> None:
    try:
        req = urllib.request.Request(f"{QDRANT}/collections/{name}", method="DELETE")
        urllib.request.urlopen(req, timeout=10).read()
    except Exception:
        pass


@unittest.skipUnless(RAG_UP, RAG_WHY)
class TestCorpusAvailableRealRetrieval(unittest.TestCase):
    """Corpus presente -> recuperação real, com proveniência e fence, ponta-a-ponta
    por `gather()` (o caminho que o runtime usa, não só `kb.search`)."""

    def setUp(self):
        self.coll = f"ai_e2e_rag_{uuid.uuid4().hex[:8]}"
        self.addCleanup(_delete_collection, self.coll)
        w = QdrantWriter(qdrant_url=QDRANT, embed_endpoint=EMBED,
                         embed_model=EMBED_MODEL, timeout=20)
        w.ensure_collection(self.coll)
        # colecção não-scoped (como kb_hybrid): o payload tem de declarar
        # scope=GLOBAL, senão o filtro defensivo de knowledge.py descarta o ponto.
        pts = [
            {"id": 1, "vector": w.embed(_SSRF_DOC),
             "payload": {"src": "e2e/ssrf.md", "text": _SSRF_DOC, "scope": "GLOBAL"}},
            {"id": 2, "vector": w.embed(_DISTRACTOR),
             "payload": {"src": "e2e/commits.md", "text": _DISTRACTOR, "scope": "GLOBAL"}},
        ]
        w.upsert(self.coll, pts)

    def _provider(self) -> ContextProvider:
        kb = QdrantKnowledge(qdrant_url=QDRANT, collection=self.coll,
                             embed_endpoint=EMBED, embed_model=EMBED_MODEL,
                             vector_mode="single", scoped=False, top_k=6, timeout=20)
        return ContextProvider(Path("/tmp"), knowledge=kb, project_id="e2e")

    def test_knowledge_context_real_retrieval_with_provenance(self):
        cp = self._provider()
        kc = cp.knowledge_context(_QUERY)
        self.assertTrue(kc["meta"]["available"], "servidor vivo: available tem de ser True")
        self.assertGreaterEqual(kc["meta"]["n_selected"], 1, "recuperação real devolve conteúdo")
        self.assertIn("ZZXSSRFPROOF42", kc["block"], "o texto recuperado tem de estar no bloco")
        srcs = {s["source"] for s in kc["sources"]}
        self.assertIn("e2e/ssrf.md", srcs, "proveniência (source) preservada")

    def test_gather_fences_untrusted_and_keeps_sources(self):
        cp = self._provider()
        g = cp.gather(_QUERY)
        self.assertTrue(g["context_meta"]["rag"]["available"])
        self.assertGreaterEqual(g["context_meta"]["rag"]["n"], 1)
        block = g["knowledge_block"]
        self.assertIn("ZZXSSRFPROOF42", block)
        # conteúdo recuperado é não confiável: tem de sair dentro da valla
        self.assertIn(UNTRUSTED_BEGIN, block)
        self.assertIn(UNTRUSTED_END, block)
        self.assertTrue(any(s["source"] == "e2e/ssrf.md" for s in g["retrieved_sources"]))


@unittest.skipUnless(RAG_UP, RAG_WHY)
class TestCorpusUnavailableMissingCollection(unittest.TestCase):
    """Servidor VIVO + colecção AUSENTE = vazio honesto. É o bloqueador actual:
    6333 responde, `kb_hybrid` não está local. Nunca fabricar recall."""

    def _kb(self) -> QdrantKnowledge:
        absent = f"ai_absent_{uuid.uuid4().hex[:8]}"   # garantidamente inexistente
        return QdrantKnowledge(qdrant_url=QDRANT, collection=absent,
                               embed_endpoint=EMBED, embed_model=EMBED_MODEL,
                               vector_mode="single", scoped=False, timeout=20)

    def test_collection_missing_is_distinguished_from_server_down(self):
        kb = self._kb()
        # servidor vivo, colecção não existe -> é vazio, não indisponibilidade
        self.assertTrue(kb._collection_missing())
        self.assertEqual(kb.search(_QUERY), [])

    def test_knowledge_context_honest_empty_no_fabrication(self):
        kb = self._kb()
        cp = ContextProvider(Path("/tmp"), knowledge=kb, project_id="e2e")
        kc = cp.knowledge_context(_QUERY)
        # servidor respondeu: available=True, mas nada recuperado e bloco vazio
        self.assertTrue(kc["meta"]["available"])
        self.assertEqual(kc["meta"]["n_selected"], 0)
        self.assertEqual(kc["block"], "")
        self.assertEqual(kc["sources"], [])

    def test_gather_does_not_invent_rag_content(self):
        kb = self._kb()
        cp = ContextProvider(Path("/tmp"), knowledge=kb, project_id="e2e")
        g = cp.gather(_QUERY)
        self.assertTrue(g["context_meta"]["rag"]["available"])
        self.assertEqual(g["context_meta"]["rag"]["n"], 0)
        self.assertFalse(any(s.get("collection") for s in g["retrieved_sources"]
                             if s.get("source", "").startswith("e2e/")))
        # nenhuma fonte RAG fabricada entrou no bloco
        self.assertNotIn("ZZXSSRFPROOF42", g["knowledge_block"])


class TestServerDownHonestUnavailable(unittest.TestCase):
    """Servidor em baixo: a busca LEVANTA (não devolve vazio silencioso) e a
    camada de contexto degrada para available=False. Sem rede: porta morta."""

    def _kb(self) -> QdrantKnowledge:
        return QdrantKnowledge(qdrant_url="http://127.0.0.1:9",
                               collection="kb_hybrid",
                               embed_endpoint="http://127.0.0.1:9/api/embed",
                               embed_model=EMBED_MODEL, vector_mode="single",
                               scoped=False, timeout=0.5)

    def test_search_raises_knowledge_unavailable(self):
        # a busca NUNCA pode mascarar indisponibilidade como "sem resultados".
        with self.assertRaises(KnowledgeUnavailable):
            self._kb().search(_QUERY)

    def test_health_reports_unavailable(self):
        self.assertFalse(self._kb().health()["available"])

    def test_knowledge_context_degrades_without_raising(self):
        cp = ContextProvider(Path("/tmp"), knowledge=self._kb(), project_id="e2e")
        kc = cp.knowledge_context(_QUERY)
        self.assertFalse(kc["meta"]["available"])
        self.assertEqual(kc["block"], "")
        self.assertTrue(kc["meta"]["error"])        # razão registada, não engolida

    def test_gather_degrades_without_raising(self):
        cp = ContextProvider(Path("/tmp"), knowledge=self._kb(), project_id="e2e")
        g = cp.gather(_QUERY)
        self.assertFalse(g["context_meta"]["rag"]["available"])
        self.assertEqual(g["context_meta"]["rag"]["n"], 0)
        self.assertEqual(g["retrieved_sources"], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
