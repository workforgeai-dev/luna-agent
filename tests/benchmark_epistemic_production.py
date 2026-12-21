#!/usr/bin/env python3
"""LUNA EPISTEMIC PRODUCTION — benchmark de overhead (missão M13 Fase 15).

Diferença para tests/benchmark_epistemic.py (M12, que media as primitivas
isoladas): este mede o custo MARGINAL real que a M13 acrescentou aos
caminhos de produção (runtime.py::_validate/_execute, team.py) — quanto é
que ligar o Epistemic Layer custou a mais numa task real. Tudo Python puro,
sem LLM (Fase 15: preferir lógica determinística). Mede também claims
gerados/verificados/conflituantes por task típica, para provar que não há
"claim explosion" (Fase 15 do brief)."""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent.contracts import Step, StepStatus, Task                       # noqa: E402
from agent.epistemic import (                                             # noqa: E402
    claim_from_team_conflict, claim_from_validation, register_answer_claim, state,
)

N = 2000


def _time(label, fn, *, n=N):
    t0 = time.perf_counter()
    for _ in range(n):
        fn()
    dt = time.perf_counter() - t0
    per_call_us = (dt / n) * 1_000_000
    print(f"  {label:56s} {per_call_us:9.2f} µs/chamada  ({n} chamadas em {dt*1000:.1f} ms)")
    return per_call_us


def _task():
    return Task(request="qual é a versão estável do projecto?", working_directory="/tmp")


def bench_validation_overhead():
    print("\n== overhead de _validate() -> claims (por check, caso típico N=4) ==")
    checks = [{"check": "passos sem falha", "level": "execution", "ok": True},
             {"check": "py_compile", "level": "content", "ok": True},
             {"check": "pytest", "level": "content", "ok": True},
             {"check": "media_probe", "level": "content", "ok": False}]

    def run():
        t = _task()
        for c in checks:
            claim_from_validation(t, c, subject=f"{t.request} — {c['check']}")
    _time("4 checks -> 4 claims (loop real de _validate())", run, n=500)


def bench_answer_claim_worst_case():
    print("\n== register_answer_claim() — pior caso: 20 fontes + 5 passos de tool ==")

    def run():
        t = _task()
        t.context["retrieved_sources"] = [
            {"collection": "docs", "chunk_id": f"c{i}", "confidence": "CONFIRMED"} for i in range(20)]
        for i in range(5):
            t.steps.append(Step(n=i + 1, description="x", tool="rag_search",
                               status=StepStatus.DONE, ok=True))
        register_answer_claim(t, intent="RESEARCH", capabilities=["RESEARCH"],
                              subject=t.request, value="2.0")
    _time("20 fontes + 5 tool steps -> 1 claim + 25 evidências", run, n=500)


def bench_answer_claim_typical_case():
    print("\n== register_answer_claim() — caso típico: 3 fontes, sem tools ==")

    def run():
        t = _task()
        t.context["retrieved_sources"] = [
            {"collection": "docs", "chunk_id": f"c{i}"} for i in range(3)]
        register_answer_claim(t, intent="RESEARCH", capabilities=["RESEARCH"],
                              subject=t.request, value="2.0")
    _time("3 fontes -> 1 claim + 4 evidências (típico)", run)


def bench_answer_claim_revision():
    print("\n== register_answer_claim() — 2ª chamada (self-review, valor igual, idempotente) ==")
    t = _task()
    register_answer_claim(t, intent="RESEARCH", capabilities=["RESEARCH"],
                          subject=t.request, value="2.0")
    _time("chamada repetida (idempotente, sem nova evidência)",
         lambda: register_answer_claim(t, intent="RESEARCH", capabilities=["RESEARCH"],
                                       subject=t.request, value="2.0"))


def bench_team_conflict_resolution():
    print("\n== claim_from_team_conflict() — resolução de conflito da equipa ==")
    conflict = {"id": "m1", "claim": "achado X contradiz achado Y", "status": "RESOLVED",
               "resolution": "", "target_role": ""}
    _time("1 conflito -> 1 claim (loop real de _round_verifier())",
         lambda: claim_from_team_conflict(_task(), conflict, "PASS"))


def bench_non_factual_gate_cost():
    print("\n== custo do gate para capabilities NÃO factuais (caminho mais comum) ==")

    def run():
        t = _task()
        register_answer_claim(t, intent="GENERAL", capabilities=["GENERAL"],
                              subject=t.request, value="resposta qualquer")
    _time("GENERAL/CODING/CONTENT — early-return, zero claims", run)


def claims_per_typical_task():
    print("\n== claims/evidência gerados por task típica (evitar explosão) ==")
    t = _task()
    t.context["retrieved_sources"] = [{"collection": "docs", "chunk_id": "c1", "confidence": "CONFIRMED"},
                                      {"collection": "docs", "chunk_id": "c2"}]
    t.steps.append(Step(n=1, description="x", tool="rag_search", status=StepStatus.DONE, ok=True))
    register_answer_claim(t, intent="RESEARCH", capabilities=["RESEARCH"],
                          subject=t.request, value="2.0")
    for c in [{"check": "passos sem falha", "level": "execution", "ok": True}]:
        claim_from_validation(t, c, subject=f"{t.request} — {c['check']}")
    st = state(t)
    print(f"  claims: {len(st['claims'])} | evidências: {len(st['evidence'])} "
         f"(2 fontes RAG + 1 tool step + 1 validação -> {len(st['claims'])} claims)")
    print("  bounded: 1 claim por RESPOSTA + 1 claim por CHECK de validação — "
         "nunca 1 claim por fonte/chunk/passo individual.")


def main():
    print("LUNA EPISTEMIC PRODUCTION — benchmark (M13 Fase 15)")
    bench_validation_overhead()
    bench_answer_claim_worst_case()
    bench_answer_claim_typical_case()
    bench_answer_claim_revision()
    bench_team_conflict_resolution()
    bench_non_factual_gate_cost()
    claims_per_typical_task()
    print("\nTudo Python puro, sem LLM — o overhead real de uma task é dominado "
         "pela chamada ao modelo (segundos), não por isto (µs/dezenas de µs).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
