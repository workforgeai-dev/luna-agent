"""§16 — testes da camada Mission (agent/missions.py).

A Mission é composição que SÓ estreita (INV-3). Estes testes provam cada
propriedade em vez de a assumir: assinatura fail-closed, allow-list por nome,
expiry, kill-switch, derivação monotónica, persistência atómica, e — o mais
importante — que o gate NUNCA converte DENY/CONFIRM em ALLOW.
"""
import time

import pytest

from agent import missions as m
from agent.config import AgentConfig
from agent.contracts import Decision, RiskLevel
from agent.policy import PolicyResult
from agent.tools import ToolSpec


# -- fixtures mínimas -------------------------------------------------------
@pytest.fixture
def config(tmp_path):
    return AgentConfig(state_root=tmp_path / "state")


def _spec(name):
    return ToolSpec(name=name, description="", risk_level=RiskLevel.SAFE_WRITE,
                    read_only=False, run=lambda a, c: (True, "", ""))


def _res(decision, risk=RiskLevel.SAFE_WRITE, human_only=False):
    return PolicyResult(decision, risk, "teste", human_only=human_only)


def _mission(config, **kw):
    spec = kw.pop("spec", "objective=auditar;tools=read_file,run_command;ttl=1h")
    return m.build_from_cli(spec, config=config, **kw)


# -- integridade (fail-closed) ---------------------------------------------
def test_build_sign_verify_roundtrip(config):
    ms = _mission(config)
    ok, why = ms.verify(m.scope_key(config))
    assert ok, why
    assert ms.allowed_tools == frozenset({"read_file", "run_command"})
    assert ms.data_scope == ""
    assert ms.mission_id.startswith("mission-")


def test_tamper_objective_breaks_signature(config):
    ms = _mission(config)
    import dataclasses
    forged = dataclasses.replace(ms, objective="exfiltrar tudo")
    ok, why = forged.verify(m.scope_key(config))
    assert not ok and why                         # rejeitado, com motivo


def test_tamper_tools_breaks_signature(config):
    ms = _mission(config)
    import dataclasses
    forged = dataclasses.replace(ms, allowed_tools=frozenset({"read_file", "run_command", "delete"}))
    ok, _ = forged.verify(m.scope_key(config))
    assert not ok


def test_wrong_key_fails(config):
    ms = _mission(config)
    ok, _ = ms.verify(b"chave errada" * 4)
    assert not ok


# -- gate: só estreita, nunca alarga (INV-3) --------------------------------
def test_gate_tool_in_allowlist_passes_unchanged(config):
    ms = _mission(config)
    res = _res(Decision.CONFIRM)
    g = m.mission_gate(ms, res, _spec("read_file"), {})
    assert g.status == m.IN_MISSION
    assert g.decision is res                      # exactamente a mesma decisão


def test_gate_tool_not_in_allowlist_blocks(config):
    ms = _mission(config)
    g = m.mission_gate(ms, _res(Decision.ALLOW), _spec("delete_file"), {})
    assert g.status == m.OUT_OF_MISSION
    assert g.detail["code"] == "TOOL_NOT_ALLOWED"


def test_gate_empty_allowlist_allows_any_tool(config):
    ms = _mission(config, spec="objective=livre;ttl=1h")
    assert ms.allowed_tools == frozenset()
    g = m.mission_gate(ms, _res(Decision.ALLOW), _spec("qualquer_tool"), {})
    assert g.status == m.IN_MISSION


def test_gate_never_flips_confirm_to_allow(config):
    ms = _mission(config)
    res = _res(Decision.CONFIRM, risk=RiskLevel.PRIVILEGED, human_only=True)
    g = m.mission_gate(ms, res, _spec("run_command"), {})
    assert g.decision.decision == Decision.CONFIRM
    assert g.decision.human_only is True


def test_gate_deny_is_sovereign_even_for_blocked_tool(config):
    # DENY passa inalterado mesmo quando a tool nem está na allow-list:
    # a Mission nunca "resgata" uma tool proibida, e nunca pisa um DENY.
    ms = _mission(config)
    res = _res(Decision.DENY)
    g = m.mission_gate(ms, res, _spec("delete_file"), {})
    assert g.status == m.IN_MISSION
    assert g.decision.decision == Decision.DENY


# -- expiry -----------------------------------------------------------------
def test_gate_expired_mission_blocks(config):
    ms = _mission(config)
    future = ms.expires_at + 1.0
    g = m.mission_gate(ms, _res(Decision.ALLOW), _spec("read_file"), {}, now=future)
    assert g.status == m.OUT_OF_MISSION
    assert g.detail["code"] == "MISSION_EXPIRED"


# -- kill-switch AI_MISSIONS=0 ----------------------------------------------
def test_kill_switch_disables_gate(config, monkeypatch):
    ms = _mission(config)
    monkeypatch.setenv("AI_MISSIONS", "0")
    assert not m.missions_enabled()
    # mesmo com tool fora da allow-list, o gate passa inalterado
    res = _res(Decision.ALLOW)
    g = m.mission_gate(ms, res, _spec("delete_file"), {})
    assert g.status == m.IN_MISSION and g.decision is res


def test_kill_switch_absent_means_enabled(config, monkeypatch):
    monkeypatch.delenv("AI_MISSIONS", raising=False)
    assert m.missions_enabled()


def test_gate_none_mission_passthrough(config):
    res = _res(Decision.CONFIRM)
    g = m.mission_gate(None, res, _spec("x"), {})
    assert g.status == m.IN_MISSION and g.decision is res


# -- derivação monotónica (child > parent é erro) ---------------------------
def test_derive_narrows_tools_ok(config):
    parent = _mission(config)
    child = parent.derive(key=m.scope_key(config), allowed_tools=["read_file"])
    assert child.allowed_tools == frozenset({"read_file"})
    assert child.parent_mission == parent.mission_id
    ok, _ = child.verify(m.scope_key(config))
    assert ok


def test_derive_widening_tools_rejected(config):
    parent = _mission(config)
    with pytest.raises(m.MissionError):
        parent.derive(key=m.scope_key(config), allowed_tools=["read_file", "novo_tool"])


def test_derive_empty_tools_when_parent_restricts_rejected(config):
    # filho sem restrição = universal = alargar um pai restrito -> proibido
    parent = _mission(config)
    with pytest.raises(m.MissionError):
        parent.derive(key=m.scope_key(config), allowed_tools=[])


def test_derive_ttl_beyond_parent_rejected(config):
    parent = _mission(config)
    with pytest.raises(m.MissionError):
        parent.derive(key=m.scope_key(config), ttl=m.MAX_TTL_SECONDS, now=parent.created_at)


# -- parse_spec (origem humana) ---------------------------------------------
def test_parse_spec_requires_objective():
    with pytest.raises(m.MissionError):
        m.parse_spec("tools=read_file;ttl=1h")


def test_parse_spec_unknown_key():
    with pytest.raises(m.MissionError):
        m.parse_spec("objective=x;foo=bar")


def test_parse_spec_segment_without_equals():
    with pytest.raises(m.MissionError):
        m.parse_spec("objective=x;lixo")


def test_parse_spec_collects_tools_and_ttl():
    p = m.parse_spec("objective=o;tools=a, b ,c;ttl=30m;data=d;id=mx;parent=mp")
    assert p["tools"] == {"a", "b", "c"}
    assert p["ttl"] == 1800.0
    assert p["id"] == "mx" and p["parent"] == "mp" and p["data"] == "d"


# -- persistência + sessão activa -------------------------------------------
def test_save_load_roundtrip(config):
    ms = _mission(config)
    m.save(ms, config)
    loaded = m.load(ms.mission_id, config)
    assert loaded.to_dict() == ms.to_dict()


def test_active_session_lifecycle(config):
    ms = _mission(config)
    m.save(ms, config)
    m.set_active(ms.mission_id, config)
    assert m.load_active(config).mission_id == ms.mission_id
    m.clear_active(config)
    assert m.load_active(config) is None


def test_load_active_kill_switch_returns_none(config, monkeypatch):
    ms = _mission(config)
    m.save(ms, config)
    m.set_active(ms.mission_id, config)
    monkeypatch.setenv("AI_MISSIONS", "0")
    assert m.load_active(config) is None


def test_load_active_tampered_file_fails_closed(config):
    import json
    ms = _mission(config)
    path = m.save(ms, config)
    m.set_active(ms.mission_id, config)
    raw = json.loads(path.read_text())
    raw["allowed_tools"] = ["read_file", "run_command", "delete_everything"]
    path.write_text(json.dumps(raw))
    # assinatura já não bate -> load_active trata como ausência (fail-closed)
    assert m.load_active(config) is None


def test_invalid_mission_id_rejected(config):
    import dataclasses
    ms = dataclasses.replace(_mission(config), mission_id="../escape")
    with pytest.raises(m.MissionError):
        m.save(ms, config)
    with pytest.raises(m.MissionError):
        m.load("../escape", config)


def test_load_missing_mission_returns_none(config):
    assert m.load("nao-existe", config) is None
    assert m.active_id(config) == ""
    assert m.load_active(config) is None


def test_compensation_outside_mission_does_not_run(config, tmp_path):
    # sec-review 2026-10-08: a compensação (delete de um ficheiro criado) corria
    # mesmo com `delete` fora da allow-list da missão
    import types
    from agent import simulation as sim
    from agent.contracts import Autonomy
    from agent.policy import PolicyEngine
    from agent.tools import ToolContext, build_registry
    work = tmp_path / "ws"
    work.mkdir()
    fpath = work / "novo.txt"
    fpath.write_text("x")
    step = types.SimpleNamespace(
        tool="write_file", args={"path": str(fpath)},
        transaction={"class": sim.TransactionClass.REVERSIBLE.value, "committed": True})
    kw = dict(registry=build_registry(), tctx=ToolContext(working_directory=work),
              policy=PolicyEngine(), autonomy=Autonomy.AUTONOMOUS, wd=work, task=None,
              confirm=lambda *a: True)
    r = sim.rollback_transaction(step, mission=_mission(config, spec="objective=x;tools=write_file;ttl=1h"), **kw)
    assert not r["rolled_back"] and "fora da missão" in r["reason"]
    assert fpath.exists()
    r = sim.rollback_transaction(step, mission=_mission(config, spec="objective=x;tools=write_file,delete;ttl=1h"), **kw)
    assert r["rolled_back"], r["reason"]
    assert not fpath.exists()

def test_task_creation_binds_mission_snapshot(config, tmp_path, monkeypatch):
    task = __import__("agent.contracts", fromlist=["Task"]).Task(
        request="x", working_directory=str(tmp_path))
    task.context = {"mission_bound": True, "mission": None}
    assert m.resolve_for_task(task, config) is None
    active = _mission(config)
    m.save(active, config); m.set_active(active.mission_id, config)
    m.bind_task(task, config)
    # Trocar a missão activa não muda a autoridade desta task.
    other = _mission(config, spec="objective=outra;tools=list_dir;ttl=1h")
    m.save(other, config); m.set_active(other.mission_id, config)
    got = m.resolve_for_task(task, config)
    assert got is not None and got.mission_id == active.mission_id
    # Snapshot adulterado falha fechado (missão expirada), não cai para baseline.
    task.context["mission"] = dict(task.context["mission"])
    task.context["mission"]["objective"] = "adulterado"
    got = m.resolve_for_task(task, config)
    assert got is not None and got.is_expired()

def test_taskmanager_binds_active_mission_and_preserves_after_switch(config, tmp_path):
    from agent.contracts import Task
    from agent.taskmanager import TaskManager
    ws = tmp_path / "ws"; ws.mkdir()
    mission = _mission(config, spec="objective=task-bound;tools=list_dir,read_file;ttl=1h")
    m.save(mission, config)
    m.set_active(mission.mission_id, config)
    tm = TaskManager(config)
    task = tm.create("t", working_directory=str(ws))
    assert task.context["mission_bound"] is True
    assert task.context["mission"]["mission_id"] == mission.mission_id
    other = _mission(config, spec="objective=other;tools=write_file;ttl=1h")
    m.save(other, config); m.set_active(other.mission_id, config)
    got = m.resolve_for_task(task, config)
    assert got is not None and got.mission_id == mission.mission_id
