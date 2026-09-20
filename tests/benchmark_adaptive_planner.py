"""Missão M16 — benchmark do Adaptive Planner.

PARTE A (determinística, sem LLM, <1s): as 10 categorias A-J do brief,
verificando que decide_strategy() escolhe a estratégia esperada a partir de
sinais REAIS (route/broker-plan/skill/epistemic) — correcção estrutural,
nunca "mais rápido = mais inteligente".

PARTE B (real, LLM local via Ollama): 3 workloads representativos, cada um
corrido AUTO vs --single vs --team forçados, medindo latência/nº de passos/
verdict — amostra pequena, ver LIMITATIONS no relatório final. Requer Ollama
local a correr (mesmo endpoint de agent/config.py::AgentConfig.llm_endpoint).

Corre com: python -m tests.benchmark_adaptive_planner
"""
import json
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

from agent.adaptive_planner import decide_strategy
from agent.broker import Plan
from agent.config import AgentConfig
from agent.contracts import Task, TaskState
from agent.doctor import Check
from agent.executive import establish_goal
from agent.routing import Route
from agent.skills import Skill
from agent.taskmanager import TaskManager

_DOCTOR_OK = [Check("LLM", "OK", "ok"), Check("EMBED", "OK", "ok"), Check("QDRANT", "OK", "ok"),
             Check("SPARSE", "OK", "ok"), Check("RERANK", "OK", "ok"), Check("TUNEL", "OK", "ok")]


class _FakeReg:
    """Registo mínimo em memória p/ Parte A — sem Qdrant, determinístico."""

    def __init__(self, skills=None):
        self._skills = skills or []

    def search(self, query, *, project_id, domain=None, status=None):
        class Hit:
            def __init__(self, chunk_id, score):
                self.chunk_id, self.score = chunk_id, score
        hits = [Hit(s.id, 1.0) for s in self._skills
               if (domain is None or s.domain == domain) and (status is None or s.status == status)]
        return hits

    def inspect(self, skill_id, *, project_id):
        for s in self._skills:
            if s.id == skill_id:
                return s.payload()
        return None


def _task(request, route, *, extra_context=None) -> Task:
    t = Task(request=request, working_directory="/tmp")
    t.project = "bench"
    t.context = dict(extra_context or {})
    t.context["routed"] = route.to_dict()
    establish_goal(t, route)
    return t


def _plan(mode="FAST", exec_class="INTERACTIVE") -> Plan:
    return Plan(mode=mode, model="m", placement="LOCAL", agents=1, capabilities=["GENERAL"],
               exec_class=exec_class)


def _skill(**kw) -> Skill:
    base = dict(name="coding: fix", description="Procedimento validado", domain="CODING",
               project_id="bench", required_capabilities=["CODING"], required_tools=["write_file"],
               validation="confirma-se com: pytest", status="ACTIVE", success_count=3, failure_count=0)
    base.update(kw)
    return Skill(**base)


CATEGORIES = []


def _case(name, expect, fn):
    CATEGORIES.append((name, expect, fn))


_case("A.Simple", {"DIRECT"}, lambda: decide_strategy(
    _task("lê ficheiro.txt e diz-me o que lá está",
         Route(intent="GENERAL", capabilities=["GENERAL"], matched=["ficheiro.txt"])),
    route=Route(intent="GENERAL", capabilities=["GENERAL"], matched=["ficheiro.txt"]),
    broker_plan=_plan(), config=AgentConfig()))

_case("B.Moderate", {"PLAN", "SKILL_REUSE"}, lambda: decide_strategy(
    _task("corrige o bug e testa a alteração no módulo de autenticação",
         Route(intent="CODING", capabilities=["CODING", "DOCS"], matched=["corrige"])),
    route=Route(intent="CODING", capabilities=["CODING", "DOCS"], matched=["corrige"]),
    broker_plan=_plan(), config=AgentConfig()))

_case("C.Complex", {"PLAN", "TEAM", "RESEARCH_FIRST"}, lambda: decide_strategy(
    _task("migra o schema da base de dados, actualiza os testes, a documentação e o CI",
         Route(intent="CODING", capabilities=["CODING", "DATA", "DOCS", "OPS"], matched=["migra"])),
    route=Route(intent="CODING", capabilities=["CODING", "DATA", "DOCS", "OPS"], matched=["migra"]),
    broker_plan=_plan(mode="DEEP"), config=AgentConfig()))

_case("D.Ambiguous", {"RESEARCH_FIRST"}, lambda: decide_strategy(
    (lambda t: (t.context.__setitem__("executive", {"goal_confidence": "AMBIGUOUS",
                                                     "open_questions": ["âmbito por definir"]}), t)[1])(
        _task("preciso de perceber melhor isto",
             Route(intent="RESEARCH", capabilities=["RESEARCH"]))),
    route=Route(intent="RESEARCH", capabilities=["RESEARCH"]),
    broker_plan=_plan(), config=AgentConfig()))


def _conflicting_task():
    from agent.epistemic import register_claim, register_evidence, evaluate_claim, state as epi_state
    t = _task("qual é o domínio associado a este username?",
             Route(intent="OSINT", capabilities=["OSINT"]))
    t.validation = {"verdict": "PASS", "checks": []}
    ev1 = register_evidence(t, type="TOOL_RESULT", source="s1", source_quality="RELIABLE_SECONDARY")
    ev2 = register_evidence(t, type="TOOL_RESULT", source="s2", source_quality="RELIABLE_SECONDARY")
    register_claim(t, subject=t.request, value="dominio-a.example", evidence_ids=[ev1["id"]])
    register_claim(t, subject=t.request, value="dominio-b.example", evidence_ids=[ev2["id"]])
    for cid in list(epi_state(t)["claims"]):
        evaluate_claim(t, cid)
    return t


_case("E.Conflicting", {"conflicting_evidence"}, lambda: {
    "classify_outcome": __import__("agent.adaptive_planner", fromlist=["classify_outcome"])
    .classify_outcome(_conflicting_task())}.get("classify_outcome"))


def _skill_positive():
    reg = _FakeReg([_skill()])
    t = _task("fix", Route(intent="CODING", capabilities=["CODING"]),
             extra_context={"world": {"tools": {"write_file": {}}}})
    return decide_strategy(t, route=Route(intent="CODING", capabilities=["CODING"]),
                           broker_plan=_plan(), config=AgentConfig(), skill_registry=reg)


_case("F.SkillPositive", {"SKILL_REUSE"}, lambda: _skill_positive())


def _skill_negative():
    reg = _FakeReg([_skill(failure_modes=["não aplicar quando está em produção"])])
    t = _task("fix isto em produção", Route(intent="CODING", capabilities=["CODING"]),
             extra_context={"world": {"tools": {"write_file": {}}}})
    return decide_strategy(t, route=Route(intent="CODING", capabilities=["CODING"]),
                           broker_plan=_plan(), config=AgentConfig(), skill_registry=reg)


_case("G.SkillNegative", {"PLAN", "DIRECT", "RESEARCH_FIRST"}, lambda: _skill_negative())


def _skill_plus_team():
    reg = _FakeReg([_skill(success_count=5)])
    t = _task("fix", Route(intent="CODING", capabilities=["CODING"]),
             extra_context={"world": {"tools": {"write_file": {}}}, "team_mode": 1, "team_force": 1})
    return decide_strategy(t, route=Route(intent="CODING", capabilities=["CODING"]),
                           broker_plan=_plan(), config=AgentConfig(), skill_registry=reg)


_case("H.SkillPlusTeam", {"TEAM_WITH_SKILL"}, lambda: _skill_plus_team())


def _failure_replan():
    from agent.adaptive_planner import classify_outcome, RETRYABLE_OUTCOMES
    t = _task("fix", Route(intent="CODING", capabilities=["CODING"]))
    t.validation = {"verdict": "FAIL", "checks": [{"check": "pytest", "level": "content", "ok": False}]}
    outcome = classify_outcome(t)
    return outcome if outcome in RETRYABLE_OUTCOMES else f"NOT_RETRYABLE:{outcome}"


_case("I.FailureReplan", {"validation_failure"}, lambda: _failure_replan())

_case("J.HighImpact", {"STRICT"}, lambda: decide_strategy(
    _task("faz uma análise de segurança completa ao sistema",
         Route(intent="SECURITY", capabilities=["SECURITY"], matched=["segurança"])),
    route=Route(intent="SECURITY", capabilities=["SECURITY"], matched=["segurança"]),
    broker_plan=_plan(), config=AgentConfig()).verification_level)


def run_part_a():
    print("=== PARTE A: selecção de estratégia por categoria (determinístico) ===")
    with mock.patch("agent.doctor.run_checks", return_value=_DOCTOR_OK), \
         mock.patch("agent.doctor.installed_models", return_value=[]), \
         mock.patch("agent.catalog.ModelCatalog") as mc:
        mc.return_value.models = []
        from agent.world import reset_cache
        reset_cache()
        results = []
        for name, expected, fn in CATEGORIES:
            try:
                got = fn()
                strategy = got.strategy if hasattr(got, "strategy") else got
            except Exception as e:  # noqa: BLE001
                strategy = f"ERROR: {e}"
            ok = strategy in expected
            results.append({"category": name, "expected": sorted(expected), "got": strategy, "ok": ok})
            print(f"  {'OK ' if ok else 'FAIL'} {name}: esperado={sorted(expected)} obtido={strategy}")
        reset_cache()
    n_ok = sum(1 for r in results if r["ok"])
    print(f"  -> {n_ok}/{len(results)} categorias correctas")
    return results


def run_part_b(n_workloads=3):
    print("\n=== PARTE B: AUTO vs SINGLE vs TEAM (real, LLM local, amostra pequena) ===")
    workloads = [
        "Explica em 2 frases o que é uma race condition e como evitá-la em Python.",
        "Resume em 2 frases as vantagens de usar Qdrant como vector store local.",
        "Explica em 2 frases o que é uma SQL injection e como a mitigar.",
    ][:n_workloads]
    cfg = AgentConfig()
    cfg.mcp_enabled = False
    rows = []
    for req in workloads:
        row = {"request": req[:50]}
        for label, ctx in (("AUTO", {"team_mode": 1, "team_force": 0}),
                           ("SINGLE", {"team_mode": 0, "team_force": 0}),
                           ("TEAM", {"team_mode": 1, "team_force": 1})):
            with tempfile.TemporaryDirectory() as td:
                cfg2 = AgentConfig(state_root=Path(td) / "state")
                cfg2.mcp_enabled = False
                cfg2 = cfg2.ensure()
                tm = TaskManager(cfg2)
                task = tm.create(req, working_directory=td, context=dict(ctx, surface="ai"))
                t0 = time.perf_counter()
                done = tm.run(task, confirm=lambda step, decision: True)
                dt = time.perf_counter() - t0
                planning = done.context.get("planning", {}) if isinstance(done.context, dict) else {}
                row[label] = {
                    "status": done.status.value, "latency_s": round(dt, 1),
                    "steps": len(done.steps),
                    "strategy": planning.get("strategy", ""),
                    "team_mode_final": planning.get("team_mode"),
                }
                print(f"  {label:6s} [{req[:40]}...] status={done.status.value} "
                     f"latency={dt:.1f}s steps={len(done.steps)} "
                     f"strategy={planning.get('strategy','')} team_mode={planning.get('team_mode')}")
        rows.append(row)
    return rows


if __name__ == "__main__":
    a = run_part_a()
    b = []
    if "--skip-live" not in sys.argv:
        b = run_part_b()
    out = {"part_a": a, "part_b": b}
    print("\n=== JSON ===")
    print(json.dumps(out, indent=2, ensure_ascii=False))
