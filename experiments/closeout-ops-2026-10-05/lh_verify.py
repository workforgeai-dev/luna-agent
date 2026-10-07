"""`--verify` do bin/luna-supervisor para CLOSEOUT-LH: exit 0 só se o ledger do driver
diz verify=PASS E a task no estado isolado confirma COMPLETED sem paths duplicados.
Lê, nunca escreve."""
import json
import os
import sys
from pathlib import Path

BASE = Path(os.environ.get("LH_BASE", Path.home() / ".cache/luna/closeout-lh-2026-10-05"))
led = json.loads((BASE / "ledger.json").read_text())
v = led["stages"].get("verify", {})
tid = led["stages"]["launch"]["task_id"]
t = json.loads((BASE / "state/tasks" / f"{tid}.json").read_text())["task"]
paths = [(s.get("args") or {}).get("path") for s in t["steps"]
         if s["tool"] == "write_file" and s["status"] == "DONE"]
ok = (v.get("status") == "PASS" and t["status"] == "COMPLETED"
      and len(paths) == len(set(paths)) and not v.get("pre_kill_files_rewritten"))
print(f"lh_verify: ledger={v.get('status')} task={t['status']} writes={len(paths)} ok={ok}")
sys.exit(0 if ok else 1)
