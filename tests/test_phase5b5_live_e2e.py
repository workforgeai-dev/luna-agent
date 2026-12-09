"""Live Phase 5B.5 E2E: real bge-m3 + temporary Qdrant collection.

This test is skipped unless Ollama and Qdrant are available. It never creates or
modifies the persistent `ai_documents` collection and never publishes a real
user document.
"""
from __future__ import annotations

import json
import urllib.request
import uuid
from pathlib import Path

import pytest

from agent.config import AgentConfig
from agent.documents import DocumentStore
from agent.embeddings import OllamaEmbeddingProvider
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


def test_live_bound_ingest_to_persisted_ready(tmp_path):
    root = tmp_path / "workspace"
    root.mkdir()
    (root / "synthetic.md").write_text(
        "# Qualificação\n\nEste documento sintético qualifica embeddings reais.\n",
        encoding="utf-8")
    cfg = AgentConfig(state_root=tmp_path / "state", knowledge_plane_enabled=True)
    coll = f"luna_5b5_live_{uuid.uuid4().hex[:8]}"
    c = QdrantDocuments(QDRANT, timeout=30)
    DocumentCollectionAdmin(c).ensure(coll, allow_create=True)
    provider = OllamaEmbeddingProvider(
        endpoint=f"{OLLAMA}/api/embed", model="bge-m3", timeout=30)
    try:
        ds = DocumentStore(
            qdrant_url=QDRANT, embed_endpoint=f"{OLLAMA}/api/embed",
            embed_model="bge-m3", state_dir=tmp_path / "docs", collection=coll,
            config=cfg, authorized_roots=(root,), task_id="live-e2e",
            quarantine_dir=tmp_path / "quarantine",
            parser_workspace_root=tmp_path / "parser",
            embedding_provider=provider, allow_legacy=False)
        b = ProjectBindingIssuer(cfg, [root]).issue(
            root, owner="alice", task_id="live-e2e")
        store = ds._knowledge_for(b)
        orch = PublicationOrchestrator(
            store, c, embedding_provider=provider, collection=coll,
            embedding_timeout=120)
        ds.publication_orchestrator = orch
        out = ds.ingest_bound(
            root / "synthetic.md", binding=b, publish_qdrant=True)
        assert out["state"] == "READY"
        assert out["publication"] == "READY"
        assert out["run_id"]
        doc = store.get_document(b, out["document_id"])
        assert doc["state"] == "READY"
        assert doc["current_version_id"] == out["version_id"]
        flt = {"project_id": b.project_id, "document_id": out["document_id"],
               "version_id": out["version_id"],
               "publication_run_id": out["run_id"],
               "model_digest": provider.identity().model_digest,
               "schema_version": 1}
        assert c.count_exact(coll, flt) >= 1
        points = c.scroll_all(coll, flt, page_size=10, max_points=10,
                              with_vector=True)
        assert points
        for p in points:
            assert p["payload"]["embedding_contract_version"] == "embedding-v1"
            assert p["payload"]["model_digest"] == provider.identity().model_digest
            assert len(p["vector"]) == 1024
            assert any(float(x) != 0.0 for x in p["vector"])
    finally:
        _drop(coll)
