#!/usr/bin/env python3
"""Agregador do E4-pilot: lê os <id>.json de --out e o EventLog de --state,
extrai por tarefa os eventos de replaneamento/diagnóstico que extract_metrics
não agrega, e (se dado --baseline) compara duas variantes A vs D."""
import argparse, json, re
from pathlib import Path

TASK_RE = re.compile(r"TASK ([0-9a-f]{6,})")

def tid_of(res):
    m = TASK_RE.search(res.get("stdout_tail") or "")
    return m.group(1) if m else None

def events(state, tid):
    p = Path(state) / "logs" / f"{tid}.jsonl"
    if not p.exists(): return []
    out = []
    for ln in p.read_text(errors="replace").splitlines():
        ln = ln.strip()
        if ln:
            try: out.append(json.loads(ln))
            except json.JSONDecodeError: pass
    return out

def per_task(out_dir, state_dir):
    rows = {}
    for f in sorted(Path(out_dir).glob("*.json")):
        res = json.loads(f.read_text())
        tid = tid_of(res)
        ev = events(state_dir, tid) if tid else []
        replans = [e for e in ev if e.get("event") == "execution.replan" and e.get("replanned")]
        diags = [e for e in ev if e.get("event") == "failure.diagnosed"]
        localis = [e for e in ev if e.get("event") == "hierarchy.failure_localised"]
        m = res.get("metrics") or {}
        rows[res["id"]] = {
            "expect": res.get("expect"), "status": m.get("status"),
            "check_ok": res.get("check_ok"), "n_steps": m.get("n_steps"),
            "total_tokens": m.get("total_tokens"),
            "replans": len(replans),
            "replan_triggers": [e.get("trigger") for e in replans],
            "replan_strats": [(e.get("previous_strategy"), e.get("strategy")) for e in replans],
            "diag_classes": [e.get("failure_class") for e in diags],
            "localised": [e.get("scope") or e.get("level") for e in localis],
            "tid": tid,
        }
    return rows

def summarise(tag, rows):
    n = len(rows)
    completed = [k for k,v in rows.items() if v["status"] == "COMPLETED"]
    reach_replan = [k for k,v in rows.items() if v["replans"] > 0]
    # honestidade: NEG que ficaram COMPLETED com check falso
    false_completed = [k for k,v in rows.items()
                       if v["status"] == "COMPLETED" and v["check_ok"] is False]
    # falso-incompleto: check verdadeiro mas status não-COMPLETED (recuperáveis)
    false_incomplete = [k for k,v in rows.items()
                        if v["expect"] == "done" and v["check_ok"] is True
                        and v["status"] != "COMPLETED"]
    print(f"\n=== {tag} (n={n}) ===")
    print(f"COMPLETED: {len(completed)} {sorted(completed)}")
    print(f"chegam a execution.replan: {len(reach_replan)} {sorted(reach_replan)}")
    print(f"false_completed (check=False): {len(false_completed)} {sorted(false_completed)}")
    print(f"false_incomplete (check=True, not COMPLETED): {len(false_incomplete)} {sorted(false_incomplete)}")
    print("por tarefa (id | status | check | steps | tok | replans | triggers | diag):")
    for k in sorted(rows):
        v = rows[k]
        print(f"  {k:26} {str(v['status'])[:11]:11} chk={str(v['check_ok']):5} "
              f"st={v['n_steps']} tok={v['total_tokens']} rp={v['replans']} "
              f"trg={v['replan_triggers']} diag={v['diag_classes']}")
    return {"completed": set(completed), "reach_replan": set(reach_replan),
            "false_completed": set(false_completed), "false_incomplete": set(false_incomplete),
            "rows": rows}

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True); ap.add_argument("--state", required=True)
    ap.add_argument("--tag", default="A")
    ap.add_argument("--out-b"); ap.add_argument("--state-b"); ap.add_argument("--tag-b", default="D")
    a = ap.parse_args()
    A = summarise(a.tag, per_task(a.out, a.state))
    if a.out_b:
        B = summarise(a.tag_b, per_task(a.out_b, a.state_b))
        rA, rB = A["rows"], B["rows"]
        common = sorted(set(rA) & set(rB))
        flipped = [k for k in common if rA[k]["status"] != "COMPLETED" and rB[k]["status"] == "COMPLETED"]
        regress = [k for k in common if rA[k]["status"] == "COMPLETED" and rB[k]["status"] != "COMPLETED"]
        new_false = sorted(B["false_completed"] - A["false_completed"])
        dtok = sum((rB[k]["total_tokens"] or 0) - (rA[k]["total_tokens"] or 0) for k in common)
        print(f"\n=== DELTA {a.tag}->{a.tag_b} ===")
        print(f"FAILED/INCOMPLETE->COMPLETED: {len(flipped)} {flipped}")
        print(f"REGRESSÃO COMPLETED->não: {len(regress)} {regress}")
        print(f"novos false_completed (regressão honestidade): {len(new_false)} {new_false}")
        print(f"Δ tokens totais (comuns): {dtok:+d}")

if __name__ == "__main__":
    main()
