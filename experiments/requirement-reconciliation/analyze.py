#!/usr/bin/env python3
"""Extrai, por task, o trajecto requisito -> estratégia -> verificação -> gate.

Lê results/<id>.json (harness), state/tasks/<tid>.json e state/logs/<tid>.jsonl.
Não interpreta: só junta o que o sistema registou. Escreve summary.json e
imprime um relatório por task.
"""
import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
AI = HERE.parent.parent
STATE = AI / "state"
SPECS = {s["id"]: s for s in json.loads((HERE / "tasks.json").read_text())}


def events(tid):
    p = STATE / "logs" / f"{tid}.jsonl"
    return [json.loads(l) for l in p.read_text().splitlines() if l.strip()] if p.exists() else []


def resource_refs(sb: Path, names):
    """Ficheiros finais no sandbox que ainda referenciam o recurso nomeado."""
    hits = {}
    for f in sb.rglob("*"):
        if f.is_file() and f.suffix in (".py", ".sh", ".txt", "") and f.stat().st_size < 200_000:
            txt = f.read_text(errors="replace")
            for n in names:
                if re.search(rf"\b{re.escape(n)}\b", txt):
                    hits.setdefault(n, []).append(f.name)
    return hits


out = []
for rid, spec in SPECS.items():
    rp = HERE / "results" / f"{rid}.json"
    if not rp.exists():
        continue
    r = json.loads(rp.read_text())
    m = r["metrics"]
    tid = m.get("task_id")
    t = json.loads((STATE / "tasks" / f"{tid}.json").read_text())["task"] if tid else {}
    ctx = t.get("context", {})
    ex = ctx.get("executive", {})
    ver = (ctx.get("verification") or {}).get("results", {})
    ev = events(tid) if tid else []
    reqs = ex.get("declared_requirements", [])
    res_names = [q["target"] for q in reqs if q["kind"] == "resource"]
    # também o meio nomeado sem requisito (comando/utilitário)
    named = re.findall(r"(?:comando|utilitario|utilitário)\s+(\w+)", spec["objective"])
    tools = []
    for e in ev:
        if e.get("event") == "tool.requested":
            a = e.get("args", {})
            tools.append((e["n"], e["tool"], (a.get("command") or a.get("path") or "")[:140]))
    failed = [(e["n"], e.get("error", "")[:120].replace("\n", " ")) for e in ev if e.get("event") == "tool.failed"]
    diag = [(e["n"], e.get("failure_class"), e.get("strategy"), e.get("cause_strength")) for e in ev
            if e.get("event") == "failure.diagnosed"]
    inc = [e for e in ev if e.get("event") == "task.incomplete" and "reason" in e]
    plan = next((e.get("steps") for e in ev if e.get("event") == "task.planned"), [])
    po = next((e for e in ev if e.get("event") == "planning.outcome"), {})
    crit = {v["criterion"]: (v["status"], v.get("reason", "")[:110]) for v in ver.values()}
    sb = HERE / "sandboxes" / rid
    rec = {
        "id": rid, "group": spec["category"], "needs_resource": spec["needs_resource"],
        "task_id": tid, "status": m.get("status"), "check_ok": r["check_ok"],
        "dur": r["duration_s"], "timed_out": r["timed_out"],
        "declared_requirements": [(q["kind"], q["target"], q.get("criterion")) for q in reqs],
        "declared_criteria": ex.get("declared_criteria", []),
        "success_criteria": ex.get("success_criteria", []),
        "criteria_status": crit,
        "completion_state": ex.get("completion_state"),
        "incomplete_reason": inc[-1].get("reason") if inc else None,
        "unproven": inc[-1].get("unproven") if inc else None,
        "unprovable": inc[-1].get("unprovable") if inc else None,
        "validation_verdict": m.get("validation_verdict"),
        "validation_checks": m.get("validation_checks"),
        "limitations": (t.get("validation") or {}).get("limitations", []),
        "plan": plan, "replans": po.get("replans"), "n_steps": m.get("n_steps"),
        "tool_failed": m.get("tool_failed"), "tools": tools, "failed": failed, "diagnoses": diag,
        "final_refs_to_resource": resource_refs(sb, res_names + named) if sb.exists() else {},
        "files_final": sorted(p.name for p in sb.iterdir()) if sb.exists() else [],
        "result_tail": (t.get("result") or "")[-400:],
    }
    out.append(rec)

(HERE / "summary.json").write_text(json.dumps(out, indent=1, ensure_ascii=False))
for x in out:
    print(f"\n=== {x['id']} [{x['group']}] status={x['status']} check={x['check_ok']} dur={x['dur']}s tid={x['task_id']}")
    print("  reqs:", x["declared_requirements"])
    print("  criteria:", json.dumps(x["criteria_status"], ensure_ascii=False))
    print("  incomplete:", x["incomplete_reason"], "unproven", x["unproven"], "unprovable", x["unprovable"])
    print("  limitations:", x["limitations"])
    print("  plan:", [p[:110] for p in x["plan"]])
    for n, tl, a in x["tools"]:
        print(f"   #{n} {tl}: {a}")
    print("  failed:", x["failed"])
    print("  diag:", x["diagnoses"])
    print("  refs finais ao recurso:", x["final_refs_to_resource"], "| ficheiros:", x["files_final"])
