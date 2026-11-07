"""LUNA 2.0 Control Plane — snapshot read-only para interface/observabilidade.

Não executa tools, não altera policy/scope/mission, não persiste nada. É uma
vista derivada dos stores e dos contratos existentes, para que a UI/diagnóstico
não tenha de duplicar a lógica de autoridade. Não escreve estado de task,
policy, scope ou mission (pode criar diretórios de leitura vazios ao abrir os
stores).
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from . import missions
from .config import AgentConfig
from .knowledge import redact_secrets
from .logging import EventLog
from .taskmanager import TaskManager


def _mission_view(task, config) -> Optional[dict]:
    try:
        mission = missions.resolve_for_task(task, config)
    except Exception:  # noqa: BLE001 - snapshot é observabilidade, nunca autoridade
        return {"invalid": True}
    if mission is None:
        return None
    return {
        "mission_id": mission.mission_id,
        "objective": redact_secrets(mission.objective)[:200],
        "allowed_tools": sorted(mission.allowed_tools),
        "data_scope": mission.data_scope,
        "expires_at": mission.expires_at,
        "expired": mission.is_expired(),
        "fingerprint": mission.fingerprint,
        "bound": bool((task.context or {}).get("mission_bound")),
    }


def _redact_tree(value):
    """Redigir strings num snapshot, preservando a forma para a UI."""
    if isinstance(value, str):
        return redact_secrets(value)[:1000]
    if isinstance(value, dict):
        return {str(k): _redact_tree(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_redact_tree(v) for v in value]
    return value


def _budget_view(task) -> Optional[dict]:
    raw = (task.context or {}).get("budget")
    if not isinstance(raw, dict):
        return None
    keys = ("consumed", "max_elapsed_seconds", "max_steps", "max_llm_calls",
            "max_tokens", "max_replans", "max_tool_executions", "max_writes",
            "max_network_requests")
    return {k: raw.get(k) for k in keys if k in raw}



def _pending_approval_view(task) -> Optional[dict]:
    pc = getattr(task, "pending_confirmation", None)
    if not isinstance(pc, dict) or not pc:
        return None
    return {
        "n": pc.get("n"),
        "tool": str(pc.get("tool", ""))[:120],
        "risk": str(pc.get("risk", ""))[:40],
        "reason": redact_secrets(str(pc.get("reason", "")))[:300],
        "args": _redact_tree(pc.get("args") or {}),
        "args_sha": str(pc.get("args_sha", ""))[:128],
        "fingerprint": str(pc.get("fingerprint", ""))[:128],
        "resume": f"ai --resume {task.id}",
    }


def _delegation_view(task) -> Optional[dict]:
    d = (task.context or {}).get("delegation")
    if not isinstance(d, dict) or not isinstance(d.get("subtasks"), dict):
        return None
    subs = []
    counts: dict[str, int] = {}
    gaps, conflicts = [], []
    for sid in d.get("order", []):
        sub = d["subtasks"].get(sid)
        if not isinstance(sub, dict):
            continue
        status = str(sub.get("status", ""))
        counts[status] = counts.get(status, 0) + 1
        if sub.get("required") and status != "OBSOLETE" and not (
                status == "COMPLETED" and sub.get("verified")):
            gaps.append(sid)
        subs.append({
            "subtask_id": sid,
            "objective": redact_secrets(str(sub.get("objective", "")))[:160],
            "status": status,
            "capability": str(sub.get("capability", ""))[:40],
            "relation": str(sub.get("relation", ""))[:40],
            "verified": bool(sub.get("verified")),
            "attempts": int(sub.get("attempts", 0) or 0),
            "stop": redact_secrets(str(sub.get("stop", "")))[:200],
        })
    for c in d.get("conflicts", []) or []:
        if isinstance(c, dict) and c.get("status") == "OPEN":
            conflicts.append(str(c.get("conflict_id", ""))[:80])
    return {
        "active": True,
        "parent_task_id": str(d.get("parent_task_id", ""))[:80],
        "counts": dict(sorted(counts.items())),
        "subtasks": subs,
        "gaps": gaps,
        "conflicts": conflicts,
    }


def _team_view(task) -> Optional[dict]:
    t = (task.context or {}).get("team")
    if not isinstance(t, dict):
        return None
    agents = t.get("agents") or []
    return {
        "composition": t.get("composition", ""),
        "agents": [{"role": str(a.get("role", ""))[:40],
                    "capability": str(a.get("capability", ""))[:40]}
                   for a in agents if isinstance(a, dict)][:32],
        "conflicts": len(t.get("conflicts") or []),
        "verification": _redact_tree(t.get("verification") or {}),
    }


def task_snapshot(config: AgentConfig, task_id: str) -> dict:
    tm = TaskManager(config)
    task = tm.get(task_id)
    if task is None:
        return {"schema": 1, "found": False, "task_id": task_id}
    events = EventLog(config.logs_dir, task.id).read()
    steps = []
    for s in task.steps:
        steps.append({
            "n": s.n, "tool": s.tool, "status": getattr(s.status, "value", str(s.status)),
            "risk": getattr(s.risk, "value", s.risk),
            "decision": getattr(s.decision, "value", s.decision),
            "ok": s.ok, "exit_code": s.exit_code,
            "error": redact_secrets((s.error or ""))[:300],
        })
    return {
        "schema": 1,
        "found": True,
        "task": {
            "id": task.id,
            "status": task.status.value,
            "request": redact_secrets(task.request)[:500],
            "working_directory": str(Path(task.working_directory)),
            "project": task.project,
            "autonomy": task.autonomy.value,
            "title": task.title,
            "model": task.model,
            "current_step": task.current_step,
            "plan_steps": len(task.plan),
            "created_at": task.created_at,
            "started_at": task.started_at,
            "finished_at": task.finished_at,
        },
        "mission": _mission_view(task, config),
        "scope": {
            "present": bool((task.context or {}).get("authorization_scope")),
            "block": _redact_tree((task.context or {}).get("scope_block")),
        },
        "budget": _budget_view(task),
        "validation": _redact_tree(task.validation),
        "steps": steps,
        "errors": [redact_secrets(e)[:300] for e in task.errors[-20:]],
        "events": {"count": len(events), "last_at": events[-1].get("ts") if events else None},
        "approval": _pending_approval_view(task),
        "delegation": _delegation_view(task),
        "team": _team_view(task),
        "result": redact_secrets(task.result or "")[:1000],
        "artifacts": [redact_secrets(str(a))[:300] for a in (task.artifacts or [])],
        "resource_placement": _redact_tree((task.context or {}).get("resource_placement")),
        "cancellation": {
            "requested": bool((task.context or {}).get("cancel_requested")),
            "worker_lost": bool(getattr(task, "worker_lost", lambda: False)()),
        },
    }


def recent_tasks(config: AgentConfig, limit: int = 20) -> list[dict]:
    tm = TaskManager(config)
    out = []
    for task in tm.list()[:max(1, min(int(limit), 100))]:
        out.append({
            "id": task.id, "status": task.status.value,
            "title": redact_secrets(task.title)[:120],
            "project": task.project, "updated_at": task.updated_at,
            "current_step": task.current_step,
        })
    return out
