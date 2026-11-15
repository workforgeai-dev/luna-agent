#!/usr/bin/env python3
"""Independent oracle for one live team E2E run.

Reads workspace bytes, the persisted task and the event log directly; never
trusts the agent's summary. The nonce lives only in inventory.txt (not in the
request), so a correct answer.md proves a real read tool call.
Usage: oracle_e2e.py WS STATE NONCE INVENTORY_SHA256   Exit 0 only if all hold.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

MODEL = "qwen3.6:35b-a3b"


def main() -> int:
    ws, state, nonce, inv_sha = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], sys.argv[4]
    errors: list[str] = []
    out: dict = {"nonce": nonce}

    # 1. workspace: input untouched, deliverable has the value only the file knew
    artifacts = {}
    for p in sorted(ws.iterdir()):
        if p.is_symlink() or not p.is_file():
            errors.append(f"{p.name}: não é ficheiro regular")
            continue
        artifacts[p.name] = {"sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
                             "bytes": p.stat().st_size}
    out["artifacts"] = artifacts
    if artifacts.get("inventory.txt", {}).get("sha256") != inv_sha:
        errors.append("inventory.txt ausente ou alterado")
    answer = (ws / "answer.md").read_text(errors="replace") if "answer.md" in artifacts else ""
    for needle in (f"token={nonce}", "verified=yes"):
        if needle not in answer:
            errors.append(f"answer.md: falta {needle!r}")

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
        errors.append(f"status={task['status']}")
    if Path(task["working_directory"]).resolve() != ws.resolve():
        errors.append("task não pertence a este workspace")
    if nonce in task["request"]:
        errors.append("o pedido contém o nonce: a leitura não ficaria provada")
    out["errors_recorded"] = task.get("errors", [])
    if any("[model]" in e for e in task.get("errors", [])):
        errors.append("erro [model] registado numa execução dada como positiva")
    if not (task.get("result") or "").strip():
        errors.append("resultado final vazio")
    out["plan"] = task.get("plan", [])
    if not out["plan"]:
        errors.append("plano vazio")
    out["validation_verdict"] = (task.get("validation") or {}).get("verdict")

    # 3. team: real roles, required message types, synthesis is the result
    team = (task.get("context") or {}).get("team") or {}
    roles = [m.get("role") for m in team.get("agents", [])]
    out["roles"] = roles
    for r in ("PLANNER", "SYNTHESIZER"):
        if r not in roles:
            errors.append(f"papel {r} ausente")
    if not any(r in ("SPECIALIST", "RESEARCHER", "OPERATOR") for r in roles):
        errors.append("nenhum worker na equipa")
    msgs = team.get("messages", [])
    out["messages"] = [{"agent_id": m.get("agent_id"), "role": m.get("role"),
                        "type": m.get("message_type")} for m in msgs]
    types = {m.get("message_type") for m in msgs}
    for t in ("STATUS", "FINDING", "DECISION"):
        if t not in types:
            errors.append(f"mensagem {t} ausente")
    if not (team.get("synthesis") or "").strip() or team.get("synthesis") != task.get("result"):
        errors.append("síntese vazia ou diferente do resultado da task")
    out["team_verification_verdict"] = (team.get("verification") or {}).get("verdict")

    # 4. tools: a successful non-write read of inventory.txt, one write of answer.md,
    #    nothing written elsewhere
    read_ok, writes = False, []
    out["steps"] = []
    for s in task.get("steps", []):
        path = str((s.get("args") or {}).get("path", ""))
        out["steps"].append({"n": s.get("n"), "tool": s.get("tool"), "ok": s.get("ok"),
                             "status": s.get("status"), "path": path})
        if not path or not s.get("ok"):
            continue
        target = (ws / path).resolve()
        if s.get("tool") == "write_file":
            writes.append(target.name)
            if target.parent != ws.resolve():
                errors.append(f"escrita fora do workspace: {path!r}")
        elif target == (ws / "inventory.txt").resolve():
            read_ok = True
    if not read_ok:
        errors.append("nenhuma leitura bem-sucedida de inventory.txt")
    if "answer.md" not in writes or set(writes) - {"answer.md"}:
        errors.append(f"escritas={writes!r}; exigida answer.md e mais nenhuma")

    # 5. event log: intended model only, no inference errors, no hidden failures
    events = [json.loads(line) for line in
              (state / "logs" / f"{task['id']}.jsonl").read_text().splitlines() if line]
    out["event_counts"] = {}
    for e in events:
        out["event_counts"][e.get("event")] = out["event_counts"].get(e.get("event"), 0) + 1
    by_model: dict[str, int] = {}
    for e in events:
        if e.get("event") != "llm.inference":
            continue
        for m, n in (e.get("by_model") or {}).items():
            by_model[m] = by_model.get(m, 0) + n
        if e.get("errors") or e.get("fallbacks"):
            errors.append(f"llm.inference com errors={e.get('errors')} fallbacks={e.get('fallbacks')}")
    out["by_model"] = by_model
    if set(by_model) != {MODEL}:
        errors.append(f"modelos usados={sorted(by_model)!r}, esperado só {MODEL}")
    names = set(out["event_counts"])
    for bad in ("task.failed", "task.incomplete", "team.role_failed"):
        if bad in names:
            errors.append(f"event log contém {bad}")
    for need in ("team.assembled", "team.message", "task.completed"):
        if need not in names:
            errors.append(f"event log sem {need}")

    print(json.dumps({"ok": not errors, "errors": errors, **out}, indent=2, ensure_ascii=False))
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
