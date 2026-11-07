"""CLI read-only do Control Plane LUNA 2.0."""
from __future__ import annotations

import argparse
import json

from . import control
from .config import AgentConfig


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="ai control", description="Snapshot read-only do Control Plane.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("status", help="estado de uma task (JSON opcional)")
    s.add_argument("task_id")
    s.add_argument("--json", action="store_true")
    l = sub.add_parser("tasks", help="listar tasks recentes")
    l.add_argument("--limit", type=int, default=20)
    l.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    cfg = AgentConfig()
    if args.cmd == "status":
        data = control.task_snapshot(cfg, args.task_id)
        if args.json:
            print(json.dumps(data, ensure_ascii=False, indent=2, default=str))
        elif not data.get("found"):
            print(f"task não encontrada: {args.task_id}")
            return 1
        else:
            t = data["task"]
            print(f"{t['id']}  {t['status']}  {t['title']}")
            print(f"  wd={t['working_directory']} model={t['model']} step={t['current_step']}/{t['plan_steps']}")
            if data.get("mission"):
                m = data["mission"]
                print(f"  missão={m.get('mission_id')} expired={m.get('expired')} bound={m.get('bound')}")
            val = data.get("validation") or {}
            print(f"  validação={val.get('verdict')}  artefactos={len(data.get('artifacts') or [])}")
            if data.get("approval"):
                ap = data["approval"]
                print(f"  aprovação pendente: {ap.get('tool')} [{ap.get('risk')}]"
                      f" — {ap.get('reason')}")
                print(f"  retomar: {ap.get('resume')}")
            if data.get("delegation"):
                d = data["delegation"]
                print(f"  delegação: {len(d.get('subtasks') or [])} subtarefas "
                      f"{d.get('counts')} gaps={len(d.get('gaps') or [])}")
            if data.get("team"):
                tm = data["team"]
                print(f"  equipa: {tm.get('composition')} agentes={len(tm.get('agents') or [])}")
            if data.get("result"):
                print(f"  resultado: {data['result'][:200]}")
        return 0 if data.get("found") else 1
    rows = control.recent_tasks(cfg, args.limit)
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2, default=str))
    else:
        for r in rows:
            print(f"{r['id']}  {r['status']:<12} {r['title']}")
    return 0
