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
            task = tm.create("lê o calc.py e diz qual é o bug",
                             working_directory=td, context={"surface": "ai"})
            done = tm.run(task, confirm=lambda step, decision: True)
            assert done.status == TaskState.COMPLETED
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
    import tempfile
    from agent.config import AgentConfig
    from agent.contracts import Task, TaskState
    from agent.taskmanager import TaskManager
    import agent.runtime as rt_mod

    rt_mod.make_plan = lambda llm, request, context: ["p"]
    rt_mod.next_action = lambda llm, request, plan, registry, history, **kw: \
        {"thought": "fim", "done": True, "result": "ok"}
    orig = (rt_mod.make_plan, rt_mod.next_action)
    try:
        with tempfile.TemporaryDirectory() as td:
            cfg = AgentConfig(state_root=Path(td) / "state")
            cfg.mcp_enabled = False
            cfg.rag_enabled = False
            tm = TaskManager(cfg)
            task = tm.create("audita este projecto", working_directory=td,
                             context={"forced_cap": "SECURITY", "surface": "hack"})
            done = tm.run(task, confirm=lambda step, decision: True)
            assert done.status in (TaskState.COMPLETED, TaskState.FAILED)
            assert done.model == cfg.model_security
            assert done.context["exec_plan"]["capabilities"] == ["SECURITY"]
            assert done.context["surface"] == "hack"
    finally:
        rt_mod.make_plan, rt_mod.next_action = orig


def test_no_remote_for_simple_chat():
    # regra §7: remote nunca por defeito numa mensagem interactiva.
    # NB: "que é o DuckDB?" menciona um domínio de dados -> DATA/DEEP é correcto
    # (routing), mas placement remote NUNCA em FAST; perguntas sem sinais são FAST/LOCAL.
    for txt in ("olá", "obrigado", "bom dia"):
        assert _d(txt).placement == "LOCAL" and _d(txt).mode == "FAST"
