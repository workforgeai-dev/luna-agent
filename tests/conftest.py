"""Hermeticidade: a selecção de modelos (catalog.resolve_models) filtra pelos
modelos instalados no Ollama local. Sem isto, o resultado dos testes dependeria
de `ollama list` da máquina (ex.: cy4k em falta → fallback SECURITY). Lista
vazia = sem filtro, o comportamento determinístico de sempre. Testes que
precisem de uma lista concreta fazem o seu próprio mock.patch por cima."""
import os
import tempfile
from pathlib import Path
from unittest import mock

import pytest

# Qdrant persistente (127.0.0.1:6333): sem AI_QDRANT_URL explícito, nenhum teste pode cair
# no default do AgentConfig. O porto 9 é um descarte (ver tests/_env.py: UNPROVISIONED).
_q = os.environ.get("AI_QDRANT_URL", "").strip()
if not _q:                                                  # ausente OU vazio
    os.environ["AI_QDRANT_URL"] = "http://127.0.0.1:9"
else:                       # valor herdado da shell que aponta ao persistente / fora do loopback
    from urllib.parse import urlsplit
    try:
        _u = urlsplit(_q)
        _mau = _u.hostname not in ("127.0.0.1", "::1") or _u.port in (None, 6333, 6334)
        # porto alto também é recusado se não vier declarado efémero (p.ex. túnel para outra máquina)
        _decl = (os.environ.get("LUNA_QDRANT_EPHEMERAL", "").strip().lower() in ("1", "true", "yes", "on")
                 or bool(os.environ.get("LUNA_QDRANT_GATE_CONTAINER", "").strip()))
        _mau = _mau or not _decl
    except ValueError:
        _mau = True
    if _mau:
        os.environ["LUNA_QDRANT_REJECTED_URL"] = _q
        os.environ["AI_QDRANT_URL"] = "http://127.0.0.1:9"

# A allowlist de workspaces é obrigatória. Os testes usam temporários e o
# próprio worktree; o ambiente de produção não herda esta configuração.
if "AI_WORKSPACE_ROOTS" not in os.environ:
    os.environ["AI_WORKSPACE_ROOTS"] = os.pathsep.join(
        (tempfile.gettempdir(), str(Path(__file__).resolve().parents[1])))


@pytest.fixture(autouse=True)
def _no_real_installed_models():
    # L4.2: residentes no Ollama (/api/ps) idem — None = desconhecido.
    # Governor: a admissão lê MemAvailable e /api/ps REAIS; sem isto um teste
    # passaria ou esperaria conforme a carga da máquina. tests/test_governor.py
    # repõe o real com leituras injectadas.
    # World Model: snapshot() lia /api/tags REAL e ficava em cache 30 s entre
    # testes; com o Ollama em baixo a capability ficava "missing" e 5 testes de
    # resume viam estado obsoleto (medido com o endpoint numa porta morta).
    # Por omissão todo o catálogo está instalado; quem testa lacunas faz o seu
    # próprio patch de agent.doctor.installed_models por cima.
    from agent import world
    from agent.catalog import ModelCatalog
    ids = [m["id"] for m in ModelCatalog().models]
    world.reset_cache()
    with mock.patch("agent.catalog.installed_for_routing", return_value=[]), \
         mock.patch("agent.catalog.resident_for_placement", return_value=None), \
         mock.patch("agent.governor.for_config", return_value=None), \
         mock.patch("agent.doctor.installed_models", side_effect=lambda *a, **k: list(ids)):
        yield
    world.reset_cache()


_ABSENT = object()


@pytest.fixture(autouse=True)
def _restore_runtime_module_attrs():
    """14 ficheiros de teste substituem `agent.runtime.make_plan`/`next_action`/
    `progress`/`control`/`_world_observed` por stubs DIRECTAMENTE no módulo, sem
    restauro (padrão herdado de test_m17/m18/m19). O stub sobrevive ao teste que
    o pôs e passa a ser visto por qualquer teste posterior que entre no loop
    real — flake dependente da ordem de recolha, que é a causa do
    `test_m19 auto-repair: repairs 3 != 1` (passa isolado, falha em suite).

    Restaurar por TESTE, não por módulo: os stubs são postos em setUp ou dentro
    do próprio teste (nenhum dos 14 usa setUpClass), por isso o restauro no
    teardown não lhes retira nada. Compara por identidade, logo caches mutados
    in-place não são afectados."""
    import agent.runtime as _rt
    before = dict(vars(_rt))
    yield
    for k, v in before.items():
        if vars(_rt).get(k, _ABSENT) is not v:
            setattr(_rt, k, v)
    for k in [k for k in vars(_rt) if k not in before]:
        delattr(_rt, k)


@pytest.fixture(autouse=True)
def _reset_state_boundary():
    """Cada teste tem o seu próprio conjunto de configs/state roots."""
    from agent import state_boundary
    with state_boundary._LOCK:
        state_boundary._REGISTERED.clear()
    try:
        yield
    finally:
        with state_boundary._LOCK:
            state_boundary._REGISTERED.clear()


@pytest.fixture(autouse=True)
def _enable_test_leases():
    """Fronteira de teste explícita: produção nunca ativa este modo."""
    from agent import runtime_exec
    runtime_exec._enable_test_leases()
    try:
        yield
    finally:
        runtime_exec._disable_test_leases()
