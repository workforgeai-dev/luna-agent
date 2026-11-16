"""Phase 5B.5 Task 2: dedicated Qdrant document client.

Real Qdrant tests use uniquely named temporary collections and synthetic
vectors. No Ollama/model load, no `ai_documents`, no publication orchestration.
"""
from __future__ import annotations

import json
import math
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import pytest

from agent.qdrant_documents import (
    COLLECTION_ABSENT,
    DELETE_SCOPE_INCOMPLETE,
    INCOMPLETE_SCROLL,
    INVALID_PAYLOAD,
    INVALID_POINT,
    INVALID_VECTOR,
    PAGINATION_LIMIT,
    QDRANT_TIMEOUT,
    QDRANT_UNAVAILABLE,
    RESPONSE_INVALID,
    SCHEMA_MISMATCH,
    QdrantDocuments,
    QdrantDocumentError,
    make_point_id,
    identity_filter,
    validate_vector,
)
import _env  # noqa: E402

QDRANT = _env.QDRANT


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


def create_collection(name, *, dim=1024, distance="Cosine", indexes=True):
    status, body = req("PUT", f"/collections/{name}", {
        "vectors": {"size": dim, "distance": distance}})
    assert status == 200, body
    if indexes:
        for field in ("project_id", "scope", "document_id", "version_id",
                      "state", "content_hash", "chunk_id"):
            status, body = req(
                "PUT", f"/collections/{name}/index?wait=true",
                {"field_name": field, "field_schema": "keyword"})
            assert status == 200, body
    return name


def drop_collection(name):
    try:
        req("DELETE", f"/collections/{name}")
    except Exception:
        pass


@pytest.fixture
def coll():
    name = f"luna_5b5_task2_{uuid.uuid4().hex[:10]}"
    create_collection(name)
    yield name
    drop_collection(name)


def identity(**kw):
    base = {
        "project_id": "proj-task2",
        "document_id": "doc-task2",
        "version_id": "ver-task2",
        "publication_run_id": "run-task2",
        "model_digest": "d" * 64,
        "schema_version": 1,
    }
    base.update(kw)
    return base


def payload(**kw):
    base = {
        "project_id": "proj-task2",
        "scope": "PROJECT",
        "document_id": "doc-task2",
        "version_id": "ver-task2",
        "document_version": "v1",
        "content_hash": "a" * 64,
        "extracted_hash": "b" * 64,
        "chunk_id": "chunk-0",
        "ordinal": 0,
        "text_hash": "c" * 64,
        "page": 1,
        "section": "sec",
        "content_type": "text",
        "model_id": "bge-m3",
        "model_digest": "d" * 64,
        "schema_version": 1,
        "publication_run_id": "run-task2",
        "state": "PENDING",
    }
    base.update(kw)
    return base


def point(*, id=None, vec=None, **payload_kw):
    p = payload(**payload_kw)
    if id is None:
        id = make_point_id(
            p["project_id"], p["document_id"], p["version_id"],
            p["ordinal"], p["text_hash"], p["model_digest"],
            p["schema_version"])
    return {"id": id, "vector": vec or [0.001] * 1024, "payload": p}


def client():
    return QdrantDocuments(QDRANT, timeout=5)


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------


def test_inspect_schema_correct(coll):
    s = client().inspect_schema(coll)
    assert s.dim == 1024
    assert s.distance == "Cosine"
    assert s.named is False
    assert set(s.payload_indexes) == {
        "project_id", "scope", "document_id", "version_id", "state",
        "content_hash", "chunk_id"}


def test_collection_absent_and_unavailable():
    with pytest.raises(QdrantDocumentError) as e:
        client().inspect_schema("luna_5b5_task2_missing")
    assert e.value.code == COLLECTION_ABSENT
    with pytest.raises(QdrantDocumentError) as e:
        QdrantDocuments("http://127.0.0.1:9", timeout=0.2).inspect_schema("x")
    assert e.value.code in (QDRANT_UNAVAILABLE, QDRANT_TIMEOUT)


def test_wrong_dimension_distance_named_and_missing_indexes():
    n1 = f"luna_5b5_task2_{uuid.uuid4().hex[:8]}"
    create_collection(n1, dim=768)
    try:
        with pytest.raises(QdrantDocumentError) as e:
            client().inspect_schema(n1)
        assert e.value.code == SCHEMA_MISMATCH
    finally:
        drop_collection(n1)

    n2 = f"luna_5b5_task2_{uuid.uuid4().hex[:8]}"
    create_collection(n2, distance="Dot")
    try:
        with pytest.raises(QdrantDocumentError) as e:
            client().inspect_schema(n2)
        assert e.value.code == SCHEMA_MISMATCH
    finally:
        drop_collection(n2)

    n3 = f"luna_5b5_task2_{uuid.uuid4().hex[:8]}"
    req("PUT", f"/collections/{n3}", {"vectors": {"dense": {"size": 1024,
                                                           "distance": "Cosine"}}})
    try:
        with pytest.raises(QdrantDocumentError) as e:
            client().inspect_schema(n3)
        assert e.value.code == SCHEMA_MISMATCH
    finally:
        drop_collection(n3)

    n4 = f"luna_5b5_task2_{uuid.uuid4().hex[:8]}"
    create_collection(n4, indexes=False)
    try:
        with pytest.raises(QdrantDocumentError) as e:
            client().inspect_schema(n4)
        assert e.value.code == SCHEMA_MISMATCH
    finally:
        drop_collection(n4)


# ---------------------------------------------------------------------------
# Vector/ID/payload
# ---------------------------------------------------------------------------


def test_vector_validation():
    assert len(validate_vector([0.001] * 1024)) == 1024
    for bad in ([], [0.0] * 1024, [0.1] * 1023, [float("nan")] * 1024,
                [float("inf")] * 1024, ["x"] * 1024, [True] * 1024):
        with pytest.raises(QdrantDocumentError) as e:
            validate_vector(bad)
        assert e.value.code == INVALID_VECTOR


def test_point_id_deterministic_and_identity_sensitive():
    a = make_point_id("p", "d", "v", 4, "a" * 64, "b" * 64, 1)
    b = make_point_id("p", "d", "v", 4, "a" * 64, "b" * 64, 1)
    assert a == b
    assert a != make_point_id("p", "d", "v", 5, "a" * 64, "b" * 64, 1)
    assert a != make_point_id("p", "d", "v2", 4, "a" * 64, "b" * 64, 1)
    assert a != make_point_id("p", "d", "v", 4, "a" * 64, "c" * 64, 1)
    assert a != make_point_id("p", "d", "v", 4, "a" * 64, "b" * 64, 2)


def test_malformed_responses_fail_closed(monkeypatch):
    c = client()
    monkeypatch.setattr(c, "_request", lambda *a, **k: {})
    with pytest.raises(QdrantDocumentError) as e:
        c.inspect_schema("ai_documents")
    assert e.value.code == RESPONSE_INVALID
    monkeypatch.setattr(c, "_request", lambda *a, **k: {"result": {}})
    with pytest.raises(QdrantDocumentError) as e:
        c.count_exact("ai_documents", identity())
    assert e.value.code == RESPONSE_INVALID


def test_count_transport_failure_is_not_zero():
    c = QdrantDocuments("http://127.0.0.1:9", timeout=0.2)
    with pytest.raises(QdrantDocumentError) as e:
        c.count_exact("ai_documents", identity())
    assert e.value.code in (QDRANT_UNAVAILABLE, QDRANT_TIMEOUT)


def test_scroll_rejects_duplicate_and_nonprogress(monkeypatch):
    c = client()
    calls = {"n": 0}

    def duplicate(*args, **kwargs):
        calls["n"] += 1
        p = point()
        return type("P", (), {"points": [p, p], "next_offset": None})()

    monkeypatch.setattr(c, "scroll_page", duplicate)
    with pytest.raises(QdrantDocumentError) as e:
        c.scroll_all("ai_documents", identity())
    assert e.value.code == INCOMPLETE_SCROLL

    def nonprogress(*args, **kwargs):
        return type("P", (), {"points": [point()], "next_offset": "same"})()

    c2 = client()
    monkeypatch.setattr(c2, "scroll_page", nonprogress)
    with pytest.raises(QdrantDocumentError) as e:
        c2.scroll_all("ai_documents", identity(), page_size=1)
    assert e.value.code == INCOMPLETE_SCROLL


def test_upsert_rejects_ready_and_malformed_points(coll):
    with pytest.raises(QdrantDocumentError) as e:
        client().upsert_points(coll, [point(state="READY")])
    assert e.value.code == INVALID_PAYLOAD
    bad = point()
    bad["vector"] = [0.0] * 1024
    with pytest.raises(QdrantDocumentError) as e:
        client().upsert_points(coll, [bad])
    assert e.value.code == INVALID_VECTOR
    bad = point()
    del bad["payload"]["project_id"]
    with pytest.raises(QdrantDocumentError) as e:
        client().upsert_points(coll, [bad])
    assert e.value.code == INVALID_PAYLOAD
    bad = point()
    bad["id"] = "not-a-uuid"
    with pytest.raises(QdrantDocumentError) as e:
        client().upsert_points(coll, [bad])
    assert e.value.code == INVALID_POINT


# ---------------------------------------------------------------------------
# Count / scroll
# ---------------------------------------------------------------------------


def test_count_and_scroll_multi_page(coll):
    c = client()
    pts = [point(ordinal=i, text_hash=f"{i:064x}") for i in range(5)]
    c.upsert_points(coll, pts)
    assert c.count_exact(coll, identity()) == 5
    page = c.scroll_page(coll, identity(), limit=2)
    assert len(page.points) == 2
    assert page.next_offset is not None
    allp = c.scroll_all(coll, identity(), page_size=2, max_points=10)
    assert {p["id"] for p in allp} == {p["id"] for p in pts}


def test_count_empty_and_invalid_filters(coll):
    c = client()
    assert c.count_exact(coll, identity()) == 0
    for flt in ({}, {"project_id": "p"},
                identity(schema_version="1"), identity(project_id=7)):
        with pytest.raises(QdrantDocumentError) as e:
            c.count_exact(coll, flt)
        assert e.value.code == "INVALID_FILTER"


def test_scroll_invalid_offset():
    c = client()
    with pytest.raises(QdrantDocumentError) as e:
        c.scroll_page("ai_documents", identity(), offset={"bad": 1})
    assert e.value.code == RESPONSE_INVALID


def test_scroll_limits(coll):
    c = client()
    c.upsert_points(coll, [point(ordinal=i, text_hash=f"{i:064x}") for i in range(4)])
    with pytest.raises(QdrantDocumentError) as e:
        c.scroll_all(coll, identity(), page_size=1, max_points=2)
    assert e.value.code == PAGINATION_LIMIT
    with pytest.raises(QdrantDocumentError):
        c.scroll_page(coll, identity(), limit=0)


# ---------------------------------------------------------------------------
# Delete
# ---------------------------------------------------------------------------


def test_delete_exact_does_not_touch_other_version(coll):
    c = client()
    c.upsert_points(coll, [point(ordinal=0)])
    c.upsert_points(coll, [point(ordinal=0, version_id="other-version",
                                 publication_run_id="other-run")])
    c.delete_exact(coll, identity())
    assert c.count_exact(coll, identity()) == 0
    assert c.count_exact(coll, identity(version_id="other-version",
                                        publication_run_id="other-run")) == 1


def test_delete_scope_incomplete(coll):
    for flt in ({}, {"project_id": "p"}, identity(version_id=""),
                {k: v for k, v in identity().items() if k != "publication_run_id"}):
        with pytest.raises(QdrantDocumentError) as e:
            client().delete_exact(coll, flt)
        assert e.value.code == DELETE_SCOPE_INCOMPLETE


# ---------------------------------------------------------------------------
# Concurrency / real Qdrant behavior
# ---------------------------------------------------------------------------


def test_concurrent_identical_upserts_are_idempotent(coll):
    c = client()
    p = point()
    errors = []

    def worker():
        try:
            c.upsert_points(coll, [p])
        except Exception as e:  # pragma: no cover
            errors.append(e)

    ts = [threading.Thread(target=worker) for _ in range(6)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert not errors
    assert c.count_exact(coll, identity()) == 1
