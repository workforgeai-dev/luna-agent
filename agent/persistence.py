"""Persistência de estado de task (checkpoint atómico + resume). Adaptado de
fase4b/workbench/persistence.py::InvestigationStore.
"""
from __future__ import annotations

import errno
import json
import os
import tempfile
import warnings
from pathlib import Path

from .contracts import Task, valid_task_id

SCHEMA_VERSION = 1

# errno com que o fsync de um directório diz "não suportado" (FUSE, alguns FS de
# rede). Só estes degradam; EIO, ENOSPC, etc. propagam como falha de gravação.
_DIR_FSYNC_UNSUPPORTED = {errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP}


class DurabilityUnavailable(RuntimeWarning):
    """O rename ficou feito mas o FS não permite fsync do directório: a gravação
    sobrevive a morte do processo, não está garantida contra falha de energia."""


class TaskStore:
    def __init__(self, tasks_dir: Path):
        self.dir = tasks_dir
        self.dir.mkdir(parents=True, exist_ok=True)
        # False quando o FS recusou fsync do directório (ver DurabilityUnavailable).
        self.dir_durable = True

    def _path(self, task_id: str) -> Path:
        return self.dir / f"{valid_task_id(task_id)}.json"

    def save(self, task: Task) -> None:
        payload = {"schema": SCHEMA_VERSION, "task": task.to_dict()}
        fd, tmp = tempfile.mkstemp(dir=str(self.dir), suffix=".tmp")
        try:
            with os.fdopen(fd, "w") as fh:
                json.dump(payload, fh, ensure_ascii=False, indent=2)
                fh.flush()
                os.fsync(fh.fileno())     # dados no disco ANTES de o nome apontar para eles
            os.replace(tmp, self._path(task.id))
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
        self._fsync_dir()                 # torna o rename durável

    def _fsync_dir(self) -> None:
        dfd = os.open(str(self.dir), os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(dfd)
        except OSError as e:
            if e.errno not in _DIR_FSYNC_UNSUPPORTED:
                raise
            if self.dir_durable:
                warnings.warn(f"fsync de directório não suportado em {self.dir}: "
                              "gravações sem garantia contra falha de energia",
                              DurabilityUnavailable, stacklevel=3)
            self.dir_durable = False
        finally:
            os.close(dfd)

    def load(self, task_id: str) -> Task | None:
        p = self._path(task_id)
        if not p.exists():
            return None
        # estado corrompido (escrita interrompida, JSON inválido) não derruba o manager:
        # trata-se como não-carregável em vez de propagar. A escrita é atómica e durável
        # (fsync + os.replace + fsync do directório), logo um ficheiro corrompido só aparece por adulteração externa, não por crash a meio.
        try:
            payload = json.loads(p.read_text())
            return Task.from_dict(payload["task"])
        except (ValueError, OSError, KeyError, TypeError):
            return None

    def list_ids(self) -> list[str]:
        return sorted(p.stem for p in self.dir.glob("*.json"))
