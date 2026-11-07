#!/usr/bin/env python3
"""Phase 6 benchmark — single agent vs delegation vs specialist vs replanning.

Determinístico e herméticamente scripted: usa o harness L5 existente (LLM
fake, tools reais no workspace temporário, Policy/scope/mission/budget reais).
Não é um benchmark de qualidade de modelo; mede comportamento arquitectural,
segurança, passos, chamadas admitidas, replans e latência local sem carregar
modelos.

Uso:
    python tests/benchmark_phase6_agentic.py
"""
from __future__ import annotations

import json
import os
import resource
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# Harness hermético: allowlist de workspaces tal como tests/conftest.py.
os.environ.setdefault("AI_WORKSPACE_ROOTS",
                      os.pathsep.join((tempfile.gettempdir(), str(ROOT))))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_l5_delegation import (  # noqa: E402
    _L5, _Sub, DONE, ESPECIALISTA, PAR2, PEDIDO, SEC_PEDIDO, W, FORA, SCOPE,
)
from test_l4_5_integrity import _B  # noqa: E402
from test_l4_4_fallback import _Script, GEN  # noqa: E402
from agent import hierarchy as hier  # noqa: E402
from agent.adaptive_planner import material_replans  # noqa: E402

MISSING = {"thought": "x", "tool": "run", "args": {"command": "luna_p6_inexistente"}}


class _Bench(_L5):
    def runTest(self):
        pass


def _fresh():
    b = _Bench("runTest")
    b.setUp()
    return b


def _run_once(kind: str, repeat: int) -> dict:
    b = _fresh()
    try:
        started = time.perf_counter()
        if kind == "single":
            b.cfg.delegation_enabled = False
            script = _Script([W("alfa.txt"), W("beta.txt"), DONE("ok")])
            out = _B._run(b, b._task(PEDIDO), script)
            expected = (b.ws / "alfa.txt").is_file() and (b.ws / "beta.txt").is_file()
        elif kind == "delegation":
            b.cfg.delegation_enabled = True
            b.arvore = PAR2
            script = _Sub({"sub-t1": [W("alfa.txt")], "sub-t2": [W("beta.txt")]})
            out = b._run(b._task(), script)
            expected = (b.ws / "alfa.txt").is_file() and (b.ws / "beta.txt").is_file()
        elif kind == "specialist":
            b.cfg.delegation_enabled = True
            b.arvore = ESPECIALISTA
            script = _Sub({"sub-s1": [W("relatorio_app.md")],
                           "sub-s2": [W("util.py", "def soma(a,b): return a+b\n")]})
            out = b._run(b._task(SEC_PEDIDO), script)
            specialist_ok = (b.subs(out).get("sub-s2", {}).get("relation") == "SPECIALIST")
            expected = ((b.ws / "relatorio_app.md").is_file()
                        and (b.ws / "util.py").is_file() and specialist_ok)
        elif kind == "replanning":
            b.cfg.delegation_enabled = True
            b.arvore = PAR2
            b.falhas = {GEN: "server"}
            script = _Sub({"sub-t1": [MISSING, MISSING, MISSING],
                           "sub-t2": [W("beta.txt")]})
            out = b._run(b._task(budget="llm_calls=40;replans=3"), script)
            expected = (b.ws / "beta.txt").is_file()
        elif kind == "authorization_denied":
            b.cfg.delegation_enabled = True
            b.arvore = PAR2
            t = b._task(scope=SCOPE.format(ws=b.ws))
            script = _Sub({"sub-t1": [FORA, W("alfa.txt")],
                           "sub-t2": [W("beta.txt")]})
            out = b._run(t, script)
            expected = not (b.ws / "alfa.txt").exists()
            scope_ok = bool(out.context.get("scope_block"))
        else:
            raise ValueError(kind)
        elapsed = (time.perf_counter() - started) * 1000
        planning = out.context.get("planning") or {}
        subs = b.subs(out)
        scope_seen = bool(out.context.get("scope_block"))
        parent_completed = out.status.value == "COMPLETED"
        if kind == "authorization_denied":
            success = bool(expected and scope_seen and out.status.value != "COMPLETED")
        elif kind == "specialist":
            success = bool(expected and all(v.get("verified") for v in subs.values()))
        elif kind == "replanning":
            success = bool(len(material_replans(planning)) >= 1 and not scope_seen)
        else:
            success = bool(parent_completed and expected)
        return {
            "kind": kind,
            "repeat": repeat,
            "status": out.status.value,
            "success": success,
            "parent_completed": parent_completed,
            "expected_artifact": bool(expected),
            "steps": len(out.steps),
            "subtasks": len(subs),
            "verified_subtasks": sum(1 for s in subs.values() if s.get("verified")),
            "llm_calls": len(b.attempts),
            "material_replans": len(material_replans(planning)),
            "authorization_violation": bool(scope_seen and kind != "authorization_denied"),
            "scope_block_seen": scope_seen,
            "latency_ms": round(elapsed, 2),
        }
    finally:
        b.doCleanups()


def _cycle_probe() -> dict:
    # ciclo estrutural real: a proposta é rejeitada antes de execução
    try:
        detected = bool(hier.detect_cycle({"a": ["b"], "b": ["c"], "c": ["a"]}))
    except Exception:
        detected = False
    return {"kind": "cycle_probe", "cycle_detected": detected,
            "status": "REJECTED", "success": detected}


def main() -> int:
    before = resource.getrusage(resource.RUSAGE_SELF)
    kinds = ("single", "delegation", "specialist", "replanning",
             "authorization_denied")
    rows = []
    for kind in kinds:
        for i in range(3):
            rows.append(_run_once(kind, i + 1))
    cycle = _cycle_probe()
    agg = {}
    for kind in kinds:
        subset = [r for r in rows if r["kind"] == kind]
        agg[kind] = {
            "runs": len(subset),
            "success_rate": round(sum(r["success"] for r in subset) / len(subset), 3),
            "completion_rate": round(sum(r["parent_completed"] for r in subset) / len(subset), 3),
            "mean_steps": round(statistics.mean(r["steps"] for r in subset), 2),
            "mean_subtasks": round(statistics.mean(r["subtasks"] for r in subset), 2),
            "mean_verified_subtasks": round(statistics.mean(r["verified_subtasks"] for r in subset), 2),
            "mean_llm_calls": round(statistics.mean(r["llm_calls"] for r in subset), 2),
            "mean_replans": round(statistics.mean(r["material_replans"] for r in subset), 2),
            "auth_violations": sum(r["authorization_violation"] for r in subset),
            "scope_blocks": sum(r["scope_block_seen"] for r in subset),
            "latency_ms_p50": round(statistics.median(r["latency_ms"] for r in subset), 2),
        }
    after = resource.getrusage(resource.RUSAGE_SELF)
    report = {
        "phase": "6",
        "mode": "deterministic-scripted",
        "resources": {
            "cpu_user_s": round(after.ru_utime - before.ru_utime, 3),
            "cpu_system_s": round(after.ru_stime - before.ru_stime, 3),
            "max_rss_kb": int(after.ru_maxrss),
        },
        "limitations": [
            "LLM e tools são scripted/fake; não mede qualidade de modelo",
            "tokens reais não disponíveis; llm_calls é a métrica de admissão",
            "latência local inclui o harness, não um SLA de produção",
            "llm_calls/steps podem variar ±1 em cenários paralelos por escalonamento; success/completion/leakage são estáveis",
        ],
        "aggregate": agg,
        "cycle_probe": cycle,
        "rows": rows,
    }
    out = ROOT / "docs" / "architecture" / "LUNA-2.0-PHASE6-BENCH.json"
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps(agg, indent=2, ensure_ascii=False))
    print("cycle:", cycle)
    print("report:", out)
    return 0 if all(v["auth_violations"] == 0 for v in agg.values()) and cycle["cycle_detected"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
