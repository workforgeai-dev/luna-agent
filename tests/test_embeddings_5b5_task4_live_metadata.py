"""Optional real metadata probe for the local Ollama bge-m3.

This deliberately does NOT call `/api/embed`: it must not load the model or use
the GPU. It verifies only the provider-reported identity surface. Live vector
generation remains BLOCKED in Task 4.
"""
from __future__ import annotations

import urllib.request

import pytest

from agent.embeddings import CONTRACT_VERSION, OllamaEmbeddingProvider

from _env import REQUIRE_SERVICES, ollama_model, service_gate

OLLAMA = "http://127.0.0.1:11434"


def up() -> bool:
    try:
        urllib.request.urlopen(f"{OLLAMA}/api/tags", timeout=2).read()
        return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(
    not up() and not REQUIRE_SERVICES,
    reason="Ollama metadata endpoint indisponível (modo estrito falha, não salta)")


def test_real_bge_m3_metadata_identity_without_loading_model():
    # O endpoint pode responder sem o bge-m3 instalado: sonda-se o modelo, não
    # só o serviço. Local salta com razão; qualificação estrita falha.
    presente, why = ollama_model("bge-m3")
    service_gate(presente, why)
    p = OllamaEmbeddingProvider(
        endpoint=f"{OLLAMA}/api/embed", model="bge-m3", timeout=4)
    ident = p.identity()
    assert ident.model_id == "bge-m3"
    assert ident.provider == "ollama"
    assert ident.dim == 1024
    assert ident.contract_version == CONTRACT_VERSION
    assert ident.status.value == "PROVIDER_REPORTED"
    assert len(ident.model_digest) == 64
    # The provider itself never invoked /api/embed here.
