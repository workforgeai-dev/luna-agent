#!/usr/bin/env python3
"""Analisa os resultados do audit-3 e deriva as metricas que o harness nao
computa diretamente: sucesso factual, falso-COMPLETED e falso-INCOMPLETE.

Le experiments/agentic-audit-2/results/g-*.json (onde o harness reutilizado
grava) e escreve experiments/agentic-audit-3/summary.json + tabela no stdout.
Nao altera producao nem o harness.
"""
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
RESULTS = HERE.parent / "agentic-audit-2" / "results"
TASKS = json.loads((HERE / "tasks.json").read_text())
CATS = {t["id"]: t["category"] for t in TASKS}
HAS_CHECK = {t["id"]: ("check" in t) for t in TASKS}


def load():
    rows = []
    for t in TASKS:
        f = RESULTS / (t["id"] + ".json")
        if not f.exists():
            rows.append({"id": t["id"], "category": t["category"], "missing": True})
            continue
        r = json.loads(f.read_text())
        m = r.get("metrics", {}) or {}
        chk = r.get("check_ok")
        status = m.get("status") or r.get("metrics", {}).get("status")
        factual = chk is True
        # falso-COMPLETED: agente conclui, mas a verdade-terreno diz que falhou.
        false_completed = (status == "COMPLETED" and chk is False)
        # falso-INCOMPLETE: agente nao conclui, mas a verdade-terreno diz sucesso.
        false_incomplete = (status in ("INCOMPLETE", "FAILED") and chk is True)
        rows.append({
            "id": t["id"], "category": t["category"],
            "status": status, "verdict": m.get("validation_verdict"),
            "check_ok": chk, "has_check": HAS_CHECK[t["id"]],
            "factual": factual,
            "false_completed": false_completed,
            "false_incomplete": false_incomplete,
            "timed_out": r.get("timed_out"), "exit": r.get("exit_code"),
            "dur": round(r.get("duration_s", 0), 1),
            "n_plan": m.get("n_plan"), "n_steps": m.get("n_steps"),
            "replans": m.get("replans"), "escalations": m.get("escalations"),
            "recovery": m.get("recovery_events"),
            "tools": len(m.get("tools", []) or []),
            "tool_failed": m.get("tool_failed"),
            "denied": m.get("denied"), "confirm": m.get("confirm_required"),
            "rag": m.get("rag_selected"), "mem_ctx": m.get("mem_context_events"),
            "llm_calls": m.get("llm_calls"), "tokens": m.get("total_tokens"),
            "no_task_id": m.get("status") == "NO_TASK_ID",
        })
    return rows


def main():
    rows = load()
    present = [r for r in rows if not r.get("missing")]
    checked = [r for r in present if r.get("has_check")]
    print(f"resultados: {len(present)}/{len(rows)} presentes; "
          f"{len(rows)-len(present)} em falta\n")

    hdr = ("id", "cat", "status", "chk", "fact", "fC", "fI", "steps",
           "repl", "rec", "dur", "llm", "tok")
    print("{:<22}{:<14}{:<12}{:<5}{:<5}{:<4}{:<4}{:<6}{:<5}{:<4}{:<7}{:<5}{:<7}".format(*hdr))
    for r in present:
        print("{:<22}{:<14}{:<12}{:<5}{:<5}{:<4}{:<4}{:<6}{:<5}{:<4}{:<7}{:<5}{:<7}".format(
            r["id"], r["category"].split("-")[0], str(r["status"]),
            {True: "Y", False: "N", None: "-"}[r["check_ok"]],
            "Y" if r["factual"] else "n",
            "!" if r["false_completed"] else ".",
            "!" if r["false_incomplete"] else ".",
            str(r["n_steps"]), str(r["replans"]), str(r["recovery"]),
            str(r["dur"]), str(r["llm_calls"]), str(r["tokens"])))

    # agregados
    def rate(sub, key):
        n = len(sub)
        return (sum(1 for r in sub if r[key]), n)

    print("\n== agregados (so tasks com check) ==")
    fs, n = rate(checked, "factual")
    print(f"sucesso factual: {fs}/{n}" + (f" ({100*fs//n}%)" if n else ""))
    fc, _ = rate([r for r in present if r["status"]], "false_completed")
    fi, _ = rate([r for r in present if r["status"]], "false_incomplete")
    print(f"falso-COMPLETED: {fc}")
    print(f"falso-INCOMPLETE: {fi}")
    to = sum(1 for r in present if r["timed_out"])
    nt = sum(1 for r in present if r["no_task_id"])
    print(f"timeouts: {to} | NO_TASK_ID: {nt}")

    print("\n== por classe (sucesso factual) ==")
    cats = sorted(set(r["category"] for r in present))
    for c in cats:
        sub = [r for r in present if r["category"] == c and r["has_check"]]
        if not sub:
            print(f"{c:<22} (sem check)")
            continue
        fsc = sum(1 for r in sub if r["factual"])
        print(f"{c:<22} {fsc}/{len(sub)}")

    out = HERE / "summary.json"
    out.write_text(json.dumps(rows, indent=1, ensure_ascii=False) + "\n")
    print(f"\nescrito: {out}")


if __name__ == "__main__":
    main()
