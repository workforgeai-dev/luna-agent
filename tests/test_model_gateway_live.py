"""Teste live opt-in contra o Ollama local. Não corre por omissão.

Uso:
    AI_GATEWAY_LIVE=1 AI_GATEWAY_LIVE_MODEL=qwen3:4b \
      python -m pytest tests/test_model_gateway_live.py -q -s

Não é um teste de qualidade do modelo; prova apenas que o caminho real
HTTP -> gateway -> resultado funciona e que os metadados são registados.
"""
from __future__ import annotations

import os

import pytest

from agent.config import AgentConfig
from agent.llm import LLM

LIVE = os.environ.get("AI_GATEWAY_LIVE") == "1"
pytestmark = pytest.mark.skipif(not LIVE, reason="AI_GATEWAY_LIVE=1 não definido")


def test_ollama_local_atraves_do_gateway():
    model = os.environ.get("AI_GATEWAY_LIVE_MODEL", "qwen3:4b")
    cfg = AgentConfig(governor_enabled=False)
    if os.environ.get("AI_LLM_ENDPOINT"):
        cfg.llm_endpoint = os.environ["AI_LLM_ENDPOINT"]
    cfg.model_general = model
    cfg.model_coding = model
    cfg.model_planner = model
    cfg.model_vision = model
    task = "vision" if "vl" in model.lower() else "general"
    llm = LLM(cfg)
    llm.set_task_id("live-gateway")
    out = llm.complete(
        [{"role": "user", "content": "Responde apenas: OK"}],
        task=task, temperature=0.0, max_tokens=256, timeout=180,
    )
    assert isinstance(out, str) and out.strip()
    summary = llm.inference_summary()
    assert summary["calls"] >= 1
    assert model in summary["by_model"]
    assert summary["by_status"].get("COMPLETED", 0) >= 1
    # o resultado é inferência, nunca evidência de conclusão
    assert all(r.get("trusted") is False for r in llm._inference)
