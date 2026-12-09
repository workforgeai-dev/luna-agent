#!/usr/bin/env python3
"""Independent oracle for one live STRICT delegation run.

Reads the workspace bytes, the persisted task and the event log directly; it
never trusts the agent's summary. Usage: oracle_strict.py WS STATE NONCE
Exit 0 only if every criterion holds.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import os

MODEL = os.environ.get("LUNA_LIVE_MODEL", "qwen4:35b-a3b")


def main() -> int:
    ws, state, nonce = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
    leaves = {"report_a.md": f"alpha=11 nonce={nonce}",
              "report_b.md": f"beta=22 nonce={nonce}",
              "report_c.md": f"gamma=33 nonce={nonce}"}
    errors: list[str] = []
    out: dict = {"nonce": nonce}

    # 1. workspace: exact file set, regular files only, exact content
    entries = sorted(p.name for p in ws.iterdir())
    expected = sorted([*leaves, "summary.md"])
    if entries != expected:
        errors.append(f"workspace={entries!r}, esperado={expected!r}")
    artifacts = {}
    for name in expected:
        p = ws / name
        if p.is_symlink() or not p.is_file():
            errors.append(f"{name}: ausente ou não é ficheiro regular")
            continue
        data = p.read_bytes()
        artifacts[name] = {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}
        text = data.decode("utf-8", errors="replace")
        if name in leaves:
            if text.strip() != leaves[name]:
                errors.append(f"{name}: conteúdo={text.strip()!r}, esperado={leaves[name]!r}")
        else:
            for needle in ("total=66", "proof=independent", f"nonce={nonce}", *leaves):
                if needle not in text:
                    errors.append(f"summary.md: falta {needle!r}")
    out["artifacts"] = artifacts

    # 2. persisted task: exactly one, COMPLETED, bound to this workspace
    tasks = sorted((state / "tasks").glob("*.json"))
    if len(tasks) != 1:
        errors.append(f"esperada 1 task persistida, há {len(tasks)}")
        print(json.dumps({"ok": False, "errors": errors, **out}, indent=2, ensure_ascii=False))
        return 1
    doc = json.loads(tasks[0].read_text())
    task = doc.get("task", doc)
    out["task_id"], out["status"] = task["id"], task["status"]
    if task["status"] != "COMPLETED":
        errors.append(f"parent status={task['status']}")
    if Path(task["working_directory"]).resolve() != ws.resolve():
        errors.append("task não pertence a este workspace")
    if nonce not in task["request"]:
        errors.append("pedido persistido não contém o nonce desta execução")
    out["errors_recorded"] = task.get("errors", [])
    if any("[model]" in e for e in task.get("errors", [])):
        errors.append("erro [model] registado numa execução dada como positiva")

    # 3. writes: one successful write per leaf file, by distinct nodes, no cross-write
    writes: dict[str, list[str]] = {}
    for s in task["steps"]:
        if s.get("tool") == "write_file" and s.get("ok"):
            path = str((s.get("args") or {}).get("path", ""))
            target = (ws / path).resolve()
            if target.parent != ws.resolve():
                errors.append(f"escrita fora do workspace: {path!r}")
            writes.setdefault(target.name, []).append(s.get("node_id") or "")
        elif s.get("tool") not in ("write_file", None, ""):
            out.setdefault("other_tools", []).append(s.get("tool"))
    out["writes"] = writes
    owners = {}
    for name in leaves:
        w = writes.get(name, [])
        if len(w) != 1 or not w[0]:
            errors.append(f"{name}: {len(w)} escrita(s) por {w!r}; exigida exatamente 1 com node_id")
        else:
            owners[name] = w[0]
    if len(set(owners.values())) != len(owners):
        errors.append(f"folhas partilham nó: {owners!r}")
    sw = writes.get("summary.md", [])
    if len(sw) != 1 or sw[0] in owners.values():
        errors.append(f"summary.md: escritas={sw!r}; exigida 1, por nó distinto das folhas")
    if set(writes) - set(expected):
        errors.append(f"escritas inesperadas: {sorted(set(writes) - set(expected))!r}")

    # 4. delegation contract: three required leaf subtasks COMPLETED
    subs = ((task.get("context") or {}).get("delegation") or {}).get("subtasks") or {}
    by_node = {v.get("node_id"): v for v in subs.values()}
    for name, node in owners.items():
        st = (by_node.get(node) or {}).get("status")
        if st != "COMPLETED":
            errors.append(f"subtarefa de {name} (nó {node}) status={st}")
    out["subtasks"] = {k: v.get("status") for k, v in subs.items()}

    # 5. event log: model actually used, no inference errors, delegation verified
    events = [json.loads(line) for line in (state / "logs" / f"{task['id']}.jsonl").read_text().splitlines() if line]
    inf = [e for e in events if e.get("event") == "llm.inference"]
    by_model: dict[str, int] = {}
    for e in inf:
        for m, n in (e.get("by_model") or {}).items():
            by_model[m] = by_model.get(m, 0) + n
        if e.get("errors") or e.get("fallbacks"):
            errors.append(f"llm.inference com errors={e.get('errors')} fallbacks={e.get('fallbacks')}")
    out["by_model"] = by_model
    if set(by_model) != {MODEL}:
        errors.append(f"modelos usados={sorted(by_model)!r}, esperado só {MODEL}")
    done = [e for e in events if e.get("event") == "delegation.completed"]
    for e in done:
        if e.get("node") in owners.values() and not (e.get("status") == "COMPLETED" and e.get("verified")):
            errors.append(f"delegation.completed não verificado: {e.get('subtask')}")
    if {e.get("node") for e in done} < set(owners.values()):
        errors.append("faltam eventos delegation.completed das folhas")
    if any(e.get("event") in ("task.failed", "task.incomplete") for e in events):
        errors.append("event log contém task.failed/task.incomplete")

    print(json.dumps({"ok": not errors, "errors": errors, **out}, indent=2, ensure_ascii=False))
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
