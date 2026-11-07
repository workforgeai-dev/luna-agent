"""Integration of the embedding contract into existing document/RAG boundaries.

No network or live model: the provider is a deterministic test double. The
production factories only construct the adapter (metadata probing is deferred).
"""
from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from agent.config import AgentConfig
from agent.embeddings import (
    EmbeddingBatch, EmbeddingModelIdentity, EmbeddingRequest, IdentityStatus,
    validate_vector,
)
from agent.knowledge import KnowledgeUnavailable, QdrantKnowledge
from agent.qstore import QdrantWriter

DIGEST = "d" * 64
VEC = [0.001] * 1024


class Provider:
    def __init__(self, fail=False):
        self.fail = fail
        self.identity_obj = EmbeddingModelIdentity(
            "bge-m3", DIGEST, provider="test", status=IdentityStatus.PROVIDER_REPORTED)

    def identity(self):
        return self.identity_obj

    def embed(self, request: EmbeddingRequest):
        if self.fail:
            from agent.embeddings import EmbeddingUnavailable
            raise EmbeddingUnavailable("injected")
        vectors = tuple(validate_vector(VEC) for _ in request.texts)
        return EmbeddingBatch(vectors, self.identity_obj,
                              tuple(hashlib.sha256(t.encode()).hexdigest()
                                    for t in request.texts), 0, len(vectors))


def test_qdrant_writer_uses_provider_and_never_falls_back():
    w = QdrantWriter(qdrant_url="http://127.0.0.1:9", embed_endpoint="x",
                     embed_model="bge-m3", embedding_provider=Provider())
    assert w.embed("hello") == VEC
    bad = QdrantWriter(qdrant_url="http://127.0.0.1:9", embed_endpoint="x",
                       embed_model="bge-m3", embedding_provider=Provider(fail=True))
    with pytest.raises(KnowledgeUnavailable):
        bad.embed("hello")


def test_qdrant_knowledge_uses_provider_for_query_embeddings():
    kb = QdrantKnowledge(qdrant_url="http://127.0.0.1:9", collection="x",
                         embed_endpoint="x", embed_model="bge-m3",
                         embedding_provider=Provider())
    assert kb._embed("hello") == VEC
    bad = QdrantKnowledge(qdrant_url="http://127.0.0.1:9", collection="x",
                          embed_endpoint="x", embed_model="bge-m3",
                          embedding_provider=Provider(fail=True))
    with pytest.raises(KnowledgeUnavailable):
        bad._embed("hello")


def test_production_factories_construct_provider_without_network(tmp_path):
    cfg = AgentConfig(state_root=tmp_path / "state", knowledge_plane_enabled=False,
                      rag_enabled=True, memory_enabled=True,
                      documents_enabled=True, skills_enabled=True)
    from agent.documents import build_document_store
    from agent.knowledge import build_knowledge
    from agent.memory import build_memory_store
    from agent.skills import build_skill_registry
    assert build_knowledge(cfg).embedding_provider is not None
    assert build_document_store(cfg).embedding_provider is not None
    assert build_memory_store(cfg).embedding_provider is not None
    assert build_skill_registry(cfg).embedding_provider is not None


def test_consumer_does_not_reprobe_identity_after_provider_batch():
    class Counting(Provider):
        def __init__(self):
            super().__init__()
            self.identity_calls = 0
        def identity(self):
            self.identity_calls += 1
            return super().identity()

    p = Counting()
    w = QdrantWriter(qdrant_url="http://127.0.0.1:9", embed_endpoint="x",
                     embed_model="bge-m3", embedding_provider=p)
    assert w.embed("hello") == VEC
    assert p.identity_calls == 0


def test_production_factory_wires_orchestrator_only_on_explicit_opt_in(tmp_path):
    from agent.documents import build_document_store, build_publication_orchestrator
    from agent.publication import PublicationOrchestrator
    cfg = AgentConfig(state_root=tmp_path / "state", knowledge_plane_enabled=False,
                      rag_enabled=True, memory_enabled=True,
                      documents_enabled=True, skills_enabled=True)
    default = build_document_store(cfg)
    assert default.publication_factory is None
    explicit = build_document_store(cfg, publication_enabled=True)
    assert explicit.publication_factory is not None
    assert explicit.publication_orchestrator is None
    made = build_publication_orchestrator(
        cfg, object(), embedding_provider=Provider(), client=object())
    assert isinstance(made, PublicationOrchestrator)
    assert made.model is None


def test_production_factory_forwards_explicit_publication_factory(tmp_path):
    from agent.documents import build_document_store
    cfg = AgentConfig(state_root=tmp_path / "state", knowledge_plane_enabled=False,
                      rag_enabled=True, memory_enabled=True,
                      documents_enabled=True, skills_enabled=True)
    marker = lambda store: "orchestrator"
    ds = build_document_store(cfg, publication_factory=marker)
    assert ds.publication_factory is marker
    assert ds.publication_orchestrator is None
