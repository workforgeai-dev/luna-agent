"""Identidade estável de projeto. O basename sozinho colide (dois `.../backend`
de clientes diferentes) e, numa colecção scoped, cruzaria PRIVATE. Aqui define-se
um `project_id` determinístico e único por caminho, com override por `.ai-project`.

O ContextProvider/Memory/Documents usam ESTA identidade para isolar conhecimento.
stdlib-only.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

GLOBAL_SCOPE = "GLOBAL"


@dataclass
class ProjectIdentity:
    project_id: str
    root: str
    scope: str = "PROJECT"
    metadata: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {"project_id": self.project_id, "root": self.root,
                "scope": self.scope, "metadata": self.metadata}


def project_id_for(path: Path) -> str:
    """Determinístico e único por caminho: `.ai-project` (1ª linha) senão
    basename + hash8 do caminho absoluto resolvido."""
    root = path.resolve()
    marker = root / ".ai-project"
    if marker.is_file():
        try:
            name = marker.read_text().strip().splitlines()[0].strip()
            if name:
                return name
        except OSError:
            pass
    h = hashlib.sha256(str(root).encode()).hexdigest()[:8]
    return f"{root.name}-{h}"


def resolve_project(cwd: Path, explicit: Optional[str] = None) -> ProjectIdentity:
    """Identidade do projeto atual. `explicit` (de --project) tem prioridade sobre
    a derivação do caminho. Lê metadata opcional de `.ai-project.json` se existir."""
    root = cwd.resolve()
    meta = {}
    meta_file = root / ".ai-project.json"
    if meta_file.is_file():
        try:
            meta = json.loads(meta_file.read_text())
        except (json.JSONDecodeError, OSError):
            meta = {}
    pid = explicit or meta.get("project_id") or project_id_for(root)
    return ProjectIdentity(project_id=pid, root=str(root),
                           scope=meta.get("scope", "PROJECT"), metadata=meta)
