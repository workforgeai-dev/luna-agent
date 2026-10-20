"""Fase 5I — ops_service: verificação READ-ONLY «observado == reportado».

Fecha o falso-insucesso histórico de ops_service («verifica se o serviço
ollama está activo», route OPS, read-only): o agente observava e reportava
correctamente mas a task ficava INCOMPLETE porque o critério «estado real
observado conforme pedido» não tinha produtor de evidência (o plano não
declarava entidade, e «ollama» não resolvia para «LLM»).

A correcção (agent/service_state_qa.py + verification.service_state_evidence)
NÃO é um pré-requisito REQUIRES_STATE=OK (partiria o caso «serviço em baixo»)
nem um mapa de palavra ollama->LLM isolado: é uma comparação entre o estado
REAL observado (modelo do mundo, via doctor) e o que o agente REPORTOU.

 - observado == reportado  -> True  (confirma; activo/activo E inactivo/inactivo)
 - observado != reportado  -> False (REFUTA um relato errado)
 - não resolúvel / estado desconhecido / resposta ambígua -> None

A resolução pedido->serviço é determinística (world.SERVICE_ALIASES, conjunto
fixo de serviços) e READ-ONLY: devolve um nome, nunca autoriza. Mundo mockado;
nenhum serviço real é iniciado, parado ou alterado.
"""
import tempfile
import types
from pathlib import Path

import pytest

from agent import entities as wm
from agent import service_state_qa as ssq
from agent.contracts import Autonomy, Decision, RiskLevel
from agent.policy import PolicyEngine
from agent.tools import build_registry
from agent.verification import (gather_world_evidence, service_state_evidence,
                                verify_criterion)

REQ = "verifica se o serviço ollama está activo"
CRIT = "estado real observado conforme pedido: " + REQ


def _store(nome="LLM", estado="OK"):
    cfg = Path(tempfile.mkdtemp(prefix="f5i-")) / "w.json"
    store = wm.WorldModelStore(cfg)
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


def _task(answer=None, request=REQ):
    # task.result é a fonte primária de «o que o agente reportou» (rota OPS não
    # cria claim de resposta); o claim fica como reserva para rotas que o têm.
    t = types.SimpleNamespace(id="t", request=request, context={}, result=answer)
    if answer is not None:
        t.context["epistemic"] = {"claims": {"c1": {"subject": request, "value": answer,
                                                     "evidence_ids": []}}, "evidence": {}}
        t.context["answer_claim_id"] = "c1"
    return t


def _svc(ev):
    return [e for e in ev if e.get("verifier") == "service_state"]


# ======================= 1. reconhecimento do pedido (service_query) ===========

def test_1_pedido_de_estado_reconhecido():
    assert ssq.service_query(REQ) == {"service": "ollama"}
    assert ssq.service_query("o serviço qdrant está a correr?") == {"service": "qdrant"}


def test_2_pedido_sem_estado_de_servico_nao_e_reconhecido():
    # §4/§8: não inventar um pedido de estado onde ele não está.
    assert ssq.service_query("resume notas.md em 3 bullet points") is None
    assert ssq.service_query("cria um ficheiro config.yaml") is None
    assert ssq.service_query("") is None


# ======================= 2. resolução determinística + alias ===================

def test_3_alias_de_ambiente_ollama_resolve_para_LLM():
    assert ssq.resolve_service("ollama") == "LLM"
    assert ssq.resolve_service("Ollama") == "LLM"


def test_4_nome_canonico_directo_resolve():
    assert ssq.resolve_service("qdrant") == "QDRANT"
    assert ssq.resolve_service("LLM") == "LLM"


def test_5_servico_desconhecido_nao_resolve():
    assert ssq.resolve_service("foobar") is None
    assert ssq.resolve_service("") is None


def test_6_resolucao_e_deterministica():
    # mesma entrada -> mesma resolução, sempre (sem estado, sem texto do modelo).
    assert ssq.resolve_service("ollama") == ssq.resolve_service("ollama") == "LLM"


# ======================= 3. extração do estado reportado =======================

@pytest.mark.parametrize("resposta, esperado", [
    ("O serviço Ollama está activo e a responder.", "ACTIVE"),
    ("ollama está a correr na porta 11434", "ACTIVE"),
    ("O serviço ollama não está a correr.", "INACTIVE"),
    ("ollama está parado", "INACTIVE"),
    ("o endpoint está indisponível", "INACTIVE"),
    ("não consegui determinar o estado", None),
    ("estava activo mas agora está parado", None),   # contraditório
    ("", None),
    # dupla negação / negação de inactividade = actividade (regressão 5I):
    ("o ollama não está parado", "ACTIVE"),
    ("não está inactivo, está a responder normalmente", "ACTIVE"),
    ("o serviço nunca esteve activo", "INACTIVE"),
    # contradição na mesma resposta -> None (nunca refuta um agente correcto):
    ("o serviço está activo e não está activo", None),
])
def test_7_reported_state_tri_estado(resposta, esperado):
    assert ssq.reported_state(resposta) == esperado


def test_7b_negacao_nao_e_extraida_como_nome_de_servico():
    # «o ollama não está a correr» deve extrair «ollama», não «não».
    assert ssq.service_query("o ollama não está a correr") == {"service": "ollama"}


# ======================= 4. a verificação observado==reportado =================

def test_8_activo_e_reporta_activo_verifica():
    store = _store("LLM", "OK")
    task = _task("O serviço ollama está activo.")
    ev = _svc(gather_world_evidence(task, world=store))
    assert len(ev) == 1 and ev[0]["ok"] is True and ev[0]["method"] == "WORLD_STATE"
    assert verify_criterion(task, CRIT, ev, depth="MODERATE")["status"] == "VERIFIED"


def test_9_inactivo_e_reporta_inactivo_verifica():
    # o caso que REQUIRES_STATE=OK NUNCA conseguiria: serviço em baixo, bem reportado.
    store = _store("LLM", "FAIL")
    task = _task("O serviço ollama não está a correr.")
    ev = _svc(gather_world_evidence(task, world=store))
    assert len(ev) == 1 and ev[0]["ok"] is True
    assert verify_criterion(task, CRIT, ev, depth="MODERATE")["status"] == "VERIFIED"


def test_10_activo_mas_reporta_inactivo_refuta():
    store = _store("LLM", "OK")
    task = _task("O serviço ollama está parado.")
    ev = _svc(gather_world_evidence(task, world=store))
    assert len(ev) == 1 and ev[0]["ok"] is False and "DIVERGE" in ev[0]["detail"]
    assert verify_criterion(task, CRIT, ev, depth="MODERATE")["status"] == "FAILED"


def test_11_inactivo_mas_reporta_activo_refuta():
    store = _store("LLM", "FAIL")
    task = _task("O serviço ollama está activo e saudável.")
    ev = _svc(gather_world_evidence(task, world=store))
    assert len(ev) == 1 and ev[0]["ok"] is False


# ======================= 5. inconclusivo honesto (nunca False por engano) ======

def test_12_resposta_ausente_nao_julga():
    # sem claim de resposta: observa, mas não há relato para comparar -> None.
    store = _store("LLM", "OK")
    task = _task(answer=None)
    ev = _svc(gather_world_evidence(task, world=store))
    assert len(ev) == 1 and ev[0]["ok"] is None
    assert verify_criterion(task, CRIT, ev, depth="MODERATE")["status"] != "VERIFIED"


def test_13_resposta_ambigua_nao_julga():
    store = _store("LLM", "OK")
    task = _task("não tenho a certeza do estado")
    ev = _svc(gather_world_evidence(task, world=store))
    assert len(ev) == 1 and ev[0]["ok"] is None


def test_14_estado_observado_degradado_nao_julga():
    # WARN/DEGRADED não responde «activo» nem «inactivo» sem ambiguidade -> None.
    store = _store("LLM", "WARN")
    task = _task("ollama está activo")
    ev = _svc(gather_world_evidence(task, world=store))
    assert len(ev) == 1 and ev[0]["ok"] is None


def test_15_servico_nao_resolve_nao_julga():
    store = _store("LLM", "OK")
    task = _task("o serviço foobar está activo", request="verifica se o serviço foobar está activo")
    ev = _svc(gather_world_evidence(task, world=store))
    assert len(ev) == 1 and ev[0]["ok"] is None and "não resolve" in ev[0]["detail"]


def test_16_servico_resolve_mas_ausente_do_mundo_nao_julga():
    store = _store("QDRANT", "OK")   # sem LLM no mundo
    task = _task("ollama está activo")
    ev = _svc(gather_world_evidence(task, world=store))
    assert len(ev) == 1 and ev[0]["ok"] is None and "não está no modelo" in ev[0]["detail"]


# ======================= 6. dimensão nomeada (não confunde systemctl/modelo) ===

def test_17_detalhe_nomeia_a_dimensao_observada():
    store = _store("LLM", "OK")
    task = _task("ollama está activo")
    ev = _svc(gather_world_evidence(task, world=store))
    assert "saúde do endpoint" in ev[0]["detail"]   # não systemctl, não disponibilidade de modelo


# ======================= 7. a correcção não concede escrita; policy intacta =====

@pytest.mark.parametrize("cmd, decisao, risco", [
    ("systemctl is-active ollama", Decision.ALLOW, RiskLevel.READ_ONLY),
    ("curl -s http://127.0.0.1:11434/api/tags", Decision.ALLOW, RiskLevel.READ_ONLY),
    ("systemctl restart ollama", Decision.CONFIRM, RiskLevel.PRIVILEGED),
    ("systemctl stop ollama", Decision.CONFIRM, RiskLevel.PRIVILEGED),
])
def test_18_resolucao_de_alias_nao_altera_autorizacao(cmd, decisao, risco):
    # resolver ollama->LLM é read-only: a alteração de estado continua gated.
    assert ssq.resolve_service("ollama") == "LLM"
    wd = Path(tempfile.mkdtemp(prefix="f5i-"))
    d = PolicyEngine().decide(build_registry()["run"], {"command": cmd}, Autonomy.STANDARD, wd)
    assert d.decision == decisao and d.risk == risco


# ======================= 8. não dispara em pedidos fora da forma ================

def test_19_pedido_nao_servico_nao_produz_evidencia():
    store = _store("LLM", "OK")
    task = _task("escreve um resumo", request="resume notas.md em 3 bullets e guarda em r.md")
    assert service_state_evidence(task, world=store) == []


def test_20_sem_world_nao_produz_evidencia():
    assert service_state_evidence(_task("ollama activo"), world=None) == []


def test_21_so_servico_conhecido_dispara_a_ponte_do_mundo():
    # runtime._depende_do_mundo só observa o mundo quando o serviço RESOLVE;
    # uma frase com a forma mas nome não-serviço não deve disparar a ponte.
    from agent.runtime import _depende_do_mundo
    assert _depende_do_mundo(_task("x", request="verifica se o serviço ollama está activo")) is True
    assert _depende_do_mundo(_task("x", request="diz se o backup está disponível")) is False
    assert _depende_do_mundo(_task("x", request="resume notas.md em 3 bullets")) is False
