"""Telemetria de LLM por task (auditoria §21.5).

Verifica que `LLM.complete()` acumula metadados de custo (latência, tokens,
contagem de chamadas) sem NUNCA guardar prompts, respostas ou segredos, e que
o agregado sobrevive a erros de transporte. `urllib.request.urlopen` é mockado;
zero rede.
"""
from __future__ import annotations

import io
import json
import sys
import urllib.error
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent.config import AgentConfig  # noqa: E402
from agent.llm import LLM, LLMError  # noqa: E402


class _FakeResp:
    def __init__(self, payload: dict):
        self._data = json.dumps(payload).encode()

    def read(self):
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _mk_llm(monkeypatch, payload=None, *, raise_url=False):
    llm = LLM(AgentConfig())

    def fake_urlopen(req, timeout=None):
        if raise_url:
            raise urllib.error.URLError("connection refused")
        return _FakeResp(payload)

    monkeypatch.setattr("agent.llm.urllib.request.urlopen", fake_urlopen)
    return llm


_MSGS = [{"role": "user", "content": "SEGREDO api_key=sk-live-ABCDEF conteúdo do prompt"}]


def _payload(content="ok", usage=None):
    p = {"choices": [{"message": {"content": content}}]}
    if usage is not None:
        p["usage"] = usage
    return p


class TestTelemetryCaptura:
    def test_call_regista_latencia_e_tokens(self, monkeypatch):
        llm = _mk_llm(monkeypatch, _payload(usage={
            "prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20}))
        out = llm.complete(_MSGS, task="planning")
        assert out == "ok"
        s = llm.telemetry_summary()
        assert s["calls"] == 1 and s["errors"] == 0
        assert s["prompt_tokens"] == 12 and s["completion_tokens"] == 8
        assert s["total_tokens"] == 20
        assert s["latency_ms"] >= 0
        assert s["by_model"] == {llm.model_for("planning"): 1}

    def test_agrega_multiplas_chamadas(self, monkeypatch):
        llm = _mk_llm(monkeypatch, _payload(usage={
            "prompt_tokens": 5, "completion_tokens": 5, "total_tokens": 10}))
        llm.complete(_MSGS, task="planning")
        llm.complete(_MSGS, task="security")
        s = llm.telemetry_summary()
        assert s["calls"] == 2 and s["total_tokens"] == 20
        assert sum(s["by_model"].values()) == 2

    def test_usage_ausente_nao_inventa_tokens(self, monkeypatch):
        llm = _mk_llm(monkeypatch, _payload())          # sem `usage`
        llm.complete(_MSGS, task="general")
        s = llm.telemetry_summary()
        assert s["calls"] == 1
        assert s["prompt_tokens"] == 0 and s["total_tokens"] == 0

    def test_erro_de_transporte_conta_como_falha(self, monkeypatch):
        llm = _mk_llm(monkeypatch, raise_url=True)
        with pytest.raises(LLMError):
            llm.complete(_MSGS, task="planning")
        s = llm.telemetry_summary()
        assert s["calls"] == 1 and s["errors"] == 1
        assert s["total_tokens"] == 0

    def test_reset_limpa_acumulador(self, monkeypatch):
        llm = _mk_llm(monkeypatch, _payload(usage={"total_tokens": 3}))
        llm.complete(_MSGS, task="general")
        assert llm.telemetry_summary()["calls"] == 1
        llm.reset_telemetry()
        assert llm.telemetry_summary()["calls"] == 0
        assert llm.telemetry_summary()["total_tokens"] == 0


class TestTelemetriaNaoVazaConteudo:
    """A fronteira de dados: telemetria observa CUSTO, nunca CONTEÚDO."""

    def test_nenhum_prompt_ou_resposta_no_registo(self, monkeypatch):
        llm = _mk_llm(monkeypatch, _payload(
            content="RESPOSTA secreta password=hunter2",
            usage={"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}))
        llm.complete(_MSGS, task="planning")
        blob = json.dumps(llm._telemetry) + json.dumps(llm.telemetry_summary())
        # nada do prompt, da resposta ou de segredos entra na telemetria
        for leak in ("SEGREDO", "api_key", "sk-live", "conteúdo do prompt",
                     "RESPOSTA", "password", "hunter2"):
            assert leak not in blob, f"telemetria vazou: {leak!r}"

    def test_campos_do_registo_sao_so_metadados(self, monkeypatch):
        llm = _mk_llm(monkeypatch, _payload(usage={"total_tokens": 4}))
        llm.complete(_MSGS, task="planning")
        rec = llm._telemetry[0]
        assert set(rec) <= {"task", "model", "latency_ms", "ok",
                            "prompt_tokens", "completion_tokens", "total_tokens"}
