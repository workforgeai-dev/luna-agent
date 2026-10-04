"""Artefactos: abstração central para os ficheiros produzidos por tasks.

Um artefacto tem identidade estável (id) + nome legível, vive no workspace do
projeto (canónico, isolado) e nunca guarda os bytes dentro do metadata da task —
o índice guarda só uma referência (caminho RELATIVO ao workspace) + sha256/size.

Ciclo de vida: CREATED -> VALIDATED -> FINAL | FAILED | DELETED.
Versionamento: vários artefactos partilham `logical_id` e incrementam `version`.
Isolamento: um artefacto de A nunca é servido a B (filtro por project_id + caminho
sempre confinado ao workspace). stdlib-only.
"""
from __future__ import annotations

import hashlib
import mimetypes
import secrets
import time
from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path
from typing import Optional

from .knowledge import looks_secret


class ArtifactType(str, Enum):
    CODE = "CODE"
    DOCUMENT = "DOCUMENT"
    SPREADSHEET = "SPREADSHEET"
    PRESENTATION = "PRESENTATION"
    IMAGE = "IMAGE"
    AUDIO = "AUDIO"                 # M26: media temporal — .mp3/.wav/.m4a...
    VIDEO = "VIDEO"                 # M26: media temporal com imagem
    DATASET = "DATASET"
    REPORT = "REPORT"
    WEBSITE = "WEBSITE"
    APPLICATION = "APPLICATION"
    LOG = "LOG"
    OTHER = "OTHER"


class ArtifactStatus(str, Enum):
    CREATED = "CREATED"
    VALIDATED = "VALIDATED"
    FINAL = "FINAL"
    FAILED = "FAILED"
    DELETED = "DELETED"


_EXT_TYPE = {
    ".py": ArtifactType.CODE, ".js": ArtifactType.CODE, ".ts": ArtifactType.CODE,
    ".sh": ArtifactType.CODE, ".rs": ArtifactType.CODE, ".go": ArtifactType.CODE,
    ".c": ArtifactType.CODE, ".cpp": ArtifactType.CODE, ".java": ArtifactType.CODE,
    ".json": ArtifactType.DATASET, ".csv": ArtifactType.DATASET, ".parquet": ArtifactType.DATASET,
    ".md": ArtifactType.DOCUMENT, ".txt": ArtifactType.DOCUMENT, ".rst": ArtifactType.DOCUMENT,
    ".docx": ArtifactType.DOCUMENT, ".pdf": ArtifactType.REPORT, ".odt": ArtifactType.DOCUMENT,
    ".xlsx": ArtifactType.SPREADSHEET, ".ods": ArtifactType.SPREADSHEET,
    ".pptx": ArtifactType.PRESENTATION, ".odp": ArtifactType.PRESENTATION,
    ".png": ArtifactType.IMAGE, ".jpg": ArtifactType.IMAGE, ".jpeg": ArtifactType.IMAGE,
    ".gif": ArtifactType.IMAGE, ".svg": ArtifactType.IMAGE, ".webp": ArtifactType.IMAGE,
    ".html": ArtifactType.WEBSITE, ".htm": ArtifactType.WEBSITE,
    ".log": ArtifactType.LOG,
    # M26: até aqui um .mp4 e um .mp3 eram OTHER, indistinguíveis de um binário
    # qualquer. Sem tipo, não há modalidade; sem modalidade, o planeador não
    # sabe que precisa de extracção temporal.
    ".mp3": ArtifactType.AUDIO, ".wav": ArtifactType.AUDIO, ".flac": ArtifactType.AUDIO,
    ".m4a": ArtifactType.AUDIO, ".ogg": ArtifactType.AUDIO, ".opus": ArtifactType.AUDIO,
    ".aac": ArtifactType.AUDIO,
    ".mp4": ArtifactType.VIDEO, ".mkv": ArtifactType.VIDEO, ".mov": ArtifactType.VIDEO,
    ".avi": ArtifactType.VIDEO, ".webm": ArtifactType.VIDEO,
}


def classify_artifact(name: str) -> ArtifactType:
    return _EXT_TYPE.get(Path(name).suffix.lower(), ArtifactType.OTHER)


def new_artifact_id() -> str:
    # ordenável por criação (prefixo temporal ms) + aleatório anticolisão. Não é a identidade humana.
    return f"art_{int(time.time() * 1000):011x}{secrets.token_hex(3)}"


def _logical_id(project_id: str, base_name: str) -> str:
    return "lg_" + hashlib.sha256(f"{project_id}::{base_name}".encode()).hexdigest()[:12]


@dataclass
class Artifact:
    id: str
    task_id: str
    project_id: str
    type: str                       # ArtifactType value
    name: str                       # nome humano (não é a identidade)
    rel_path: str                   # caminho RELATIVO à raiz de artefactos do workspace
    mime_type: str = ""
    size: int = 0
    sha256: str = ""
    logical_id: str = ""            # agrupa versões do mesmo artefacto lógico
    version: int = 1
    status: str = ArtifactStatus.CREATED.value
    source: str = ""                # origem (ex.: task, tool, path original)
    derived_from: str = ""          # M26: id do artefacto de onde este foi extraído
                                    # (frame<-vídeo, áudio<-vídeo). Sem isto, a cadeia
                                    # de derivação quebra na fronteira do artefacto e
                                    # dois derivados do mesmo original passariam por
                                    # fontes independentes.
    derivation: str = ""            # M26: como (ex.: "frame:12@161.50s", "audio-extract")
    validation: Optional[dict] = None
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict:
        return asdict(self)


class ArtifactStore:
    """Índice de artefactos por projeto (JSON atómico). Os bytes vivem em ficheiros
    dentro de `artifacts_root`; o índice guarda só referência + hash."""

    def __init__(self, project_id: str, artifacts_root: Path, index_path: Path):
        self.project_id = project_id
        self.root = Path(artifacts_root)
        self.index_path = Path(index_path)
        self.root.mkdir(parents=True, exist_ok=True)
        self.index_path.parent.mkdir(parents=True, exist_ok=True)

    # -- índice ------------------------------------------------------------
    def _load(self) -> dict:
        if self.index_path.is_file():
            try:
                import json
                return json.loads(self.index_path.read_text())
            except (ValueError, OSError):
                return {"artifacts": {}}
        return {"artifacts": {}}

    def _save(self, data: dict) -> None:
        import json
        import os
        tmp = self.index_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1))
        os.replace(tmp, self.index_path)

    def _confine(self, rel_path: str) -> Path:
        """Resolve um rel_path DENTRO da raiz de artefactos. Rejeita fuga (../, symlink,
        absoluto) — mesma garantia da camada de tools/MCP, não uma sandbox paralela."""
        base = self.root.resolve()
        p = (base / rel_path).resolve()
        if base != p and base not in p.parents:
            raise ValueError(f"artefacto aponta para fora do workspace: {rel_path}")
        return p

    # -- criação (copia o ficheiro produzido para o workspace canónico) ----
    def register_file(self, src: Path, *, task_id: str, name: Optional[str] = None,
                      type: Optional[str] = None, source: str = "task",
                      status: str = ArtifactStatus.CREATED.value,
                      derived_from: str = "", derivation: str = "") -> Artifact:
        src = Path(src)
        if not src.is_file():
            raise ValueError(f"não é ficheiro: {src}")
        raw = src.read_bytes()
        name = name or src.name
        # nome legível não é confiável: sanear para não escapar do workspace nem vazar segredos
        safe_name = Path(name).name or "artifact"
        if looks_secret(safe_name):
            safe_name = "artifact" + src.suffix
        art_id = new_artifact_id()
        rel = f"{art_id}/{safe_name}"
        dest = self._confine(rel)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(raw)
        base_name = safe_name
        logical = _logical_id(self.project_id, base_name)
        data = self._load()
        version = 1 + max([a["version"] for a in data["artifacts"].values()
                           if a.get("logical_id") == logical] or [0])
        art = Artifact(
            id=art_id, task_id=task_id, project_id=self.project_id,
            type=(type or classify_artifact(safe_name).value), name=safe_name, rel_path=rel,
            mime_type=mimetypes.guess_type(safe_name)[0] or "application/octet-stream",
            size=len(raw), sha256=hashlib.sha256(raw).hexdigest(),
            logical_id=logical, version=version, status=status, source=source,
            derived_from=derived_from, derivation=derivation)
        data["artifacts"][art_id] = art.to_dict()
        self._save(data)
        return art

    # -- leitura -----------------------------------------------------------
    def get(self, artifact_id: str) -> Optional[Artifact]:
        d = self._load()["artifacts"].get(artifact_id)
        if not d:
            return None
        art = Artifact(**d)
        if art.project_id != self.project_id:          # isolamento: nunca servir doutro projeto
            return None
        return art

    def find_by_origin(self, source: str, sha256: str) -> Optional[Artifact]:
        """M26.1: o artefacto que já representa ESTE ficheiro de origem, se
        existir e se o conteúdo não tiver mudado.

        Único consumidor: a ponte multimodal, que vê o mesmo ficheiro em vários
        passos (probe, depois frames, depois OCR de cada frame). Sem isto, cada
        passagem copiava outra vez os bytes e dava uma identidade nova ao mesmo
        material — e duas identidades para o mesmo material é como nasce
        corroboração falsa.

        A identidade é (CAMINHO DE ORIGEM, conteúdo), não o conteúdo sozinho.
        Três frames de um vídeo estático têm bytes idênticos e são pontos
        DIFERENTES do mesmo vídeo: colapsá-los pelo hash atribuiria a leitura do
        frame 2 ao instante do frame 1, que é proveniência falsa. Conteúdo
        diferente no mesmo caminho não casa, e o registo segue para uma versão
        nova — que é o comportamento de versionamento de sempre."""
        if not source or not sha256:
            return None
        for d in self._load()["artifacts"].values():
            if (d.get("source") == source and d.get("sha256") == sha256
                    and d.get("project_id") == self.project_id
                    and d.get("status") != ArtifactStatus.DELETED.value):
                return Artifact(**d)
        return None

    def path_of(self, artifact_id: str) -> Optional[Path]:
        art = self.get(artifact_id)
        if not art:
            return None
        return self._confine(art.rel_path)             # sempre reconfinado ao ler

    def list(self, *, include_deleted: bool = False) -> list[Artifact]:
        arts = [Artifact(**d) for d in self._load()["artifacts"].values()
                if d.get("project_id") == self.project_id]
        if not include_deleted:
            arts = [a for a in arts if a.status != ArtifactStatus.DELETED.value]
        return sorted(arts, key=lambda a: a.created_at, reverse=True)

    def by_task(self, task_id: str) -> list[Artifact]:
        return [a for a in self.list(include_deleted=True) if a.task_id == task_id]

    def versions(self, logical_id: str) -> list[Artifact]:
        return sorted([a for a in self.list(include_deleted=True) if a.logical_id == logical_id],
                      key=lambda a: a.version)

    # -- transições --------------------------------------------------------
    def set_status(self, artifact_id: str, status: str, validation: Optional[dict] = None) -> bool:
        data = self._load()
        d = data["artifacts"].get(artifact_id)
        if not d or d.get("project_id") != self.project_id:
            return False
        d["status"] = status
        d["updated_at"] = time.time()
        if validation is not None:
            d["validation"] = validation
        self._save(data)
        return True

    def remove(self, artifact_id: str, *, unlink: bool = True) -> bool:
        data = self._load()
        d = data["artifacts"].get(artifact_id)
        if not d or d.get("project_id") != self.project_id:
            return False
        if unlink:
            try:
                self._confine(d["rel_path"]).unlink(missing_ok=True)
            except (ValueError, OSError):
                pass
        d["status"] = ArtifactStatus.DELETED.value
        d["updated_at"] = time.time()
        self._save(data)
        return True


# ---------------------------------------------------------------------------
# Validação de artefactos (abstração extensível; liga ao sistema de validação)
# ---------------------------------------------------------------------------
def validate_artifact(art: Artifact, path: Path) -> dict:
    """Valida estruturalmente um artefacto. Extensível por tipo; nesta fase:
    verificação básica (existe, não-vazio, hash coincide) + hook de código.
    Devolve {ok, verdict, checks}."""
    checks = []
    exists = path.is_file()
    checks.append({"check": "ficheiro existe", "ok": exists})
    nonempty = exists and path.stat().st_size > 0
    checks.append({"check": "não-vazio", "ok": nonempty})
    if exists:
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        checks.append({"check": "integridade (sha256)", "ok": digest == art.sha256})
    # hook extensível: código Python compila (via compile() builtin — não escreve .pyc)
    if art.type == ArtifactType.CODE.value and path.suffix == ".py" and exists:
        try:
            compile(path.read_text(errors="replace"), str(path), "exec")
            checks.append({"check": "py_compile", "ok": True})
        except (SyntaxError, MemoryError, RecursionError) as e:
            # fonte demasiado aninhada rebenta o parser com MemoryError/RecursionError
            # (~10 KB bastam): é um artefacto inválido, não uma falha do finalizador
            checks.append({"check": "py_compile", "ok": False, "detail": str(e)[:200]})
    ok = all(c["ok"] for c in checks)
    return {"ok": ok, "verdict": "PASS" if ok else "FAIL", "checks": checks}
