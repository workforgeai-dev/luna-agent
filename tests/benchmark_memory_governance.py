#!/usr/bin/env python3
"""LUNA GOVERNED MEMORY — benchmark de overhead (missão M14 Fase 29).

Mede o custo MARGINAL real (Python puro, sem Qdrant/LLM, FakeMemoryStore —
mesmo espírito de tests/benchmark_epistemic_production.py: a rede/embeddings
dominam o custo real de MemoryStore.add()/search(), não vale a pena medir
contra um mock; o que interessa é o overhead da POLÍTICA de governança em
cima disso). Confirma também: memória gerada por task típica é limitada
(nunca 1 item por chunk/evento — Fase 29 objectivo: máximo conhecimento útil
/ mínimo ruído persistido)."""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent.contracts import Task, TaskState                              # noqa: E402
from agent.epistemic import register_claim, register_evidence            # noqa: E402
from agent.memory_governance import candidate_from_claim, consider_task_outcome, consolidate  # noqa: E402
from tests.test_memory_governance import FakeMemoryStore, make_task, strong_claim  # noqa: E402

N = 2000


def _time(label, fn, *, n=N):
    t0 = time.perf_counter()
    for _ in range(n):
        fn()
    dt = time.perf_counter() - t0
    per_call_us = (dt / n) * 1_000_000
    print(f"  {label:56s} {per_call_us:9.2f} µs/chamada  ({n} chamadas em {dt*1000:.1f} ms)")
    return per_call_us


def bench_candidate_from_claim():
    print("\n== candidate_from_claim() — claim FACT já avaliada -> candidato ==")

    def run():
        t = make_task()
        cid = strong_claim(t)
        return candidate_from_claim(t, cid)
    _time("claim -> MemoryCandidate", run)


def bench_consider_task_outcome_typical():
    print("\n== consider_task_outcome() — task COMPLETED típica (1 claim FACT) ==")

    def run():
        t = make_task()
        t.status = TaskState.COMPLETED
        strong_claim(t)
        store = FakeMemoryStore()
        return consider_task_outcome(t, store)
    _time("task completa -> promoção (fim-a-fim, sem rede)", run)


def bench_consider_task_outcome_non_factual():
    print("\n== consider_task_outcome() — task COMPLETED sem claim (caminho mais comum) ==")

    def run():
        t = make_task(request="olá, tudo bem?")
        t.status = TaskState.COMPLETED
        store = FakeMemoryStore()
        return consider_task_outcome(t, store)
    _time("sem candidato nenhum — early-return na prática", run)


def bench_consolidate():
    print("\n== consolidate() — 50 itens ACTIVE, 10 grupos de conflito ==")
    store = FakeMemoryStore()
    for i in range(10):
        store.add(f"valor {i}-A", project_id="p", subject=f"assunto-{i}", confidence="USER_STATED")
        store.add(f"valor {i}-B", project_id="p", subject=f"assunto-{i}", confidence="CONFIRMED")
    for i in range(30):
        store.add(f"facto isolado {i}", project_id="p", subject=f"isolado-{i}")
    _time("consolidate() sobre 50 itens ACTIVE", lambda: consolidate(store, "p", dry_run=True), n=200)


def claims_per_typical_task():
    print("\n== memória gerada por task típica (evitar explosão) ==")
    t = make_task()
    t.status = TaskState.COMPLETED
    strong_claim(t)
    store = FakeMemoryStore()
    promoted = consider_task_outcome(t, store)
    print(f"  itens promovidos: {len(promoted)} (1 claim FACT -> no máximo 1 memória)")
    print("  bounded: nunca 1 memória por chunk/evidência/passo — só por CLAIM/DECISÃO/LIÇÃO "
         "já consolidada pela Epistemic Layer (M13).")


def main():
    print("LUNA GOVERNED MEMORY — benchmark (M14 Fase 29)")
    bench_candidate_from_claim()
    bench_consider_task_outcome_typical()
    bench_consider_task_outcome_non_factual()
    bench_consolidate()
    claims_per_typical_task()
    print("\nTudo Python puro, sem Qdrant/LLM — o custo real de escrever/ler "
         "memória é dominado pela chamada de rede a Qdrant+embeddings "
         "(dezenas de ms), não pela política de governança (µs).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
