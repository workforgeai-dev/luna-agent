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


# ---------------- o falso-insucesso: critério world: sem evidência ----------------

def test_sem_entidade_declarada_nao_ha_evidencia_e_fica_insufficient():
    # reproduz o histórico: plano sem nó de entidade -> gather_world_evidence []
    store = _store_com_servico()
    task = _task({"n1": {"id": "n1", "entity_ref": "", "depends_on": []}})
    ev = gather_world_evidence(task, world=store)
    assert ev == []
    assert verify_criterion(task, CRIT, ev, depth="MODERATE")["status"] == "INSUFFICIENT"


def test_nome_do_pedido_ollama_nao_resolve_para_a_entidade_do_mundo():
    # o blocker concreto de nomes: ollama != LLM
    store = _store_com_servico()
    assert wm.find_by_ref_or_name(store, "LLM") is not None
    assert wm.find_by_ref_or_name(store, "ollama") is None
    task = _task({"n1": {"id": "n1", "entity_ref": "ollama", "depends_on": []}})
    ev = gather_world_evidence(task, world=store)
    assert len(ev) == 1 and ev[0]["ok"] is None and "não está no modelo" in ev[0]["detail"]
    assert verify_criterion(task, CRIT, ev, depth="MODERATE")["status"] == "UNAVAILABLE"


def test_entity_ref_sem_valor_esperado_observa_mas_nao_julga():
    # observação read-only sem expected -> ok=None (observa, não julga) -> UNAVAILABLE
    store = _store_com_servico()
    task = _task({"n1": {"id": "n1", "entity_ref": "LLM", "depends_on": []}})
    ev = gather_world_evidence(task, world=store)
    assert len(ev) == 1 and ev[0]["ok"] is None and "sem valor esperado" in ev[0]["detail"]
    assert verify_criterion(task, CRIT, ev, depth="MODERATE")["status"] == "UNAVAILABLE"


# ---------------- a via FUNCIONA quando a entidade é declarada, resolúvel e o esperado bate ----------------

def test_entidade_declarada_resoluvel_e_estado_esperado_verifica():
    store = _store_com_servico(estado="OK")
    task = _task({"n1": {"id": "n1", "entity_ref": "LLM",
                         "depends_on": [{"kind": "REQUIRES_STATE", "ref": "LLM", "detail": "OK"}]}})
    ev = gather_world_evidence(task, world=store)
    assert len(ev) == 1 and ev[0]["ok"] is True and ev[0]["method"] == "WORLD_STATE"
    assert verify_criterion(task, CRIT, ev, depth="MODERATE")["status"] == "VERIFIED"


def test_entidade_errada_observa_o_servico_errado():
    # declarar a entidade errada "verifica" o serviço errado: a declaração tem de
    # corresponder ao serviço pedido (não basta um serviço qualquer estar OK).
    store = _store_com_servico(nome="QDRANT", estado="OK")   # só QDRANT no mundo, não LLM
    task = _task({"n1": {"id": "n1", "entity_ref": "QDRANT",
                         "depends_on": [{"kind": "REQUIRES_STATE", "ref": "QDRANT", "detail": "OK"}]}})
    ev = gather_world_evidence(task, world=store)
    qdrant_id = wm.find_by_ref_or_name(store, "QDRANT")["entity_id"]
    assert len(ev) == 1 and ev[0]["ok"] is True          # observou QDRANT, o serviço errado
    assert ev[0]["origin"] == f"world:{qdrant_id}"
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
