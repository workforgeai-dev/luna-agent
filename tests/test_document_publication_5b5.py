"""Secure DocumentStore -> PublicationOrchestrator integration (isolated).

Real Qdrant is used only with a unique temporary collection; no persistent
`ai_documents`, no live embedding provider, no real user document.
"""
from __future__ import annotations

import hashlib
import json
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import pytest

from agent.config import AgentConfig
from agent.documents import DocError, DocumentStore, build_document_store
from agent.embeddings import (
    EmbeddingBatch, EmbeddingModelIdentity, EmbeddingRequest, IdentityStatus,
    validate_vector,
)
from agent.project_binding import ProjectBindingIssuer
from agent.publication import PublicationOrchestrator
from agent.qdrant_admin import DocumentCollectionAdmin
from agent.qdrant_documents import QdrantDocuments

import _env  # noqa: E402

QDRANT = _env.QDRANT
DIGEST = "7" * 64
VEC = [0.001] * 1024


def q_ok():
    try:
        urllib.request.urlopen(f"{QDRANT}/collections", timeout=2).read()
        return True
    except Exception:
        return False


@pytest.fixture(autouse=True)
def _qdrant_gate():
    """Integração com Qdrant real: SKIP local com razão; FAIL com LUNA_REQUIRE_SERVICES."""
    _env.service_gate(q_ok(), _env.missing(f"Qdrant ({QDRANT})"))


def req(method, path, body=None):
    data = None if body is None else json.dumps(body).encode()
    r = urllib.request.Request(QDRANT + path, data=data, method=method,
                               headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=5) as f:
            return f.status, json.loads(f.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, {}


def drop(name):
    try:
        req("DELETE", f"/collections/{name}")
    except Exception:
        pass


class Provider:
    def __init__(self, fail=False):
        self.fail = fail
        self.identity_obj = EmbeddingModelIdentity(
            "bge-m3", DIGEST, provider="test",
            status=IdentityStatus.PROVIDER_REPORTED, observed_model="bge-m3")

    def identity(self):
        return self.identity_obj

    def embed(self, request: EmbeddingRequest):
        if self.fail:
            from agent.embeddings import EmbeddingUnavailable
            raise EmbeddingUnavailable("injected")
        vs = tuple(validate_vector(VEC) for _ in request.texts)
        return EmbeddingBatch(
            vs, self.identity_obj,
            tuple(hashlib.sha256(t.encode()).hexdigest() for t in request.texts),
            0, len(vs))


@pytest.fixture
def env(tmp_path):
    root = tmp_path / "workspace"
    root.mkdir()
    (root / "doc.md").write_text("# Doc\n\nO projeto Alpha usa PostgreSQL.\n", encoding="utf-8")
    cfg = AgentConfig(state_root=tmp_path / "state", knowledge_plane_enabled=True)
    coll = f"luna_5b5_ingest_{uuid.uuid4().hex[:8]}"
    DocumentCollectionAdmin(QdrantDocuments(QDRANT, timeout=5)).ensure(
        coll, allow_create=True)
    ds = DocumentStore(
        qdrant_url=QDRANT, embed_endpoint="http://127.0.0.1:9/api/embed",
        embed_model="bge-m3", state_dir=tmp_path / "docs", collection=coll,
        config=cfg, authorized_roots=(root,), task_id="t5",
        quarantine_dir=tmp_path / "quarantine",
        parser_workspace_root=tmp_path / "parser",
        embedding_provider=Provider(), allow_legacy=True)
    issuer = ProjectBindingIssuer(cfg, [root])
    b = issuer.issue(root, owner="alice", task_id="t5")
    yield {"root": root, "cfg": cfg, "coll": coll, "ds": ds, "b": b}
    drop(coll)


def test_ingest_bound_without_publish_stays_blocked(env):
    out = env["ds"].ingest_bound(env["root"] / "doc.md", binding=env["b"])
    assert out["state"] == "CLASSIFIED"
    assert out["publication"] == "BLOCKED"
    assert out["chunks"] >= 1


def test_ingest_bound_publishes_to_ready_after_verified_orchestrator(env):
    store = env["ds"]._knowledge_for(env["b"])
    orch = PublicationOrchestrator(
        store, QdrantDocuments(QDRANT, timeout=5),
        embedding_provider=Provider(), collection=env["coll"])
    env["ds"].publication_orchestrator = orch
    out = env["ds"].ingest_bound(
        env["root"] / "doc.md", binding=env["b"], publish_qdrant=True)
    assert out["state"] == "READY"
    assert out["publication"] == "READY"
    assert out["run_id"]
    assert store.get_document(env["b"], out["document_id"])["state"] == "READY"
    flt = {"project_id": env["b"].project_id,
           "document_id": out["document_id"],
           "version_id": out["version_id"],
           "publication_run_id": out["run_id"],
           "model_digest": DIGEST, "schema_version": 1}
    assert QdrantDocuments(QDRANT, timeout=5).count_exact(env["coll"], flt) >= 1


def test_ingest_bound_publication_failure_never_ready(env):
    store = env["ds"]._knowledge_for(env["b"])
    orch = PublicationOrchestrator(
        store, QdrantDocuments(QDRANT, timeout=5),
        embedding_provider=Provider(fail=True), collection=env["coll"])
    env["ds"].publication_orchestrator = orch
    out = env["ds"].ingest_bound(
        env["root"] / "doc.md", binding=env["b"], publish_qdrant=True)
    assert out["state"] != "READY"
    assert out["publication"] == "FAILED"
    assert store.get_document(env["b"], out["document_id"])["state"] != "READY"


def test_publication_requires_explicit_orchestrator(env):
    with pytest.raises(DocError):
        env["ds"].ingest_bound(
            env["root"] / "doc.md", binding=env["b"], publish_qdrant=True)


def test_production_factory_disables_legacy_ingest(tmp_path):
    root = tmp_path / "workspace"
    root.mkdir()
    cfg = AgentConfig(state_root=tmp_path / "state", knowledge_plane_enabled=False,
                      rag_enabled=True, memory_enabled=True,
                      documents_enabled=True, skills_enabled=True)
    ds = build_document_store(cfg)
    assert ds is not None and ds.allow_legacy is False
    with pytest.raises(DocError):
        ds.ingest(root / "x.md", project_id="p")


def test_retry_after_pre_begin_failure_is_a_real_retry(env):
    store = env["ds"]._knowledge_for(env["b"])
    bad = PublicationOrchestrator(
        store, QdrantDocuments(QDRANT, timeout=5),
        embedding_provider=Provider(fail=True), collection=env["coll"])
    env["ds"].publication_orchestrator = bad
    failed = env["ds"].ingest_bound(
        env["root"] / "doc.md", binding=env["b"], publish_qdrant=True)
    assert failed["state"] == "FAILED"
    assert failed["publication"] == "FAILED"
    env["ds"].publication_orchestrator = PublicationOrchestrator(
        store, QdrantDocuments(QDRANT, timeout=5),
        embedding_provider=Provider(), collection=env["coll"])
    retried = env["ds"].ingest_bound(
        env["root"] / "doc.md", binding=env["b"], publish_qdrant=True)
    assert retried["state"] == "READY"
    assert retried["publication"] == "READY"
