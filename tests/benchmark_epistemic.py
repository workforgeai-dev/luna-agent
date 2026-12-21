#!/usr/bin/env python3
"""LUNA EPISTEMIC — benchmark de overhead (missão M12 Fase 25).

Tudo aqui é Python puro sobre task.context — sem I/O, sem LLM (Fase 25 pede
explicitamente para preferir lógica determinística a chamadas de modelo).
Mede: avaliação de claim, lookup de evidência, deteção de contradições,
lookup de proveniência, avaliação de freshness, lookup pelo Executive
(capability_readiness -> claims), impacto no Context Compiler, e overhead de
memória (nº de claims/evidências guardados em task.context)."""
import sys
import time
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent.config import AgentConfig                                          # noqa: E402
from agent.context_compiler import compile_context                            # noqa: E402
from agent.contracts import Task                                              # noqa: E402
from agent.doctor import Check                                                # noqa: E402
from agent.epistemic import (                                                 # noqa: E402
    claim_from_chunk, claim_from_world_service, detect_contradictions,
    evaluate_claim, explain, freshness_of, register_claim, register_evidence, state,
)
from agent.executive import capability_readiness, establish_goal                    # noqa: E402
from agent.routing import route as _route                                          # noqa: E402
from agent.world import reset_cache, snapshot                                       # noqa: E402

N = 2000
_CHECKS = [Check("LLM", "OK", "ok"), Check("EMBED", "OK", "ok"), Check("QDRANT", "OK", "ok"),
          Check("SPARSE", "OK", "ok"), Check("RERANK", "OK", "ok"), Check("TUNEL", "OK", "ok")]


def _time(label, fn, *, n=N):
    t0 = time.perf_counter()
    for _ in range(n):
        fn()
    dt = time.perf_counter() - t0
    per_call_us = (dt / n) * 1_000_000
    print(f"  {label:48s} {per_call_us:9.2f} µs/chamada  ({n} chamadas em {dt*1000:.1f} ms)")
    return per_call_us


def _task():
    return Task(request="bench", working_directory="/tmp")


def bench_claim_evaluation():
    print("\n== avaliação de claim (evaluate_claim) ==")
    t = _task()
    c = register_claim(t, subject="X", value="1")
    _time("evaluate_claim() sobre 1 claim isolado", lambda: evaluate_claim(t, c["id"]))


def bench_claim_evaluation_at_scale(n_claims=200):
    print(f"\n== avaliação de claim com {n_claims} claims na task (pior caso O(n²)) ==")
    t = _task()
    for i in range(n_claims):
        register_claim(t, subject=f"subject-{i}", value=str(i))
    last = state(t)["claims"][list(state(t)["claims"])[-1]]
    _time(f"evaluate_claim() com {n_claims} claims (detect_contradictions incluído)",
         lambda: evaluate_claim(t, last["id"]), n=200)


def bench_evidence_lookup():
    print("\n== lookup de evidência ==")
    t = _task()
    ev = register_evidence(t, type="TOOL_RESULT", source="tool:x", source_quality="PRIMARY_SOURCE")
    c = register_claim(t, subject="Y", value="1", evidence_ids=[ev["id"]])
    _time("explain() (evidência + proveniência + freshness)", lambda: explain(t, c["id"]))


def bench_contradiction_detection(n_claims=200):
    print(f"\n== deteção de contradições standalone ({n_claims} claims) ==")
    t = _task()
    for i in range(n_claims):
        register_claim(t, subject=f"s{i}", value=str(i % 3))
    _time(f"detect_contradictions() com {n_claims} claims", lambda: detect_contradictions(t), n=200)


def bench_provenance_lookup():
    print("\n== lookup de proveniência (claim_from_chunk) ==")
    prov = {"collection": "docs", "chunk_id": "abc", "confidence": "USER_STATED"}
    # task NOVA a cada chamada: claim_from_chunk() cria sempre 1 claim isolado
    # numa task fresca (nunca acumula O(n²) de detect_contradictions()) —
    # o custo de acumulação já está medido em bench_claim_evaluation_at_scale().
    _time("claim_from_chunk() (evidência + claim + evaluate, task isolada)",
         lambda: claim_from_chunk(_task(), prov, subject="Z", value="1"))


def bench_freshness_evaluation():
    print("\n== avaliação de freshness ==")
    ev = {"type": "WORLD_OBSERVATION", "observed_at": time.time()}
    _time("freshness_of()", lambda: freshness_of(ev))


def bench_executive_lookup():
    print("\n== lookup pelo Executive (capability_readiness -> claims epistémicos) ==")
    cfg = AgentConfig()
    cfg.world_snapshot_ttl_seconds = 999
    reset_cache()
    with mock.patch("agent.doctor.run_checks", return_value=_CHECKS), \
         mock.patch("agent.doctor.installed_models", return_value=["qwen3.6:35b-a3b"]):
        snapshot(cfg)
        t = _task()
        establish_goal(t, _route(t.request))
        _time("capability_readiness() (World -> Executive -> Epistemic claims)",
             lambda: capability_readiness(t, cfg), n=500)
        n_claims = len(state(t)["claims"])
        print(f"  claims epistémicos produzidos por capability_readiness(): {n_claims}")


def bench_context_compiler_impact():
    print("\n== impacto no Context Compiler (ordenação por confiança) ==")
    exec_state = {"goal": "x", "goal_confidence": "KNOWN"}
    gathered = {"tiered": [
        {"tier": "WARM", "label": "MEMÓRIA", "text": "a" * 200,
         "sources": [{"confidence": "MODEL_INFERRED"}]},
        {"tier": "WARM", "label": "DOCUMENTO", "text": "b" * 200,
         "sources": [{"confidence": "CONFIRMED"}]},
        {"tier": "COLD", "label": "RAG", "text": "c" * 200, "sources": [{}]},
    ]}
    _time("compile_context() com ordenação por confiança",
         lambda: compile_context(exec_state, gathered, budget_tokens=99999))


def bench_memory_overhead(n_claims=1000):
    print(f"\n== overhead de memória ({n_claims} claims + evidências) ==")
    t = _task()
    for i in range(n_claims):
        claim_from_world_service(t, {"id": f"m{i}", "source": "doctor", "observed_at": time.time()},
                                 subject=f"MACHINE m{i} availability", value="AVAILABLE")
    import sys as _sys
    st = state(t)
    size_claims = _sys.getsizeof(st["claims"])
    size_evidence = _sys.getsizeof(st["evidence"])
    print(f"  {n_claims} claims + {n_claims} evidências: "
         f"~{(size_claims + size_evidence) / 1024:.1f} KiB (dicts topo, sem recursão)")
    per_claim_bytes = (size_claims + size_evidence) / n_claims
    print(f"  ~{per_claim_bytes:.0f} bytes/claim (estrutura topo) — nada persistido em disco "
         "(task.context é efémero, Fase 20)")


def main():
    print("LUNA EPISTEMIC — benchmark (M12 Fase 25)")
    bench_claim_evaluation()
    bench_claim_evaluation_at_scale()
    bench_evidence_lookup()
    bench_contradiction_detection()
    bench_provenance_lookup()
    bench_freshness_evaluation()
    bench_executive_lookup()
    bench_context_compiler_impact()
    bench_memory_overhead()
    print("\nTudo Python puro sobre task.context — nenhuma chamada a LLM em "
         "nenhuma destas operações (Fase 25: lógica determinística preferida).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
