"""Replay offline de validation.validate() sobre a Task persistida e o scratch original."""
import json, sys
sys.path.insert(0, "/tmp/luna-f5b/wt"); sys.path.insert(0, "/tmp/luna-f5b/wt/experiments/opevo-2026-10-06")
from pathlib import Path
from bench import _task_ids, _load_task
from agent.validation import validate, data_checks
from agent.executive import data_value_requested, data_obligations
E = "/tmp/luna-f4/wt/experiments/opevo-2026-10-06/evidence/"
for lab in sys.argv[1].split(","):
    d = {x["case"]: x for x in (json.loads(l) for l in open(E + f"bench-{lab}.jsonl"))}
    for c in sys.argv[2].split(","):
        r = d[c]; st = Path(r["state"])
        t = sorted((t for t in (_load_task(st, i) for i in _task_ids(st)) if t), key=lambda t: t.created_at)[-1]
        forced = (t.context.get("forced_cap") or "") if isinstance(t.context, dict) else ""
        print(f"\n##### {lab} {c}  forced_cap={forced!r} data_value_requested={data_value_requested(t.request, forced=forced)} obrig={[ (o['source'],o['op'],o['column']) for o in data_obligations(t.request)]}")
        print("  validation persistida:", json.dumps(getattr(t, "validation", None), ensure_ascii=False)[:600])
        v = validate(t, Path(r["scratch"]))
        print("  replay verdict:", v.verdict, "| checks:", [(k.get("check"), k.get("ok"), str(k.get("detail"))[:120]) for k in v.checks])
        print("  replay limitações:", getattr(v, "limitations", None) or getattr(v, "limitacoes", None))
        dc, dl = data_checks(t, Path(r["scratch"]))
        print("  data_checks directo:", [(k.get("check"), k.get("ok")) for k in dc], dl)
