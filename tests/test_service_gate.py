"""O gate de serviços reais: SKIP local com razão, FAIL na qualificação."""
import _env
import pytest


def test_disponivel_nao_faz_nada():
    _env.service_gate(True, "x", strict=True)
    _env.service_gate(True, "x", strict=False)


def test_local_sem_servico_e_skip_com_razao(monkeypatch):
    monkeypatch.setattr(_env, "REQUIRE_SERVICES", False)
    with pytest.raises(pytest.skip.Exception) as e:
        _env.service_gate(False, "NOT AVAILABLE: Qdrant", strict=False)
    assert "Qdrant" in str(e.value)


def test_qualificacao_sem_servico_e_falha_nunca_skip():
    with pytest.raises(pytest.fail.Exception) as e:
        _env.service_gate(False, "NOT AVAILABLE: Qdrant", strict=True)
    assert "Qdrant" in str(e.value)


def test_estrito_vem_da_variavel_de_ambiente(monkeypatch):
    monkeypatch.setattr(_env, "REQUIRE_SERVICES", True)
    with pytest.raises(pytest.fail.Exception):
        _env.service_gate(False, "r")
    monkeypatch.setattr(_env, "REQUIRE_SERVICES", False)
    with pytest.raises(pytest.skip.Exception):
        _env.service_gate(False, "r")


@pytest.mark.parametrize("valor,esperado", [("1", True), ("true", True), ("YES", True), ("on", True),
                                            ("", False), ("0", False), ("no", False), ("off", False), ("false", False),
                                            ("2", True), ("enable", True), ("tru", True)])
def test_variavel_de_ambiente_aceita_valores_truthy(valor, esperado, monkeypatch):
    import importlib
    monkeypatch.setenv("LUNA_REQUIRE_SERVICES", valor)
    try:
        assert importlib.reload(_env).REQUIRE_SERVICES is esperado
    finally:
        monkeypatch.delenv("LUNA_REQUIRE_SERVICES", raising=False)
        importlib.reload(_env)


def test_strict_false_nao_anula_a_variavel_de_ambiente(monkeypatch):
    monkeypatch.setattr(_env, "REQUIRE_SERVICES", True)
    with pytest.raises(pytest.fail.Exception):
        _env.service_gate(False, "r", strict=False)


@pytest.mark.parametrize("url,explicit,recusa", [
    ("http://127.0.0.1:6333", "", True),                    # omissão = persistente
    ("http://127.0.0.1:9", "http://127.0.0.1:9", True),     # sentinela do conftest = não provisionado
    ("http://127.0.0.1:6333", "http://127.0.0.1:6333", True),
    ("http://127.0.0.1:6334", "x", True),
    ("http://localhost:6333", "x", True),
    ("http://localhost:26333", "x", True),                  # só IP literal
    ("http://10.0.0.5:26333", "x", True),                   # fora do loopback
    ("http://um790:26333", "x", True),
    ("https://127.0.0.1:26333", "x", True),
    ("http://127.0.0.1", "x", True),                        # sem porto
    ("http://127.0.0.1:abc", "x", True),
    ("http://127.0.0.1:26333", "http://127.0.0.1:26333", False),
    ("http://[::1]:26333", "x", False)])
def test_alvo_do_qdrant_so_efemero_explicito(url, explicit, recusa, monkeypatch):
    monkeypatch.setattr(_env, "REQUIRE_SERVICES", False)
    monkeypatch.setenv("LUNA_QDRANT_EPHEMERAL", "1")
    assert bool(_env.qdrant_unsafe_reason(url, explicit)) is recusa


def test_porto_alto_sem_declaracao_de_efemero_e_recusado_p_ex_tunel(monkeypatch):
    """Um túnel para o Qdrant de outra máquina (ex. 16333) não pode passar por 'não persistente'."""
    monkeypatch.setattr(_env, "REQUIRE_SERVICES", False)
    monkeypatch.delenv("LUNA_QDRANT_EPHEMERAL", raising=False)
    monkeypatch.delenv("LUNA_QDRANT_GATE_CONTAINER", raising=False)
    u = "http://127.0.0.1:16333"
    assert "efémero" in _env.qdrant_unsafe_reason(u, u)
    monkeypatch.setenv("LUNA_QDRANT_EPHEMERAL", "0")
    assert _env.qdrant_unsafe_reason(u, u)
    monkeypatch.setenv("LUNA_QDRANT_EPHEMERAL", "1")
    assert _env.qdrant_unsafe_reason(u, u) == ""


def test_modo_estrito_so_aceita_o_efemero_do_gate(monkeypatch):
    monkeypatch.setattr(_env, "REQUIRE_SERVICES", True)
    u = "http://127.0.0.1:26333"
    monkeypatch.setenv("LUNA_QDRANT_EPHEMERAL", "1")                 # não basta no estrito
    monkeypatch.delenv("LUNA_QDRANT_GATE_CONTAINER", raising=False)
    assert "estrita" in _env.qdrant_unsafe_reason(u, u)
    monkeypatch.setenv("LUNA_QDRANT_GATE_CONTAINER", "c")
    monkeypatch.setenv("LUNA_QDRANT_GATE_URL", "http://127.0.0.1:26334")   # URL diferente
    assert _env.qdrant_unsafe_reason(u, u)
    monkeypatch.setenv("LUNA_QDRANT_GATE_URL", u)
    assert _env.qdrant_unsafe_reason(u, u) == ""


def test_sessao_de_testes_nunca_herda_o_default_6333():
    """conftest: sem AI_QDRANT_URL o AgentConfig() (usado por testes que não passam por _env)
    aponta ao descarte e não ao Qdrant persistente."""
    from agent.config import AgentConfig
    assert ":6333" not in AgentConfig().qdrant_url and ":6334" not in AgentConfig().qdrant_url


def test_qdrant_gate_local_recusa_persistente_com_skip(monkeypatch):
    monkeypatch.setattr(_env, "REQUIRE_SERVICES", False)
    monkeypatch.setattr(_env, "QDRANT", "http://127.0.0.1:6333")
    monkeypatch.setenv("AI_QDRANT_URL", "http://127.0.0.1:6333")
    with pytest.raises(pytest.skip.Exception) as e:
        _env.qdrant_gate()
    assert "persistente" in str(e.value)


def test_qdrant_gate_estrito_sem_url_explicito_falha(monkeypatch):
    monkeypatch.setattr(_env, "REQUIRE_SERVICES", True)
    monkeypatch.delenv("AI_QDRANT_URL", raising=False)
    with pytest.raises(pytest.fail.Exception) as e:
        _env.qdrant_gate()
    assert "AI_QDRANT_URL" in str(e.value)


def test_qdrant_gate_nunca_contacta_o_persistente(monkeypatch):
    chamadas = []
    monkeypatch.setattr(_env, "reachable", lambda *a, **k: chamadas.append(a) or True)
    monkeypatch.setattr(_env, "REQUIRE_SERVICES", False)
    monkeypatch.setattr(_env, "QDRANT", "http://127.0.0.1:6333")
    monkeypatch.setenv("AI_QDRANT_URL", "http://127.0.0.1:6333")
    with pytest.raises(pytest.skip.Exception):
        _env.qdrant_gate()
    assert chamadas == []


def test_rag_state_recusa_alvo_inseguro(monkeypatch):
    monkeypatch.setattr(_env, "QDRANT", "http://127.0.0.1:6333")
    monkeypatch.delenv("AI_QDRANT_URL", raising=False)
    ok, why = _env.rag_state()
    assert ok is False and "AI_QDRANT_URL" in why


def test_instancia_com_colecoes_de_producao_nao_e_descartavel(monkeypatch):
    import io, json
    monkeypatch.setattr(_env, "_prod_checked", [])
    monkeypatch.setattr(_env, "QDRANT", "http://127.0.0.1:26333")
    resp = json.dumps({"result": {"collections": [{"name": "ai_memory"}, {"name": "x"}]}}).encode()
    monkeypatch.setattr(_env.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(resp))
    assert "ai_memory" in _env.qdrant_production_reason()
    monkeypatch.setattr(_env, "REQUIRE_SERVICES", False)
    monkeypatch.setattr(_env, "reachable", lambda *a, **k: True)
    monkeypatch.setenv("AI_QDRANT_URL", "http://127.0.0.1:26333")
    monkeypatch.setenv("LUNA_QDRANT_EPHEMERAL", "1")
    with pytest.raises(pytest.skip.Exception) as e:
        _env.qdrant_gate()
    assert "produção" in str(e.value)


def test_instancia_vazia_e_descartavel_e_o_resultado_fica_em_cache(monkeypatch):
    import io, json
    monkeypatch.setattr(_env, "_prod_checked", [])
    resp = json.dumps({"result": {"collections": []}}).encode()
    monkeypatch.setattr(_env.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(resp))
    assert _env.qdrant_production_reason() == ""
    monkeypatch.setattr(_env.urllib.request, "urlopen", lambda *a, **k: 1 / 0)   # não volta a sondar
    assert _env.qdrant_production_reason() == ""


def test_model_in_tags_casa_nome_e_modelo_sem_caixa():
    tags = {"models": [{"name": "BGE-M3:latest", "model": "bge-m3:latest"},
                       {"name": "qwen4:35b-a3b", "model": "qwen4:35b-a3b"},
                       {"name": "cy4k:latest", "model": "cy4k:latest"}]}
    assert _env.model_in_tags(tags, "bge-m3:latest")["name"] == "BGE-M3:latest"
    assert _env.model_in_tags(tags, "bge-m3")["name"] == "BGE-M3:latest"      # :latest implícito
    assert _env.model_in_tags(tags, "QWEN4:35B-A3B")["name"] == "qwen4:35b-a3b"
    assert _env.model_in_tags(tags, "cy4k")["name"] == "cy4k:latest"
    assert _env.model_in_tags(tags, "nao-existe") is None
    assert _env.model_in_tags(tags, "") is None
    assert _env.model_in_tags(None, "x") is None


def test_ollama_model_sonda_o_modelo_nao_so_o_endpoint(monkeypatch):
    import io, json
    resp = json.dumps({"models": [{"name": "qwen4:35b-a3b", "model": "qwen4:35b-a3b"}]}).encode()
    monkeypatch.setattr(_env.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(resp))
    assert _env.ollama_model("qwen4:35b-a3b")[0] is True
    ok, why = _env.ollama_model("bge-m3")
    assert ok is False and "bge-m3" in why
    monkeypatch.setattr(_env.urllib.request, "urlopen", lambda *a, **k: 1 / 0)
    ok, why = _env.ollama_model("bge-m3")
    assert ok is False and "inacessível" in why


def test_docling_model_unavailable_so_reconhece_falha_com_falta_de_cache():
    assert "Docling" in _env.docling_model_unavailable(
        {"state": "FAILED",
         "error": "docling rc=1: huggingface_hub.errors.LocalEntryNotFoundError: ..."})
    assert "Docling" in _env.docling_model_unavailable(
        {"state": "FAILED", "detail": "Cannot find an appropriate cached snapshot folder"})
    # falha real de parsing não pode ser mascarada como dependência
    assert _env.docling_model_unavailable(
        {"state": "FAILED", "error": "docling rc=1: json inválido"}) == ""
    # só FAILED conta: REJECTED/CLASSIFIED nunca são reclassificados
    assert _env.docling_model_unavailable(
        {"state": "REJECTED", "error": "LocalEntryNotFoundError"}) == ""
    assert _env.docling_model_unavailable({"state": "FAILED"}) == ""
    assert _env.docling_model_unavailable(None) == ""
