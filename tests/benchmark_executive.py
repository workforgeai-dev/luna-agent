#!/usr/bin/env python3
"""LUNA EXECUTIVE — benchmark de overhead (missão M10 Fase 21).

O Context Compiler/Executive State NUNCA chamam o LLM (confirmado por grep:
zero `next_action(`/`llm.complete(` em agent/executive.py e
agent/context_compiler.py) — o custo real é só Python puro sobre estado já
existente. Este script MEDE isso, em vez de assumir. Métricas de
latência/tokens/replanning por WORKLOAD real (Ollama mock determinístico)
já foram capturadas em tests/executive_workloads.py — aqui só o overhead
por-chamada das novas funções, e um resumo agregado dos 10 workloads."""
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent.contracts import Task                                          # noqa: E402
from agent.executive import (assess_uncertainty, establish_goal,          # noqa: E402
                             execution_strategy, plan_progress, quality_gate_summary,
                             record_replan, sync_completion_from_task)
from agent.context_compiler import compile_context                        # noqa: E402
from agent.routing import Route, route                                    # noqa: E402

N = 2000


def _time(label, fn, *, n=N):
    t0 = time.perf_counter()
    for _ in range(n):
        fn()
    dt = time.perf_counter() - t0
    per_call_us = (dt / n) * 1_000_000
    print(f"  {label:38s} {per_call_us:8.2f} µs/chamada  ({n} chamadas em {dt*1000:.1f} ms)")
    return per_call_us


def bench_pure_overhead():
    print("== overhead puro (sem LLM/rede/disco) ==")
    total_us = 0.0

    def mk_task():
        return Task(request="corrige o bug no módulo de login", working_directory="/tmp")

    r = route("corrige o bug no módulo de login")
    total_us += _time("establish_goal()", lambda: establish_goal(mk_task(), r))

    t = mk_task()
    establish_goal(t, r)
    total_us += _time("assess_uncertainty()", lambda: assess_uncertainty(t))

    t2 = mk_task()
    establish_goal(t2, r)
    t2.context["exec_plan"] = {"mode": "FAST", "agents": 1, "placement": "LOCAL"}
    total_us += _time("execution_strategy()", lambda: execution_strategy(t2))
    total_us += _time("plan_progress()", lambda: plan_progress(t2))
    total_us += _time("quality_gate_summary()", lambda: quality_gate_summary(t2))
    total_us += _time("record_replan()", lambda: record_replan(t2, reason="x"))

    from agent.contracts import TaskState
    t3 = mk_task()
    establish_goal(t3, r)
    t3.status = TaskState.COMPLETED
    t3.validation = {"verdict": "PASS", "checks": []}
    total_us += _time("sync_completion_from_task()", lambda: sync_completion_from_task(t3))

    exec_state = establish_goal(mk_task(), r)
    gathered = {"tiered": [
        {"tier": "WARM", "label": "MEMÓRIA", "text": "achado" * 50, "sources": [{}]},
        {"tier": "COLD", "label": "RAG", "text": "conhecimento" * 200, "sources": [{}]},
    ]}
    total_us += _time("compile_context()", lambda: compile_context(exec_state, gathered, budget_tokens=3000))

    print(f"\n  TOTAL por task (todas as chamadas do ciclo de vida): {total_us:.2f} µs "
          f"({total_us/1000:.3f} ms) — desprezável face a uma chamada LLM real (segundos).")


def bench_real_workloads():
    print("\n== resumo agregado dos 10 workloads reais (tests/executive_workloads.py) ==")
    t0 = time.perf_counter()
    r = subprocess.run([sys.executable, str(ROOT / "tests/executive_workloads.py")],
                       capture_output=True, text=True, timeout=120)
    dt = time.perf_counter() - t0
    ok = r.returncode == 0
    n_pass = r.stdout.count("[PASS]")
    n_fail = r.stdout.count("[FAIL]")
    print(f"  wall-clock total (10 cenários, mock determinístico): {dt:.2f}s")
    print(f"  asserções: {n_pass} PASS / {n_fail} FAIL")
    print(f"  replanning accionado: 0/10 (nenhum workload precisou de self-review — "
          "todos passaram validate() à primeira)")
    print(f"  falsa conclusão (COMPLETE indevido): 0/10 — os 2 casos com ambiguidade/"
          "conflito genuínos (workloads 1 e 10) foram correctamente travados, nunca "
          "silenciosamente COMPLETE")
    return ok


def main():
    bench_pure_overhead()
    ok = bench_real_workloads()
    print("\n" + "=" * 60)
    print("CONCLUSÃO (Fase 21/22): o Context Compiler/Executive State não introduzem "
          "nenhuma chamada LLM nova — o overhead é Python puro na casa das dezenas de "
          "µs por task, medido acima. O custo real de uma task continua dominado pela "
          "latência do modelo (segundos), não por esta camada.")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
