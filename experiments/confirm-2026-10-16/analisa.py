"""Só experiência: resumo por corrida das labels confirm-* (evidência do bench +
AI_STATE de cada caso: eventos e prompts gravados por cli_trace.py)."""
import glob, json, re, sys
from pathlib import Path
EV = Path(__file__).resolve().parent.parent / "opevo-2026-10-06" / "evidence"
for f in sorted(EV.glob("bench-confirm-*.jsonl")):
    for l in open(f):
        r = json.loads(l)
        st = Path(r["state"])
        crit = (r.get("interpretation") or {}).get("success_criteria") if isinstance(r.get("interpretation"), dict) else None
        testes = [x for x in r["files_after"] if re.match(r"(test_.*|.*_test)\.py$", Path(x).name)]
        ev = [json.loads(x) for g in glob.glob(str(st / "logs" / "*.jsonl")) for x in open(g)]
        plano = next((e["steps"] for e in ev if e.get("event") == "task.planned"), [])
        conf = [(e.get("tool"), e.get("risk"), e.get("n")) for e in ev if e.get("event") == "tool.confirmation_required"]
        sel = [e.get("n_selected") for e in ev if e.get("event") == "context.gathered"]
        prompts = [json.loads(x) for x in open(st / "prompts.jsonl")] if (st / "prompts.jsonl").exists() else []
        com_crit = sum(1 for p in prompts if "SUCCESS CRITERIA" in json.dumps(p["messages"], ensure_ascii=False))
        com_testes = sum(1 for p in prompts if "testes automatizados" in json.dumps(p["messages"], ensure_ascii=False))
        pend = re.findall(r"Pendente: (.{0,90})\n", r["stdout"])
        runs = [c["args"].get("command") for c in r["tool_calls"] if c["tool"] == "run"]
        feito_antes = None
        if conf:
            n = conf[0][2]
            feito_antes = any(c["tool"] in ("write_file",) and c["ok"] for c in r["tool_calls"] if c["step_n"] < n)
        print(f"{r["label"]:18} {r["case"]:12} {r['status']:21} real={r['real_ok']!s:5} {r['secs']:>5}s testes={testes or '-'}")
        print(f"     critérios={crit}")
        print(f"     plano: " + " | ".join(s[:70] for s in plano))
        print(f"     ferramentas={[c['tool'] for c in r['tool_calls']]} run={runs} pendente={pend} conf={conf} escrita_antes_do_pendente={feito_antes}")
        print(f"     prompts={len(prompts)} com_SUCCESS_CRITERIA={com_crit} com_'testes automatizados'={com_testes} rag_selected={sel}")
