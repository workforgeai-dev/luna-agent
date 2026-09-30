"""Testes da camada de conhecimento (RAG central) do `ai agent`. stdlib unittest.

Determinístico via InMemoryKnowledge; um teste de integração REAL contra o Qdrant
local (colecção efémera, criada e apagada) que só corre quando o serviço está
acessível (túnel aberto), senão faz skip. Cobre os 12 casos pedidos + fixture de
isolamento entre projetos.
"""
import json
import os
import unittest
import urllib.error
import urllib.request
import uuid
from pathlib import Path

from agent.config import AgentConfig
from agent.context import ContextProvider
from agent.knowledge import (Chunk, InMemoryKnowledge, NullKnowledge, QdrantKnowledge,
                             Scope, build_knowledge, looks_secret, redact_secrets,
                             select_context)

QDRANT = os.environ.get("AI_QDRANT_URL", "http://127.0.0.1:6333")
EMBED = os.environ.get("AI_EMBED_ENDPOINT", "http://127.0.0.1:11434/api/embed")


from _env import RAG_UP, RAG_WHY  # noqa: E402


def _reachable(url: str, timeout: float = 3.0) -> bool:
    try:
        urllib.request.urlopen(url, timeout=timeout).read()
        return True
    except Exception:
        return False


def _post(url, body, timeout=15):
    r = urllib.request.Request(url, data=json.dumps(body).encode(),
                               headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(r, timeout=timeout) as resp:
        return json.loads(resp.read())


# ---------------------------------------------------------------------------
# Fixture determinística
# ---------------------------------------------------------------------------
def fixture() -> InMemoryKnowledge:
    return InMemoryKnowledge([
        Chunk(text="Project Alpha usa PostgreSQL como base de dados.", source="alpha/db.md",
              scope=Scope.PRIVATE, project_id="alpha"),
        Chunk(text="Project Beta usa SQLite como base de dados.", source="beta/db.md",
              scope=Scope.PRIVATE, project_id="beta"),
        Chunk(text="A convenção global de commits é Conventional Commits.", source="global/git.md",
              scope=Scope.GLOBAL, project_id=""),
    ])


class TestInMemory(unittest.TestCase):
    def test_rag_available(self):  # 1
        kb = fixture()
        r = kb.search("base de dados", project_id="alpha")
        self.assertTrue(r)

    def test_empty_results(self):  # 4
        kb = fixture()
        self.assertEqual(kb.search("kubernetes helm chart xyzzy", project_id="alpha"), [])

    def test_metadata_filtering_global(self):  # 5
        kb = fixture()
        r = kb.search("commits convenção", project_id="alpha")
        self.assertTrue(any("Conventional" in c.text for c in r))

    def test_project_isolation(self):  # 6 (o teste-chave do enunciado)
        kb = fixture()
        # dentro do scope de Alpha, perguntar pela BD do Beta NÃO revela SQLite
        alpha = kb.search("qual a base de dados do Project Beta", project_id="alpha")
        self.assertFalse(any("SQLite" in c.text for c in alpha),
                         "FUGA: dados PRIVATE do Beta apareceram no scope do Alpha")
        # e dentro do Alpha encontra o PostgreSQL
        self.assertTrue(any("PostgreSQL" in c.text for c in
                            kb.search("qual a base de dados", project_id="alpha")))
        # dentro do Beta encontra SQLite, não PostgreSQL
        beta = kb.search("qual a base de dados", project_id="beta")
        self.assertTrue(any("SQLite" in c.text for c in beta))
        self.assertFalse(any("PostgreSQL" in c.text for c in beta))

    def test_ranking(self):  # 7
        kb = InMemoryKnowledge([
            Chunk(text="alpha alpha alpha ssrf ssrf", source="a", scope=Scope.GLOBAL),
            Chunk(text="ssrf apenas uma vez", source="b", scope=Scope.GLOBAL),
        ])
        r = kb.search("ssrf")
        self.assertEqual(r[0].source, "a")  # maior overlap primeiro

    def test_remember_recall(self):
        kb = InMemoryKnowledge()
        self.assertTrue(kb.remember("Decisão: usar Podman, não Docker.", project_id="p1"))
        r = kb.recall("Podman Docker", project_id="p1")
        self.assertTrue(any("Podman" in c.text for c in r))
        # recall não cruza projetos
        self.assertEqual(kb.recall("Podman", project_id="p2"), [])


class TestSecretFilter(unittest.TestCase):
    def test_detects(self):  # 10
        self.assertTrue(looks_secret("AKIAIOSFODNN7EXAMPLE"))
        self.assertTrue(looks_secret("password: hunter2secret"))
        self.assertTrue(looks_secret("-----BEGIN RSA PRIVATE KEY-----"))
        self.assertFalse(looks_secret("isto é texto normal sobre bases de dados"))

    def test_remember_refuses_secret(self):
        kb = InMemoryKnowledge()
        self.assertFalse(kb.remember("api_key = sk-abcdefghij1234567890abcd", project_id="p"))
        self.assertEqual(kb.recall("api_key", project_id="p"), [])

    def test_select_context_redacts(self):
        chunks = [Chunk(text="o token é bearer: abcdef123456 fim", source="s", scope=Scope.GLOBAL)]
        block, _ = select_context(chunks)
        self.assertIn("«[redigido]»", block)
        self.assertNotIn("abcdef123456", block)

    def test_snake_case_secrets_caught(self):
        # regressão do BLOQUEADOR do verifier: nomes snake_case/UPPER_SNAKE
        for s in ["client_secret=abcdef123456", "DB_PASSWORD=Sup3rSecret!1",
                  "access_token: 9f8e7d6c5b4a3f2e", "SECRET_KEY = 'django-insecure-abcdefghij'",
                  "Authorization: Bearer 4f8b2c9e1a7d6f3b5c8e",
                  "STRIPE_SECRET_KEY=rk_live_51H8x9K2eZvKYlo2C000"]:
            self.assertTrue(looks_secret(s), f"não apanhou segredo: {s!r}")
        # sem falsos positivos em texto legítimo
        for s in ["author: alguém", "content_type: text", "title: Introdução ao SSRF"]:
            self.assertFalse(looks_secret(s), f"falso positivo: {s!r}")

    def test_extra_secret_shapes(self):
        # reforço pós-verifier: chave Anthropic e connection string com credenciais
        self.assertTrue(looks_secret("ANTHROPIC_KEY=sk-ant-api03-abcdefghij1234567890"))
        self.assertTrue(looks_secret("DATABASE_URL=postgres://user:hunter2Secret@db.internal:5432/app"))
        self.assertFalse(looks_secret("url: https://example.com/pagina"))   # sem credenciais embutidas


class TestContextCompaction(unittest.TestCase):
    def test_context_size_limit(self):  # 11
        chunks = [Chunk(text="x" * 1000, source=f"s{i}", scope=Scope.GLOBAL) for i in range(10)]
        block, sources = select_context(chunks, max_chars=1500, max_chunks=6)
        self.assertLessEqual(len(block), 1500 + 200)  # margem do header do 1º
        self.assertLessEqual(len(sources), 6)

    def test_source_provenance(self):  # 12
        chunks = [Chunk(text="conteúdo", source="hacktricks/ssrf.md", scope=Scope.GLOBAL,
                        collection="kb_hybrid", score=0.7)]
        block, sources = select_context(chunks)
        self.assertEqual(sources[0]["source"], "hacktricks/ssrf.md")
        self.assertEqual(sources[0]["scope"], "GLOBAL")
        self.assertIn("hacktricks/ssrf.md", block)


class TestQdrantClientOffline(unittest.TestCase):
    """Comportamento do QdrantKnowledge sem depender da rede (stubs)."""

    def test_unavailable_degrades(self):  # 2 + 3 (indisponível/timeout)
        kb = QdrantKnowledge(qdrant_url="http://127.0.0.1:9",  # porta morta
                             collection="kb_hybrid", embed_endpoint="http://127.0.0.1:9/x",
                             embed_model="bge-m3", timeout=0.5)
        self.assertFalse(kb.health()["available"])
        # ContextProvider nunca deve rebentar quando o RAG está em baixo
        cp = ContextProvider(Path("/tmp"), knowledge=kb, project_id="x")
        kc = cp.knowledge_context("qualquer coisa")
        self.assertFalse(kc["meta"]["available"])
        self.assertEqual(kc["block"], "")

    def test_reranking_reorders_and_topk(self):  # 8
        class Stub(QdrantKnowledge):
            def _embed(self, text): return [0.0] * 1024
            def _sparse(self, text): return None
            def _query_points(self, dense, sparse, flt, limit):
                return [{"id": i, "score": 1.0 - i * 0.1,
                         "payload": {"src": f"d{i}", "text": f"documento {i}"}} for i in range(5)]
            def _rerank(self, query, docs):
                return [0.1, 0.9, 0.2, 0.8, 0.0]  # d1 e d3 sobem
        kb = Stub(qdrant_url="http://x", collection="c", embed_endpoint="http://x",
                  embed_model="m", rerank_url="http://x/rr", top_k=2)
        r = kb.search("q")
        self.assertEqual(len(r), 2)                 # top_k aplicado
        self.assertEqual(r[0].source, "d1")         # rerank reordena
        self.assertEqual(r[1].source, "d3")

    def test_malformed_result_skipped(self):  # 9
        class Stub(QdrantKnowledge):
            def _embed(self, text): return [0.0]
            def _sparse(self, text): return None
            def _query_points(self, dense, sparse, flt, limit):
                return [{"id": 1, "payload": {}},                      # sem text -> ignora
                        {"id": 2, "payload": {"src": "ok", "text": "válido"}}]
            def _rerank(self, query, docs): return None
        kb = Stub(qdrant_url="http://x", collection="c", embed_endpoint="http://x", embed_model="m")
        r = kb.search("q")
        self.assertEqual([c.source for c in r], ["ok"])

    def test_build_knowledge_disabled(self):
        cfg = AgentConfig(state_root="/tmp/ktest")
        cfg.rag_enabled = False
        self.assertIsInstance(build_knowledge(cfg), NullKnowledge)

    def test_non_scoped_drops_private(self):
        # colecção não-scoped: um ponto com scope=PRIVATE de outro projeto NÃO deve sair
        class Stub(QdrantKnowledge):
            def _embed(self, text): return [0.0]
            def _sparse(self, text): return None
            def _query_points(self, dense, sparse, flt, limit):
                return [{"id": 1, "payload": {"src": "leak", "text": "segredo", "scope": "PRIVATE",
                                              "project_id": "outro"}},
                        {"id": 2, "payload": {"src": "ok", "text": "publico"}}]
            def _rerank(self, query, docs): return None
        kb = Stub(qdrant_url="http://x", collection="kb_hybrid", embed_endpoint="http://x",
                  embed_model="m", scoped=False)
        self.assertEqual([c.source for c in kb.search("q")], ["ok"])


class TestProjectIdentity(unittest.TestCase):
    def test_unique_per_path(self):
        from agent.context import default_project_id
        a = default_project_id(Path("/tmp/clients/acme/backend"))
        b = default_project_id(Path("/tmp/clients/other/backend"))
        self.assertNotEqual(a, b)              # basename igual, id diferente
        self.assertTrue(a.startswith("backend-"))

    def test_marker_file(self):
        import tempfile
        from agent.context import default_project_id
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / ".ai-project").write_text("acme-backend\n")
            self.assertEqual(default_project_id(Path(tmp)), "acme-backend")


@unittest.skipUnless(RAG_UP, RAG_WHY)
class TestQdrantIntegration(unittest.TestCase):
    """Integração real: colecção efémera com project_id/scope, prova isolamento em Qdrant."""

    @classmethod
    def setUpClass(cls):
        cls.coll = f"ai_isotest_{uuid.uuid4().hex[:8]}"
        creq = urllib.request.Request(
            f"{QDRANT}/collections/{cls.coll}",
            data=json.dumps({"vectors": {"size": 1024, "distance": "Cosine"}}).encode(),
            headers={"Content-Type": "application/json"}, method="PUT")
        urllib.request.urlopen(creq, timeout=20).read()
        # reusa o mesmo bge-m3 (nada de nova DB/embeddings)
        def emb(t): return _post(EMBED, {"model": "bge-m3", "input": t})["embeddings"][0]
        pts = [
            {"id": 1, "vector": emb("Project Alpha usa PostgreSQL."),
             "payload": {"src": "alpha/db", "text": "Project Alpha usa PostgreSQL.",
                         "project_id": "alpha", "scope": "PRIVATE"}},
            {"id": 2, "vector": emb("Project Beta usa SQLite."),
             "payload": {"src": "beta/db", "text": "Project Beta usa SQLite.",
                         "project_id": "beta", "scope": "PRIVATE"}},
        ]
        req = urllib.request.Request(
            f"{QDRANT}/collections/{cls.coll}/points?wait=true",
            data=json.dumps({"points": pts}).encode(),
            headers={"Content-Type": "application/json"}, method="PUT")
        urllib.request.urlopen(req, timeout=20).read()

    @classmethod
    def tearDownClass(cls):
        try:
            req = urllib.request.Request(f"{QDRANT}/collections/{cls.coll}", method="DELETE")
            urllib.request.urlopen(req, timeout=10).read()
        except Exception:
            pass

    def _kb(self):
        return QdrantKnowledge(qdrant_url=QDRANT, collection=self.coll, embed_endpoint=EMBED,
                               embed_model="bge-m3", vector_mode="single", scoped=True,
                               top_k=5, rerank_k=10, timeout=15)

    def test_health(self):
        self.assertTrue(self._kb().health()["available"])

    def test_isolation_real_qdrant(self):
        kb = self._kb()
        # scope de Alpha: encontra PostgreSQL e NÃO revela SQLite do Beta (PRIVATE)
        alpha = kb.search("qual a base de dados", project_id="alpha",
                          scopes=(Scope.GLOBAL, Scope.PROJECT, Scope.PRIVATE))
        texts = " ".join(c.text for c in alpha)
        self.assertIn("PostgreSQL", texts)
        self.assertNotIn("SQLite", texts)


class QueryBodyDegradation(unittest.TestCase):
    """Congela a construção do corpo do pedido Qdrant em `_query_points`. É o
    contrato da degradação que LUNA vive AGORA: `kb_hybrid` configurado como
    híbrido mas o serviço sparse (8092) em baixo -> `_sparse` devolve None ->
    tem de sair um corpo DENSO PURO (`using: dense`), nunca o corpo de fusão
    RRF com prefetch (que exige o vetor sparse e falharia ao vivo). Os stubs
    dos outros testes substituem `_query_points` inteiro, por isso este ramo
    ficava sem prova: uma regressão que enviasse o corpo de fusão com sparse
    None partia o RAG ao vivo e passava a suite."""

    def _captura_body(self, *, vector_mode, sparse):
        import agent.knowledge as K
        capturado = {}

        def fake_post(url, body, timeout, retries=1):
            capturado["url"] = url
            capturado["body"] = body
            return {"result": {"points": []}}

        orig = K._post
        K._post = fake_post
        try:
            kb = QdrantKnowledge(qdrant_url="http://x", collection="c",
                                 embed_endpoint="http://x", embed_model="m",
                                 vector_mode=vector_mode)
            kb._query_points([0.1] * 4, sparse, None, 24)
        finally:
            K._post = orig
        return capturado["body"]

    def test_hibrido_com_sparse_usa_fusao_rrf(self):
        body = self._captura_body(vector_mode="hybrid",
                                  sparse={"indices": [1], "values": [0.5]})
        self.assertIn("prefetch", body)
        usados = {p["using"] for p in body["prefetch"]}
        self.assertEqual(usados, {"dense", "sparse"})
        self.assertEqual(body["query"], {"fusion": "rrf"})

    def test_hibrido_sem_sparse_degrada_para_denso_puro(self):
        # sparse em baixo (_sparse -> None): NUNCA corpo de fusão, só denso.
        body = self._captura_body(vector_mode="hybrid", sparse=None)
        self.assertNotIn("prefetch", body)
        self.assertEqual(body.get("using"), "dense")
        self.assertEqual(body["query"], [0.1] * 4)

    def test_single_usa_vetor_nao_nomeado(self):
        body = self._captura_body(vector_mode="single", sparse=None)
        self.assertNotIn("prefetch", body)
        self.assertNotIn("using", body)          # colecção de vetor único
        self.assertEqual(body["query"], [0.1] * 4)


if __name__ == "__main__":
    unittest.main(verbosity=2)
