"""Testes do broker de decisão (missão ORCHESTRATION §30/§33).

Cobertura: FAST vs DEEP, modelo por capability (security=cy4k), placement
LOCAL/REMOTE/PARALLEL, número mínimo de agentes, superfícies hack/osint,
override --fast/--deep. Tudo determinístico (sem LLM, sem rede).
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent.broker import Plan, decide, model_for  # noqa: E402
from agent.routing import route  # noqa: E402

GEN, SEC = "qwen3.6:35b-a3b", "cy4k:latest"


def _d(text, surface="ai", force_mode=""):
    return decide(route(text), general=GEN, security=SEC,
                  force_mode=force_mode, surface=surface)


# --- modelo por capability -------------------------------------------------
def test_model_for_security_uses_cy4k():
    assert model_for("SECURITY", general=GEN, security=SEC) == SEC


def test_model_for_general_uses_general():
    assert model_for("GENERAL", general=GEN, security=SEC) == GEN
    assert model_for("CODING", general=GEN, security=SEC) == GEN


def test_security_route_gets_cy4k_model():
    p = _d("audita este projeto em segurança e corrige o sqli")
    assert p.model == SEC
    assert p.mode == "DEEP"          # SECURITY é domínio pesado


# --- FAST vs DEEP -----------------------------------------------------------
def test_simple_question_is_fast_single_agent():
    p = _d("explica-me o que é RBAC")
    assert p.mode == "FAST" and p.agents == 1 and p.placement == "LOCAL"


def test_coding_single_capability_is_fast():
    p = _d("corrige o bug do calc.py")
    assert p.mode == "FAST" and p.agents == 1 and p.model == GEN


def test_heavy_domain_is_deep():
    # "audita" + domínio security explícito (bandit/vulnerabilidade) -> DEEP
    p = _d("audita este código à procura de vulnerabilidades com bandit")
    assert p.mode == "DEEP"


def test_composite_route_is_deep():
    p = _d("analisa o csv de vendas e faz um relatório do dashboard de receita")
    assert p.mode == "DEEP" and len(p.capabilities) >= 2


def test_force_fast_overrides_deep():
    p = _d("audita este código à procura de vulnerabilidades com bandit", force_mode="fast")
    assert p.mode == "FAST" and p.agents == 1


def test_force_deep_overrides_fast():
    p = _d("explica-me o que é RBAC", force_mode="deep")
    assert p.mode == "DEEP"


# --- placement ---------------------------------------------------------------
def test_research_deep_is_remote_candidate():
    p = _d("faz uma pesquisa exaustiva com cross-check de fontes sobre o tema X")
    assert p.placement == "REMOTE_CANDIDATE"


def test_vision_and_local_domains_never_remote():
    for txt in ("analisa esta imagem e lê o texto do screenshot",
                "diagnostica o serviço systemd que falhou"):
        assert _d(txt).placement == "LOCAL"


def test_parallel_candidate_needs_three_caps_deep():
    p = _d("pesquisa o tema, analisa os dados e escreve o código do relatório")
    if len(p.capabilities) >= 3:
        assert p.placement == "PARALLEL_CANDIDATE" and p.agents == 2
    else:
        assert p.agents >= 1


def test_two_capabilities_still_one_agent():
    p = _d("analisa o código e identifica a vulnerabilidade")
    # encadeamento de 2 caps é servido por UM especialista (mínimo possível)
    assert p.agents == 1


# --- superfícies --------------------------------------------------------------
def test_hack_surface_with_general_request_gets_deep():
    p = _d("verifica o que está a correr no sistema", surface="hack")
    assert p.mode == "DEEP"


def test_osint_surface_research_is_remote_candidate():
    p = _d("investiga o domínio e compila o relatório com fontes", surface="osint")
    assert p.placement in ("REMOTE_CANDIDATE", "PARALLEL_CANDIDATE")


def test_plan_to_dict_roundtrip():
    d = _d("audita em segurança").to_dict()
    # missão §22: exec_class (INTERACTIVE|BATCH|MEDIA) entrou no plano
    assert set(d) == {"mode", "model", "placement", "agents", "capabilities", "reason", "exec_class"}
    assert isinstance(d["agents"], int) and d["agents"] >= 1


def test_exec_class_media_for_content():
    # missão §22/§23: geração de media é job de longa duração
    from agent.routing import route as rfn
    p = _d("gera um vídeo de apresentação")
    assert p.exec_class == "MEDIA"


def test_exec_class_batch_for_research_deep():
    p = _d("pesquisa estado da arte sobre vector databases e sintetiza")
    assert p.exec_class == "BATCH"


def test_exec_class_interactive_default():
    p = _d("corrige o bug do calc.py")
    assert p.exec_class == "INTERACTIVE"


# --- fio broker -> runtime -> task persistida (regressão do finding do smoke: ---
# --- a decisão da UI tinha de ser a MESMA no estado persistido) ----------------
def test_runtime_persists_exec_plan_and_surface():
    """A decisão do broker sobrevive a TODO o run: model/agents/context.exec_plan/
    context.routed/context.surface persistidos na task (não apagados pelo merge de
    contexto do planner). Regressão: `task.context = {...}` no _plan() apagava
    exec_plan/routed — o UI dizia cy4k/DEEP e o estado guardava None."""
    import tempfile
    from agent.config import AgentConfig
    from agent.contracts import Autonomy, Task, TaskState
    from agent.taskmanager import TaskManager
    import agent.runtime as rt_mod

    actions = iter([{"thought": "ler", "tool": "read_file", "args": {"path": "calc.py"}},
                    {"thought": "fim", "done": True, "result": "ok"}])
    orig_plan, orig_next = rt_mod.make_plan, rt_mod.next_action
    rt_mod.make_plan = lambda llm, request, context: ["passo único"]
    rt_mod.next_action = lambda llm, request, plan, registry, history, **kw: next(actions)
    try:
        with tempfile.TemporaryDirectory() as td:
            cfg = AgentConfig(state_root=Path(td) / "state")
            cfg.mcp_enabled = False
            cfg.rag_enabled = False
            tm = TaskManager(cfg)
            ws = Path(td) / "workspace"; ws.mkdir()
            task = tm.create("lê o calc.py e diz qual é o bug",
                             working_directory=ws, context={"surface": "ai"})
            done = tm.run(task, confirm=lambda step, decision: True)
            # opevo ops_log: ficheiro nomeado e nada verificado ("ok") não conclui
            assert done.status == TaskState.INCOMPLETE
            assert done.model, "model do broker tem de ficar na task"
            assert done.agents and ":agents=" in done.agents[0]
            ep = done.context.get("exec_plan")
            assert ep, "exec_plan tem de sobreviver ao planner (regressão merge)"
            assert ep["model"] == done.model, "UI decision != persisted model"
            assert done.context.get("routed"), "rota tem de sobreviver (regressão merge)"
            assert done.context.get("surface") == "ai"
    finally:
        rt_mod.make_plan, rt_mod.next_action = orig_plan, orig_next


def test_runtime_uses_forced_cap_from_context():
    # --cap security (superfície hack): a rota forçada da CLI chega ao broker do
    # runtime via context['forced_cap'] -> modelo SECURITY (cy4k), não o geral.
    # Hermeticidade: o placement L4.2 desta task DEEP lê o WorldSnapshot real
    # (memória disponível da máquina); com RAM apertada rejeitaria o PRIMARY
    # cy4k (29GB) por insufficient_memory e cairia no SECONDARY. Fixa-se o
    # snapshot com folga para o alvo ser SÓ a intenção de routing (cap SECURITY
    # -> modelo SECURITY), não o estado de memória do runner. A semântica
    # PRIMARY/SECONDARY por memória é coberta por
    # test_security_placement_primary_vs_secondary_by_memory.
    import tempfile
    from unittest import mock
    from agent.config import AgentConfig
    from agent.contracts import Task, TaskState
    from agent.taskmanager import TaskManager
    import agent.runtime as rt_mod

    orig = (rt_mod.make_plan, rt_mod.next_action)
    rt_mod.make_plan = lambda llm, request, context: ["p"]
    rt_mod.next_action = lambda llm, request, plan, registry, history, **kw: \
        {"thought": "fim", "done": True, "result": "ok"}
    try:
        with tempfile.TemporaryDirectory() as td:
            cfg = AgentConfig(state_root=Path(td) / "state")
            cfg.mcp_enabled = False
            cfg.rag_enabled = False
            tm = TaskManager(cfg)
            ws = Path(td) / "workspace"; ws.mkdir()
            task = tm.create("audita este projecto", working_directory=ws,
                             context={"forced_cap": "SECURITY", "surface": "hack"})
            with mock.patch("agent.world.snapshot",
                            return_value=_snap_with_headroom(50.0)):
                done = tm.run(task, confirm=lambda step, decision: True)
            # H1: SECURITY sem entregável tem obrigação de resposta; sem
            # observação nenhuma fica INCOMPLETE. O alvo aqui é o modelo.
            assert done.status in (TaskState.COMPLETED, TaskState.FAILED,
                                   TaskState.INCOMPLETE)
            assert done.model == cfg.model_security
            assert done.context["exec_plan"]["capabilities"] == ["SECURITY"]
            assert done.context["surface"] == "hack"
    finally:
        rt_mod.make_plan, rt_mod.next_action = orig


def test_security_placement_primary_vs_secondary_by_memory():
    """Semântica determinística e explicável do caminho SECURITY (Objectivo 1
    da conclusão LUNA). A rota forçada SECURITY resolve SEMPRE para a cadeia de
    capability SECURITY; dentro dela o placement L4.2 é função PURA da memória
    disponível (catálogo real cy4k PRIMARY 29GB > Foundation-Sec SECONDARY 9GB):
      - folga        -> PRIMARY cy4k (SELECTED, sem downgrade);
      - RAM apertada -> PRIMARY não cabe, SECONDARY cabe -> downgrade LEGÍTIMO
                        para Foundation-Sec, AINDA na cadeia SECURITY;
      - nada cabe    -> modelo do broker (cy4k) mantido, falha VISÍVEL
                        (UNAVAILABLE/hard_blocked), nunca escolha às cegas;
      - requisito LOW (snap=None) -> sem gate de memória -> PRIMARY cy4k.
    Regressão contra routing SECURITY dependente da RAM do runner: a escolha
    PRIMARY/SECONDARY é uma função dos sinais, não aleatória. Não toca
    classificação SECURITY, Policy, autorização nem risk (cap==SECURITY em todos
    os ramos)."""
    from agent.broker import resource_aware_placement
    SECONDARY = "hf.co/fdtn-ai/Foundation-Sec-8B-Instruct-Q8_0-GGUF"
    r = route("audita este projecto", forced="SECURITY")
    p = decide(r, general=GEN, security=SEC, coding=GEN,
               text="audita este projecto", surface="hack")
    assert p.capabilities == ["SECURITY"] and p.model == SEC

    def place(gb_snap):
        return resource_aware_placement(
            p, gb_snap, capability="SECURITY", installed=None,
            resident=None, required_ctx=8192)

    amplo = place(_snap_with_headroom(50.0))
    assert amplo.model == SEC and amplo.outcome == "SELECTED"
    assert not amplo.downgraded and amplo.capability == "SECURITY"

    apertado = place(_snap_with_headroom(25.0))
    assert apertado.model == SECONDARY and apertado.downgraded
    assert "insufficient_memory" in apertado.reason
    assert apertado.capability == "SECURITY"

    nenhum = place(_snap_with_headroom(8.0))
    assert nenhum.model == SEC and nenhum.outcome == "UNAVAILABLE"
    assert nenhum.hard_blocked and nenhum.capability == "SECURITY"

    low = place(None)
    assert low.model == SEC and low.outcome == "SELECTED" and low.capability == "SECURITY"


# --- catalog -> broker (fecho de dívida técnica: catalog.py deixou de ser só ---
# --- fixture de teste, tem de influenciar de facto o modelo da task real) -----
def test_catalog_drives_model_in_real_runtime():
    """Prova end-to-end (não só decide() isolado): um catálogo com PRIMARY
    GENERAL diferente do default muda o modelo persistido na task real.
    Regressão do Finding 1 (verifier 2026-09-18): model_overrides_from_catalog()
    existia mas nada em runtime.py/cli.py o chamava — este teste falha se essa
    chamada for removida outra vez."""
    import json
    import os
    import tempfile
    from unittest import mock
    from agent.config import AgentConfig
    from agent.taskmanager import TaskManager
    import agent.runtime as rt_mod

    orig_plan, orig_next = rt_mod.make_plan, rt_mod.next_action
    rt_mod.make_plan = lambda llm, request, context: ["p"]
    rt_mod.next_action = lambda llm, request, plan, registry, history, **kw: \
        {"thought": "fim", "done": True, "result": "ok"}
    try:
        with tempfile.TemporaryDirectory() as td:
            catalog_path = Path(td) / "catalog.json"
            catalog_path.write_text(json.dumps({"version": 1, "updated": "test", "models": [
                {"id": "catalog-runtime-proof:1b", "version": "1", "quantization": "Q4_K",
                 "node": "LAPTOP", "capabilities": ["GENERAL"], "latency": "n/a",
                 "quality": "n/a", "memory_gb": 1, "status": "PRIMARY", "source": "test fixture"},
            ]}))
            env = dict(os.environ)
            env.pop("AI_MODEL_GENERAL", None)     # sem override explícito a mascarar o catálogo
            env["AI_MODEL_CATALOG"] = str(catalog_path)
            with mock.patch.dict(os.environ, env, clear=True):
                cfg = AgentConfig(state_root=Path(td) / "state")
                cfg.mcp_enabled = False
                cfg.rag_enabled = False
                tm = TaskManager(cfg)
                ws = Path(td) / "workspace"; ws.mkdir()
                task = tm.create("qual é a capital de Portugal?", working_directory=ws)
                done = tm.run(task, confirm=lambda step, decision: True)
                assert done.model == "catalog-runtime-proof:1b", (
                    f"catalog desligado do broker: esperava modelo do catálogo, veio {done.model!r}")
                assert done.context["exec_plan"]["model"] == "catalog-runtime-proof:1b"
    finally:
        rt_mod.make_plan, rt_mod.next_action = orig_plan, orig_next


def test_catalog_model_reaches_real_llm_call():
    """Regressão do achado mais grave da auditoria LUNA Fase 0: resolve_models()
    alimentava só task.model/exec_plan (logging), mas LLM.model_for() lia
    AgentConfig directamente, nunca o override do catálogo -- promover um
    modelo a PRIMARY não mudava o modelo REALMENTE chamado no planner/executor.
    Este teste espia LLM.complete() (não só o resultado persistido) e falha se
    o modelo passado ao LLM divergir do catálogo."""
    import json
    import os
    import tempfile
    from unittest import mock
    from agent.config import AgentConfig
    from agent.taskmanager import TaskManager
    import agent.llm as llm_mod

    calls = []

    def spy_complete(self, messages, task="general", **kw):
        calls.append((task, self.model_for(task)))
        if len(calls) == 1:
            return "1. responde directamente ao pedido"
        return json.dumps({"thought": "fim", "done": True, "result": "ok"})

    with tempfile.TemporaryDirectory() as td:
        catalog_path = Path(td) / "catalog.json"
        catalog_path.write_text(json.dumps({"version": 1, "updated": "test", "models": [
            {"id": "catalog-llm-proof:1b", "version": "1", "quantization": "Q4_K",
             "node": "LAPTOP", "capabilities": ["GENERAL"], "latency": "n/a",
             "quality": "n/a", "memory_gb": 1, "status": "PRIMARY", "source": "test fixture"},
        ]}))
        env = dict(os.environ)
        env.pop("AI_MODEL_GENERAL", None)
        env["AI_MODEL_CATALOG"] = str(catalog_path)
        with mock.patch.dict(os.environ, env, clear=True), \
             mock.patch.object(llm_mod.LLM, "complete", spy_complete):
            cfg = AgentConfig(state_root=Path(td) / "state")
            cfg.mcp_enabled = False
            cfg.rag_enabled = False
            tm = TaskManager(cfg)
            ws = Path(td) / "workspace"; ws.mkdir()
            task = tm.create("qual é a capital de Portugal?", working_directory=ws)
            tm.run(task, confirm=lambda step, decision: True)

    assert calls, "LLM.complete nunca foi chamado"
    assert all(model == "catalog-llm-proof:1b" for _, model in calls), (
        f"modelo real do LLM não reflecte o catálogo: {calls}")


def test_catalog_never_overrides_explicit_model_override():
    """AI_MODEL_GENERAL explícito continua a vencer o catálogo (mission §6:
    catalog informa o broker, não substitui override do utilizador)."""
    import json
    import os
    import tempfile
    from unittest import mock
    from agent.config import AgentConfig
    from agent.catalog import resolve_models

    with tempfile.TemporaryDirectory() as td:
        catalog_path = Path(td) / "catalog.json"
        catalog_path.write_text(json.dumps({"version": 1, "updated": "test", "models": [
            {"id": "catalog-should-not-win:1b", "version": "1", "quantization": "Q4_K",
             "node": "LAPTOP", "capabilities": ["GENERAL"], "latency": "n/a",
             "quality": "n/a", "memory_gb": 1, "status": "PRIMARY", "source": "test fixture"},
        ]}))
        with mock.patch.dict(os.environ, {"AI_MODEL_CATALOG": str(catalog_path),
                                           "AI_MODEL_GENERAL": "utilizador-mandou:1b"}):
            cfg = AgentConfig(state_root=Path(td) / "state")
            general_m, _ = resolve_models(cfg)
            assert general_m == "utilizador-mandou:1b"


def test_no_remote_for_simple_chat():
    # regra §7: remote nunca por defeito numa mensagem interactiva.
    # NB: "que é o DuckDB?" menciona um domínio de dados -> DATA/DEEP é correcto
    # (routing), mas placement remote NUNCA em FAST; perguntas sem sinais são FAST/LOCAL.
    for txt in ("olá", "obrigado", "bom dia"):
        assert _d(txt).placement == "LOCAL" and _d(txt).mode == "FAST"


# ---------------------------------------------------------------------------
# RESOURCE-AWARE PLACEMENT (missão M21) — decide() continua 0-I/O; estes
# testes cobrem resource_aware_placement()/requirement_class_for()/
# migration_gate(), sempre com WorldSnapshot/ModelCatalog fabricados
# (nunca I/O real, nunca rede).
# ---------------------------------------------------------------------------
class _FakeCatalog:
    def __init__(self, models):
        self.models = models


def _model(id_, *, capabilities, memory_gb, status="PRIMARY"):
    return {"id": id_, "version": "1", "quantization": "Q4_K", "node": "LAPTOP",
           "capabilities": capabilities, "latency": "n/a", "quality": "n/a",
           "memory_gb": memory_gb, "status": status, "source": "test fixture"}


def _snap_with_headroom(gb):
    from agent.world import MachineState, WorldSnapshot
    from agent.resources import ResourceState
    laptop = MachineState(id="LAPTOP", availability="AVAILABLE",
                          resources=ResourceState(available=True, memory_available_gb=gb))
    um790 = MachineState(id="UM790", availability="AVAILABLE", resources=None)
    return WorldSnapshot(machines={"LAPTOP": laptop, "UM790": um790}, observed_at=1.0)


def _snap_unknown():
    from agent.world import MachineState, WorldSnapshot
    laptop = MachineState(id="LAPTOP", availability="AVAILABLE", resources=None)
    return WorldSnapshot(machines={"LAPTOP": laptop}, observed_at=1.0)


def test_requirement_class_for_media_is_high():
    from agent.broker import requirement_class_for
    p = Plan(mode="DEEP", model=GEN, placement="REMOTE_CANDIDATE", agents=1, exec_class="MEDIA")
    assert requirement_class_for(p) == "HIGH"


def test_requirement_class_for_parallel_candidate_is_high():
    from agent.broker import requirement_class_for
    p = Plan(mode="DEEP", model=GEN, placement="PARALLEL_CANDIDATE", agents=2)
    assert requirement_class_for(p) == "HIGH"


def test_requirement_class_for_deep_is_moderate():
    from agent.broker import requirement_class_for
    p = Plan(mode="DEEP", model=GEN, placement="LOCAL", agents=1)
    assert requirement_class_for(p) == "MODERATE"


def test_requirement_class_for_fast_is_low():
    from agent.broker import requirement_class_for
    p = Plan(mode="FAST", model=GEN, placement="LOCAL", agents=1)
    assert requirement_class_for(p) == "LOW"


def test_resource_aware_placement_fits_with_plenty_of_headroom():
    from agent.broker import resource_aware_placement
    cat = _FakeCatalog([_model(GEN, capabilities=["GENERAL"], memory_gb=22)])
    p = Plan(mode="FAST", model=GEN, placement="LOCAL", agents=1, capabilities=["GENERAL"])
    dec = resource_aware_placement(p, _snap_with_headroom(50.0), catalog=cat)
    assert dec.fits is True and not dec.hard_blocked and not dec.downgraded
    assert dec.model == GEN


def test_resource_aware_placement_unknown_when_no_resource_reading():
    from agent.broker import resource_aware_placement
    cat = _FakeCatalog([_model(GEN, capabilities=["GENERAL"], memory_gb=22)])
    p = Plan(mode="FAST", model=GEN, placement="LOCAL", agents=1, capabilities=["GENERAL"])
    dec = resource_aware_placement(p, _snap_unknown(), catalog=cat)
    assert dec.fits is None and not dec.hard_blocked
    assert dec.model == GEN, "sem leitura fiável -- decisão original do broker mantida"


def test_resource_aware_placement_unknown_when_model_not_in_catalog():
    from agent.broker import resource_aware_placement
    cat = _FakeCatalog([])
    p = Plan(mode="FAST", model="modelo-fora-do-catalogo:1b", placement="LOCAL", agents=1,
             capabilities=["GENERAL"])
    dec = resource_aware_placement(p, _snap_with_headroom(50.0), catalog=cat)
    assert dec.fits is None


def test_resource_aware_placement_downgrades_to_lighter_model_same_capability():
    from agent.broker import resource_aware_placement
    heavy = _model("heavy:30b", capabilities=["GENERAL"], memory_gb=25, status="PRIMARY")
    light = _model("light:3b", capabilities=["GENERAL"], memory_gb=4, status="SECONDARY")
    cat = _FakeCatalog([heavy, light])
    p = Plan(mode="FAST", model="heavy:30b", placement="LOCAL", agents=1, capabilities=["GENERAL"])
    dec = resource_aware_placement(p, _snap_with_headroom(10.0), catalog=cat)
    assert dec.downgraded is True
    assert dec.model == "light:3b"
    assert dec.hard_blocked is False


def test_resource_aware_placement_never_downgrades_to_different_capability():
    from agent.broker import resource_aware_placement
    heavy = _model("heavy:30b", capabilities=["SECURITY"], memory_gb=25)
    unrelated_light = _model("light:3b", capabilities=["GENERAL"], memory_gb=2)
    cat = _FakeCatalog([heavy, unrelated_light])
    p = Plan(mode="DEEP", model="heavy:30b", placement="LOCAL", agents=1, capabilities=["SECURITY"])
    dec = resource_aware_placement(p, _snap_with_headroom(6.0), catalog=cat)
    assert dec.hard_blocked is True
    assert dec.model == "heavy:30b", "nunca troca de capability -- fica bloqueado, nunca outra capability"


def test_resource_aware_placement_hard_blocked_when_nothing_fits():
    from agent.broker import resource_aware_placement
    only = _model("only:30b", capabilities=["SECURITY"], memory_gb=25)
    cat = _FakeCatalog([only])
    p = Plan(mode="DEEP", model="only:30b", placement="LOCAL", agents=1, capabilities=["SECURITY"])
    dec = resource_aware_placement(p, _snap_with_headroom(2.0), catalog=cat)
    assert dec.hard_blocked is True and dec.fits is False and not dec.downgraded


def test_resource_aware_placement_explicit_model_never_silently_swapped():
    from agent.broker import resource_aware_placement
    heavy = _model("heavy:30b", capabilities=["GENERAL"], memory_gb=25)
    light = _model("light:3b", capabilities=["GENERAL"], memory_gb=4)
    cat = _FakeCatalog([heavy, light])
    p = Plan(mode="FAST", model="heavy:30b", placement="LOCAL", agents=1, capabilities=["GENERAL"])
    dec = resource_aware_placement(p, _snap_with_headroom(6.0), catalog=cat, model_explicit=True)
    assert dec.hard_blocked is True
    assert dec.model == "heavy:30b", "modelo pinado pelo operador nunca é trocado silenciosamente"
    assert dec.downgraded is False


def test_resource_aware_placement_respects_configured_reserve():
    from agent.broker import resource_aware_placement
    class _Cfg:
        resource_headroom_reserve_gb = 20.0
    cat = _FakeCatalog([_model(GEN, capabilities=["GENERAL"], memory_gb=22)])
    p = Plan(mode="FAST", model=GEN, placement="LOCAL", agents=1, capabilities=["GENERAL"])
    # 25GB headroom - 20GB reserva = 5GB, insuficiente para os 22GB do modelo
    dec = resource_aware_placement(p, _snap_with_headroom(25.0), catalog=cat, config=_Cfg())
    assert dec.fits is False


def test_migration_gate_never_approves_without_live_second_placement():
    from agent.broker import migration_gate
    class _FakeTask:
        steps = []
    gate = migration_gate(_FakeTask(), destination="UM790")
    assert gate["approved"] is False
    assert gate["reason"] == "no_live_second_placement"


def test_migration_gate_blocks_on_ambiguous_prepared_not_committed_transaction():
    from agent.broker import migration_gate

    class _Step:
        n = 3
        transaction = {"prepared": True, "committed": None}

    class _FakeTask:
        steps = [_Step()]

    gate = migration_gate(_FakeTask(), destination="UM790")
    assert gate["approved"] is False
    assert "PREPARED" in gate["reason"]
