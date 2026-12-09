"""Phase 5C.2 real republish_required E2E (temporary Qdrant + real bge-m3)."""
from __future__ import annotations

import json
import urllib.request
import uuid
from pathlib import Path

import pytest

from agent.config import AgentConfig
from agent.documents import DocumentStore
from agent.embeddings import OllamaEmbeddingProvider
from agent.knowledge_governance import KnowledgeGovernance
from agent.project_binding import ProjectBindingIssuer
from agent.publication import PublicationOrchestrator
from agent.qdrant_admin import DocumentCollectionAdmin
from agent.qdrant_documents import QdrantDocuments

OLLAMA = "http://127.0.0.1:11434"
import _env  # noqa: E402

QDRANT = _env.QDRANT   # nunca o 6333 por omissão: ver _env.qdrant_unsafe_reason


def _up(url):
    try:
        urllib.request.urlopen(url, timeout=2).read()
        return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(
    not (_up(f"{OLLAMA}/api/tags")
         and (not _env.qdrant_unsafe_reason() and _up(f"{QDRANT}/collections"))),
    reason="live Ollama/Qdrant indisponível")


def _drop(name):
    try:
        urllib.request.urlopen(urllib.request.Request(
            f"{QDRANT}/collections/{name}", method="DELETE"), timeout=5).read()
    except Exception:
        pass


def test_real_republish_missing_point(tmp_path):
    root = tmp_path / "workspace"
    root.mkdir()
    text = "alpha"
    (root / "synthetic.md").write_text(text, encoding="utf-8")
    cfg = AgentConfig(state_root=tmp_path / "state", knowledge_plane_enabled=True)
    coll = f"luna_5c2_repair_{uuid.uuid4().hex[:8]}"
    c = QdrantDocuments(QDRANT, timeout=30)
    DocumentCollectionAdmin(c).ensure(coll, allow_create=True)
    provider = OllamaEmbeddingProvider(
        endpoint=f"{OLLAMA}/api/embed", model="bge-m3", timeout=30)
    try:
        ds = DocumentStore(
            qdrant_url=QDRANT, embed_endpoint=f"{OLLAMA}/api/embed",
            embed_model="bge-m3", state_dir=tmp_path / "docs", collection=coll,
            config=cfg, authorized_roots=(root,), task_id="5c2",
            quarantine_dir=tmp_path / "quarantine",
            parser_workspace_root=tmp_path / "parser",
            embedding_provider=provider, allow_legacy=False)
        b = ProjectBindingIssuer(cfg, [root]).issue(root, owner="alice", task_id="5c2")
        store = ds._knowledge_for(b)
        orch = PublicationOrchestrator(
            store, c, embedding_provider=provider, collection=coll,
            embedding_timeout=120)
        ds.publication_orchestrator = orch
        out = ds.ingest_bound(root / "synthetic.md", binding=b, publish_qdrant=True)
        assert out["state"] == "READY"
        run_id = out["run_id"]
        flt = {"project_id": b.project_id, "document_id": out["document_id"],
               "version_id": out["version_id"], "publication_run_id": run_id,
               "model_digest": provider.identity().model_digest, "schema_version": 1}
        initial = c.count_exact(coll, flt)
        assert initial >= 1
        points = c.scroll_all(coll, flt, page_size=10, max_points=10, with_vector=False)
        assert points
        victim = str(points[0]["id"])
        c.delete_point_ids(coll, [victim])
        assert c.count_exact(coll, flt) == initial - 1
        # Source chunks are synthetic and unchanged; exact text hash is checked
        # again by PublicationOrchestrator._validate_chunks.
        chunks = [{"ordinal": 0, "text": text, "content_type": "text"}]
        g = KnowledgeGovernance(store, qdrant=c)
        plan = g.reconciliation_plan(b, c, collection=coll)
        assert any(a["action"] == "republish_required" for a in plan["actions"])
        result = g.apply_republish_plan(b, plan, orch, {out["document_id"]: chunks}, c)
        assert result["verified"] is True and result["republished"] == 1
        assert c.count_exact(coll, flt) == initial
        repaired = c.scroll_all(coll, flt, page_size=10, max_points=10, with_vector=False)
        ids = {str(p["id"]) for p in repaired}
        assert victim in ids
        assert all(p["payload"].get("state") == "PENDING" for p in repaired)
        # Replay must not call the orchestrator again or duplicate points.
        replay = g.apply_republish_plan(b, plan, orch, {out["document_id"]: chunks}, c)
        assert replay["already_completed"] is True
        assert c.count_exact(coll, flt) == initial
        assert store.get_document(b, out["document_id"])["state"] == "READY"
    finally:
        _drop(coll)
