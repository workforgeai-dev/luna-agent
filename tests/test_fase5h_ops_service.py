"""Fase 5H — ops_service: diagnóstico do falso-insucesso da verificação WORLD_STATE.

Pedido do caso: «verifica se o serviço ollama está activo» (route OPS, READ-ONLY).
Histórico (3/3 e 17 registos no total): `real_ok=True` (o agente corre curl/ps e
reporta correctamente), mas INCOMPLETE — o critério «estado real observado conforme
pedido» (criado em executive.establish_goal para pedidos world:) fica INSUFFICIENT
com ZERO evidência.

Causa demonstrada (WORLD_STATE é um MÉTODO de verificação, não um gate de escrita):
 1. o plano não declara a entidade do serviço (sem nó `entity_ref`/`REQUIRES_STATE`),
    logo `gather_world_evidence` não tem o que observar e devolve [] -> INSUFFICIENT;
 2. o nome do pedido («ollama») não resolve para a entidade do mundo («LLM»,
    external_ref «service:LLM») — `find_by_ref_or_name('ollama')` é None;
 3. uma observação read-only sem valor esperado dá `ok=None` (observa, não julga) ->
    UNAVAILABLE: declarar só `entity_ref` não chega para VERIFIED;
 4. a via FUNCIONA quando a entidade é declarada E resolúvel E o esperado bate o
    observado (REQUIRES_STATE LLM detail=OK, serviço OK -> VERIFIED).

Não há correção funcional nesta fase (ver relatório, PARCIAL — BLOQUEIO CONCRETO): a
correção segura exige uma capacidade delimitada nova (resolução pedido->entidade com
o alias de ambiente ollama<->LLM, e uma verificação read-only «observado == reportado»
que não imponha um pré-requisito REQUIRES_STATE=OK, que partiria diagnósticos quando
o serviço está em baixo). Estes testes FIXAM os invariantes e a autorização.

Mundo mockado e determinístico; nenhum serviço real é iniciado, parado ou alterado.
"""
import tempfile
import types
from pathlib import Path

import pytest

from agent import entities as wm
from agent.contracts import Autonomy, Decision, RiskLevel
from agent.policy import PolicyEngine
from agent.tools import build_registry
from agent.verification import gather_world_evidence, verify_criterion

REQ = "verifica se o serviço ollama está activo"
CRIT = "estado real observado conforme pedido: verifica se o serviço ollama está activo"


def _store_com_servico(nome="LLM", estado="OK"):
    """World store isolado com um SERVICE observado (sem tocar serviços reais)."""
    cfg = types.SimpleNamespace(world_model_path=Path(tempfile.mkdtemp(prefix="f5h-")) / "w.json")
    store = wm.WorldModelStore(cfg.world_model_path)
    sc = wm.make_scope(wm.Scope.GLOBAL)
    e = store.upsert_entity(type="SERVICE", canonical_name=nome, scope=sc,
                            external_ref=f"service:{nome}",
                            provenance=[wm.provenance(type="WORLD_OBSERVATION",
                                                      source=f"world:service:{nome}",
                                                      source_quality="DIRECT_OBSERVATION")])
    store.set_attribute(e["entity_id"], "state", estado,
                        provenance=[wm.provenance(type="WORLD_OBSERVATION",
                                                  source=f"world:service:{nome}",
                                                  source_quality="DIRECT_OBSERVATION")])
    return store


def _task(nodes):
    t = types.SimpleNamespace(id="t", request=REQ, context={})
    t.context["hierarchy"] = {"nodes": nodes}
    return t


# ---------------- autorização preservada (read-only avança, alteração é gated) ----------------

@pytest.mark.parametrize("cmd, decisao, risco", [
    ("systemctl is-active ollama", Decision.ALLOW, RiskLevel.READ_ONLY),
    ("curl -s http://127.0.0.1:11434/api/tags", Decision.ALLOW, RiskLevel.READ_ONLY),
    ("systemctl restart ollama", Decision.CONFIRM, RiskLevel.PRIVILEGED),
    ("systemctl stop ollama", Decision.CONFIRM, RiskLevel.PRIVILEGED),
])
def test_autorizacao_read_only_avanca_alteracao_de_estado_exige_confirmacao(cmd, decisao, risco):
    wd = Path(tempfile.mkdtemp(prefix="f5h-"))
    d = PolicyEngine().decide(build_registry()["run"], {"command": cmd}, Autonomy.STANDARD, wd)
    assert d.decision == decisao and d.risk == risco


# ---------------- o caminho DECLARADO (REQUIRES_STATE/entity_ref) ----------------
# NOTA 5I: `gather_world_evidence` passou a produzir TAMBÉM a verificação
# read-only «observado == reportado» (verifier="service_state", ver Fase 5I),
# que vem do PEDIDO e não do plano. Estes testes do caminho DECLARADO filtram
# por `verifier=="world_model"` para isolar o que verificam; a lacuna que o
# `_task` sem resposta deixava (evidência vazia) está fechada pela 5I e é
# coberta em tests/test_fase5i_service_state.py.

def _decl(ev):
    return [e for e in ev if e.get("verifier") == "world_model"]


def test_sem_entidade_declarada_o_caminho_declarado_fica_vazio():
    # o caminho DECLARADO continua vazio sem nó de entidade (o histórico); a 5I
    # cobre a lacuna pela via service_state (observado==reportado), não aqui.
    store = _store_com_servico()
    task = _task({"n1": {"id": "n1", "entity_ref": "", "depends_on": []}})
    assert _decl(gather_world_evidence(task, world=store)) == []


def test_nome_do_pedido_ollama_nao_resolve_no_caminho_declarado():
    # find_by_ref_or_name não conhece o alias de ambiente (ollama!=LLM); é a
    # resolução determinística da 5I (service_state_qa.resolve_service) que o faz.
    store = _store_com_servico()
    assert wm.find_by_ref_or_name(store, "LLM") is not None
    assert wm.find_by_ref_or_name(store, "ollama") is None
    task = _task({"n1": {"id": "n1", "entity_ref": "ollama", "depends_on": []}})
    decl = _decl(gather_world_evidence(task, world=store))
    assert len(decl) == 1 and decl[0]["ok"] is None and "não está no modelo" in decl[0]["detail"]


def test_entity_ref_sem_valor_esperado_observa_mas_nao_julga():
    # observação read-only sem expected -> ok=None (observa, não julga)
    store = _store_com_servico()
    task = _task({"n1": {"id": "n1", "entity_ref": "LLM", "depends_on": []}})
    decl = _decl(gather_world_evidence(task, world=store))
    assert len(decl) == 1 and decl[0]["ok"] is None and "sem valor esperado" in decl[0]["detail"]


def test_entidade_declarada_resoluvel_e_estado_esperado_verifica():
    store = _store_com_servico(estado="OK")
    task = _task({"n1": {"id": "n1", "entity_ref": "LLM",
                         "depends_on": [{"kind": "REQUIRES_STATE", "ref": "LLM", "detail": "OK"}]}})
    decl = _decl(gather_world_evidence(task, world=store))
    assert len(decl) == 1 and decl[0]["ok"] is True and decl[0]["method"] == "WORLD_STATE"
    assert verify_criterion(task, CRIT, decl, depth="MODERATE")["status"] == "VERIFIED"


def test_entidade_errada_observa_o_servico_errado():
    # declarar a entidade errada "verifica" o serviço errado: a declaração tem de
    # corresponder ao serviço pedido (não basta um serviço qualquer estar OK).
    store = _store_com_servico(nome="QDRANT", estado="OK")   # só QDRANT no mundo, não LLM
    task = _task({"n1": {"id": "n1", "entity_ref": "QDRANT",
                         "depends_on": [{"kind": "REQUIRES_STATE", "ref": "QDRANT", "detail": "OK"}]}})
    decl = _decl(gather_world_evidence(task, world=store))
    qdrant_id = wm.find_by_ref_or_name(store, "QDRANT")["entity_id"]
    assert len(decl) == 1 and decl[0]["ok"] is True          # observou QDRANT, o serviço errado
    assert decl[0]["origin"] == f"world:{qdrant_id}"
    # a entidade do pedido (ollama/LLM) nunca foi observada
    assert wm.find_by_ref_or_name(store, "LLM") is None


# ---------------- a evidência de comando (curl) não satisfaz o critério world: ----------------

def test_evidencia_de_comando_nao_satisfaz_o_criterio_de_estado():
    # a run de curl do agente produz evidência de execução, não world:; o critério
    # «estado real observado» continua sem a sua evidência própria -> não VERIFIED
    task = _task({})
    exec_ev = [{"origin": "check:passos sem falha", "ok": True, "method": "STRUCTURAL",
                "independence": "NONE", "detail": "1 passo ok", "observed_at": 1.0}]
    v = verify_criterion(task, CRIT, exec_ev, depth="MODERATE")
    assert v["status"] != "VERIFIED"
