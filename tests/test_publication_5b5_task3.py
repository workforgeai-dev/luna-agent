"""Phase 5B.5 Task 3: publication orchestrator and dedicated collection admin.

Real Qdrant collections are temporary and are removed after each test. No
persistent `ai_documents` is created and no live embedding model is used.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import textwrap
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import pytest

from agent.config import AgentConfig
from agent.embeddings import (
    EmbeddingBatch, EmbeddingModelIdentity, EmbeddingResponseInvalid,
    EmbeddingRequest, IdentityStatus, validate_vector,
)
from agent.knowledge_store import KnowledgeStore
from agent.project_binding import ProjectBindingIssuer
from agent.publication import ModelIdentity, OrchestrationError, PublicationOrchestrator
from agent.qdrant_admin import DocumentCollectionAdmin
from agent.qdrant_documents import (
    CollectionAbsent,
    QdrantDocumentError,
    QdrantDocuments,
    QdrantTimeout,
    SchemaMismatch,
    make_point_id,
)

import _env  # noqa: E402

QDRANT = _env.QDRANT
MODEL_DIGEST = "d" * 64


def q_ok():
    try:
        urllib.request.urlopen(f"{QDRANT}/collections", timeout=3).read()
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
        with urllib.request.urlopen(r, timeout=8) as f:
            return f.status, json.loads(f.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except Exception:
            return e.code, {}


def drop_collection(name):
    try:
        req("DELETE", f"/collections/{name}")
    except Exception:
        pass


def cfg(tmp_path):
    return AgentConfig(state_root=tmp_path / "state", knowledge_plane_enabled=True)


def workspace(tmp_path, name="workspace"):
    p = tmp_path / name
    p.mkdir(exist_ok=True)
    return p


@pytest.fixture
def coll():
    name = f"luna_5b5_task3_{uuid.uuid4().hex[:10]}"
    c = QdrantDocuments(QDRANT, timeout=5)
    DocumentCollectionAdmin(c).ensure(name, allow_create=True)
    yield name
    drop_collection(name)


@pytest.fixture
def data(tmp_path, coll):
    root = workspace(tmp_path)
    p = root / "doc.md"
    p.write_text("alpha beta", encoding="utf-8")
    s = KnowledgeStore(cfg(tmp_path), [root], task_id="t3")
    s.migrate()
    issuer = ProjectBindingIssuer(cfg(tmp_path), [root])
    b = issuer.issue(root, owner="alice", task_id="t3")
    src = s.register_source(b, kind="FILE", canonical_uri=f"file://{p}",
                            content_hash="a" * 64)
    doc = s.register_document(b, source_id=src["source_id"],
                              canonical_path=str(p), state="CLASSIFIED")
    ver = s.register_version(b, document_id=doc["document_id"],
                             content_hash="b" * 64, extracted_hash="c" * 64,
                             extractor="text", extractor_version="utf8",
                             state="CLASSIFIED")
    texts = ["alpha", "beta"]
    for i, text in enumerate(texts):
        s.register_chunk(b, version_id=ver["version_id"], ordinal=i,
                         text_hash=hashlib.sha256(text.encode()).hexdigest(),
                         page=i + 1, section="s", chunker_version="test")
    return {"root": root, "store": s, "binding": b, "doc": doc, "ver": ver,
            "chunks": [{"ordinal": i, "text": t, "content_type": "text"}
                       for i, t in enumerate(texts)], "coll": coll}


def vector_for(text):
    # Deterministic transport-only vector. This does NOT prove embedding
    # quality and is not a live ModelGateway integration.
    n = int(hashlib.sha256(text.encode()).hexdigest()[:8], 16)
    return [((n + i) % 17 + 1) / 1000.0 for i in range(1024)]


class DeterministicProvider:
    """Test-only provider. Clearly separate from live Ollama inference."""

    def __init__(self, fn=vector_for, model=None):
        base = model or ModelIdentity("bge-m3", MODEL_DIGEST, 1024)
        self.identity_obj = EmbeddingModelIdentity(
            model_id=base.model_id, model_digest=base.model_digest, dim=base.dim,
            provider="test", status=IdentityStatus.PROVIDER_REPORTED,
            observed_model=base.model_id, source="test")
        self.fn = fn

    def identity(self):
        return self.identity_obj

    def embed(self, request: EmbeddingRequest) -> EmbeddingBatch:
        vectors = tuple(validate_vector(self.fn(t), dim=self.identity_obj.dim)
                        for t in request.texts)
        hashes = tuple(hashlib.sha256(t.encode()).hexdigest() for t in request.texts)
        return EmbeddingBatch(vectors=vectors, identity=self.identity_obj,
                              input_hashes=hashes, latency_ms=0,
                              batch_size=len(vectors))


def make_orch(data, *, embedding_fn=vector_for, model=None):
    return PublicationOrchestrator(
        data["store"], QdrantDocuments(QDRANT, timeout=5),
        embedding_provider=DeterministicProvider(embedding_fn, model),
        collection=data["coll"], page_size=1)


def test_collection_admin_creates_exact_contract_and_validates(coll):
    c = QdrantDocuments(QDRANT, timeout=5)
    s = c.inspect_schema(coll)
    assert s.dim == 1024 and s.distance == "Cosine" and s.named is False
    assert set(s.payload_indexes) == {
        "project_id", "scope", "document_id", "version_id", "state",
        "content_hash", "chunk_id"}
    # Existing valid collection is never recreated/altered.
    assert DocumentCollectionAdmin(c).ensure(coll).collection == coll


def test_collection_admin_never_creates_implicitly():
    c = QdrantDocuments(QDRANT, timeout=5)
    name = f"luna_5b5_task3_absent_{uuid.uuid4().hex[:8]}"
    with pytest.raises(CollectionAbsent):
        DocumentCollectionAdmin(c).ensure(name, allow_create=False)


def test_collection_admin_rejects_wrong_schema_without_repair():
    name = f"luna_5b5_task3_wrong_{uuid.uuid4().hex[:8]}"
    status, _ = req("PUT", f"/collections/{name}", {"vectors": {"size": 768, "distance": "Cosine"}})
    assert status == 200
    try:
        with pytest.raises(SchemaMismatch):
            DocumentCollectionAdmin(QdrantDocuments(QDRANT, timeout=5)).ensure(name)
    finally:
        drop_collection(name)


def test_valid_publication_reaches_ready_after_independent_verification(data):
    o = make_orch(data)
    result = o.publish(data["binding"], data["doc"]["document_id"],
                       data["ver"]["version_id"], data["chunks"])
    assert result.state == "READY"
    assert result.chunks == 2
    doc = data["store"].get_document(data["binding"], data["doc"]["document_id"])
    ver = data["store"].get_version(data["binding"], data["ver"]["version_id"])
    run = data["store"].get_publication(data["binding"], result.run_id)
    assert doc["state"] == "READY"
    assert doc["current_version_id"] == data["ver"]["version_id"]
    assert ver["state"] == "VERIFIED"
    assert run["state"] == "VERIFIED"
    # Real Qdrant has exactly the expected points and the audit log verifies.
    flt = {"project_id": data["binding"].project_id,
           "document_id": data["doc"]["document_id"],
           "version_id": data["ver"]["version_id"],
           "publication_run_id": result.run_id,
           "model_digest": MODEL_DIGEST, "schema_version": 1}
    assert QdrantDocuments(QDRANT, timeout=5).count_exact(data["coll"], flt) == 2
    assert data["store"].verify_audit_chain()["events"] >= 5


def test_idempotent_publication_does_not_duplicate_or_false_ready(data):
    o = make_orch(data)
    first = o.publish(data["binding"], data["doc"]["document_id"],
                      data["ver"]["version_id"], data["chunks"])
    second = o.publish(data["binding"], data["doc"]["document_id"],
                       data["ver"]["version_id"], data["chunks"])
    assert first.state == second.state == "READY"
    assert second.skipped is True
    flt = {"project_id": data["binding"].project_id,
           "document_id": data["doc"]["document_id"],
           "version_id": data["ver"]["version_id"],
           "publication_run_id": first.run_id,
           "model_digest": MODEL_DIGEST, "schema_version": 1}
    assert QdrantDocuments(QDRANT, timeout=5).count_exact(data["coll"], flt) == 2


def test_document_without_chunks_fails_closed_without_run(data):
    with pytest.raises(OrchestrationError):
        make_orch(data).publish(data["binding"], data["doc"]["document_id"],
                                data["ver"]["version_id"], [])
    assert data["store"].get_document(
        data["binding"], data["doc"]["document_id"])["state"] == "CLASSIFIED"
    assert data["store"].status()["counts"].get("publication_runs", 0) == 0


def test_chunk_hash_divergence_fails_before_durable_intent(data):
    bad = [dict(c) for c in data["chunks"]]
    bad[0]["text"] = "tampered"
    with pytest.raises(OrchestrationError):
        make_orch(data).publish(data["binding"], data["doc"]["document_id"],
                                data["ver"]["version_id"], bad)
    assert data["store"].get_document(
        data["binding"], data["doc"]["document_id"])["state"] == "CLASSIFIED"


def test_invalid_vector_fails_before_publication_intent(data):
    with pytest.raises(OrchestrationError):
        make_orch(data, embedding_fn=lambda _t: [0.0] * 1024).publish(
            data["binding"], data["doc"]["document_id"],
            data["ver"]["version_id"], data["chunks"])
    assert data["store"].status()["counts"].get("publication_runs", 0) == 0


def test_invalid_model_identity_rejected(data):
    for model in (ModelIdentity("bge-m3", MODEL_DIGEST, 512),
                  ModelIdentity("", MODEL_DIGEST, 1024)):
        with pytest.raises(OrchestrationError):
            make_orch(data, model=model).publish(
                data["binding"], data["doc"]["document_id"],
                data["ver"]["version_id"], data["chunks"])


def test_missing_schema_and_wrong_schema_fail_without_ready(data):
    absent = f"luna_5b5_task3_absent_{uuid.uuid4().hex[:8]}"
    o = PublicationOrchestrator(
        data["store"], QdrantDocuments(QDRANT, timeout=5),
        embedding_provider=DeterministicProvider(vector_for),
        collection=absent)
    with pytest.raises(CollectionAbsent):
        o.publish(data["binding"], data["doc"]["document_id"],
                  data["ver"]["version_id"], data["chunks"])
    assert data["store"].get_document(
        data["binding"], data["doc"]["document_id"])["state"] == "CLASSIFIED"

    wrong = f"luna_5b5_task3_wrong_{uuid.uuid4().hex[:8]}"
    req("PUT", f"/collections/{wrong}", {"vectors": {"size": 768, "distance": "Cosine"}})
    try:
        o2 = PublicationOrchestrator(
            data["store"], QdrantDocuments(QDRANT, timeout=5),
            embedding_provider=DeterministicProvider(vector_for),
            collection=wrong)
        with pytest.raises(SchemaMismatch):
            o2.publish(data["binding"], data["doc"]["document_id"],
                       data["ver"]["version_id"], data["chunks"])
        assert data["store"].get_document(
            data["binding"], data["doc"]["document_id"])["state"] == "CLASSIFIED"
    finally:
        drop_collection(wrong)


def test_expired_binding_cannot_publish_or_finalize(data):
    # Issue an expired binding for the same project/state root and prove the
    # store rejects it before any run.
    root = data["root"]
    expired = ProjectBindingIssuer(data["store"].config, [root]).issue(
        root, owner="alice", task_id="t3", ttl=0.01)
    time.sleep(0.03)
    with pytest.raises(Exception):
        make_orch(data).publish(expired, data["doc"]["document_id"],
                                data["ver"]["version_id"], data["chunks"])
    assert data["store"].status()["counts"].get("publication_runs", 0) == 0


def test_partial_and_extra_points_never_become_ready(data):
    class Partial(PublicationOrchestrator):
        def _verify(self, run, manifest):
            self.client.delete_exact(self.collection, {
                "project_id": run["project_id"],
                "document_id": run["document_id"],
                "version_id": run["version_id"],
                "publication_run_id": run["run_id"],
                "model_digest": run["model_digest"],
                "schema_version": run["schema_version"],
            })
            return super()._verify(run, manifest)

    with pytest.raises(OrchestrationError):
        Partial(data["store"], QdrantDocuments(QDRANT, timeout=5),
                embedding_provider=DeterministicProvider(vector_for),
                collection=data["coll"]).publish(
            data["binding"], data["doc"]["document_id"],
            data["ver"]["version_id"], data["chunks"])
    assert data["store"].get_document(
        data["binding"], data["doc"]["document_id"])["state"] != "READY"


def test_qdrant_timeout_after_intent_fails_closed(data):
    class TimeoutClient(QdrantDocuments):
        def upsert_points(self, collection, points, **kw):
            raise QdrantTimeout("injected timeout")

    o = PublicationOrchestrator(
        data["store"], TimeoutClient(QDRANT, timeout=5),
        embedding_provider=DeterministicProvider(vector_for),
        collection=data["coll"])
    with pytest.raises(OrchestrationError):
        o.publish(data["binding"], data["doc"]["document_id"],
                  data["ver"]["version_id"], data["chunks"])
    doc = data["store"].get_document(data["binding"], data["doc"]["document_id"])
    assert doc["state"] == "FAILED"
    runs = data["store"].status()["counts"].get("publication_runs", 0)
    assert runs == 1
    run = data["store"].get_publication_by_key(
        data["binding"], data["store"]._publication_key(
            data["binding"].project_id, data["doc"]["document_id"],
            data["ver"]["version_id"], data["coll"], 1, MODEL_DIGEST))
    assert run["state"] in ("FAILED", "COMPENSATING", "COMPENSATED")


def begin_and_upsert(data, o, *, state="UPSERTED", partial=False,
                     chunks=None):
    """Simulate a process crash at a durable boundary."""
    chunks = chunks or data["chunks"]
    doc = data["store"].get_document(data["binding"], data["doc"]["document_id"])
    ver = data["store"].get_version(data["binding"], data["ver"]["version_id"])
    rows = o._validate_chunks(data["binding"], doc, ver, chunks)
    embedded = o._embed_chunks(data["binding"], rows)
    manifest = o._manifest(data["binding"], doc, ver, embedded, o.model)
    run = data["store"].begin_publication(
        data["binding"], document_id=data["doc"]["document_id"],
        version_id=data["ver"]["version_id"], collection=data["coll"],
        schema_version=1, model_id="bge-m3", model_digest=MODEL_DIGEST,
        dim=1024, expected_points=len(manifest.points),
        expected_ids_hash=manifest.expected_ids_hash,
        expected_payload_hash=manifest.expected_payload_hash)
    data["store"].update_document_state(
        data["binding"], data["doc"]["document_id"], "INDEXING")
    data["store"].update_version_state(
        data["binding"], data["ver"]["version_id"], "INDEXING")
    run = data["store"].transition_publication(
        data["binding"], run["run_id"], "PREPARED", "UPSERTING")
    points = []
    chosen = manifest.points[:1] if partial else manifest.points
    for p in chosen:
        q = {"id": p["id"], "vector": p["vector"], "payload": dict(p["payload"])}
        q["payload"]["publication_run_id"] = run["run_id"]
        points.append(q)
    o.client.upsert_points(data["coll"], points)
    run = data["store"].transition_publication(
        data["binding"], run["run_id"], "UPSERTING", "UPSERTED")
    if state == "VERIFYING":
        run = data["store"].transition_publication(
            data["binding"], run["run_id"], "UPSERTED", "VERIFYING")
    return run, manifest


def test_recovery_after_complete_upsert_verifies_before_ready(data):
    o = make_orch(data)
    run, _ = begin_and_upsert(data, o, state="VERIFYING")
    assert data["store"].get_document(
        data["binding"], data["doc"]["document_id"])["state"] == "INDEXING"
    result = o.recover(data["binding"], run["run_id"], data["chunks"])
    assert result.state == "READY"
    assert data["store"].get_document(
        data["binding"], data["doc"]["document_id"])["state"] == "READY"
    assert data["store"].get_publication(
        data["binding"], run["run_id"])["state"] == "VERIFIED"


def test_partial_upsert_recovery_compensates_and_never_ready(data):
    o = make_orch(data)
    run, _ = begin_and_upsert(data, o, partial=True)
    with pytest.raises(OrchestrationError):
        o.recover(data["binding"], run["run_id"], data["chunks"])
    current = data["store"].get_publication(data["binding"], run["run_id"])
    assert current["state"] == "COMPENSATED"
    assert data["store"].get_document(
        data["binding"], data["doc"]["document_id"])["state"] != "READY"
    flt = {"project_id": data["binding"].project_id,
           "document_id": data["doc"]["document_id"],
           "version_id": data["ver"]["version_id"],
           "publication_run_id": run["run_id"],
           "model_digest": MODEL_DIGEST, "schema_version": 1}
    assert QdrantDocuments(QDRANT, timeout=5).count_exact(data["coll"], flt) == 0


def test_compensation_deletes_only_exact_run_identity(data):
    o = make_orch(data)
    run, manifest = begin_and_upsert(data, o, state="VERIFYING")
    foreign = {"id": make_point_id(
        data["binding"].project_id, data["doc"]["document_id"],
        data["ver"]["version_id"], 99, "e" * 64, MODEL_DIGEST, 1),
        "vector": vector_for("foreign"),
        "payload": {"project_id": data["binding"].project_id,
                    "scope": "PROJECT", "document_id": data["doc"]["document_id"],
                    "version_id": data["ver"]["version_id"],
                    "document_version": data["ver"]["version"],
                    "content_hash": data["ver"]["content_hash"],
                    "extracted_hash": data["ver"]["extracted_hash"],
                    "chunk_id": "foreign-chunk", "ordinal": 99,
                    "text_hash": "e" * 64, "page": 1, "section": "s",
                    "content_type": "text", "model_id": "bge-m3",
                    "model_digest": MODEL_DIGEST, "schema_version": 1,
                    "publication_run_id": "foreign-run", "state": "PENDING"}}
    o.client.upsert_points(data["coll"], [foreign])
    # Corrupt one run point so verification fails and compensation runs.
    o.client.delete_exact(data["coll"], {
        "project_id": data["binding"].project_id,
        "document_id": data["doc"]["document_id"],
        "version_id": data["ver"]["version_id"],
        "publication_run_id": run["run_id"],
        "model_digest": MODEL_DIGEST, "schema_version": 1})
    with pytest.raises(OrchestrationError):
        o.recover(data["binding"], run["run_id"], data["chunks"])
    foreign_flt = {"project_id": data["binding"].project_id,
                   "document_id": data["doc"]["document_id"],
                   "version_id": data["ver"]["version_id"],
                   "publication_run_id": "foreign-run",
                   "model_digest": MODEL_DIGEST, "schema_version": 1}
    assert QdrantDocuments(QDRANT, timeout=5).count_exact(
        data["coll"], foreign_flt) == 1


def test_old_run_cannot_finalize_after_newer_publication_epoch(data):
    o = make_orch(data)
    old, _ = begin_and_upsert(data, o, state="VERIFYING")
    # A second version/publication intent advances the document fence.
    ver2 = data["store"].register_version(
        data["binding"], document_id=data["doc"]["document_id"],
        content_hash="e" * 64, extracted_hash="f" * 64,
        extractor="text", extractor_version="utf8", state="CLASSIFIED")
    data["store"].register_chunk(
        data["binding"], version_id=ver2["version_id"], ordinal=0,
        text_hash=hashlib.sha256(b"new").hexdigest(), page=1, section="s")
    data["store"].begin_publication(
        data["binding"], document_id=data["doc"]["document_id"],
        version_id=ver2["version_id"], collection=data["coll"],
        schema_version=1, model_id="bge-m3", model_digest=MODEL_DIGEST,
        dim=1024, expected_points=1, expected_ids_hash="a" * 64,
        expected_payload_hash="b" * 64)
    with pytest.raises(Exception):
        data["store"]._finalize_publication(
            data["binding"], old["run_id"], expected_version_id=data["ver"]["version_id"])
    assert data["store"].get_document(
        data["binding"], data["doc"]["document_id"])["state"] != "READY"


def test_new_binding_generation_blocks_old_run(data):
    o = make_orch(data)
    run, _ = begin_and_upsert(data, o)
    # Reissue a newer binding for the same project.
    new_b = ProjectBindingIssuer(data["store"].config, [data["root"]]).issue(
        data["root"], owner="alice", task_id="t3")
    data["store"].register_binding(new_b)
    with pytest.raises(Exception):
        data["store"].transition_publication(
            data["binding"], run["run_id"], "UPSERTED", "VERIFYING")
    assert data["store"].get_document(
        new_b, data["doc"]["document_id"])["state"] != "READY"


def test_cross_project_binding_cannot_publish(data, tmp_path):
    other = workspace(tmp_path, "other")
    ob = ProjectBindingIssuer(data["store"].config, [other]).issue(
        other, owner="alice", task_id="t3-other")
    with pytest.raises(Exception):
        make_orch(data).publish(ob, data["doc"]["document_id"],
                                data["ver"]["version_id"], data["chunks"])
    assert data["store"].get_document(
        data["binding"], data["doc"]["document_id"])["state"] == "CLASSIFIED"


def test_late_write_after_compensation_never_becomes_ready(data):
    o = make_orch(data)
    run, manifest = begin_and_upsert(data, o, partial=True)
    with pytest.raises(OrchestrationError):
        o.recover(data["binding"], run["run_id"], data["chunks"])
    # A late write arriving after compensation is not promoted by state alone.
    p = manifest.points[0]
    late = {"id": p["id"], "vector": p["vector"], "payload": dict(p["payload"])}
    late["payload"]["publication_run_id"] = run["run_id"]
    o.client.upsert_points(data["coll"], [late])
    result = o.recover(data["binding"], run["run_id"], data["chunks"])
    assert result.state == "COMPENSATED"
    assert data["store"].get_document(
        data["binding"], data["doc"]["document_id"])["state"] != "READY"
    flt = {"project_id": data["binding"].project_id,
           "document_id": data["doc"]["document_id"],
           "version_id": data["ver"]["version_id"],
           "publication_run_id": run["run_id"],
           "model_digest": MODEL_DIGEST, "schema_version": 1}
    assert QdrantDocuments(QDRANT, timeout=5).count_exact(data["coll"], flt) == 0


def test_two_concurrent_publications_same_version_do_not_create_false_ready(data):
    o1 = make_orch(data)
    o2 = make_orch(data)
    barrier = threading.Barrier(2)
    results = []
    errors = []

    def worker(o):
        barrier.wait()
        try:
            results.append(o.publish(data["binding"], data["doc"]["document_id"],
                                     data["ver"]["version_id"], data["chunks"]))
        except Exception as e:
            errors.append(e)

    threads = [threading.Thread(target=worker, args=(o,)) for o in (o1, o2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results or errors
    assert any(r.state == "READY" for r in results)
    doc = data["store"].get_document(data["binding"], data["doc"]["document_id"])
    assert doc["state"] == "READY"
    flt = {"project_id": data["binding"].project_id,
           "document_id": data["doc"]["document_id"],
           "version_id": data["ver"]["version_id"],
           "publication_run_id": results[0].run_id,
           "model_digest": MODEL_DIGEST, "schema_version": 1}
    assert QdrantDocuments(QDRANT, timeout=5).count_exact(data["coll"], flt) == 2


def test_extra_point_after_upsert_fails_closed(data):
    class Extra(PublicationOrchestrator):
        def _verify(self, run, manifest):
            p = manifest.points[0]
            payload = dict(p["payload"])
            payload.update(ordinal=99, text_hash="e" * 64, chunk_id="extra")
            payload["publication_run_id"] = run["run_id"]
            extra = {"id": make_point_id(
                payload["project_id"], payload["document_id"], payload["version_id"],
                99, "e" * 64, MODEL_DIGEST, 1),
                "vector": vector_for("extra"), "payload": payload}
            self.client.upsert_points(self.collection, [extra])
            return super()._verify(run, manifest)

    with pytest.raises(OrchestrationError):
        Extra(data["store"], QdrantDocuments(QDRANT, timeout=5),
              embedding_provider=DeterministicProvider(vector_for),
              collection=data["coll"]).publish(
            data["binding"], data["doc"]["document_id"],
            data["ver"]["version_id"], data["chunks"])
    assert data["store"].get_document(
        data["binding"], data["doc"]["document_id"])["state"] != "READY"


def test_finalization_sqlite_failure_never_produces_ready(data, monkeypatch):
    o = make_orch(data)
    def fail(*a, **k):
        raise RuntimeError("injected SQLite failure")
    monkeypatch.setattr(data["store"], "_finalize_publication", fail)
    with pytest.raises(OrchestrationError):
        o.publish(data["binding"], data["doc"]["document_id"],
                  data["ver"]["version_id"], data["chunks"])
    assert data["store"].get_document(
        data["binding"], data["doc"]["document_id"])["state"] != "READY"


def test_audit_failure_rolls_back_ready(data, monkeypatch):
    o = make_orch(data)
    original = data["store"]._append_audit_conn
    def fail_ready(conn, key, actor, action, entity_kind, entity_id, **kw):
        if action == "document.state.READY":
            raise RuntimeError("injected audit failure")
        return original(conn, key, actor, action, entity_kind, entity_id, **kw)
    monkeypatch.setattr(data["store"], "_append_audit_conn", fail_ready)
    with pytest.raises(OrchestrationError):
        o.publish(data["binding"], data["doc"]["document_id"],
                  data["ver"]["version_id"], data["chunks"])
    assert data["store"].get_document(
        data["binding"], data["doc"]["document_id"])["state"] != "READY"


def test_sigkill_after_upsert_recovers_and_never_false_ready(data, tmp_path):
    """Real child process is SIGKILLed after durable UPSERTED state."""
    script = tmp_path / "crash_child.py"
    script.write_text(textwrap.dedent("""
        import json, sys, time
        from pathlib import Path
        from agent.config import AgentConfig
        from agent.knowledge_store import KnowledgeStore
        from agent.project_binding import ProjectBinding
        from agent.embeddings import (EmbeddingBatch, EmbeddingModelIdentity,
            EmbeddingRequest, IdentityStatus, validate_vector)
        from agent.publication import PublicationOrchestrator
        from agent.qdrant_documents import QdrantDocuments
        class P:
            def __init__(self):
                self.i = EmbeddingModelIdentity("bge-m3", "d" * 64,
                    provider="test", status=IdentityStatus.PROVIDER_REPORTED)
            def identity(self): return self.i
            def embed(self, req):
                vs = tuple(validate_vector([1.0] + [0.0] * 1023) for _ in req.texts)
                return EmbeddingBatch(vs, self.i,
                    tuple(__import__("hashlib").sha256(t.encode()).hexdigest()
                          for t in req.texts), 0, len(vs))
        cfg = AgentConfig(state_root=Path(sys.argv[1]), knowledge_plane_enabled=True)
        root = Path(sys.argv[2]); coll = sys.argv[3]
        b = ProjectBinding.from_dict(json.loads(sys.argv[4]))
        doc_id, ver_id = sys.argv[5], sys.argv[6]
        chunks = json.loads(sys.argv[7])
        s = KnowledgeStore(cfg, [root], task_id="t3")
        o = PublicationOrchestrator(s, QdrantDocuments(__import__("os").environ["AI_QDRANT_URL"], timeout=5),
            embedding_provider=P(), collection=coll)
        doc = s.get_document(b, doc_id); ver = s.get_version(b, ver_id)
        rows = o._validate_chunks(b, doc, ver, chunks)
        embedded = o._embed_chunks(b, rows)
        m = o._manifest(b, doc, ver, embedded, o.model)
        run = s.begin_publication(b, document_id=doc_id, version_id=ver_id,
            collection=coll, schema_version=1, model_id="bge-m3",
            model_digest="d" * 64, dim=1024, expected_points=len(m.points),
            expected_ids_hash=m.expected_ids_hash,
            expected_payload_hash=m.expected_payload_hash)
        s.update_document_state(b, doc_id, "INDEXING")
        s.update_version_state(b, ver_id, "INDEXING")
        run = s.transition_publication(b, run["run_id"], "PREPARED", "UPSERTING")
        pts = []
        for p in m.points:
            q = {"id": p["id"], "vector": p["vector"], "payload": dict(p["payload"])}
            q["payload"]["publication_run_id"] = run["run_id"]
            pts.append(q)
        o.client.upsert_points(coll, pts)
        s.transition_publication(b, run["run_id"], "UPSERTING", "UPSERTED")
        print("CRASH_READY", flush=True)
        time.sleep(60)
    """), encoding="utf-8")
    env = dict(os.environ)
    env["PYTHONPATH"] = str(Path.cwd())
    env["AI_QDRANT_URL"] = QDRANT       # o filho usa o mesmo Qdrant do teste
    proc = subprocess.Popen(
        [sys.executable, str(script), str(data["store"].config.state_root),
         str(data["root"]), data["coll"], json.dumps(data["binding"].to_dict()),
         data["doc"]["document_id"], data["ver"]["version_id"],
         json.dumps(data["chunks"])],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
        cwd=str(Path.cwd()))
    try:
        line = proc.stdout.readline()
        assert line.strip() == "CRASH_READY", (line, proc.stderr.read())
        proc.kill()
        proc.wait(timeout=10)
    finally:
        if proc.poll() is None:
            proc.kill()
    # The parent did not observe a READY transition; recovery must verify.
    run = data["store"].get_publication_by_key(
        data["binding"], data["store"]._publication_key(
            data["binding"].project_id, data["doc"]["document_id"],
            data["ver"]["version_id"], data["coll"], 1, MODEL_DIGEST))
    assert run["state"] == "UPSERTED"
    assert data["store"].get_document(
        data["binding"], data["doc"]["document_id"])["state"] == "INDEXING"
    result = make_orch(data).recover(data["binding"], run["run_id"], data["chunks"])
    assert result.state == "READY"
    assert data["store"].get_document(
        data["binding"], data["doc"]["document_id"])["state"] == "READY"


def test_recovery_of_prepared_run_without_points_compensates(data):
    o = make_orch(data)
    doc = data["store"].get_document(data["binding"], data["doc"]["document_id"])
    ver = data["store"].get_version(data["binding"], data["ver"]["version_id"])
    rows = o._validate_chunks(data["binding"], doc, ver, data["chunks"])
    embedded = o._embed_chunks(data["binding"], rows)
    manifest = o._manifest(data["binding"], doc, ver, embedded, o.model)
    run = data["store"].begin_publication(
        data["binding"], document_id=data["doc"]["document_id"],
        version_id=data["ver"]["version_id"], collection=data["coll"],
        schema_version=1, model_id="bge-m3", model_digest=MODEL_DIGEST,
        dim=1024, expected_points=len(manifest.points),
        expected_ids_hash=manifest.expected_ids_hash,
        expected_payload_hash=manifest.expected_payload_hash)
    with pytest.raises(OrchestrationError):
        o.recover(data["binding"], run["run_id"], data["chunks"])
    assert data["store"].get_publication(
        data["binding"], run["run_id"])["state"] == "COMPENSATED"
    assert data["store"].get_document(
        data["binding"], data["doc"]["document_id"])["state"] != "READY"


def test_recovery_is_idempotent_after_ready(data):
    o = make_orch(data)
    run, _ = begin_and_upsert(data, o, state="VERIFYING")
    first = o.recover(data["binding"], run["run_id"], data["chunks"])
    second = o.recover(data["binding"], run["run_id"], data["chunks"])
    assert first.state == second.state == "READY"
    assert data["store"].get_publication(
        data["binding"], run["run_id"])["state"] == "VERIFIED"
    assert data["store"].get_document(
        data["binding"], data["doc"]["document_id"])["state"] == "READY"


def test_compensating_run_requires_successful_exact_cleanup(data):
    o = make_orch(data)
    run, manifest = begin_and_upsert(data, o, state="VERIFYING")
    # Move to COMPENSATING without deleting, as a crash during compensation.
    data["store"].transition_publication(
        data["binding"], run["run_id"], "VERIFYING", "FAILED")
    data["store"].transition_publication(
        data["binding"], run["run_id"], "FAILED", "COMPENSATING")
    result = o.recover(data["binding"], run["run_id"], data["chunks"])
    assert result.state == "COMPENSATED"
    assert data["store"].get_publication(
        data["binding"], run["run_id"])["state"] == "COMPENSATED"
    flt = {"project_id": data["binding"].project_id,
           "document_id": data["doc"]["document_id"],
           "version_id": data["ver"]["version_id"],
           "publication_run_id": run["run_id"],
           "model_digest": MODEL_DIGEST, "schema_version": 1}
    assert QdrantDocuments(QDRANT, timeout=5).count_exact(data["coll"], flt) == 0


def test_audit_head_write_failure_rolls_back_ready(data, monkeypatch):
    o = make_orch(data)
    def fail_head(*a, **k):
        raise RuntimeError("injected audit head failure")
    monkeypatch.setattr(data["store"], "_write_audit_head", fail_head)
    with pytest.raises(Exception):
        o.publish(data["binding"], data["doc"]["document_id"],
                  data["ver"]["version_id"], data["chunks"])
    # The head is part of the finalization protocol: no READY may survive a
    # failed anchor write. The failure occurs at the first durable intent here.
    assert data["store"].get_document(
        data["binding"], data["doc"]["document_id"])["state"] != "READY"
    assert data["store"].status()["counts"].get("publication_runs", 0) == 0


def test_finalization_head_failure_cannot_commit_ready(data, monkeypatch):
    o = make_orch(data)
    original = data["store"]._write_audit_head
    def fail_if_ready(conn=None):
        if conn is not None:
            row = conn.execute(
                "SELECT state FROM documents WHERE document_id=?",
                (data["doc"]["document_id"],)).fetchone()
            if row is not None and row["state"] == "READY":
                raise RuntimeError("injected final head failure")
        return original(conn=conn)
    monkeypatch.setattr(data["store"], "_write_audit_head", fail_if_ready)
    with pytest.raises(OrchestrationError):
        o.publish(data["binding"], data["doc"]["document_id"],
                  data["ver"]["version_id"], data["chunks"])
    assert data["store"].get_document(
        data["binding"], data["doc"]["document_id"])["state"] != "READY"


def test_replay_after_point_loss_invalidates_ready(data):
    o = make_orch(data)
    first = o.publish(data["binding"], data["doc"]["document_id"],
                      data["ver"]["version_id"], data["chunks"])
    flt = {"project_id": data["binding"].project_id,
           "document_id": data["doc"]["document_id"],
           "version_id": data["ver"]["version_id"],
           "publication_run_id": first.run_id,
           "model_digest": MODEL_DIGEST, "schema_version": 1}
    QdrantDocuments(QDRANT, timeout=5).delete_exact(data["coll"], flt)
    with pytest.raises(OrchestrationError):
        o.publish(data["binding"], data["doc"]["document_id"],
                  data["ver"]["version_id"], data["chunks"])
    assert data["store"].get_document(
        data["binding"], data["doc"]["document_id"])["state"] != "READY"


def test_tampered_advisory_epoch_cannot_revive_stale_run(data):
    o = make_orch(data)
    old, _ = begin_and_upsert(data, o, state="VERIFYING")
    ver2 = data["store"].register_version(
        data["binding"], document_id=data["doc"]["document_id"],
        content_hash="e" * 64, extracted_hash="f" * 64,
        extractor="text", extractor_version="utf8", state="CLASSIFIED")
    data["store"].register_chunk(
        data["binding"], version_id=ver2["version_id"], ordinal=0,
        text_hash=hashlib.sha256(b"new").hexdigest(), page=1, section="s")
    data["store"].begin_publication(
        data["binding"], document_id=data["doc"]["document_id"],
        version_id=ver2["version_id"], collection=data["coll"],
        schema_version=1, model_id="bge-m3", model_digest=MODEL_DIGEST,
        dim=1024, expected_points=1, expected_ids_hash="a" * 64,
        expected_payload_hash="b" * 64)
    # publication_epoch is advisory and intentionally outside the document
    # MAC. Tampering it must not make the old run newest.
    con = sqlite3.connect(data["store"].db_path)
    try:
        con.execute("UPDATE documents SET publication_epoch=? WHERE document_id=?",
                    (old["fence"], data["doc"]["document_id"]))
        con.commit()
    finally:
        con.close()
    with pytest.raises(Exception):
        data["store"]._finalize_publication(
            data["binding"], old["run_id"], expected_version_id=data["ver"]["version_id"])
    assert data["store"].get_document(
        data["binding"], data["doc"]["document_id"])["state"] != "READY"


def test_stale_recovery_does_not_mutate_newer_run(data):
    o = make_orch(data)
    old, _ = begin_and_upsert(data, o, state="VERIFYING")
    ver2 = data["store"].register_version(
        data["binding"], document_id=data["doc"]["document_id"],
        content_hash="e" * 64, extracted_hash="f" * 64,
        extractor="text", extractor_version="utf8", state="CLASSIFIED")
    data["store"].register_chunk(
        data["binding"], version_id=ver2["version_id"], ordinal=0,
        text_hash=hashlib.sha256(b"new").hexdigest(), page=1, section="s")
    new = data["store"].begin_publication(
        data["binding"], document_id=data["doc"]["document_id"],
        version_id=ver2["version_id"], collection=data["coll"],
        schema_version=1, model_id="bge-m3", model_digest=MODEL_DIGEST,
        dim=1024, expected_points=1, expected_ids_hash="a" * 64,
        expected_payload_hash="b" * 64)
    with pytest.raises(OrchestrationError):
        o.recover(data["binding"], old["run_id"], data["chunks"])
    assert data["store"].get_publication(
        data["binding"], old["run_id"])["state"] == "ABORTED_STALE"
    assert data["store"].get_publication(
        data["binding"], new["run_id"])["state"] == "PREPARED"
    assert data["store"].get_document(
        data["binding"], data["doc"]["document_id"])["state"] == "INDEXING"


def test_publication_persists_embedding_contract_identity(data):
    o = make_orch(data)
    result = o.publish(data["binding"], data["doc"]["document_id"],
                       data["ver"]["version_id"], data["chunks"])
    flt = {"project_id": data["binding"].project_id,
           "document_id": data["doc"]["document_id"],
           "version_id": data["ver"]["version_id"],
           "publication_run_id": result.run_id,
           "model_digest": MODEL_DIGEST, "schema_version": 1}
    points = QdrantDocuments(QDRANT, timeout=5).scroll_all(
        data["coll"], flt, page_size=10, max_points=10, with_vector=False)
    assert len(points) == 2
    identities = {(p["payload"]["model_id"], p["payload"]["model_digest"],
                   p["payload"]["embedding_contract_version"],
                   p["payload"]["embedding_normalization"],
                   p["payload"]["embedding_pooling"]) for p in points}
    assert len(identities) == 1
    assert identities.pop()[0:3] == (
        "bge-m3", MODEL_DIGEST, "embedding-v1")


def test_embedding_provider_failure_creates_no_run(data):
    class Failing(DeterministicProvider):
        def embed(self, request):
            from agent.embeddings import EmbeddingUnavailable
            raise EmbeddingUnavailable("injected provider failure")

    o = PublicationOrchestrator(
        data["store"], QdrantDocuments(QDRANT, timeout=5),
        embedding_provider=Failing(), collection=data["coll"])
    with pytest.raises(OrchestrationError):
        o.publish(data["binding"], data["doc"]["document_id"],
                  data["ver"]["version_id"], data["chunks"])
    assert data["store"].status()["counts"].get("publication_runs", 0) == 0
    assert data["store"].get_document(
        data["binding"], data["doc"]["document_id"])["state"] == "CLASSIFIED"


def test_embedding_identity_change_during_publish_is_rejected(data):
    class Changing(DeterministicProvider):
        def embed(self, request):
            batch = super().embed(request)
            from dataclasses import replace
            from agent.embeddings import EmbeddingModelIdentity, IdentityStatus
            other = EmbeddingModelIdentity(
                "bge-m3", "e" * 64, status=IdentityStatus.PROVIDER_REPORTED,
                provider="test", observed_model="bge-m3")
            return replace(batch, identity=other)

    o = PublicationOrchestrator(
        data["store"], QdrantDocuments(QDRANT, timeout=5),
        embedding_provider=Changing(), collection=data["coll"])
    with pytest.raises(OrchestrationError):
        o.publish(data["binding"], data["doc"]["document_id"],
                  data["ver"]["version_id"], data["chunks"])
    assert data["store"].status()["counts"].get("publication_runs", 0) == 0
