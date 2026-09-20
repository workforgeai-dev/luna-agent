#!/usr/bin/env python3
"""BENCHMARK missão M8: agente único vs LUNA TEAM KERNEL — REAL (Ollama local,
sem mocks), 6 domínios (reasoning/coding/research/documents/security/osint).

Mede: latência, nº de agentes, passos, veredicto de verificação, conflitos,
tamanho do resultado. NÃO assume que uma equipa maior é sempre melhor — só
mede, e imprime o delta de latência ao lado de cada resultado (missão M8
§PERFORMANCE: "Don't assume 3 is always better than 2 — measure").

Uso:
    python3 tests/benchmark_team.py
Saída: tabela por domínio + tests/benchmark_team_results.json (bruto).
"""
from __future__ import annotations

import json
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agent.config import AgentConfig  # noqa: E402
from agent.taskmanager import TaskManager  # noqa: E402


def ollama_up() -> bool:
    try:
        urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=2)
        return True
    except Exception:
        return False


SCENARIOS = [
    {"domain": "reasoning", "request":
        "Explica em 2 frases a diferença entre concorrência e paralelismo."},
    {"domain": "coding", "request":
        "Explica em 2 frases o que é uma race condition e como evitá-la em Python."},
    {"domain": "research", "request":
        "Resume em 2 frases as vantagens de usar Qdrant como vector store local."},
    {"domain": "documents", "request":
        "Explica em 2 frases como extrair texto de um PDF de forma fiável."},
    {"domain": "security", "request":
        "Explica em 2 frases o que é uma SQL injection e como a mitigar."},
    {"domain": "osint", "request":
        "Explica em 2 frases como correlacionar fontes públicas de forma ética em OSINT."},
]


def run_once(tm: TaskManager, wd: str, request: str, *, team_mode: bool) -> dict:
    # team_force=1: comparação FORÇADA team vs single (M9) — ver mesma nota
    # em tests/benchmark_quality.py::run_once (missão M16 adaptive planner).
    ctx = {"team_mode": 1, "team_force": 1, "surface": "ai"} if team_mode else {}
    task = tm.create(request, working_directory=wd, context=ctx)
    t0 = time.perf_counter()
    done = tm.run(task, confirm=lambda step, decision: True)
    dt = time.perf_counter() - t0
    team = done.context.get("team", {}) if team_mode else {}
    verif = team.get("verification", {}) or {}
    return {
        "status": done.status.value,
        "latency_s": round(dt, 1),
        "steps": len(done.steps),
        "result_chars": len(done.result or ""),
        "team_size": len(team.get("agents", [])) if team_mode else 1,
        "roles": [m["role"] for m in team.get("agents", [])] if team_mode else ["SINGLE"],
        "conflicts": len(team.get("conflicts", [])),
        "verification_verdict": verif.get("verdict", ""),
    }


def main() -> int:
    if not ollama_up():
        print("Ollama indisponível (127.0.0.1:11434) — benchmark não pode correr "
              "com modelos reais. NOT AVAILABLE.")
        return 1
    rows = []
    with tempfile.TemporaryDirectory() as td:
        cfg = AgentConfig(state_root=Path(td) / "state")
        cfg.mcp_enabled = False
        cfg.rag_enabled = False
        cfg = cfg.ensure()
        tm = TaskManager(cfg)
        for sc in SCENARIOS:
            wd = str(Path(td) / sc["domain"])
            Path(wd).mkdir(parents=True, exist_ok=True)
            print(f"\n== {sc['domain']} ==")
            single = run_once(tm, wd, sc["request"], team_mode=False)
            print(f"  single-agent: {single}")
            team = run_once(tm, wd, sc["request"], team_mode=True)
            print(f"  team ({team['team_size']} agentes, {team['roles']}): {team}")
            rows.append({"domain": sc["domain"], "single": single, "team": team})

    print("\n" + "=" * 108)
    print(f"{'domain':12} {'single_s':9} {'team_s':8} {'delta_s':8} {'team_n':7} "
          f"{'verdict':10} {'conflitos':10} {'single_chars':13} {'team_chars':11}")
    for r in rows:
        s, t = r["single"], r["team"]
        delta = t["latency_s"] - s["latency_s"]
        print(f"{r['domain']:12} {s['latency_s']:<9} {t['latency_s']:<8} {delta:<8.1f} "
              f"{t['team_size']:<7} {t['verification_verdict'] or '-':<10} {t['conflicts']:<10} "
              f"{s['result_chars']:<13} {t['result_chars']:<11}")

    out = ROOT / "tests" / "benchmark_team_results.json"
    out.write_text(json.dumps(rows, indent=2, ensure_ascii=False))
    print(f"\nresultados completos em {out}")
    print("Nota: mais agentes tem custo de latência mensurável (ver delta_s) — "
          "não presumir que a equipa maior é sempre a escolha certa; a decisão "
          "de dimensionamento (decide_team) já reflecte a complexidade do "
          "pedido, não uma preferência por equipas grandes.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
