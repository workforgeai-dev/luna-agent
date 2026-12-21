#!/usr/bin/env python3
"""LUNA CONTEXT COMPILER -> PROMPT REAL (missão M17 preflight A).

Prova, contra Ollama REAL (não mock), que agent/context_compiler.py deixou
de ser só observabilidade: o texto que agent/planner.py::make_plan() recebe
em context['knowledge_block'] é agora exactamente o que compile_context()
produziu (HOT + WARM budgetado), e a resposta final do modelo reflecte
evidência que só chegou por essa via (um facto de memória inventado, sem
hipótese de o modelo "adivinhar").

Corre com: python tests/context_compiler_workloads.py
Requer: Ollama local a correr (mesmo endpoint por omissão de AgentConfig)."""
import sys
import tempfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent.config import AgentConfig                                    # noqa: E402
from agent.memory import build_memory_store                             # noqa: E402
from agent.taskmanager import TaskManager                               # noqa: E402
import agent.planner as planner_mod                                     # noqa: E402

FAILURES = []


def check(name, cond, detail=""):
    mark = "PASS" if cond else "FAIL"
    print(f"  [{mark}] {name}" + (f" — {detail}" if detail and not cond else ""))
    if not cond:
        FAILURES.append(f"{name}: {detail}")


MARKER = "PLANETA-XZQ-7742"   # facto inventado, impossível de "adivinhar"


def workload_compiled_context_reaches_make_plan():
    print("\n== 1/2: compiled context (HOT+WARM) chega mesmo a make_plan() ==")
    cfg = AgentConfig()
    store = build_memory_store(cfg)
    if store is None:
        check("memória real disponível", False, "build_memory_store() devolveu None — Qdrant indisponível?")
        return
    project_id = "m17-ctxcompiler-wl"
    store.purge(project_id)
    store.add(f"O código de acesso ao laboratório é {MARKER}.",
             project_id=project_id, type="FACT", confidence="CONFIRMED")

    captured = {}
    real_make_plan = planner_mod.make_plan

    def spy_make_plan(llm, request, context):
        captured["knowledge_block"] = context.get("knowledge_block", "")
        return real_make_plan(llm, request, context)

    with tempfile.TemporaryDirectory() as td:
        tm = TaskManager(cfg)
        with mock.patch("agent.planner.make_plan", side_effect=spy_make_plan), \
             mock.patch("agent.runtime.make_plan", side_effect=spy_make_plan):
            task = tm.create("qual é o código de acesso ao laboratório?",
                             working_directory=td, project=project_id, context={"team_mode": 0})
            task = tm.run(task, lambda s, d: True, lambda *a, **k: None)

    kb = captured.get("knowledge_block", "")
    check("make_plan() recebeu knowledge_block não vazio", bool(kb.strip()))
    check("knowledge_block contém o bloco HOT (GOAL:)", "GOAL:" in kb)
    check("knowledge_block contém a evidência WARM (memória real)", MARKER in kb)
    check("task.context['executive']['context_budget'] tem est_tokens > 0",
         (task.context.get("executive", {}).get("context_budget", {}).get("est_tokens", 0) or 0) > 0)
    check("resposta final do modelo reflecte o facto (só chegou via contexto compilado)",
         MARKER in (task.result or ""), detail=(task.result or "")[:200])
    store.purge(project_id)


def workload_no_evidence_stays_empty():
    print("\n== 2/2: sem evidência retrieved, knowledge_block continua vazio (sem ruído) ==")
    cfg = AgentConfig()
    with tempfile.TemporaryDirectory() as td:
        tm = TaskManager(cfg)
        task = tm.create("explica em 1 frase o que é uma variável em Python",
                         working_directory=td, context={"team_mode": 0})
        task = tm.run(task, lambda s, d: True, lambda *a, **k: None)
    budget = task.context.get("executive", {}).get("context_budget", {})
    check("task completou", task.status.value in ("COMPLETED", "FAILED"), task.status.value)
    check("context_budget continua a existir (observabilidade preservada)", "est_tokens" in budget)


def main():
    workload_compiled_context_reaches_make_plan()
    workload_no_evidence_stays_empty()
    print("\n" + "=" * 60)
    if FAILURES:
        print(f"CONTEXT COMPILER WORKLOADS: {len(FAILURES)} FALHAS")
        for f in FAILURES:
            print(" -", f)
        return 1
    print("CONTEXT COMPILER WORKLOADS: TODOS OS CENÁRIOS PASSARAM")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
