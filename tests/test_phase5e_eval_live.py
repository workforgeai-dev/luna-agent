"""Small live Phase 5E evaluation; skipped when local services are unavailable."""
from __future__ import annotations

import urllib.request

import pytest

import _env


def _up(url):
    try:
        urllib.request.urlopen(url, timeout=2).read()
        return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(
    not ((not _env.qdrant_unsafe_reason() and _up(f"{_env.QDRANT}/collections"))
         and _up("http://127.0.0.1:11434/api/tags")),
    reason="live Qdrant/Ollama indisponível")


def test_live_campaign_small_has_zero_temporal_or_cross_project_leaks():
    from agent.knowledge_eval import run_live_campaign
    out = run_live_campaign(qdrant_url=_env.QDRANT, sizes=(12,), k=5)
    assert out["status"] == "OK", out
    assert out["empty_collection_ok"] is True
    m = out["results"][0]["metrics"]
    assert m["stale_leakage"] == 0
    assert m["future_leakage"] == 0
    assert m["cross_project_leakage"] == 0
    assert 0.0 <= m["precision"] <= 1.0
    assert 0.0 <= m["recall"] <= 1.0
    assert m["latency_ms"]["p50"] >= 0
