"""MODEL CATALOG 2.0 (missão §21/§38): matriz factual de modelos para o broker.

Fonte única: model_catalog.json (versionado, editável, auditável). O broker lê
daqui os modelos por capability quando o ficheiro existe; AgentConfig/ENV
continuam a ter precedência (override explícito do utilizador — não quebra o
contrato actual).

Status (§38): PRIMARY | SECONDARY | SPECIALIST | EXPERIMENTAL | RETIRED
Entradas EXPERIMENTAL nunca são servidas por model_for() sem AI_CATALOG_ALLOW_EXPERIMENTAL=1.

Cada entrada: {id, version, quantization, node, capabilities[], latency, quality,
memory_gb, tools, status, source} — source documenta PROVA (benchmark local com
data/comando) ou PROSPECT (pesquisa; precisa benchmark antes de PRIMARY).
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Optional

DEFAULT_CATALOG_PATH = Path(__file__).resolve().parent.parent / "MODEL-CATALOG.json"
VALID_STATUS = ("PRIMARY", "SECONDARY", "SPECIALIST", "EXPERIMENTAL", "RETIRED")
REQUIRED_FIELDS = ("id", "version", "quantization", "node", "capabilities",
                   "latency", "quality", "memory_gb", "status", "source")
# kind de conteúdo -> capability real do catálogo. Não existe "CONTENT" nu:
# cada kind é um backend diferente (faster-whisper/ComfyUI/kokoro), nunca um
# modelo de chat único (ao contrário de general/security).
CONTENT_KINDS = {"stt": "CONTENT-STT", "image": "CONTENT-IMAGE",
                 "video": "CONTENT-VIDEO", "tts": "CONTENT-TTS", "3d": "CONTENT-3D"}


class ModelCatalog:
    def __init__(self, path: Optional[Path] = None):
        self.path = Path(path or os.environ.get("AI_MODEL_CATALOG", DEFAULT_CATALOG_PATH))
        self._data: dict = {}
        self.load()

    def load(self) -> dict:
        """Carrega e valida o catálogo. Catálogo ausente/corrupto -> vazio
        (broker cai nos defaults do AgentConfig — degrada, não falha)."""
        self._data = {"version": 0, "updated": "", "models": []}
        if not self.path.is_file():
            return self._data
        try:
            d = json.loads(self.path.read_text())
        except (json.JSONDecodeError, OSError):
            return self._data
        models = d.get("models", [])
        clean = []
        for m in models:
            if not isinstance(m, dict) or any(f not in m for f in REQUIRED_FIELDS):
                continue
            if m.get("status") not in VALID_STATUS:
                continue
            clean.append(m)
        self._data = {"version": d.get("version", 0), "updated": d.get("updated", ""),
                      "models": clean}
        return self._data

    @property
    def models(self) -> list[dict]:
        return self._data["models"]

    def for_capability(self, capability: str, *, allow_experimental: bool = False) -> Optional[dict]:
        """Melhor modelo PARA uma capability: PRIMARY primeiro, depois SECONDARY/
        SPECIALIST. EXPERIMENTAL só com flag (nunca por acidente)."""
        cap = capability.upper()
        allow_exp = allow_experimental or os.environ.get("AI_CATALOG_ALLOW_EXPERIMENTAL") == "1"
        for want in ("PRIMARY", "SECONDARY", "SPECIALIST"):
            for m in self.models:
                if (m["status"] == want and cap in [c.upper() for c in m["capabilities"]]):
                    return m
        if allow_exp:
            for m in self.models:
                if m["status"] == "EXPERIMENTAL" and cap in [c.upper() for c in m["capabilities"]]:
                    return m
        return None

    def model_name_for(self, capability: str) -> Optional[str]:
        """Nome servível no endpoint (ex.: 'qwen3.6:35b-a3b'); vazio se não houver
        PRIMARY/SECONDARY provado para a capability."""
        m = self.for_capability(capability)
        return m["id"] if m else None

    def model_name_for_content(self, kind: str) -> Optional[str]:
        """Resolve um kind de conteúdo (stt/image/video/tts/3d) para o modelo
        PRIMARY/SECONDARY do catálogo, ou None se só houver EXPERIMENTAL (sem
        backend real hoje). Não existe capability 'CONTENT' genérica: cada kind
        usa um backend próprio (faster-whisper != ComfyUI != kokoro), por isso
        um kind desconhecido é erro explícito — nunca fallback silencioso."""
        cap = CONTENT_KINDS.get(kind.lower())
        if not cap:
            raise ValueError(f"kind de conteúdo desconhecido: {kind!r} "
                              f"(esperado: {sorted(CONTENT_KINDS)})")
        return self.model_name_for(cap)

    def to_matrix(self) -> list[dict]:
        """Matriz factual (§21): CAPABILITY MODEL NODE QUANT LATENCY MEMORY QUALITY
        RECOMMENDED USE."""
        rows = []
        for m in self.models:
            rows.append({"capability": "/".join(m["capabilities"]), "model": m["id"],
                         "node": m["node"], "quant": m["quantization"],
                         "latency": m["latency"], "memory_gb": m["memory_gb"],
                         "quality": m["quality"], "use": m.get("use", ""),
                         "status": m["status"], "source": m["source"]})
        return rows


_SLOT_CAP = {"general": "GENERAL", "security": "SECURITY"}
_SLOT_ENV_DEFAULT = {"general": "qwen3.6:35b-a3b", "security": "cy4k:latest"}


def model_overrides_from_catalog(config) -> dict[str, str]:
    """Modelos do catálogo que podem sobrepor os defaults do AgentConfig.
    ENV/Config explícitos têm SEMPRE precedência (o catálogo é default, não ordem).

    Só general/security: são os únicos slots servidos por UM modelo de chat
    Ollama (broker.model_for). 'media'/CONTENT não entra aqui de propósito —
    cobre backends distintos por kind (STT/IMAGE/VIDEO/TTS/3D), resolvidos
    individualmente por ModelCatalog.model_name_for_content()."""
    cat = ModelCatalog()
    if not cat.models:
        return {}
    overrides = {}
    for slot, cap in _SLOT_CAP.items():
        env_name = f"AI_MODEL_{slot.upper()}"
        env_set = os.environ.get(env_name) is not None
        config_set = getattr(config, f"model_{slot}", "") != _SLOT_ENV_DEFAULT[slot]
        if env_set or config_set:
            continue                      # utilizador mandou — catálogo não passa a frente
        name = cat.model_name_for(cap)
        if name:
            overrides[slot] = name
    return overrides


def resolve_models(config) -> tuple[str, str]:
    """(general, security) finais para o broker.decide(): overrides do catálogo
    aplicados sobre os defaults do AgentConfig quando o utilizador não forçou
    nada. Ponto único de fio routing/config -> catalog -> broker (chamar isto
    ANTES de broker.decide(), nos dois call sites: cli.py e runtime.py) — o
    broker fica puro/offline (0 I/O), o catalog fica a única fonte de modelos."""
    overrides = model_overrides_from_catalog(config)
    return (overrides.get("general", config.model_general),
            overrides.get("security", config.model_security))
