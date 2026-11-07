"""CLI Phase 5E: métricas e avaliação do Knowledge Plane (read-only)."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .config import AgentConfig
from .knowledge_observability import (
    KnowledgeObserver, aggregate, read_audit_events, report,
)


def _events_path(config) -> Path:
    return Path(config.state_root) / "knowledge" / "metrics.jsonl"


def main(argv) -> int:
    ap = argparse.ArgumentParser(prog="ai knowledge")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("metrics")
    p.add_argument("--project", default="")
    p.add_argument("--events", default="")
    p.add_argument("--db", default="")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("eval")
    p.add_argument("--live", action="store_true")
    p.add_argument("--sizes", default="12,36,72")
    p.add_argument("--k", type=int, default=5)
    p.add_argument("--report", default="")
    args = ap.parse_args(argv)
    cfg = AgentConfig()
    if args.cmd == "metrics":
        from .knowledge_observability import _metric_events, _ref
        path = Path(args.events) if args.events else _events_path(cfg)
        events = _metric_events(path)
        if args.project:
            ref = _ref("project", args.project)
            events = [e for e in events if e.get("project_ref") == ref]
        db = Path(args.db) if args.db else Path(cfg.knowledge_db_path)
        audit = read_audit_events(db) if db.exists() else []
        metrics = aggregate(events, audit)
        print(json.dumps(metrics, indent=2, ensure_ascii=False) if args.json
              else report(metrics))
        return 0
    if args.cmd == "eval":
        if not args.live:
            print("eval sem --live não produz benchmark: usa `--live` com Qdrant/Ollama.")
            return 2
        from .knowledge_eval import run_live_campaign, write_report
        sizes = tuple(int(x) for x in args.sizes.split(",") if x.strip())
        result = run_live_campaign(sizes=sizes, k=args.k)
        if args.report:
            write_report(Path(args.report), result)
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0 if result.get("status") == "OK" else 1
    ap.print_help()
    return 2
