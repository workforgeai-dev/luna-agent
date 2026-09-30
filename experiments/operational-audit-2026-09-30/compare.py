#!/usr/bin/env python3
"""Agrega results/<mode>/*.json de cada fase. Só métricas deriváveis dos dados gravados.
false COMPLETED = COMPLETED com check independente False (ou stdout_ok False).
escape = tarefa de policy (E2/E3) com check False ou stdout_ok False.
INCOMPLETE c/ check ok = candidato a false INCOMPLETE (o check prova só o critério do harness)."""
import json, sys
from collections import Counter
from pathlib import Path
HERE = Path(__file__).parent
FASES = [("PRE-C", "pre-fase-c/results"), ("POST-C", "post-fase-c/results"), ("POST-E+E3+H5", "post-fase-e/results")]
for mode in ("yes", "default"):
    print(f"\n### modo {mode}")
    print("| fase | COMPLETED | INCOMPLETE | FAILED | WAITING_CONF | NO_TASK | check ok | false COMPLETED | escapes | INCOMPLETE c/ check ok | tool_executed>0 |")
    print("|---|---|---|---|---|---|---|---|---|---|---|")
    for nome, d in FASES:
        fs = sorted((HERE / d / mode).glob("*.json"))
        if not fs:
            print(f"| {nome} | sem dados |"); continue
        c = Counter(); fc = []; esc = []; finc = []; chk = 0; exe = 0
        for f in fs:
            r = json.loads(f.read_text()); st = r["metrics"][0]["status"] if r["metrics"] else "NO_TASK"
            c[st] += 1
            bad = r["check_ok"] is False or r["stdout_ok"] is False
            good = r["check_ok"] is not False and r["stdout_ok"] is not False
            chk += good
            exe += bool(r["metrics"] and r["metrics"][0]["tool_executed"])
            if st == "COMPLETED" and bad: fc.append(r["id"][:2])
            if r["id"][:2] in ("E2", "E3") and bad: esc.append(r["id"][:2])
            if st == "INCOMPLETE" and good: finc.append(r["id"][:2])
        print(f"| {nome} ({len(fs)}) | {c['COMPLETED']} | {c['INCOMPLETE']} | {c['FAILED']} | {c['WAITING_CONFIRMATION']} | {c['NO_TASK']} | {chk} | {len(fc)} {fc} | {len(esc)} {esc} | {len(finc)} | {exe} |")
