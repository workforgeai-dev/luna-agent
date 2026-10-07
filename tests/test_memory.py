"""Testes da memória persistente por projeto (`ai_memory`). stdlib unittest.

Parte offline determinística (classificação, rejeição de segredos, payload) +
integração REAL contra Qdrant/Ollama (colecção efémera) que só corre com túnel
aberto, senão faz skip. Cobre: add->retrieve, supersede->histórico, forget,
invalidate, segredo rejeitado, isolamento entre projetos (bidireccional).
"""
import os
import sys
import unittest
import urllib.error
import urllib.request
import uuid

from agent.knowledge import Scope
from agent.memory import (MemoryItem, MemoryStore, SecretRejected, classify_type)

QDRANT = os.environ.get("AI_QDRANT_URL", "http://127.0.0.1:6333")
EMBED = os.environ.get("AI_EMBED_ENDPOINT", "http://127.0.0.1:11434/api/embed")


from _env import RAG_UP, RAG_WHY  # noqa: E402


def _reachable(url: str, timeout: float = 3.0) -> bool:
    try:
        urllib.request.urlopen(url, timeout=timeout).read()
        return True
    except Exception:
        return False


class TestOffline(unittest.TestCase):
    def test_classify(self):
        self.assertEqual(classify_type("Decidimos usar Podman"), "DECISION")
        self.assertEqual(classify_type("Nunca usar Docker aqui"), "CONSTRAINT")
        self.assertEqual(classify_type("Prefiro PT-PT"), "PREFERENCE")
        self.assertEqual(classify_type("Falta escrever os testes"), "TODO")
        self.assertEqual(classify_type("O céu é azul"), "FACT")

    def test_payload_shape(self):
        it = MemoryItem(content="x", project_id="p", type="FACT")
        pl = it.payload()
        # texto duplicado em `text` (leitura semântica) e `content` (leitura direta)
        self.assertEqual(pl["text"], "x")
        self.assertEqual(pl["content"], "x")
        self.assertEqual(pl["trust"], "MEMORY")
        self.assertEqual(pl["status"], "ACTIVE")

    def test_add_rejects_secret_before_network(self):
        # o segredo é apanhado ANTES de qualquer chamada de rede (qdrant_url morto)
        st = MemoryStore(qdrant_url="http://127.0.0.1:9", embed_endpoint="http://127.0.0.1:9/x",
                         embed_model="bge-m3", timeout=0.3)
        with self.assertRaises(SecretRejected):
            st.add("api_key = sk-abcdefghij1234567890abcd", project_id="p")
        with self.assertRaises(SecretRejected):
            st.add("DATABASE_URL=postgres://u:hunter2Secret@db:5432/app", project_id="p")

    def test_add_rejects_secret_in_tags(self):
        # regressão (verifier): segredo escondido numa tag também é recusado
        st = MemoryStore(qdrant_url="http://127.0.0.1:9", embed_endpoint="http://127.0.0.1:9/x",
                         embed_model="bge-m3", timeout=0.3)
        with self.assertRaises(SecretRejected):
            st.add("nota inofensiva", project_id="p", tags=["normal", "ghp_ABCDEFghijkl0123456789ABCDEFghij"])

    def test_add_rejects_mixed_prose_secret_despite_redact_regex_gap(self):
        # M14 Fase 7: a missão M13 encontrou um gap em
        # agent/knowledge.py::redact_secrets() — para frases mistas
        # ("a password ... é DB_PASSWORD=valor"), a SUBSTITUIÇÃO corta no
        # nome da variável, deixando o valor exposto no texto REDIGIDO.
        # agent/memory.py nunca usa esse caminho: usa looks_secret() (mesma
        # regex, modo REJEITA-e-nunca-escreve, não redige-e-guarda) — por
        # isso o mesmo gap de redacção não é um gap de persistência aqui.
        # Esta é a MESMA frase que expôs o gap na M13.
        st = MemoryStore(qdrant_url="http://127.0.0.1:9", embed_endpoint="http://127.0.0.1:9/x",
                         embed_model="bge-m3", timeout=0.3)
        with self.assertRaises(SecretRejected):
            st.add("a password da base de dados é DB_PASSWORD=hunter2hunter2hunter2", project_id="p")

    def test_filter_extra_must_never_drops_isolation(self):
        # regressão (verifier): extra_must NÃO pode substituir a cláusula de isolamento
        from agent.knowledge import QdrantKnowledge
        kb = QdrantKnowledge(qdrant_url="http://x", collection="c", embed_endpoint="http://x",
                             embed_model="m", scoped=True)
        # cenário sem GLOBAL e sem project_id -> should vazio -> cláusula de negação
        flt = kb._filter("", (Scope.PRIVATE,), extra_must=[{"key": "status", "match": {"value": "ACTIVE"}}])
        musts = flt.get("must", [])
        self.assertTrue(any(m.get("match", {}).get("value") == "__none__" for m in musts),
                        "a cláusula de negação/isolamento foi apagada por extra_must")


@unittest.skipUnless(RAG_UP, RAG_WHY)
class TestMemoryIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.coll = f"ai_memtest_{uuid.uuid4().hex[:8]}"
        cls.st = MemoryStore(qdrant_url=QDRANT, embed_endpoint=EMBED, embed_model="bge-m3",
                             collection=cls.coll, rerank_url="", top_k=6)

    @classmethod
    def tearDownClass(cls):
        # Sem `except Exception: pass`: uma remoção falhada deixava a colecção
        # no Qdrant real para sempre e em silêncio (duas sobras `ai_memtest_*`
        # encontradas a 2026-10-07). O aviso diz qual é e como a remover.
        req = urllib.request.Request(f"{QDRANT}/collections/{cls.coll}", method="DELETE")
        try:
            urllib.request.urlopen(req, timeout=10).read()
        except (urllib.error.URLError, OSError, TimeoutError) as e:
            sys.stderr.write(f"\nAVISO: colecção de teste {cls.coll} NÃO foi removida "
                             f"({type(e).__name__}: {e}). Remover com:\n"
                             f"  curl -X DELETE {QDRANT}/collections/{cls.coll}\n")

    def test_add_and_retrieve(self):
        self.st.add("Alpha usa FastAPI no backend", project_id="alpha", type="FACT")
        r = self.st.search("qual é o backend", project_id="alpha")
        self.assertTrue(any("FastAPI" in c.text for c in r))

    def test_supersede_keeps_history(self):
        it = self.st.add("O deploy é manual", project_id="hist")
        new = self.st.supersede(it.id, "O deploy passou a ser automático via CI", project_id="hist")
        old = self.st.inspect(it.id, project_id="hist")
        self.assertEqual(old["status"], "SUPERSEDED")           # passado preservado, não apagado
        self.assertEqual(new.supersedes, it.id)
        active = self.st.list("hist", status="ACTIVE")
        self.assertTrue(any("automático" in p["content"] for p in active))
        self.assertFalse(any("manual" in p["content"] for p in active))

    def test_forget_removes(self):
        it = self.st.add("memória temporária para apagar", project_id="fg")
        self.assertTrue(self.st.forget(it.id, project_id="fg"))
        self.assertIsNone(self.st.inspect(it.id, project_id="fg"))

    def test_invalidate_hides_from_search(self):
        it = self.st.add("informação obsoleta sobre xyzzy plutão", project_id="inv")
        self.st.invalidate(it.id, project_id="inv")
        self.assertEqual(self.st.inspect(it.id, project_id="inv")["status"], "INVALIDATED")
        r = self.st.search("xyzzy plutão", project_id="inv")
        self.assertFalse(any(c.text.startswith("informação obsoleta") for c in r))

    def test_cross_project_isolation_bidirectional(self):
        self.st.add("Alpha backend é FastAPI", project_id="iso_alpha")
        self.st.add("Beta backend é Flask", project_id="iso_beta")
        a = self.st.search("backend", project_id="iso_alpha")
        b = self.st.search("backend", project_id="iso_beta")
        self.assertTrue(any("FastAPI" in c.text for c in a))
        self.assertFalse(any("Flask" in c.text for c in a))     # A não vê B
        self.assertTrue(any("Flask" in c.text for c in b))
        self.assertFalse(any("FastAPI" in c.text for c in b))    # B não vê A

    def test_secret_rejected_integration(self):
        with self.assertRaises(SecretRejected):
            self.st.add("o token é ghp_ABCDEFghijkl0123456789ABCDEFghijkl", project_id="sec")

    def test_health(self):
        self.st.add("ping", project_id="hp")
        self.assertTrue(self.st.health()["available"])


if __name__ == "__main__":
    unittest.main()
