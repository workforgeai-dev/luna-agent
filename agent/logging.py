"""Eventos estruturados por task (JSONL append-only). Adaptado de
fase4b/workbench/observability.py. Observabilidade não depende de texto humano.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from .contracts import valid_task_id


# eventos canónicos (Fase K)
EVENTS = {
    "task.created", "task.planned", "task.started",
    "tool.requested", "tool.approved", "tool.denied", "tool.confirmation_required",
    "tool.executed", "tool.failed",
    "agent.delegated", "validation.started", "validation.completed",
    "rag.search_started", "rag.search_completed", "rag.search_failed", "rag.context_selected",
    "mcp.discovered", "mcp.started", "mcp.initialized", "mcp.tool_requested",
    "mcp.tool_allowed", "mcp.tool_confirmed", "mcp.tool_denied",
    "mcp.tool_completed", "mcp.tool_failed", "mcp.stopped",
    "task.completed", "task.failed", "task.cancelled", "task.resumed",
    # Fase 5: gestão de tasks + artefactos
    "task.paused", "task.pause_requested", "task.cancel_requested", "task.checkpoint",
    "task.confirmation_deferred", "task.archived", "task.needs_review",
    # L5/M28: decisão e estrutura, incluindo recusas observáveis
    "delegation.decided", "hierarchy.skipped", "hierarchy.proposal_empty",
    "hierarchy.proposal_failed", "hierarchy.proposed", "hierarchy.decided",
    "hierarchy.installed", "hierarchy.flattened",
    "artifact.created", "artifact.validated", "artifact.failed", "artifact.deleted",
}


_LOG_CAP = 2 * 1024 * 1024  # 2 MiB por task — rotação única, crescimento limitado


class EventLog:
    def __init__(self, logs_dir: Path, task_id: str):
        logs_dir.mkdir(parents=True, exist_ok=True)
        self.path = logs_dir / f"{valid_task_id(task_id)}.jsonl"

    def emit(self, event: str, **fields) -> dict:
        try:
            if self.path.stat().st_size > _LOG_CAP:
                self.path.replace(self.path.with_suffix(".jsonl.old"))
        except OSError:
            pass
        record = {"ts": round(time.time(), 3), "event": event, **fields}
        with self.path.open("a") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        return record

    def read(self) -> list[dict]:
        if not self.path.exists():
            return []
        return [json.loads(l) for l in self.path.read_text().splitlines() if l.strip()]
