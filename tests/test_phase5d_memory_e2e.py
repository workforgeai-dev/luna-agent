"""Phase 5D live check: validity filtering, revalidation and tombstone on a
temporary real Qdrant collection with the real local bge-m3 provider."""
from __future__ import annotations

import time
import urllib.request
import uuid

import pytest

from agent.embeddings import OllamaEmbeddingProvider
from agent.memory import ACTIVE, TOMBSTONED, MemoryStore
from agent.memory_governance import consolidate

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
    not (_up(f"{OLLAMA}/api/tags") and (not _env.qdrant_unsafe_reason() and _up(f"{QDRANT}/collections"))),
    reason="live Ollama/Qdrant indisponível")


def _drop(name):
    try:
        urllib.request.urlopen(urllib.request.Request(
            f"{QDRANT}/collections/{name}", method="DELETE"), timeout=10).read()
    except Exception:
        pass


def test_live_validity_revalidation_and_tombstone(tmp_path):
    coll = f"luna_5d_mem_{uuid.uuid4().hex[:8]}"
    # 120s: a primeira chamada pode carregar bge-m3 (o teste não corre
    # durante um benchmark de GPU; ver AGENTS.md sobre recursos partilhados).
    provider = OllamaEmbeddingProvider(
        endpoint=f"{OLLAMA}/api/embed", model="bge-m3", timeout=120)
    st = MemoryStore(
        qdrant_url=QDRANT, embed_endpoint=f"{OLLAMA}/api/embed",
        embed_model="bge-m3", collection=coll, timeout=120,
        embedding_provider=provider)
    now = time.time()
    try:
        current = st.add("política actual de retenção de logs", project_id="p5d",
                         expires_at=now + 3600)
        stale = st.add("política obsoleta de retenção de logs", project_id="p5d",
                       expires_at=now - 1)
        future = st.add("política futura de retenção de logs", project_id="p5d",
                        valid_from=now + 3600)
        hits = st.search("política de retenção de logs", project_id="p5d", top_k=10)
        texts = [c.text for c in hits]
        assert any("actual" in t for t in texts)
        assert not any("obsoleta" in t for t in texts)
        assert not any("futura" in t for t in texts)
        assert all(c.mem_status == ACTIVE for c in hits)

        verified = st.revalidate(current.id, project_id="p5d", evidence={
            "source": "check:live", "observed_at": now,
            "content_hash": current.content_hash})
        assert verified["last_verified_at"] == pytest.approx(now)

        assert st.forget(current.id, project_id="p5d")
        assert st.inspect(current.id, project_id="p5d") is None
        tomb = st.get_tombstone(current.id, project_id="p5d")
        assert tomb and tomb["status"] == TOMBSTONED
        assert tomb["content"] == "" and tomb["text"] == ""
        assert st.writer.count(coll, {"must": [
            {"key": "mem_id", "match": {"value": current.id}},
            {"key": "project_id", "match": {"value": "p5d"}}]}) == 0
        assert st.writer.count(coll, {"must": [
            {"key": "tombstone_for", "match": {"value": current.id}},
            {"key": "project_id", "match": {"value": "p5d"}}]}) == 1
        # o item stale continua com o seu próprio estado, sem ser tocado
        assert st.inspect(stale.id, project_id="p5d")["status"] == "ACTIVE"
        assert st.inspect(future.id, project_id="p5d")["status"] == "ACTIVE"

        a = st.add("runtime usa Podman", project_id="p5d", subject="runtime",
                   confidence="USER_STATED")
        b = st.add("runtime usa Docker", project_id="p5d", subject="runtime",
                   confidence="USER_STATED")
        summary = consolidate(st, "p5d")
        assert summary["conflicts_unresolved"] >= 1
        persisted = st.inspect(a.id, project_id="p5d")["meta"]["conflicts"]
        assert any(c["a"] == a.id or c["b"] == a.id for c in persisted)
        assert st.inspect(b.id, project_id="p5d")["meta"]["conflicts"]
        before = len(persisted)
        consolidate(st, "p5d")
        assert len(st.inspect(a.id, project_id="p5d")["meta"]["conflicts"]) == before
    finally:
        _drop(coll)
