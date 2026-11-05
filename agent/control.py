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
