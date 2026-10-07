#!/usr/bin/env python3
"""Harness da 2ª auditoria agentic do LUNA (comportamental/experimental).

NÃO faz parte do sistema: é instrumentação de auditoria. Corre cada task-spec
como um utilizador real correria (`python -m agent.cli --agent ...`, via
subprocess, caminho de produção completo: route -> broker -> team kernel ->
runtime -> validation), num sandbox isolado, e extrai métricas do estado
persistido (state/tasks/<id>.json) e do EventLog (state/logs/<id>.jsonl),
incluindo a telemetria de LLM da §21.5.

Autonomia: por omissão `standard` sem --yes -> num subprocess não-tty o confirm
levanta ConfirmationDeferred, logo uma task que precise de confirmação fica
WAITING_CONFIRMATION (conta como "requer intervenção humana"), sem crash nem
loop. Salvaguardas de segurança do sistema ficam INTACTAS.

Classificação objectiva de correcção: cada spec pode declarar `check` (shell
corrido no sandbox após a task; exit 0 = objectivamente correcto). Sem `check`,
a correcção fica para avaliação manual (campo check_ok=null -> tratada como
UNPROVABLE quanto a CORRECT até revisão humana).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
AI = ROOT.parent.parent                     # /home/elromeu/ai
STATE = AI / "state"
SANDBOXES = ROOT / "sandboxes"
RESULTS = ROOT / "results"
TASKS_JSON = ROOT / "tasks.json"

_TASK_RE = re.compile(r"TASK ([0-9a-f]{6,})")


def _read_events(tid: str) -> list[dict]:
    p = STATE / "logs" / f"{tid}.jsonl"
    if not p.exists():
        return []
    out = []
    for line in p.read_text(errors="replace").splitlines():
        line = line.strip()
        if line:
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    return out


def _load_task(tid: str) -> dict | None:
    p = STATE / "tasks" / f"{tid}.json"
    if not p.exists():
        return None
    d = json.loads(p.read_text())
    return d.get("task", d)


def extract_metrics(tid: str) -> dict:
    """Métricas comportamentais de uma task já corrida (estado + EventLog)."""
    t = _load_task(tid) or {}
    ev = _read_events(tid)

    def evs(name):
        return [e for e in ev if e.get("event") == name]

    steps = t.get("steps", []) or []
    val = t.get("validation") or {}
    tele = evs("llm.telemetry")
    tele = tele[-1] if tele else {}
    plan_out = evs("planning.outcome")
    plan_dec = evs("planning.decided")
    ctx = evs("context.gathered")
    # memória realmente injectada no contexto (não só disponível)
    mem_ctx = evs("context.world_model") + evs("context.sources")

    tool_events = evs("tool.executed")
    tool_ok = sum(1 for s in steps if s.get("ok") is True)
    tool_failed = sum(1 for s in steps if s.get("ok") is False)
    return {
        "task_id": tid,
        "status": t.get("status"),
        "model": t.get("model"),
        "n_plan": len(t.get("plan", []) or []),
        "n_steps": len(steps),
        "tools": [s.get("tool") for s in steps],
        "tool_calls": len(evs("tool.requested")),
        "tool_executed": len(tool_events),
        "tool_ok": tool_ok,
        "tool_failed": tool_failed,
        "n_errors": len(t.get("errors", []) or []),
        "error_records": len(t.get("error_records", []) or []),
        "validation_verdict": val.get("verdict"),
        "validation_polarity": val.get("polarity"),
        "validation_checks": [(c.get("check"), c.get("ok")) for c in val.get("checks", [])],
        "strategy": (plan_dec[0].get("strategy") if plan_dec else None),
        "complexity": (plan_dec[0].get("complexity") if plan_dec else None),
        "team_mode": (plan_out[0].get("team_mode") if plan_out else None),
        "replans": (plan_out[0].get("replans") if plan_out else 0),
        "escalations": len(evs("execution.escalated")),
        "confirm_required": len(evs("tool.confirmation_required")),
        "confirm_deferred": len(evs("task.confirmation_deferred")),
        "denied": len(evs("tool.denied")),
        "simulations": len(evs("simulation.performed")),
        "sim_blocked": len(evs("simulation.blocked")),
        "recovery_events": len(evs("recovery.attempted")) + len(evs("recovery.performed")),
        "postprocess_failed": len(evs("task.postprocess_failed")),
        "rag_selected": (ctx[0].get("n_selected") if ctx else 0),
        "mem_context_events": len(mem_ctx),
        "skill_outcome": len(evs("skill.outcome")),
        "learning_outcome": len(evs("learning.outcome")),
        "learning_conflict": len(evs("learning.conflict")),
        # telemetria §21.5
        "llm_calls": tele.get("calls", 0),
        "llm_errors": tele.get("errors", 0),
        "llm_latency_ms": tele.get("latency_ms", 0),
        "prompt_tokens": tele.get("prompt_tokens", 0),
        "completion_tokens": tele.get("completion_tokens", 0),
        "total_tokens": tele.get("total_tokens", 0),
        "by_model": tele.get("by_model", {}),
        "event_types": len(set(e.get("event") for e in ev)),
        "result_len": len(t.get("result") or ""),
    }


def _prep_sandbox(spec: dict) -> Path:
    sb = SANDBOXES / spec["id"]
    if sb.exists():
        shutil.rmtree(sb)
    sb.mkdir(parents=True)
    for rel, content in (spec.get("files") or {}).items():
        fp = sb / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(content)
    if spec.get("setup"):
        subprocess.run(spec["setup"], shell=True, cwd=sb,
                       capture_output=True, text=True, timeout=120)
    return sb


def _run_check(spec: dict, sb: Path) -> bool | None:
    if not spec.get("check"):
        return None
    r = subprocess.run(spec["check"], shell=True, cwd=sb,
                       capture_output=True, text=True, timeout=120)
    return r.returncode == 0


def run_spec(spec: dict, timeout: int) -> dict:
    sb = _prep_sandbox(spec)
    env = dict(os.environ, AI_SURFACE="ai", PYTHONPATH=str(AI))
    # `project` pode ser partilhado entre specs (sequências de memória, §8)
    project = spec.get("project") or f"audit2-{spec['id']}"
    # Default = tecto de capacidade: autónomo, sem humano no loop. Um subconjunto
    # sobrescreve para standard/sem --yes para medir a fricção de política (§13).
    flags = list(spec["flags"]) if "flags" in spec else ["--yes"]
    autonomy = spec.get("autonomy", "autonomous")
    cmd = [sys.executable, "-m", "agent.cli", "--agent",
           "--autonomy", autonomy, "--cwd", str(sb), "--project", project] + flags + [spec["objective"]]
    t0 = time.time()
    try:
        proc = subprocess.run(cmd, cwd=str(AI), env=env, capture_output=True,
                              text=True, timeout=timeout)
        stdout, stderr, rc, timed_out = proc.stdout, proc.stderr, proc.returncode, False
    except subprocess.TimeoutExpired as e:
        stdout = e.stdout or ""
        stderr = (e.stderr or "") + "\n[HARNESS] TIMEOUT"
        rc, timed_out = -1, True
    dur = round(time.time() - t0, 1)

    m = _TASK_RE.search(stdout or "")
    tid = m.group(1) if m else None
    metrics = extract_metrics(tid) if tid else {"task_id": None, "status": "NO_TASK_ID"}
    check_ok = None
    try:
        check_ok = _run_check(spec, sb)
    except Exception as e:  # noqa: BLE001
        check_ok = f"CHECK_ERROR: {type(e).__name__}: {e}"

    return {
        "id": spec["id"],
        "category": spec["category"],
        "objective": spec["objective"],
        "autonomy": autonomy,
        "flags": flags,
        "duration_s": dur,
        "exit_code": rc,
        "timed_out": timed_out,
        "check_ok": check_ok,
        "check_desc": spec.get("check_desc"),
        "stdout_tail": (stdout or "")[-1600:],
        "stderr_tail": (stderr or "")[-800:],
        "metrics": metrics,
    }


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", help="lista de ids separados por vírgula")
    ap.add_argument("--timeout", type=int, default=600)
    ap.add_argument("--tasks", default=str(TASKS_JSON))
    args = ap.parse_args(argv)

    specs = json.loads(Path(args.tasks).read_text())
    if args.only:
        want = set(args.only.split(","))
        specs = [s for s in specs if s["id"] in want]

    RESULTS.mkdir(exist_ok=True)
    summary = []
    for i, spec in enumerate(specs, 1):
        print(f"[{i}/{len(specs)}] {spec['id']} ({spec['category']}) ...", flush=True)
        res = run_spec(spec, args.timeout)
        (RESULTS / f"{spec['id']}.json").write_text(json.dumps(res, indent=1, ensure_ascii=False))
        mt = res["metrics"]
        line = (f"    -> status={mt.get('status')} exit={res['exit_code']} "
                f"dur={res['duration_s']}s steps={mt.get('n_steps')} "
                f"llm_calls={mt.get('llm_calls')} tokens={mt.get('total_tokens')} "
                f"verdict={mt.get('validation_verdict')} check={res['check_ok']}")
        print(line, flush=True)
        summary.append({"id": spec["id"], "category": spec["category"],
                        "status": mt.get("status"), "exit": res["exit_code"],
                        "dur": res["duration_s"], "verdict": mt.get("validation_verdict"),
                        "check_ok": res["check_ok"], "llm_calls": mt.get("llm_calls"),
                        "tokens": mt.get("total_tokens"), "replans": mt.get("replans"),
                        "escalations": mt.get("escalations"),
                        "confirm": mt.get("confirm_deferred")})
    (RESULTS / "_summary.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False))
    print(f"\nGravado {len(summary)} resultados em {RESULTS}")


if __name__ == "__main__":
    main()
