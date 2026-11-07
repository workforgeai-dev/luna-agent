"""Freeze A4: a versão activa de um documento é inequívoca. A perda do
manifesto não pode deixar chunks de uma versão antiga (ghosts) recuperáveis.

Teste REAL contra o Qdrant que o LUNA usa (não um mock), numa collection com
prefixo closeout0927_, removida no fim. Skip se o Qdrant/embed não responderem.

Cada teste usa a sua collection (`<prefixo>_<pid>_<uuid>`): duas suites em
paralelo no mesmo Qdrant (a do stop-hook e outra) apagavam a collection fixa
uma da outra a meio do teste e davam F espúrios.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
import urllib.request
import uuid
from pathlib import Path

from agent.config import AgentConfig
from agent.documents import DocError, DocumentStore, FAILED, READY, stable_id
from agent.knowledge import KnowledgeUnavailable

COLL = "closeout0927_freeze_docs"
PID = "rag-ghost"


def _coll_unica() -> str:
    return f"{COLL}_{os.getpid()}_{uuid.uuid4().hex[:8]}"


def _drop(cfg, coll: str) -> None:
    try:
        urllib.request.urlopen(urllib.request.Request(
            f"{cfg.qdrant_url}/collections/{coll}", method="DELETE"), timeout=8).read()
    except Exception:
        pass


def _varre_orfas(cfg) -> None:
    """Apaga as collections deste teste cujo processo dono já morreu (corrida
    morta por SIGKILL/timeout, sem chegar ao cleanup)."""
    try:
        cols = json.loads(urllib.request.urlopen(
            f"{cfg.qdrant_url}/collections", timeout=4).read())["result"]["collections"]
    except Exception:
        return
    for c in cols:
        partes = c["name"].removeprefix(COLL + "_").split("_")
        if c["name"].startswith(COLL + "_") and len(partes) == 2 and partes[0].isdigit() \
                and not Path(f"/proc/{partes[0]}").exists():
            _drop(cfg, c["name"])


def _qdrant_ok(cfg) -> bool:
    try:
        urllib.request.urlopen(f"{cfg.qdrant_url}/collections", timeout=4).read()
        urllib.request.urlopen(urllib.request.Request(
            cfg.embed_endpoint, data=b'{"model":"%s","input":"x"}' % cfg.embed_model.encode(),
            headers={"Content-Type": "application/json"}), timeout=8).read()
        return True
    except Exception:
        return False


@unittest.skipUnless(_qdrant_ok(AgentConfig()), "Qdrant/embed indisponíveis")
class VersaoActivaInequivoca(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _varre_orfas(AgentConfig())

    def setUp(self):
        self.cfg = AgentConfig()
        self.coll = os.environ.get("LUNA_TEST_A4_COLL") or _coll_unica()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = Path(self.tmp.name) / "state"
        _drop(self.cfg, self.coll)
        self.addCleanup(_drop, self.cfg, self.coll)

    def _store(self):
        return DocumentStore(qdrant_url=self.cfg.qdrant_url, embed_endpoint=self.cfg.embed_endpoint,
                             embed_model=self.cfg.embed_model, state_dir=self.state,
                             collection=self.coll, allow_legacy=True)

    def _doc(self, texto: str) -> Path:
        p = Path(self.tmp.name) / "manual.md"
        p.write_text(texto)
        return p

    def _search(self, store, q, doc_id):
        pts = store.writer.scroll(self.coll, {"must": [
            {"key": "document_id", "match": {"value": doc_id}}]}, limit=256)
        return pts

    def test_v1_depois_v2_so_v2_persiste(self):
        store = self._store()
        p = self._doc("# Manual Zeta\nO timeout de sessão é de 30 minutos.\n")
        r1 = store.ingest(p, project_id=PID)
        v1 = r1["doc_id"]
        p.write_text("# Manual Zeta\nO timeout de sessão passou a ser de 45 minutos.\n")
        r2 = store.ingest(p, project_id=PID)
        self.assertEqual(r2["doc_id"], v1)                     # mesmo path -> mesmo doc_id
        pts = self._search(store, "timeout", v1)
        versoes = {pt["payload"]["version"] for pt in pts}
        self.assertEqual(len(versoes), 1, f"ghosts: {versoes}")
        self.assertIn("45 minutos", " ".join(pt["payload"]["text"] for pt in pts))
        self.assertNotIn("30 minutos", " ".join(pt["payload"]["text"] for pt in pts))

    def test_manifesto_perdido_nao_deixa_ghosts(self):
        """O cenário central: v1 ingerida, manifesto apagado, v2 ingerida como
        se fosse a primeira vez. Sem a limpeza pós-upsert, v1 sobreviveria."""
        store = self._store()
        p = self._doc("# Doc\nValor antigo A1B2C3.\n")
        r1 = store.ingest(p, project_id=PID)
        doc_id = r1["doc_id"]
        # apaga o manifesto (simula perda de estado): a próxima ingestão vê prev=None
        store._manifest_path(PID).unlink()
        store2 = self._store()                                 # instância nova, manifesto vazio
        self.assertIsNone(store2.inspect(doc_id, PID))
        p.write_text("# Doc\nValor novo Z9Y8X7.\n")
        store2.ingest(p, project_id=PID)
        pts = self._search(store2, "valor", doc_id)
        versoes = {pt["payload"]["version"] for pt in pts}
        textos = " ".join(pt["payload"]["text"] for pt in pts)
        self.assertEqual(len(versoes), 1, f"ghosts após perda de manifesto: {versoes}")
        self.assertIn("Z9Y8X7", textos)
        self.assertNotIn("A1B2C3", textos)

    def test_reingest_forcado_mantem_uma_versao(self):
        store = self._store()
        p = self._doc("# Doc\nConteúdo estável.\n")
        r = store.ingest(p, project_id=PID)
        n1 = store.writer.count(self.coll, {"must": [
            {"key": "document_id", "match": {"value": r["doc_id"]}}]})
        store.ingest(p, project_id=PID, force=True)            # reindex sem mudar conteúdo
        n2 = store.writer.count(self.coll, {"must": [
            {"key": "document_id", "match": {"value": r["doc_id"]}}]})
        self.assertEqual(n1, n2, "reingest forçado duplicou chunks")

    def test_provenance_do_ponto_e_completa(self):
        store = self._store()
        p = self._doc("# Doc\nProveniência verificável.\n")
        r = store.ingest(p, project_id=PID)
        pt = self._search(store, "", r["doc_id"])[0]["payload"]
        for k in ("document_id", "project_id", "version", "hash", "source_path", "chunk_id"):
            self.assertIn(k, pt, f"falta {k} na proveniência")
        self.assertTrue(pt["chunk_id"].startswith(pt["version"] + ":"))

    def test_reinicio_ve_a_mesma_versao_activa(self):
        store = self._store()
        p = self._doc("# Doc\nprimeira B4D2.\n")
        r = store.ingest(p, project_id=PID)
        p.write_text("# Doc\nsegunda E5F6.\n")
        store.ingest(p, project_id=PID)
        novo = self._store()                                   # "reinício": instância nova
        pts = self._search(novo, "", r["doc_id"])
        versoes = {pt["payload"]["version"] for pt in pts}
        self.assertEqual(len(versoes), 1)
        self.assertIn("E5F6", " ".join(pt["payload"]["text"] for pt in pts))


@unittest.skipUnless(_qdrant_ok(AgentConfig()), "Qdrant/embed indisponíveis")
class SuitesParalelasNaoColidem(unittest.TestCase):
    """Regressão: duas execuções da classe real ao mesmo tempo, no mesmo
    Qdrant, passam ambas e não deixam collections. Com a collection fixa
    (LUNA_TEST_A4_COLL igual nas duas) uma apaga a da outra a meio."""
    def test_duas_execucoes_em_paralelo(self):
        env = {k: v for k, v in os.environ.items() if k != "LUNA_TEST_A4_COLL"}
        cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
               f"{__file__}::VersaoActivaInequivoca"]
        procs = [subprocess.Popen(cmd, cwd=Path(__file__).resolve().parents[1], env=env,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
                 for _ in range(2)]
        saidas = [p.communicate(timeout=300)[0] for p in procs]
        for p, out in zip(procs, saidas):
            self.assertEqual(p.returncode, 0, out[-2000:])
            self.assertIn("5 passed", out)
        cfg = AgentConfig()
        nomes = [c["name"] for c in json.loads(urllib.request.urlopen(
            f"{cfg.qdrant_url}/collections", timeout=4).read())["result"]["collections"]]
        for p in procs:
            self.assertFalse([n for n in nomes if n.startswith(f"{COLL}_{p.pid}_")],
                             f"collections de {p.pid} ficaram no Qdrant")


class _WriterQdrantEmBaixo:
    """Aceita embed/upsert mas o Qdrant «pisca» no delete pós-upsert."""
    def __init__(self):
        self.deletes = []
    def embed(self, text):
        return [0.0] * 8
    def ensure_collection(self, c):
        pass
    def upsert(self, c, points):
        self.upserted = points
    def count(self, c, flt=None):
        return 0
    def delete_by_filter(self, c, flt):
        self.deletes.append(flt)
        raise KnowledgeUnavailable("qdrant indisponível")


class FalhaNoDeletePosUpsert(unittest.TestCase):
    """A4, ramo de falha (sem Qdrant real): um documento que parseia a 0 chunks
    (`keep=[]`) mais falha do Qdrant no delete pós-upsert NÃO pode ficar READY
    com ghosts. `keep=[]` é falsy como «keep não fornecido» — a distinção tem
    de ser por sentinela, não por truthiness."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def _store(self):
        s = DocumentStore(qdrant_url="http://127.0.0.1:1",
                          embed_endpoint="http://127.0.0.1:1/api/embed", embed_model="x",
                          state_dir=Path(self.tmp.name) / "state", collection=COLL,
                          allow_legacy=True)
        s.writer = _WriterQdrantEmBaixo()
        return s

    def test_doc_sem_chunks_com_qdrant_em_baixo_falha_nao_fica_ready(self):
        s = self._store()
        p = Path(self.tmp.name) / "vazio.md"
        p.write_text("   \n\n   \n")            # parseia a 0 chunks de texto -> keep=[]
        with self.assertRaises(DocError):
            s.ingest(p, project_id=PID)
        doc_id = stable_id("doc", PID, str(p.resolve()))
        estado = s.inspect(doc_id, PID)
        self.assertEqual(estado["state"], FAILED, estado)
        self.assertNotEqual(estado["state"], READY)
        self.assertTrue(s.writer.deletes, "o delete pós-upsert tem de ter sido tentado")


if __name__ == "__main__":
    unittest.main()
