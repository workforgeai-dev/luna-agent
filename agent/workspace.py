"""Workspaces por projeto. Cada projeto tem um diretório previsível e ISOLADO
para os seus artefactos + metadata.

Não duplica armazenamento existente: a memória vive no Qdrant (`ai_memory`), os
documentos têm manifesto próprio em `state/documents/<project>.json`, e as tasks/
logs são globais indexadas por id (filtráveis por projeto). O workspace acrescenta
só o que faltava: artefactos e metadata do projeto.

Isolamento reutiliza a mesma garantia de confinamento de caminho da camada de
tools/MCP (não é uma sandbox paralela): o id de projeto é saneado e o diretório
resultante é reconfinado sob a raiz de workspaces. stdlib-only.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path

from .artifacts import ArtifactStore

_SAFE = re.compile(r"[^A-Za-z0-9._-]")


def safe_project_dirname(project_id: str) -> str:
    """Nome de diretório seguro e ÚNICO a partir de um project_id (que pode vir de
    --project). Impede path traversal (sem barras/'.'/'..'/vazio) E colisão: o sufixo
    de hash do project_id CRU garante que "foo/bar" e "foo_bar" (que saneiam para o
    mesmo texto) não partilham workspace/index/metadata."""
    raw = project_id or ""
    name = _SAFE.sub("_", raw).strip("._-")
    if not name or name in (".", ".."):
        name = "default"
    suffix = hashlib.sha256(raw.encode()).hexdigest()[:8]
    return f"{name[:110]}-{suffix}"


class Workspace:
    def __init__(self, project_id: str, root: Path):
        self.project_id = project_id
        self.root = Path(root)
        self.artifacts_dir = self.root / "artifacts"
        self.metadata_path = self.root / "metadata.json"

    def ensure(self) -> "Workspace":
        self.artifacts_dir.mkdir(parents=True, exist_ok=True)
        if not self.metadata_path.is_file():
            self._write_metadata({"project_id": self.project_id, "created_at": time.time()})
        return self

    def _write_metadata(self, data: dict) -> None:
        tmp = self.metadata_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1))
        os.replace(tmp, self.metadata_path)

    def metadata(self) -> dict:
        if self.metadata_path.is_file():
            try:
                return json.loads(self.metadata_path.read_text())
            except (ValueError, OSError):
                pass
        return {"project_id": self.project_id}

    def artifact_store(self) -> ArtifactStore:
        return ArtifactStore(self.project_id, self.artifacts_dir,
                             self.artifacts_dir / "index.json")


class WorkspaceManager:
    def __init__(self, projects_root: Path):
        self.root = Path(projects_root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _dir_for(self, project_id: str) -> Path:
        base = self.root.resolve()
        d = (base / safe_project_dirname(project_id)).resolve()
        # reconfinamento (defesa em profundidade, mesmo já saneado)
        if base != d and base not in d.parents:
            raise ValueError(f"workspace fora da raiz: {project_id}")
        return d

    def get(self, project_id: str) -> Workspace:
        return Workspace(project_id, self._dir_for(project_id))

    def ensure(self, project_id: str) -> Workspace:
        return self.get(project_id).ensure()

    def list_projects(self) -> list[str]:
        out = []
        for p in sorted(self.root.glob("*/metadata.json")):
            try:
                out.append(json.loads(p.read_text()).get("project_id", p.parent.name))
            except (ValueError, OSError):
                out.append(p.parent.name)
        return out
