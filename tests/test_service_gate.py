"""O gate de serviços reais: SKIP local com razão, FAIL na qualificação."""
import _env
import pytest


def test_disponivel_nao_faz_nada():
    _env.service_gate(True, "x", strict=True)
    _env.service_gate(True, "x", strict=False)


def test_local_sem_servico_e_skip_com_razao():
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
                                            ("", False), ("0", False), ("no", False)])
def test_variavel_de_ambiente_aceita_valores_truthy(valor, esperado, monkeypatch):
    import importlib
    monkeypatch.setenv("LUNA_REQUIRE_SERVICES", valor)
    try:
        assert importlib.reload(_env).REQUIRE_SERVICES is esperado
    finally:
        monkeypatch.delenv("LUNA_REQUIRE_SERVICES", raising=False)
        importlib.reload(_env)
