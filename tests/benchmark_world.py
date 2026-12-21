#!/usr/bin/env python3
"""LUNA WORLD MODEL — benchmark de overhead (missão M11 Fase 24).

Separa o custo REAL em dois: (1) observar o mundo (I/O — health checks de
`ai doctor`, dominado pela rede/serviços, não por este código) e (2) ler o
snapshot já observado (Python puro, cache, devia ser desprezável). "Não
fazer polling excessivo": por isso o TTL existe — este benchmark prova que
uma leitura em cache custa µs, não ms, justificando o cache em vez de
reobservar a cada pergunta do Executive."""
import sys
import time
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent.config import AgentConfig                                                # noqa: E402
from agent.contracts import Task                                                     # noqa: E402
from agent.doctor import Check                                                       # noqa: E402
from agent.executive import capability_readiness, establish_goal                     # noqa: E402
from agent.routing import route                                                      # noqa: E402
from agent.world import (WorldSnapshot, capability_providers, project_state,         # noqa: E402
                         reset_cache, snapshot, tool_availability)

N = 2000
_CHECKS = [Check("LLM", "OK", "ok"), Check("EMBED", "OK", "ok"), Check("QDRANT", "OK", "ok"),
          Check("SPARSE", "OK", "ok"), Check("RERANK", "OK", "ok"), Check("TUNEL", "OK", "ok")]


def _time(label, fn, *, n=N):
    t0 = time.perf_counter()
    for _ in range(n):
        fn()
    dt = time.perf_counter() - t0
    per_call_us = (dt / n) * 1_000_000
    print(f"  {label:42s} {per_call_us:9.2f} µs/chamada  ({n} chamadas em {dt*1000:.1f} ms)")
    return per_call_us


def bench_cached_reads():
    print("== leitura em cache (Python puro, sem I/O) ==")
    cfg = AgentConfig()
    cfg.world_snapshot_ttl_seconds = 999
    reset_cache()
    with mock.patch("agent.doctor.run_checks", return_value=_CHECKS), \
         mock.patch("agent.doctor.installed_models", return_value=["qwen3.6:35b-a3b"]):
        snapshot(cfg)   # observação inicial, fora da medição
        total_us = _time("snapshot() dentro do TTL (cache hit)", lambda: snapshot(cfg))

    snap = WorldSnapshot(installed_models=["qwen3.6:35b-a3b"], observed_at=time.time(), stale_after=999)

    class _Cat:
        models = [{"id": "qwen3.6:35b-a3b", "node": "LAPTOP", "status": "PRIMARY",
                  "capabilities": ["GENERAL"]}]

    total_us += _time("capability_providers()", lambda: capability_providers("GENERAL", snap, catalog=_Cat()))

    reg = {"read_file": type("S", (), {"risk_level": type("R", (), {"value": "READ_ONLY"})(),
                                       "mcp_id": ""})()}
    total_us += _time("tool_availability() (1 tool)", lambda: tool_availability(reg))

    t = Task(request="corrige o bug X", working_directory="/tmp", project="p1")
    total_us += _time("project_state()", lambda: project_state(t))

    with mock.patch("agent.doctor.run_checks", return_value=_CHECKS), \
         mock.patch("agent.doctor.installed_models", return_value=["qwen3.6:35b-a3b"]), \
         mock.patch("agent.catalog.ModelCatalog", lambda *a, **kw: _Cat()):
        r = route("corrige o bug X")
        establish_goal(t, r)
        t.context["routed"] = r.to_dict()
        total_us += _time("capability_readiness() (Executive, snapshot em cache)",
                          lambda: capability_readiness(t, cfg))

    print(f"\n  TOTAL (todas as leituras World Model, cache quente): {total_us:.2f} µs "
         f"({total_us/1000:.3f} ms) — desprezável face a uma chamada LLM real (segundos).")
    reset_cache()


def bench_cold_observation():
    print("\n== observação a frio (I/O real — health checks) ==")
    cfg = AgentConfig().ensure()
    reset_cache()
    t0 = time.perf_counter()
    snap = snapshot(cfg, force_refresh=True)
    dt_ms = (time.perf_counter() - t0) * 1000
    print(f"  snapshot(force_refresh=True) 1x real: {dt_ms:.1f} ms "
         f"({len(snap.services)} serviços observados — dominado pela rede, não pelo World Model)")
    reset_cache()


def main():
    bench_cached_reads()
    bench_cold_observation()
    print("\n" + "=" * 60)
    print("CONCLUSÃO (Fase 24): leituras em cache custam µs (Python puro); só a "
         "observação a frio custa ms-segundos, e É dominada pelos health checks de rede "
         "já existentes em agent/doctor.py — não por código novo do World Model. O TTL "
         "(config.world_snapshot_ttl_seconds) existe precisamente para amortizar esse "
         "custo real ao longo de várias perguntas do Executive.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
