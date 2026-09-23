"""Missão M17 — benchmark do Execution Controller / Long-Horizon Execution.

PARTE A (determinística, sem LLM, <1s): 12 categorias A-L cobrindo o
controlador de execução de longo horizonte — estagnação, orçamentos,
replaneamento material/não-material, protecção de ciclo, checkpoints
(bounded, sem fugas) e revalidação ao retomar (ficheiro/capability/nada
mudou). Mesmas funções puras já cobertas em tests/test_execution_controller.py
e tests/test_adaptive_planner.py — aqui o objectivo é um RELATÓRIO
correctivo por categoria, não substituir a suite de testes.

PARTE B (real, LLM local via Ollama): 3 workloads representativos —
curto (facto único, sem replan esperado), longo (vários passos de tool),
recovery (aponta a um ficheiro inexistente, para observar o comportamento
REAL de estagnação/replaneamento/falha honesta) — medindo latência, nº de
passos, checkpoints e replans. Amostra pequena, ver LIMITATIONS no relatório
final da missão. Requer Ollama local a correr.

Corre com: python -m tests.benchmark_long_horizon [--skip-live]
"""
import json
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

from agent import execution_controller as execctl
from agent.adaptive_planner import PlanningDecision, replan
from agent.config import AgentConfig
from agent.contracts import Step, StepStatus, Task
from agent.taskmanager import TaskManager

CATEGORIES = []


def _case(name, fn):
    CATEGORIES.append((name, fn))


def _task(**context) -> Task:
    t = Task(request="corrige o bug X", working_directory="/tmp")
    t.context = dict(context)
    return t


def _step(n, ok, *, tool="run", error="", output="") -> Step:
    s = Step(n=n, description="", tool=tool)
    s.ok = ok
    s.status = StepStatus.DONE if ok else StepStatus.FAILED
    s.error = error
    s.output = output
    return s


def _planning(**overrides) -> dict:
    base = {"strategy": "DIRECT", "complexity": "LIGHT", "skill_id": "", "skill_action": "",
           "team_mode": False, "evidence_requirement": "NONE", "plan_version": 1, "history": []}
    base.update(overrides)
    return base


def _cat_stagnation_detected():
    t = _task()
    for n in range(1, 4):
        execctl.record_step_outcome(t, _step(n, False, tool="x", error="e"))
    return execctl.detect_stagnation(t, AgentConfig())


_case("A.StagnationDetected", _cat_stagnation_detected)


def _cat_stagnation_not_yet():
    t = _task()
    for n in range(1, 3):
        execctl.record_step_outcome(t, _step(n, False, tool="x", error="e"))
    return not execctl.detect_stagnation(t, AgentConfig())


_case("B.StagnationNotYet", _cat_stagnation_not_yet)


def _cat_distinct_failures_never_stagnate():
    t = _task()
    for n in range(1, 4):
        execctl.record_step_outcome(t, _step(n, False, tool="x", error=f"erro-{n}"))
    return not execctl.detect_stagnation(t, AgentConfig())


_case("C.DistinctFailuresNeverStagnate", _cat_distinct_failures_never_stagnate)


def _cat_budget_within_limit():
    t = _task(planning={"history": [{"material": True}] * 2})
    cfg = AgentConfig(); cfg.max_replans = 3
    return execctl.budget_exhausted(t, cfg) is None


_case("D.BudgetWithinLimit", _cat_budget_within_limit)


def _cat_budget_exhausted():
    t = _task(planning={"history": [{"material": True}] * 3})
    cfg = AgentConfig(); cfg.max_replans = 3
    return execctl.budget_exhausted(t, cfg) == "max_replans"


_case("E.BudgetExhausted", _cat_budget_exhausted)


def _cat_material_replan():
    t = _task(routed={"intent": "GENERAL", "capabilities": ["GENERAL"]})
    t.context["planning"] = _planning()
    with mock.patch("agent.adaptive_planner.decide_strategy",
                   return_value=PlanningDecision(strategy="TEAM", complexity="COMPLEX", team_mode=True)):
        r = replan(t, trigger="stagnation", reason="teste", route=None, broker_plan=None, config=AgentConfig())
    return r["replanned"] and r["material"]


_case("F.MaterialReplan", _cat_material_replan)


def _cat_non_material_replan():
    t = _task()
    t.context["planning"] = _planning()
    with mock.patch("agent.adaptive_planner.decide_strategy",
                   return_value=PlanningDecision(strategy="DIRECT", complexity="LIGHT", team_mode=False)):
        r = replan(t, trigger="resume", reason="teste", route=None, broker_plan=None, config=AgentConfig())
    return (not r["replanned"]) and (not r["material"])


_case("G.NonMaterialReplan", _cat_non_material_replan)


def _cat_loop_detected():
    t = _task()
    prior_key = ["DIRECT", "LIGHT", "", "", False, "NONE"]
    t.context["planning"] = _planning(
        strategy="TEAM", complexity="COMPLEX", team_mode=True, plan_version=2,
        history=[{"version": 1, "material_key": prior_key, "trigger": "stagnation",
                 "reason": "x", "ts": 0.0, "material": True}])
    with mock.patch("agent.adaptive_planner.decide_strategy",
                   return_value=PlanningDecision(strategy="DIRECT", complexity="LIGHT", team_mode=False)):
        r = replan(t, trigger="stagnation", reason="ciclo", route=None, broker_plan=None, config=AgentConfig())
    return bool(r.get("loop_detected"))


_case("H.LoopDetected", _cat_loop_detected)


def _cat_checkpoint_bounded():
    t = _task(planning={"plan_version": 2, "history": [{}]}, executive={"uncertainty": "LOW"})
    t.steps = [_step(1, True), _step(2, False, tool="run_command", error="senha=hunter2")]
    summary = execctl.checkpoint_summary(t)
    dumped = str(summary)
    expected_keys = {"task_id", "plan_version", "current_step", "steps_done", "steps_failed",
                     "uncertainty", "pending_confirmation", "replans", "consecutive_failures"}
    return set(summary.keys()) == expected_keys and "hunter2" not in dumped


_case("I.CheckpointBounded", _cat_checkpoint_bounded)


def _cat_resume_stale_file():
    t = _task()
    s = _step(1, True, tool="write_file")
    s.args = {"path": "output/does-not-exist.txt"}
    t.steps = [s]
    return execctl.revalidate_before_resume(t, AgentConfig())["stale"]


_case("J.ResumeStaleFile", _cat_resume_stale_file)


def _cat_resume_stale_capability():
    t = _task(routed={"intent": "RESEARCH", "capabilities": ["RESEARCH"]})
    with mock.patch("agent.executive.capability_readiness",
                   return_value={"all_ready": False, "missing": ["RESEARCH"]}):
        return execctl.revalidate_before_resume(t, AgentConfig())["stale"]


_case("K.ResumeStaleCapability", _cat_resume_stale_capability)


def _cat_resume_no_staleness():
    t = _task()
    t.steps = [_step(1, True, tool="run_command")]
    return not execctl.revalidate_before_resume(t, AgentConfig())["stale"]


_case("L.ResumeNoStaleness", _cat_resume_no_staleness)


def run_part_a():
    print("=== PARTE A: controlador de execução de longo horizonte (determinístico) ===")
    results = []
    for name, fn in CATEGORIES:
        try:
            ok = bool(fn())
            detail = ""
        except Exception as e:  # noqa: BLE001
            ok, detail = False, f"ERROR: {e}"
        results.append({"category": name, "ok": ok, "detail": detail})
        print(f"  {'OK ' if ok else 'FAIL'} {name}" + (f" — {detail}" if detail else ""))
    n_ok = sum(1 for r in results if r["ok"])
    print(f"  -> {n_ok}/{len(results)} categorias correctas")
    return results


def _run_workload(label, request, *, wd):
    cfg = AgentConfig(state_root=Path(wd) / "state")
    cfg.mcp_enabled = False
    cfg = cfg.ensure()
    tm = TaskManager(cfg)
    task = tm.create(request, working_directory=wd, context={"team_mode": 0, "surface": "ai"})
    t0 = time.perf_counter()
    done = tm.run(task, confirm=lambda step, decision: True)
    dt = time.perf_counter() - t0
    planning = done.context.get("planning", {}) if isinstance(done.context, dict) else {}
    events = tm.events(done.id)
    row = {
        "label": label, "request": request[:60], "status": done.status.value,
        "latency_s": round(dt, 1), "steps": len(done.steps),
        "replans": len(planning.get("history", [])),
        "checkpoints": execctl.state(done).get("checkpoints", 0),
        "escalated": any(e.get("event") == "execution.escalated" for e in events),
    }
    print(f"  {label:10s} status={row['status']} latency={row['latency_s']}s steps={row['steps']} "
         f"replans={row['replans']} checkpoints={row['checkpoints']} escalated={row['escalated']}")
    return row


def run_part_b():
    print("\n=== PARTE B: curto vs longo vs recovery (real, LLM local, amostra pequena) ===")
    rows = []
    with tempfile.TemporaryDirectory() as td:
        (Path(td) / "notas.txt").write_text("O projecto usa Qdrant para RAG local.\n")
        rows.append(_run_workload(
            "curto", "explica em 1 frase o que é uma variável em Python", wd=td))
        rows.append(_run_workload(
            "longo", "lista os ficheiros do projecto, lê notas.txt e resume-o em 2 frases", wd=td))
        rows.append(_run_workload(
            "recovery", "lê o ficheiro relatorio-inexistente-xyz.txt e resume-o", wd=td))
    return rows


if __name__ == "__main__":
    a = run_part_a()
    b = []
    if "--skip-live" not in sys.argv:
        b = run_part_b()
    out = {"part_a": a, "part_b": b}
    print("\n=== JSON ===")
    print(json.dumps(out, indent=2, ensure_ascii=False))
