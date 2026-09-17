"""Persistência de estado de task (checkpoint atómico + resume). Adaptado de
fase4b/workbench/persistence.py::InvestigationStore.
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from .contracts import Task, valid_task_id

SCHEMA_VERSION = 1


class TaskStore:
    def __init__(self, tasks_dir: Path):
        self.dir = tasks_dir
        self.dir.mkdir(parents=True, exist_ok=True)

    def _path(self, task_id: str) -> Path:
        return self.dir / f"{valid_task_id(task_id)}.json"

    def save(self, task: Task) -> None:
        payload = {"schema": SCHEMA_VERSION, "task": task.to_dict()}
        fd, tmp = tempfile.mkstemp(dir=str(self.dir), suffix=".tmp")
        try:
            with os.fdopen(fd, "w") as fh:
                json.dump(payload, fh, ensure_ascii=False, indent=2)
            os.replace(tmp, self._path(task.id))
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def load(self, task_id: str) -> Task | None:
        p = self._path(task_id)
        if not p.exists():
            return None
        # estado corrompido (escrita interrompida, JSON inválido) não derruba o manager:
        # trata-se como não-carregável em vez de propagar. A escrita é atómica (os.replace),
        # logo um ficheiro corrompido só aparece por adulteração externa, não por crash a meio.
        try:
            payload = json.loads(p.read_text())
            return Task.from_dict(payload["task"])
        except (ValueError, OSError, KeyError, TypeError):
            return None

    def list_ids(self) -> list[str]:
        return sorted(p.stem for p in self.dir.glob("*.json"))
