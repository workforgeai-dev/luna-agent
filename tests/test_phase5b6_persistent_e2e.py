"""Phase 5B.6 persistent synthetic E2E (real bge-m3 + persistent ai_documents).

This is intentionally not run unless Ollama/Qdrant are live. It never deletes
or recreates the collection; it removes only the exact synthetic run identity.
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
from agent.qdrant_documents import QdrantDocuments

OLLAMA = "http://127.0.0.1:11434"
import _env  # noqa: E402

QDRANT = _env.QDRANT   # nunca o 6333 por omissão: ver _env.qdrant_unsafe_reason
COLLECTION = "ai_documents"


def _up(url):
    try:
        urllib.request.urlopen(url, timeout=2).read()
        return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(
    not (_up(f"{OLLAMA}/api/tags") and (not _env.qdrant_unsafe_reason() and _up(f"{QDRANT}/collections"))),
    reason="live Ollama/Qdrant indisponível")


def _count(c, flt):
    return c.count_exact(COLLECTION, flt)


def _total(c):
    body = c._request("POST", f"/collections/{COLLECTION}/points/count",
                      {"exact": True})
    return body["result"]["count"]


def test_persistent_synthetic_e2e_returns_to_baseline(tmp_path):
    c = QdrantDocuments(QDRANT, timeout=30)
    schema = c.inspect_schema(COLLECTION)
    assert schema.dim == 1024 and schema.distance == "Cosine" and not schema.named
    baseline_total = _total(c)
    # Use a project identity that cannot collide with existing data.
    root = tmp_path / "workspace"
    root.mkdir()
    (root / "synthetic-phase5b6.md").write_text(
        "# Phase 5B.6\n\nSynthetic persistent qualification content.\n",
        encoding="utf-8")
    cfg = AgentConfig(state_root=tmp_path / "state", knowledge_plane_enabled=True)
    provider = OllamaEmbeddingProvider(
        endpoint=f"{OLLAMA}/api/embed", model="bge-m3", timeout=30)
    b = ProjectBindingIssuer(cfg, [root]).issue(
        root, owner="phase5b6", task_id="phase5b6")
    ds = DocumentStore(
        qdrant_url=QDRANT, embed_endpoint=f"{OLLAMA}/api/embed",
        embed_model="bge-m3", state_dir=tmp_path / "docs", collection=COLLECTION,
        config=cfg, authorized_roots=(root,), task_id="phase5b6",
        quarantine_dir=tmp_path / "quarantine",
        parser_workspace_root=tmp_path / "parser",
        embedding_provider=provider, allow_legacy=False)
    store = ds._knowledge_for(b)
    orch = PublicationOrchestrator(
        store, c, embedding_provider=provider, collection=COLLECTION,
        embedding_timeout=120)
    ds.publication_orchestrator = orch
    run_id = None
    try:
        out = ds.ingest_bound(
            root / "synthetic-phase5b6.md", binding=b, publish_qdrant=True)
        assert out["state"] == "READY", out
        assert out["publication"] == "READY"
        run_id = out["run_id"]
        doc = store.get_document(b, out["document_id"])
        assert doc["state"] == "READY"
        assert doc["current_version_id"] == out["version_id"]
        flt = {"project_id": b.project_id,
               "document_id": out["document_id"],
               "version_id": out["version_id"],
               "publication_run_id": run_id,
               "model_digest": provider.identity().model_digest,
               "schema_version": 1}
        assert _count(c, flt) >= 1
        pts = c.scroll_all(COLLECTION, flt, page_size=16, max_points=16,
                           with_vector=True)
        assert pts
        for p in pts:
            payload = p["payload"]
            assert payload["state"] == "PENDING"
            assert payload["embedding_contract_version"] == "embedding-v1"
            assert payload["model_digest"] == provider.identity().model_digest
            assert len(p["vector"]) == 1024
            assert all(isinstance(x, float) and abs(x) < 10 for x in p["vector"])
            assert any(x != 0.0 for x in p["vector"])
    finally:
        if run_id is not None:
            # Exact identity only; never collection-wide delete.
            c.delete_exact(COLLECTION, {
                "project_id": b.project_id,
                "document_id": out["document_id"],
                "version_id": out["version_id"],
                "publication_run_id": run_id,
                "model_digest": provider.identity().model_digest,
                "schema_version": 1,
            })
    assert _count(c, {
        "project_id": b.project_id,
        "document_id": out["document_id"],
        "version_id": out["version_id"],
        "publication_run_id": run_id,
        "model_digest": provider.identity().model_digest,
        "schema_version": 1}) == 0
    # Collection remains present and empty at its synthetic baseline.
    assert _total(c) == baseline_total
