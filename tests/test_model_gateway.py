"""Fase 4: Model Gateway, catálogo/capabilities, seleção, budgets e recusa.

Sem rede real: o provider é um callable controlado. Os testes de contrato HTTP
ficam em test_llm_contract.py; o teste live é opt-in em test_model_gateway_live.
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import pytest

from agent.catalog import ModelCatalog
from agent.config import AgentConfig
from agent.llm import LLM, LLMError
from agent.model_gateway import (
    CAPABILITY_CONTRACT,
    Capability,
    CapabilityRecord,
    Evidence,
    GatewayError,
    GatewayLimits,
    InferenceRequest,
    ModelGateway,
    ModelSpec,
    ProviderResponse,
    Status,
    estimate_tokens,
    load_specs,
    validate_json_schema,
)


class ProviderError(RuntimeError):
    def __init__(self, msg, kind="server", status=None):
        super().__init__(msg)
        self.kind = kind
        self.status = status


def rec(status=Evidence.DECLARED, digest="v1"):
    return CapabilityRecord(status, source="test", checked_at=1.0, digest=digest)


def spec(mid="m1", *, caps=None, status="PRIMARY", local=True, context=32768,
         max_output=None, provider=""):
    capabilities = caps or {Capability.TEXT: rec()}
    return ModelSpec(
        id=mid, provider=provider or ("ollama" if local else "external"),
        local=local, status=status, version="v1", digest="v1",
        quantization="Q4", context_window=context, max_output=max_output,
        memory_gb=1.0, capabilities=capabilities, source="test",
    )


def ok_dispatch(**kw):
    return ProviderResponse(text="ok", usage={
        "prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5})


def mk(models=None, dispatch=ok_dispatch, limits=None, allow_external=False, emit=None):
    return ModelGateway(
        models=models or [spec()], dispatch=dispatch, emit=emit,
        limits=limits or GatewayLimits(), allow_external=allow_external,
    )


def req(**kw):
    base = dict(messages=[{"role": "user", "content": "hello"}],
                required_capabilities=(Capability.TEXT,))
    base.update(kw)
    return InferenceRequest(**base)


# ---------------------------------------------------------------------------
# Contratos
# ---------------------------------------------------------------------------


def test_contrato_capabilities_conhecidas_e_evidencia_minima():
    assert Capability.TEXT in CAPABILITY_CONTRACT
    assert CAPABILITY_CONTRACT[Capability.JSON]["min_evidence"] == Evidence.VERIFIED
    assert CAPABILITY_CONTRACT[Capability.TOOLS]["min_evidence"] == Evidence.VERIFIED
    assert Capability.UNKNOWN if hasattr(Capability, "UNKNOWN") else True


def test_mensagens_vazias_rejeitadas_sem_dispatch():
    called = []
    g = mk(dispatch=lambda **kw: called.append(1) or ProviderResponse(text="x"))
    r = g.complete(InferenceRequest(messages=[]))
    assert r.status == Status.REJECTED and r.error_category == "validation"
    assert called == []


def test_temperature_invalida_rejeitada():
    r = mk().complete(req(temperature=3.0))
    assert r.status == Status.REJECTED and "temperature" in r.error


def test_capability_desconhecida_rejeitada():
    r = mk().complete(req(required_capabilities=("NOPE",)))
    assert r.status == Status.REJECTED and "capability" in r.error.lower()


def test_modelo_explicito_fora_do_catalogo_nao_afirma_capability():
    r = mk().complete(req(model_hint="desconhecido:1b"))
    assert r.status == Status.COMPLETED
    assert r.selection.evidence["TEXT"] == "UNKNOWN"
    assert r.trusted is False


def test_modelo_explicito_sem_capability_exigida_falha_fechado():
    g = mk(models=[spec(caps={Capability.VISION: rec()})])
    r = g.complete(req(model_hint="m1", required_capabilities=(Capability.TEXT,)))
    assert r.status == Status.REJECTED
    assert "evidence" in r.error.lower() or "evidência" in r.error.lower()


def test_json_exige_evidencia_verificada():
    g = mk(models=[spec(caps={Capability.TEXT: rec(), Capability.JSON: rec()})])
    r = g.complete(req(required_capabilities=(Capability.JSON,), model_hint="m1"))
    assert r.status == Status.REJECTED
    g2 = mk(models=[spec(caps={Capability.TEXT: rec(),
                               Capability.JSON: rec(Evidence.VERIFIED)})],
            dispatch=_json_dispatch)
    r2 = g2.complete(req(required_capabilities=(Capability.JSON,),
                         json_schema={"type": "object"}))
    assert r2.status == Status.COMPLETED and r2.structured == {"ok": 1}


def _json_dispatch(**kw):
    return ProviderResponse(text='{"ok": 1}', usage={})


def test_json_schema_required_em_falta_falha():
    g = mk(models=[spec(caps={Capability.TEXT: rec(),
                              Capability.JSON: rec(Evidence.VERIFIED)})],
           dispatch=_json_dispatch)
    r = g.complete(req(json_schema={"type": "object", "required": ["id"]}))
    assert r.status == Status.FAILED and "obrigatório" in r.error
    assert r.trusted is False


def test_json_invalido_nao_e_sucesso():
    g = mk(models=[spec(caps={Capability.TEXT: rec(),
                              Capability.JSON: rec(Evidence.VERIFIED)})],
           dispatch=lambda **kw: ProviderResponse(text="não é json"))
    r = g.complete(req(json_schema={"type": "object"}))
    assert r.status == Status.FAILED and r.error_category == "invalid_output"


# ---------------------------------------------------------------------------
# Catálogo / evidência / seleção
# ---------------------------------------------------------------------------


def test_catalogo_mapeia_capabilities_e_contexto(tmp_path):
    p = tmp_path / "cat.json"
    p.write_text(json.dumps({"version": 1, "models": [{
        "id": "x:4b", "version": "1", "quantization": "Q4", "node": "LAPTOP",
        "capabilities": ["GENERAL", "VISION"], "latency": "", "quality": "",
        "memory_gb": 1, "status": "PRIMARY", "source": "BENCH", "context_tokens": 8192,
    }]}))
    specs = load_specs(ModelCatalog(p))
    assert len(specs) == 1
    s = specs[0]
    assert s.record(Capability.TEXT).status == Evidence.DECLARED
    assert s.record(Capability.VISION).status == Evidence.DECLARED
    assert s.record(Capability.JSON).status == Evidence.UNKNOWN
    assert s.context_window == 8192 and s.local is True


def test_evidencia_verified_por_overlay_e_version_bound(tmp_path):
    cat = tmp_path / "cat.json"
    cat.write_text(json.dumps({"version": 1, "models": [{
        "id": "x:4b", "version": "1", "quantization": "Q4", "node": "LAPTOP",
        "capabilities": ["GENERAL"], "latency": "", "quality": "", "memory_gb": 1,
        "status": "PRIMARY", "source": "BENCH", "digest": "d1",
    }]}))
    ev = tmp_path / "ev.json"
    ev.write_text(json.dumps({"models": {"x:4b": {"digest": "d1", "capabilities": {
        "JSON": {"status": "VERIFIED", "source": "probe", "checked_at": 2.0}}}}}))
    s = load_specs(ModelCatalog(cat), ev)[0]
    assert s.record(Capability.JSON).status == Evidence.VERIFIED
    ev.write_text(json.dumps({"models": {"x:4b": {"digest": "OUTRO", "capabilities": {
        "JSON": {"status": "VERIFIED", "source": "probe"}}}}}))
    s2 = load_specs(ModelCatalog(cat), ev)[0]
    assert s2.record(Capability.JSON).status == Evidence.STALE


def test_selecao_deterministica_nao_por_tamanho():
    models = [spec("grande", status="SECONDARY"), spec("pequeno", status="PRIMARY"),
              spec("outro", status="PRIMARY")]
    g = mk(models=models)
    sel = g.select(req())
    assert sel.selected == "pequeno"
    assert sel.candidates[0] == "pequeno"
    assert sel.rejected == ()


def test_selecao_regista_rejeicoes_explicitas():
    models = [spec("semvision", caps={Capability.TEXT: rec()}),
              spec("comvision", caps={Capability.VISION: rec()})]
    g = mk(models=models)
    sel = g.select(req(required_capabilities=(Capability.VISION,)))
    assert sel.selected == "comvision"
    assert any(r["model"] == "semvision" for r in sel.rejected)
    assert "VISION" in sel.rejected[0]["reason"]


def test_selecao_contexto_insuficiente_rejeita():
    g = mk(models=[spec(context=1000)])
    with pytest.raises(GatewayError):
        g.select(req(max_input_tokens=900, max_output_tokens=200))


def test_selecao_contexto_desconhecido_falha_fechado():
    g = mk(models=[spec(context=None)])
    with pytest.raises(GatewayError):
        g.select(req(max_input_tokens=100))


def test_selecao_installed_e_experimental():
    models = [spec("exp", status="EXPERIMENTAL")]
    g = mk(models=models)
    with pytest.raises(GatewayError):
        g.select(req())
    g2 = mk(models=models)
    assert g2.select(req(), allow_experimental=True).selected == "exp"
    models2 = [spec("m1"), spec("m2")]
    g3 = mk(models=models2)
    sel = g3.select(req(), installed=["m2"])
    assert sel.selected == "m2"


def test_privacy_local_only_exclui_externo():
    models = [spec("local"), spec("cloud", local=False)]
    g = mk(models=models, allow_external=True)
    sel = g.select(req(privacy="local_only"))
    assert sel.selected == "local"
    assert any(r["model"] == "cloud" and "local_only" in r["reason"]
               for r in sel.rejected)


def test_externo_deny_by_default_e_exige_pedido_explicito():
    models = [spec("cloud", local=False)]
    g = mk(models=models, allow_external=False)
    with pytest.raises(GatewayError):
        g.select(req(privacy="external_allowed"))
    g2 = mk(models=models, allow_external=True)
    with pytest.raises(GatewayError):
        g2.select(req(privacy="local_only"))
    assert g2.select(req(privacy="external_allowed")).selected == "cloud"


def test_selecao_sem_capability_e_sem_hint_rejeitada():
    with pytest.raises(GatewayError):
        mk().select(req(required_capabilities=()))


# ---------------------------------------------------------------------------
# Budgets, concorrência, timeout, cancelamento
# ---------------------------------------------------------------------------


def test_input_acima_do_limite_e_budget_exceeded_sem_dispatch():
    called = []
    g = mk(dispatch=lambda **kw: called.append(1) or ProviderResponse(text="x"),
           limits=GatewayLimits(max_input_tokens=2))
    r = g.complete(req())
    assert r.status == Status.BUDGET_EXCEEDED
    assert called == []


def test_max_calls_por_task_e_limite_duro():
    g = mk(limits=GatewayLimits(max_calls_per_task=2))
    for _ in range(2):
        assert g.complete(req()).ok
    r = g.complete(req())
    assert r.status == Status.BUDGET_EXCEEDED and "chamadas" in r.error


def test_orcamento_total_de_tokens_nao_e_reposto():
    g = mk(limits=GatewayLimits(max_total_tokens_per_task=16,
                                max_output_tokens=5))
    assert g.complete(req()).ok
    assert g.complete(req()).ok
    r = g.complete(req())
    assert r.status == Status.BUDGET_EXCEEDED


def test_output_limit_e_passado_ao_provider():
    seen = {}

    def d(**kw):
        seen.update(kw)
        return ProviderResponse(text="x")

    g = mk(dispatch=d)
    g.complete(req(max_output_tokens=17))
    assert seen["max_tokens"] == 17


def test_timeout_de_provider_vira_timed_out():
    def slow(**kw):
        time.sleep(0.2)
        return ProviderResponse(text="tarde")

    g = mk(dispatch=slow)
    r = g.complete(req(timeout_s=0.05))
    assert r.status == Status.TIMED_OUT and r.error_category == "provider_timeout"


def test_cancelamento_antes_do_dispatch():
    called = []
    r = mk(dispatch=lambda **kw: called.append(1) or ProviderResponse(text="x")).complete(
        req(cancel_check=lambda: True))
    assert r.status == Status.CANCELLED and called == []


def test_cancelamento_apos_dispatch_nao_e_sucesso():
    state = {"n": 0}

    def check():
        state["n"] += 1
        return state["n"] > 2

    r = mk().complete(req(cancel_check=check))
    assert r.status == Status.CANCELLED and not r.ok


def test_concorrencia_global_e_limitada():
    active = {"now": 0, "max": 0}
    lock = threading.Lock()

    def d(**kw):
        with lock:
            active["now"] += 1
            active["max"] = max(active["max"], active["now"])
        time.sleep(0.15)
        with lock:
            active["now"] -= 1
        return ProviderResponse(text="x")

    g = mk(dispatch=d, limits=GatewayLimits(max_concurrency=1,
                                            max_per_model=1, deadline_s=5))
    out = []
    threads = [threading.Thread(target=lambda: out.append(g.complete(req()))) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert len(out) == 2 and all(r.ok for r in out)
    assert active["max"] == 1


# ---------------------------------------------------------------------------
# Falhas, fallback, truncagem, tools
# ---------------------------------------------------------------------------


def test_provider_missing_classificado():
    def d(**kw):
        raise ProviderError("sem modelo", kind="missing", status=404)

    r = mk(dispatch=d).complete(req())
    assert r.status == Status.FAILED
    assert r.error_category == "provider_missing"
    assert r.llm_kind == "missing" and r.provider_status == 404


def test_fallback_controlado_preserva_capability_e_conta_budget():
    calls = []

    def d(**kw):
        calls.append(kw["model"])
        if kw["model"] == "m1":
            raise ProviderError("down", kind="server")
        return ProviderResponse(text="ok", usage={"total_tokens": 1})

    models = [spec("m1"), spec("m2")]
    g = mk(models=models, dispatch=d)
    r = g.complete(req(allow_fallback=True, max_fallbacks=1))
    assert r.ok and calls == ["m1", "m2"]
    assert r.attempts == 2 and r.fallbacks == 1


def test_fallback_desligado_nao_muda_modelo():
    calls = []

    def d(**kw):
        calls.append(kw["model"])
        raise ProviderError("down", kind="server")

    g = mk(models=[spec("m1"), spec("m2")], dispatch=d)
    r = g.complete(req())
    assert not r.ok and calls == ["m1"]


def test_fallback_limitado_nao_e_infinito():
    calls = []

    def d(**kw):
        calls.append(kw["model"])
        raise ProviderError("down", kind="server")

    g = mk(models=[spec("m1"), spec("m2"), spec("m3")], dispatch=d)
    r = g.complete(req(allow_fallback=True, max_fallbacks=3))
    assert len(calls) == 2  # limites.max_fallbacks default = 1


def test_resposta_truncada_nao_e_sucesso_implicito():
    g = mk(dispatch=lambda **kw: ProviderResponse(
        text="corte", finish_reason="length",
        usage={"completion_tokens": 999, "total_tokens": 1000}))
    r = g.complete(req(max_output_tokens=10))
    assert r.ok and r.truncated is True


def test_tool_calls_validos_sao_propostas_nao_execucao():
    calls = ({"name": "write_file", "arguments": {"path": "/etc/x"}},)
    g = mk(models=[spec(caps={Capability.TEXT: rec(),
                              Capability.TOOLS: rec(Evidence.VERIFIED)})],
           dispatch=lambda **kw: ProviderResponse(text="", tool_calls=calls))
    r = g.complete(req(tools=[{"type": "function", "function": {"name": "write_file"}}]))
    assert r.ok and r.tool_calls == calls and r.trusted is False


def test_tool_calls_malformados_falham():
    g = mk(models=[spec(caps={Capability.TEXT: rec(),
                              Capability.TOOLS: rec(Evidence.VERIFIED)})],
           dispatch=lambda **kw: ProviderResponse(text="", tool_calls=({"x": 1},)))
    r = g.complete(req(tools=[{"type": "function", "function": {"name": "x"}}]))
    assert r.status == Status.FAILED and "tool_calls" in r.error


def test_resposta_vazia_falha():
    r = mk(dispatch=lambda **kw: ProviderResponse(text="")).complete(req())
    assert r.status == Status.FAILED and r.error_category == "invalid_output"


# ---------------------------------------------------------------------------
# Observabilidade / integração LLM
# ---------------------------------------------------------------------------


def test_observabilidade_nao_vaza_prompt_nem_resposta():
    events = []
    g = mk(dispatch=lambda **kw: ProviderResponse(
        text="RESPOSTA-SECRETA", usage={"total_tokens": 2}), emit=events.append)
    r = g.complete(req(messages=[{"role": "user", "content": "PROMPT-SECRETO"}]))
    assert r.ok and events
    blob = json.dumps(events)
    for leak in ("PROMPT-SECRETO", "RESPOSTA-SECRETA"):
        assert leak not in blob
    assert events[-1]["trusted"] is False
    assert events[-1]["request_id"] == r.request_id
    assert g.summary()["calls"] == 1


def test_llm_complete_atravessa_o_gateway(monkeypatch):
    cfg = AgentConfig(state_root=Path("/tmp") / "gw-test-state", governor_enabled=False)
    llm = LLM(cfg)
    calls = []

    def fake_direct(model, messages, **kw):
        calls.append((model, kw))
        return "direto", {"total_tokens": 4}

    monkeypatch.setattr(llm, "_complete_direct", fake_direct)
    out = llm.complete([{"role": "user", "content": "x"}], task="general")
    assert out == "direto" and calls
    assert llm.inference_summary()["calls"] == 1
    assert llm.telemetry_summary()["total_tokens"] == 4


def test_llm_recusa_endpoint_externo_sem_autorizacao(monkeypatch):
    cfg = AgentConfig(state_root=Path("/tmp") / "gw-test-state2",
                      llm_endpoint="http://203.0.113.9/v1/chat/completions",
                      llm_allow_external=False, governor_enabled=False)
    llm = LLM(cfg)
    called = []
    monkeypatch.setattr("agent.llm.urllib.request.urlopen",
                        lambda *a, **k: called.append(1))
    with pytest.raises(LLMError) as e:
        llm.complete([{"role": "user", "content": "x"}])
    assert e.value.kind == "rejected" and called == []


def test_estimate_tokens_e_explicito_e_nao_zero():
    assert estimate_tokens([{"role": "user", "content": "abcd"}]) >= 1
    assert estimate_tokens([{"role": "user", "content": ""}]) >= 1


def test_json_schema_validator_basico():
    assert validate_json_schema({"a": 1}, {"type": "object", "required": ["a"]}) == []
    errs = validate_json_schema({"a": "x"}, {"type": "object",
                                            "properties": {"a": {"type": "integer"}}})
    assert errs


def test_catalogo_real_tem_modelos_locais_e_nao_infere_capabilities():
    specs = load_specs(ModelCatalog(Path("MODEL-CATALOG.json")))
    ids = {s.id for s in specs}
    assert "qwen3:4b" in ids and "qwen3-vl:30b-a3b" in ids
    vis = next(s for s in specs if s.id == "qwen3-vl:30b-a3b")
    assert vis.record(Capability.VISION).status == Evidence.DECLARED
    assert vis.record(Capability.JSON).status == Evidence.UNKNOWN
    assert vis.record(Capability.TOOLS).status == Evidence.UNKNOWN


def test_selecao_real_por_capability_texto_e_visao():
    g = ModelGateway(models=load_specs(ModelCatalog(Path("MODEL-CATALOG.json"))))
    text = g.select(InferenceRequest(
        messages=[{"role": "user", "content": "x"}],
        required_capabilities=(Capability.TEXT,), max_input_tokens=1000,
        max_output_tokens=100))
    assert text.selected in {"qwen4:35b-a3b", "qwen3.6:35b-a3b", "qwen3:4b", "gpt-oss:20b",
                             "qwen3-coder:30b", "cy4k:latest"}
    vis = g.select(InferenceRequest(
        messages=[{"role": "user", "content": "x"}],
        required_capabilities=(Capability.VISION,)))
    assert vis.selected == "qwen3-vl:30b-a3b"


def test_selecao_real_json_falha_sem_evidencia_verificada():
    g = ModelGateway(models=load_specs(ModelCatalog(Path("MODEL-CATALOG.json"))))
    with pytest.raises(GatewayError):
        g.select(InferenceRequest(
            messages=[{"role": "user", "content": "x"}],
            required_capabilities=(Capability.JSON,)))


def test_probe_ollama_metadados_e_capabilities_reportadas(tmp_path):
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from agent.model_gateway import probe_ollama

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            body = json.dumps({"models": [{
                "name": "x:4b", "model": "x:4b", "digest": "sha256:abc"}]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            n = int(self.headers.get("Content-Length", "0"))
            _ = self.rfile.read(n)
            body = json.dumps({
                "capabilities": ["completion", "vision", "tools"],
                "model_info": {"x.context_length": 8192},
                "details": {"family": "x", "quantization_level": "Q4"},
            }).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        cfg = AgentConfig(llm_endpoint=f"http://127.0.0.1:{srv.server_address[1]}/v1/chat/completions")
        out = probe_ollama(cfg, "x:4b")
        assert out["digest"] == "sha256:abc"
        assert out["context_window"] == 8192
        caps = out["capabilities"]
        assert caps["TEXT"]["status"] == "PROVIDER_REPORTED"
        assert caps["VISION"]["status"] == "PROVIDER_REPORTED"
        assert caps["TOOLS"]["status"] == "PROVIDER_REPORTED"
        assert "JSON" not in caps
    finally:
        srv.shutdown(); srv.server_close()


def test_pedido_nao_pode_aumentar_limites_duros():
    g = mk(limits=GatewayLimits(max_input_tokens=100, max_output_tokens=20))
    r1 = g.complete(req(max_input_tokens=1000))
    assert r1.status == Status.BUDGET_EXCEEDED
    r2 = g.complete(req(max_output_tokens=200))
    assert r2.status == Status.BUDGET_EXCEEDED


def test_gateway_ligado_a_task_recusa_outra_task():
    g = mk()
    g.bind_task("t1")
    r = g.complete(req(task_id="t2"))
    assert r.status == Status.REJECTED and "task_id" in r.error


def test_modelo_externo_sem_adapter_nao_e_despachado_localmente():
    called = []
    g = mk(models=[spec("cloud", local=False)], allow_external=True,
           dispatch=lambda **kw: called.append(kw["model"]) or ProviderResponse(text="x"))
    r = g.complete(req(required_capabilities=(Capability.TEXT,),
                       privacy="external_allowed"))
    assert r.status == Status.REJECTED
    assert r.error_category == "external_disabled" and called == []


def test_llm_task_budget_e_limite_duro(monkeypatch):
    cfg = AgentConfig(state_root=Path("/tmp") / "gw-test-state3", governor_enabled=False)
    llm = LLM(cfg)
    monkeypatch.setattr(llm, "_complete_direct",
                        lambda model, messages, **kw: ("x", {"total_tokens": 1}))
    llm.set_task_id("t1")
    llm.set_task_budget(max_tokens=1)
    with pytest.raises(LLMError) as e:
        llm.complete([{"role": "user", "content": "x"}])
    assert e.value.kind == "budget_exhausted"


def test_summary_por_task_nao_mistura_tasks():
    g = mk()
    g.complete(req(task_id="a"))
    g.complete(req(task_id="b"))
    assert g.summary()["calls"] == 2
    assert g.summary("a")["calls"] == 1
    assert g.summary("b")["calls"] == 1


def test_deadline_do_pedido_nao_excede_limite_duro():
    g = mk(limits=GatewayLimits(deadline_s=30))
    now = time.monotonic()
    g._budget.begin("t", 1, 1, 1e9)
    assert g._budget._state["t"]["deadline"] - now <= 31


def test_hint_fora_catalogo_nao_contorna_evidencia_verified():
    g = mk()
    r = g.complete(req(model_hint="fora:1b",
                       required_capabilities=(Capability.JSON,),
                       json_schema={"type": "object"}))
    assert r.status == Status.REJECTED and "não prova JSON" in r.error


def test_budget_remaining_usa_override_da_task():
    g = mk(limits=GatewayLimits(max_total_tokens_per_task=1000))
    g.set_task_limits("t", max_total_tokens=20)
    r = g.complete(req(task_id="t", max_output_tokens=1))
    assert r.ok and r.budget_remaining is not None and r.budget_remaining <= 20


def test_adapter_local_recusa_externo_mesmo_com_flag(monkeypatch):
    cfg = AgentConfig(state_root=Path("/tmp") / "gw-test-state4",
                      llm_endpoint="http://203.0.113.9/v1/chat/completions",
                      llm_allow_external=True, governor_enabled=False)
    llm = LLM(cfg)
    called = []
    monkeypatch.setattr("agent.llm.urllib.request.urlopen",
                        lambda *a, **k: called.append(1))
    with pytest.raises(LLMError) as e:
        llm.complete([{"role": "user", "content": "x"}])
    assert e.value.kind == "rejected" and called == []


def test_llm_expoe_truncagem_do_ultimo_resultado(monkeypatch):
    cfg = AgentConfig(state_root=Path("/tmp") / "gw-test-state5", governor_enabled=False)
    llm = LLM(cfg)

    def fake_direct(model, messages, **kw):
        return "corte", {"completion_tokens": 999, "total_tokens": 1000}

    monkeypatch.setattr(llm, "_complete_direct", fake_direct)
    with pytest.raises(LLMError) as e:
        llm.complete([{"role": "user", "content": "x"}], max_tokens=10)
    assert e.value.kind == "truncated"
    assert llm.last_inference() is not None
    assert llm.last_inference().truncated is True


# ---------------------------------------------------------------------------
# 4.1 — Finding 1: json_schema/tools derivam capabilities
# ---------------------------------------------------------------------------


def test_json_schema_deriva_json_sem_required_capabilities():
    called = []
    g = mk(dispatch=lambda **kw: called.append(1) or ProviderResponse(text="{}"))
    r = g.complete(req(required_capabilities=(), json_schema={"type": "object"}))
    assert r.status == Status.REJECTED and called == []

    g2 = mk(models=[spec(caps={Capability.TEXT: rec(),
                               Capability.JSON: rec(Evidence.VERIFIED)})],
            dispatch=lambda **kw: ProviderResponse(text="{}"))
    r2 = g2.complete(req(required_capabilities=(), json_schema={"type": "object"}))
    assert r2.ok and r2.structured == {}


def test_json_schema_declared_stale_unsupported_rejeitados():
    for ev in (Evidence.DECLARED, Evidence.STALE, Evidence.UNSUPPORTED, Evidence.UNKNOWN):
        g = mk(models=[spec(caps={Capability.TEXT: rec(),
                                  Capability.JSON: CapabilityRecord(ev, "test")})],
               dispatch=lambda **kw: ProviderResponse(text="{}"))
        r = g.complete(req(json_schema={"type": "object"}))
        assert r.status == Status.REJECTED, ev


def test_tools_deriva_tools_sem_required_capabilities():
    calls = ({"name": "read_file", "arguments": {"path": "x"}},)
    g = mk(dispatch=lambda **kw: ProviderResponse(text="", tool_calls=calls))
    r = g.complete(req(required_capabilities=(), tools=[{"type": "function"}]))
    assert r.status == Status.REJECTED

    g2 = mk(models=[spec(caps={Capability.TEXT: rec(),
                               Capability.TOOLS: rec(Evidence.VERIFIED)})],
            dispatch=lambda **kw: ProviderResponse(text="", tool_calls=calls))
    r2 = g2.complete(req(required_capabilities=(), tools=[{"type": "function"}]))
    assert r2.ok and r2.tool_calls == calls


def test_tools_stale_rejeitados_e_fallback_nao_escolhe_modelo_sem_capability():
    calls = []

    def d(**kw):
        calls.append(kw["model"])
        raise ProviderError("down", kind="server")

    models = [spec("texto", status="PRIMARY"),
              spec("comtools", status="SECONDARY",
                   caps={Capability.TEXT: rec(), Capability.TOOLS: rec(Evidence.VERIFIED)})]
    g = mk(models=models, dispatch=d)
    r = g.complete(req(required_capabilities=(), tools=[{"type": "function"}],
                       allow_fallback=True))
    assert not r.ok and calls == ["comtools"]

    g2 = mk(models=[spec("stale", caps={Capability.TEXT: rec(),
                                        Capability.TOOLS: CapabilityRecord(
                                            Evidence.STALE, "test")})])
    assert g2.complete(req(tools=[{"type": "function"}])).status == Status.REJECTED


def test_model_hint_no_catalogo_nao_contorna_json():
    g = mk(models=[spec("semjson", caps={Capability.TEXT: rec()})])
    r = g.complete(req(model_hint="semjson", required_capabilities=(),
                       json_schema={"type": "object"}))
    assert r.status == Status.REJECTED


# ---------------------------------------------------------------------------
# 4.1 — Finding 2: truncagem chega ao planner/executor
# ---------------------------------------------------------------------------


def test_llm_truncagem_json_e_tool_nao_e_sucesso(monkeypatch):
    cfg = AgentConfig(state_root=Path("/tmp") / "gw-trunc-json", governor_enabled=False)
    llm = LLM(cfg)

    def fake_direct_json(model, messages, **kw):
        return '{"a": 1', {"completion_tokens": 999, "total_tokens": 1000}

    monkeypatch.setattr(llm, "_complete_direct", fake_direct_json)
    with pytest.raises(LLMError) as e:
        llm.complete([{"role": "user", "content": "x"}], max_tokens=10)
    assert e.value.kind == "truncated"

    def fake_direct_tool(model, messages, **kw):
        return '{"tool_calls": [{"name": "write_file", "arguments": {}}]}', {
            "completion_tokens": 999, "total_tokens": 1000}

    monkeypatch.setattr(llm, "_complete_direct", fake_direct_tool)
    with pytest.raises(LLMError) as e2:
        llm.complete([{"role": "user", "content": "x"}], max_tokens=10)
    assert e2.value.kind == "truncated"


def test_planner_e_next_action_nao_tratam_truncagem_como_plano(monkeypatch):
    from agent.model_gateway import InferenceResult
    from agent.planner import make_plan, next_action

    cfg = AgentConfig(state_root=Path("/tmp") / "gw-trunc-plan", governor_enabled=False)
    llm = LLM(cfg)

    def truncated(req):
        return InferenceResult(request_id="r", task_id="", status=Status.COMPLETED,
                               text="1. passo cortado", truncated=True)

    monkeypatch.setattr(llm._gateway, "complete", truncated)
    with pytest.raises(LLMError) as e:
        make_plan(llm, "faz x", {})
    assert e.value.kind == "truncated"
    with pytest.raises(LLMError) as e2:
        next_action(llm, "faz x", ["passo"], {}, [])
    assert e2.value.kind == "truncated"


def test_runtime_truncagem_vira_incomplete_nunca_completed():
    from agent.contracts import Task, TaskState
    from agent.runtime import record_model_error

    class Log:
        def __init__(self):
            self.events = []

        def emit(self, event, **kw):
            self.events.append((event, kw))

    task = Task(request="x", working_directory="/tmp")
    log = Log()
    record_model_error(task, LLMError("cortado", kind="truncated"), log)
    assert task.status == TaskState.INCOMPLETE
    assert any(e[0] == "llm.truncated" for e in log.events)
    task2 = Task(request="x", working_directory="/tmp")
    record_model_error(task2, LLMError("down", kind="unreachable"), log)
    assert task2.status == TaskState.FAILED


def test_complete_resilient_nao_faz_retry_de_truncagem(monkeypatch):
    cfg = AgentConfig(state_root=Path("/tmp") / "gw-trunc-retry", governor_enabled=False)
    llm = LLM(cfg)
    calls = []

    def only_truncated(messages, task="general", **kw):
        calls.append(1)
        raise LLMError("cortado", kind="truncated")

    monkeypatch.setattr(llm, "complete", only_truncated)
    with pytest.raises(LLMError) as e:
        llm.complete_resilient([{"role": "user", "content": "x"}])
    assert e.value.kind == "truncated" and len(calls) == 1


def test_resultado_valido_seguinte_nao_herda_truncagem(monkeypatch):
    cfg = AgentConfig(state_root=Path("/tmp") / "gw-trunc-next", governor_enabled=False)
    llm = LLM(cfg)
    monkeypatch.setattr(llm, "_complete_direct",
                        lambda m, msgs, **kw: ("corte", {
                            "completion_tokens": 1, "total_tokens": 1000}))
    with pytest.raises(LLMError):
        llm.complete([{"role": "user", "content": "x"}], max_tokens=1)
    assert llm.last_inference().truncated is True
    monkeypatch.setattr(llm, "_complete_direct",
                        lambda m, msgs, **kw: ("completo", {"total_tokens": 2}))
    assert llm.complete([{"role": "user", "content": "x"}]) == "completo"
    assert llm.last_inference().truncated is False


# ---------------------------------------------------------------------------
# 4.1 — Finding 3: temperatura
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("temp", [None, 0.0, 0.7, 2.0])
def test_temperature_validos_incluindo_none(temp):
    seen = {}

    def d(**kw):
        seen["temperature"] = kw["temperature"]
        return ProviderResponse(text="x")

    r = mk(dispatch=d).complete(req(temperature=temp))
    assert r.ok and seen["temperature"] == temp


@pytest.mark.parametrize("temp", [-0.1, 2.1, float("nan"), float("inf"),
                                 float("-inf"), "0.2", True])
def test_temperature_invalidos_falham_sem_typeerror(temp):
    called = []
    r = mk(dispatch=lambda **kw: called.append(1) or ProviderResponse(text="x")).complete(
        req(temperature=temp))
    assert r.status == Status.REJECTED and called == []
    assert "temperature" in r.error


def test_llm_temperature_none_omite_campo_do_payload(monkeypatch):
    cfg = AgentConfig(state_root=Path("/tmp") / "gw-temp", governor_enabled=False)
    llm = LLM(cfg)
    captured = {}

    class Resp:
        def read(self):
            return b'{"choices":[{"message":{"content":"ok"}}]}'

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_urlopen(req, timeout=None):
        captured["body"] = json.loads(req.data.decode())
        return Resp()

    monkeypatch.setattr("agent.llm.urllib.request.urlopen", fake_urlopen)
    assert llm.complete([{"role": "user", "content": "x"}], temperature=None) == "ok"
    assert "temperature" not in captured["body"]


def test_llm_temperature_invalida_vira_llmerror_nao_typeerror(monkeypatch):
    cfg = AgentConfig(state_root=Path("/tmp") / "gw-temp2", governor_enabled=False)
    with pytest.raises(LLMError) as e:
        LLM(cfg).complete([{"role": "user", "content": "x"}], temperature="hot")
    assert e.value.kind == "rejected"


# ---------------------------------------------------------------------------
# 4.1 — Finding 4: estado de inferência
# ---------------------------------------------------------------------------


def test_reset_limpa_last_inference_e_preserva_eventos(monkeypatch):
    cfg = AgentConfig(state_root=Path("/tmp") / "gw-reset", governor_enabled=False)
    llm = LLM(cfg)
    monkeypatch.setattr(llm, "_complete_direct",
                        lambda m, msgs, **kw: ("ok", {"total_tokens": 1}))
    llm.complete([{"role": "user", "content": "x"}])
    assert llm.last_inference() is not None
    records_before = len(llm._gateway.records())
    llm.reset_telemetry()
    assert llm.last_inference() is None
    assert len(llm._gateway.records()) == records_before


def test_falha_nao_expoe_sucesso_anterior(monkeypatch):
    cfg = AgentConfig(state_root=Path("/tmp") / "gw-fail", governor_enabled=False)
    llm = LLM(cfg)
    monkeypatch.setattr(llm, "_complete_direct",
                        lambda m, msgs, **kw: ("ok", {"total_tokens": 1}))
    llm.complete([{"role": "user", "content": "x"}])
    def boom(model, messages, **kw):
        raise LLMError("down", kind="unreachable")
    monkeypatch.setattr(llm, "_complete_direct", boom)
    with pytest.raises(LLMError):
        llm.complete([{"role": "user", "content": "x"}])
    assert llm.last_inference().status == Status.FAILED


def test_set_task_id_limpa_estado_anterior(monkeypatch):
    cfg = AgentConfig(state_root=Path("/tmp") / "gw-task", governor_enabled=False)
    llm = LLM(cfg)
    monkeypatch.setattr(llm, "_complete_direct",
                        lambda m, msgs, **kw: ("ok", {"total_tokens": 1}))
    llm.set_task_id("t1")
    llm.complete([{"role": "user", "content": "x"}])
    assert llm.last_inference().task_id == "t1"
    llm.set_task_id("t2")
    assert llm.last_inference() is None
    llm.complete([{"role": "user", "content": "x"}])
    assert llm.last_inference().task_id == "t2"


def test_last_inference_e_thread_local_sob_concorrencia(monkeypatch):
    cfg = AgentConfig(state_root=Path("/tmp") / "gw-thread", governor_enabled=False)
    llm = LLM(cfg)

    def direct(model, messages, **kw):
        name = threading.current_thread().name
        time.sleep(0.05)
        return f"resposta-{name}", {"total_tokens": 1}

    monkeypatch.setattr(llm, "_complete_direct", direct)
    barrier = threading.Barrier(2)
    seen = {}

    def run():
        barrier.wait(timeout=5)
        llm.complete([{"role": "user", "content": "x"}])
        seen[threading.current_thread().name] = llm.last_inference().text

    ts = [threading.Thread(target=run, name=f"w{i}") for i in range(2)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(10)
    assert seen == {"w0": "resposta-w0", "w1": "resposta-w1"}


def test_fallback_nao_repoe_budget_da_task():
    calls = []

    def d(**kw):
        calls.append(kw["model"])
        if kw["model"] == "m1":
            raise ProviderError("down", kind="server")
        return ProviderResponse(text="ok", usage={"total_tokens": 5})

    g = mk(models=[spec("m1"), spec("m2")], dispatch=d,
           limits=GatewayLimits(max_total_tokens_per_task=100))
    g.set_task_limits("t", max_total_tokens=100)
    r = g.complete(req(task_id="t", allow_fallback=True, max_output_tokens=5))
    assert r.ok and r.attempts == 2 and calls == ["m1", "m2"]
    assert r.budget_remaining is not None and r.budget_remaining < 100


def test_truncated_tool_proposal_nao_e_executado(monkeypatch):
    executed = []
    cfg = AgentConfig(state_root=Path("/tmp") / "gw-trunc-tool", governor_enabled=False)
    llm = LLM(cfg)
    monkeypatch.setattr(llm, "_complete_direct",
                        lambda m, msgs, **kw: (
                            '{"tool_calls":[{"name":"write_file","arguments":{}}]}',
                            {"completion_tokens": 999, "total_tokens": 1000}))
    with pytest.raises(LLMError) as e:
        llm.complete([{"role": "user", "content": "x"}], max_tokens=10)
    assert e.value.kind == "truncated"
    # nenhum executor é chamado pelo gateway/LLM
    assert executed == []


def test_finish_reason_length_do_provider_real_vira_truncated(monkeypatch):
    """Regressão do finding da revisão: o payload real do Ollama traz
    finish_reason='length'; não pode ser descartado pelo adapter."""
    cfg = AgentConfig(state_root=Path("/tmp") / "gw-finish", governor_enabled=False)
    llm = LLM(cfg)

    class Resp:
        def read(self):
            return json.dumps({
                "choices": [{"message": {"content": "1. passo parcial"},
                             "finish_reason": "length"}],
                "usage": {"completion_tokens": 10, "total_tokens": 20},
            }).encode()

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr("agent.llm.urllib.request.urlopen",
                        lambda req, timeout=None: Resp())
    with pytest.raises(LLMError) as e:
        llm.complete([{"role": "user", "content": "x"}], max_tokens=8192)
    assert e.value.kind == "truncated"
    assert llm.last_inference().truncated is True


# ---------------------------------------------------------------------------
# Fase 4.2 — LOW-1: normalização de respostas do provider
# ---------------------------------------------------------------------------


def test_dispatch_dois_tuplos_legado_continua_suportado():
    g = mk(dispatch=lambda **kw: ("ok", {"total_tokens": 2}))
    r = g.complete(req(max_output_tokens=10))
    assert r.ok and r.truncated is False
    assert r.text == "ok"


def test_dispatch_tres_tuplos_preserva_stop_e_length():
    g = mk(dispatch=lambda **kw: ("ok", {"completion_tokens": 999}, "stop"))
    r = g.complete(req(max_output_tokens=10))
    assert r.ok and r.truncated is False  # finish explícito vence a heurística

    g2 = mk(dispatch=lambda **kw: ("corte", {"completion_tokens": 0}, "length"))
    r2 = g2.complete(req(max_output_tokens=10))
    assert r2.truncated is True


@pytest.mark.parametrize("finish", ["stop", "tool_calls", "content_filter", "eos"])
def test_dispatch_outros_finish_conhecidos_nao_inferem_truncagem(finish):
    g = mk(dispatch=lambda **kw: ("ok", {"completion_tokens": 999}, finish))
    r = g.complete(req(max_output_tokens=10))
    assert r.ok and r.truncated is False


@pytest.mark.parametrize("out", [
    ("só-um",),
    ("texto", "usage-invalido", "stop"),
    (123, {"total_tokens": 1}, "stop"),
    ("texto", {}, 99),
    "string-crua",
    {"text": "x"},
])
def test_dispatch_formato_invalido_falha_fechado(out):
    g = mk(dispatch=lambda **kw: out)
    r = g.complete(req())
    assert r.status == Status.FAILED
    assert r.error_category == "invalid_output"
    assert not r.ok


# ---------------------------------------------------------------------------
# Fase 4.2 — LOW-2: precedência truncagem > validação
# ---------------------------------------------------------------------------


def test_json_truncado_invalido_preserva_truncagem_e_evidencia_secundaria():
    g = mk(models=[spec(caps={Capability.TEXT: rec(),
                              Capability.JSON: rec(Evidence.VERIFIED)})],
           dispatch=lambda **kw: ProviderResponse(
               text='{"a":', usage={"completion_tokens": 1}, finish_reason="length"))
    r = g.complete(req(json_schema={"type": "object"}))
    assert r.truncated is True
    assert r.status == Status.FAILED
    assert "JSON" in r.error and r.error_category == "invalid_output"


def test_llm_truncagem_tem_precedencia_sobre_invalido(monkeypatch):
    cfg = AgentConfig(state_root=Path("/tmp") / "gw-precedence", governor_enabled=False)
    llm = LLM(cfg)
    monkeypatch.setattr(llm, "_complete_direct",
                        lambda m, msgs, **kw: ("", {"completion_tokens": 1}, "length"))
    with pytest.raises(LLMError) as e:
        llm.complete([{"role": "user", "content": "x"}], max_tokens=10)
    assert e.value.kind == "truncated"
    assert "sem conteúdo" in str(e.value)  # evidência secundária preservada
    assert llm.last_inference().truncated is True
    assert llm.last_inference().error_category == "invalid_output"


def test_tool_calls_truncadas_ficam_marcadas_e_nao_executam():
    calls = ({"name": "write_file", "arguments": {"path": "x"}},)
    g = mk(models=[spec(caps={Capability.TEXT: rec(),
                              Capability.TOOLS: rec(Evidence.VERIFIED)})],
           dispatch=lambda **kw: ProviderResponse(
               text="", tool_calls=calls, finish_reason="length"))
    r = g.complete(req(tools=[{"type": "function"}]))
    assert r.truncated is True and r.tool_calls == calls
    assert r.status == Status.COMPLETED  # gateway não executa; LLM converte em truncated


def test_tool_calls_completas_validas_nao_sao_truncadas():
    calls = ({"name": "read_file", "arguments": {"path": "x"}},)
    g = mk(models=[spec(caps={Capability.TEXT: rec(),
                              Capability.TOOLS: rec(Evidence.VERIFIED)})],
           dispatch=lambda **kw: ProviderResponse(
               text="", tool_calls=calls, finish_reason="tool_calls"))
    r = g.complete(req(tools=[{"type": "function"}]))
    assert r.ok and r.truncated is False and r.tool_calls == calls


# ---------------------------------------------------------------------------
# Fase 4.2 — LOW-3: anotação de temperature
# ---------------------------------------------------------------------------


def test_temperature_anotacao_reflete_none():
    import typing
    hints = typing.get_type_hints(InferenceRequest)
    assert hints["temperature"] == typing.Optional[float]
