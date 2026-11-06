"""Phase 5B.5 Task 4: embedding contract and fake-transport provider tests.

These tests do not call the live Ollama `/api/embed`; they never load a model or
use the GPU. Live inference is a separate, explicitly blocked validation gate.
"""
from __future__ import annotations

import hashlib
import json
import math

import pytest

from agent.embeddings import (
    CONTRACT_VERSION,
    EmbeddingBatch,
    EmbeddingCancelled,
    EmbeddingError,
    EmbeddingIdentityChanged,
    EmbeddingModelIdentity,
    EmbeddingModelIncompatible,
    EmbeddingModelUnknown,
    EmbeddingRequest,
    EmbeddingResponseInvalid,
    EmbeddingTimeout,
    IdentityStatus,
    OllamaEmbeddingProvider,
    validate_batch,
    validate_vector,
)

DIGEST = "7907646426070047" + "0" * 48
OTHER = "a" * 64
VEC = [0.001] * 1024


class FakeTransport:
    def __init__(self, *, tags=None, show=None, embeddings=None,
                 tags_sequence=None, error=None):
        self.tags = tags if tags is not None else {
            "models": [{"name": "bge-m3:latest", "model": "bge-m3:latest",
                        "digest": DIGEST}]}
        self.show = show if show is not None else {
            "capabilities": ["embedding"],
            "model_info": {"bert.embedding_length": 1024,
                           "bert.context_length": 8192,
                           "bert.pooling_type": 2,
                           "tokenizer.ggml.model": "t5"}}
        self.embeddings = embeddings
        self.tags_sequence = tags_sequence
        self.error = error
        self.calls = []
        self.tags_calls = 0

    def get_json(self, url, timeout):
        self.calls.append(("GET", url))
        self.tags_calls += 1
        if self.tags_sequence is not None:
            return self.tags_sequence[min(self.tags_calls - 1,
                                          len(self.tags_sequence) - 1)]
        return self.tags

    def post_json(self, url, body, timeout):
        self.calls.append(("POST", url, body))
        if url.endswith("/api/show"):
            return self.show
        if url.endswith("/api/embed"):
            if self.error is not None:
                raise self.error
            if self.embeddings is not None:
                return self.embeddings
            return {"embeddings": [list(VEC) for _ in body.get("input", [])]}
        raise AssertionError(url)


def provider(transport=None, **kw):
    t = transport or FakeTransport()
    return OllamaEmbeddingProvider(
        endpoint="http://127.0.0.1:11434/api/embed", model="bge-m3",
        transport=t, **kw), t


def request(*texts, **kw):
    return EmbeddingRequest(texts=tuple(texts), **kw)


def test_valid_identity_is_provider_reported_digest_and_dim():
    p, t = provider()
    ident = p.identity()
    assert ident.model_id == "bge-m3"
    assert ident.model_digest == DIGEST
    assert ident.dim == 1024
    assert ident.status is IdentityStatus.PROVIDER_REPORTED
    assert ident.contract_version == CONTRACT_VERSION
    assert ident.tokenizer == "t5"
    assert ident.pooling == "provider_reported:2"
    assert ident.max_tokens == 8192


def test_valid_batch_is_count_checked_and_vector_validated():
    p, t = provider()
    batch = p.embed(request("alpha", "beta"))
    assert len(batch.vectors) == 2
    assert batch.batch_size == 2
    assert batch.identity.model_digest == DIGEST
    assert batch.input_hashes[0] == hashlib.sha256(b"alpha").hexdigest()
    # `truncate=false` makes truncation a provider error rather than a silent
    # shortened vector.
    embed_calls = [c for c in t.calls if c[0] == "POST" and c[1].endswith("/api/embed")]
    assert embed_calls and embed_calls[0][2]["truncate"] is False


def test_empty_and_excess_inputs_are_rejected():
    p, _ = provider()
    with pytest.raises(EmbeddingError):
        p.embed(EmbeddingRequest(texts=()))
    with pytest.raises(EmbeddingError):
        p.embed(request(""))
    with pytest.raises(EmbeddingError):
        p.embed(EmbeddingRequest(texts=tuple("x" for _ in range(33))))
    with pytest.raises(EmbeddingError):
        p.embed(request("x" * 24_001))


def test_missing_model_and_invalid_digest_are_unknown():
    p, _ = provider(FakeTransport(tags={"models": []}))
    with pytest.raises(EmbeddingModelUnknown):
        p.identity()
    p, _ = provider(FakeTransport(tags={"models": [
        {"name": "bge-m3", "model": "bge-m3", "digest": "short"}]}))
    with pytest.raises(EmbeddingModelUnknown):
        p.identity()


def test_wrong_dimension_missing_capability_and_model_swap_are_incompatible():
    bad_dim = {"capabilities": ["embedding"],
               "model_info": {"bert.embedding_length": 768}}
    p, _ = provider(FakeTransport(show=bad_dim))
    with pytest.raises(EmbeddingModelIncompatible):
        p.identity()
    no_cap = {"capabilities": ["completion"],
              "model_info": {"bert.embedding_length": 1024}}
    p, _ = provider(FakeTransport(show=no_cap))
    with pytest.raises(EmbeddingModelIncompatible):
        p.identity()
    other = {"models": [{"name": "other", "model": "other", "digest": DIGEST}]}
    p, _ = provider(FakeTransport(tags=other))
    with pytest.raises(EmbeddingModelUnknown):
        p.identity()


def test_vector_validation_rejects_bool_nan_inf_zero_and_dimension():
    for bad in ([True] * 1024, [0.0] * 1024, [float("nan")] * 1024,
                [float("inf")] * 1024, [0.1] * 10):
        with pytest.raises(EmbeddingResponseInvalid):
            validate_vector(bad)
    with pytest.raises(EmbeddingResponseInvalid):
        validate_vector([0.1] * 1023)


def test_malformed_partial_and_count_mismatch_are_rejected():
    p, _ = provider(FakeTransport(embeddings={"embeddings": [list(VEC)]}))
    with pytest.raises(EmbeddingError):
        p.embed(request("a", "b"))
    p, _ = provider(FakeTransport(embeddings={"embeddings": []}))
    with pytest.raises(EmbeddingResponseInvalid):
        p.embed(request("a"))
    p, _ = provider(FakeTransport(embeddings={"embeddings": [[0.1] * 1023]}))
    with pytest.raises(EmbeddingError):
        p.embed(request("a"))


def test_identity_change_during_batch_fails_closed():
    tags_a = {"models": [{"name": "bge-m3", "model": "bge-m3", "digest": DIGEST}]}
    tags_b = {"models": [{"name": "bge-m3", "model": "bge-m3", "digest": OTHER}]}
    p, _ = provider(FakeTransport(tags_sequence=[tags_a, tags_b]))
    with pytest.raises(EmbeddingIdentityChanged):
        p.embed(request("alpha"))


def test_timeout_cancellation_and_no_retry():
    p, t = provider(FakeTransport(error=EmbeddingTimeout("injected timeout")))
    with pytest.raises(EmbeddingTimeout):
        p.embed(request("alpha"))
    assert len([c for c in t.calls if c[1].endswith("/api/embed")]) == 1

    p, t = provider()
    with pytest.raises(EmbeddingCancelled):
        p.embed(request("alpha", cancel_check=lambda: True))
    assert not any(c[1].endswith("/api/embed") for c in t.calls)


def test_deadline_and_telemetry_do_not_expose_text():
    import time
    p, _ = provider()
    with pytest.raises(EmbeddingTimeout):
        p.embed(request("secret-alpha", deadline=time.monotonic() - 1))
    events = []
    p, _ = provider(emit=events.append)
    p.embed(request("secret-alpha", "secret-beta"))
    assert events
    blob = json.dumps(events)
    assert "secret-alpha" not in blob and "secret-beta" not in blob
    assert "model_digest" in blob and "batch_size" in blob


def test_identity_must_match_batch_and_status():
    p, _ = provider()
    ident = p.identity()
    batch = p.embed(request("alpha"))
    assert validate_batch(batch, identity=ident, expected_count=1).batch_size == 1
    wrong = EmbeddingModelIdentity("bge-m3", OTHER, status=IdentityStatus.PROVIDER_REPORTED)
    with pytest.raises(EmbeddingIdentityChanged):
        validate_batch(batch, identity=wrong, expected_count=1)
    for status in (IdentityStatus.DECLARED, IdentityStatus.UNKNOWN,
                   IdentityStatus.INCOMPATIBLE):
        with pytest.raises(EmbeddingModelUnknown):
            EmbeddingModelIdentity("bge-m3", DIGEST, status=status).validate()


def test_orchestrator_splits_publication_batches_at_provider_limit():
    from agent.embeddings import EmbeddingBatch, EmbeddingModelIdentity, IdentityStatus
    from agent.publication import PublicationOrchestrator

    ident = EmbeddingModelIdentity(
        "bge-m3", DIGEST, status=IdentityStatus.PROVIDER_REPORTED,
        provider="test", observed_model="bge-m3")

    class Provider:
        def __init__(self):
            self.sizes = []
        def identity(self):
            return ident
        def embed(self, request):
            self.sizes.append(len(request.texts))
            return EmbeddingBatch(
                vectors=tuple(tuple(VEC) for _ in request.texts),
                identity=ident,
                input_hashes=tuple(hashlib.sha256(t.encode()).hexdigest()
                                   for t in request.texts),
                latency_ms=0, batch_size=len(request.texts))

    p = Provider()
    orch = PublicationOrchestrator(None, None, embedding_provider=p,
                                   collection="ai_documents")
    class B:
        task_id = "t"
    rows = [(object(), f"text-{i}", "text") for i in range(33)]
    out = orch._embed_chunks(B(), rows)
    assert len(out) == 33
    assert p.sizes == [32, 1]
