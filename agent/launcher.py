"""Lógica pura do launcher interactivo `ia` (missão Model Refresh 2026 — Fase 2).

Isto NÃO é um segundo broker nem um segundo router: é só apresentação e
selecção sobre o `ModelCatalog` já existente (`agent/catalog.py`). A resolução
real de modelo continua a acontecer em `resolve_models()`/`broker.decide()` —
este módulo só decide QUE VARIÁVEL DE AMBIENTE definir para a sessão, usando o
mesmo mecanismo de override que `AI_MODEL_GENERAL`/`AI_MODEL_SECURITY`/
`AI_MODEL_VISION` já suportam (ver `agent/config.py` e `agent/catalog.py`).

Nada aqui é persistido: `override_env_for()` devolve um dict, nunca escreve em
`os.environ` nem em ficheiro de configuração — quem o aplica (launcher_cli.py)
decide o âmbito (processo/sub-processo), nunca `set -Ux`/ficheiro.
"""
from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from typing import Optional

from .catalog import ModelCatalog

# capabilities do catálogo que representam "modelo com quem se pode conversar"
# (exclui CONTENT-*/RAG/MEMORY/DOCUMENTS-INDEX/SPEECH_TTS/TRANSCRIBE/AUDIO-SYNC/
# IMAGE-EDIT, que são backends de ferramentas, não modelos de sessão de chat).
CHAT_CAPABILITIES = ("GENERAL", "CODING", "SECURITY", "VISION", "DATA", "DOCS",
                     "OPS", "RESEARCH", "PLANNING")

# rótulo amigável por capability — presentacional, não é metadata do modelo.
CONTEXT_LABELS = {
    "GENERAL": "Geral / Conversa",
    "CODING": "Coding",
    "RESEARCH": "Research",
    "DOCS": "Documents",
    "VISION": "Vision",
    "DATA": "Data",
    "SECURITY": "Cybersecurity",
    "OPS": "OS / DevOps",
    "PLANNING": "Planning",
}

# capability -> variável de ambiente já lida por AgentConfig (config.py) para
# esse slot. Ordem de prioridade quando um modelo tem várias capabilities:
# SECURITY e VISION têm slot dedicado; tudo o resto cai no slot geral (que já
# é o fallback de model_coding/model_planner em config.py).
_SLOT_ENV_PRIORITY = (("SECURITY", "AI_MODEL_SECURITY"), ("VISION", "AI_MODEL_VISION"))
_DEFAULT_SLOT_ENV = "AI_MODEL_GENERAL"

AUTO_ID = "AUTO"

_QUANT_SUFFIX_RE = re.compile(r'[-_](Q\d[\w.]*|GGUF|BF16|FP16|F16|F32|UD|latest)$', re.IGNORECASE)
_LETTER_DIGIT_RE = re.compile(r'(?<=[A-Za-z])(?=\d)')


def pretty_name(model_id: str) -> str:
    """Nome de apresentação derivado do id real — nunca inventado, nunca uma
    tabela de nomes por modelo. Só limpa prefixos hf.co/org e sufixos de
    quantização/formato (padrão comum a qualquer repo GGUF, não específico de
    um modelo), e separa letras de dígitos coladas para legibilidade."""
    if not model_id:
        return model_id
    base = model_id.split("/")[-1].split(":")[0]
    while True:
        stripped = _QUANT_SUFFIX_RE.sub("", base)
        if stripped == base:
            break
        base = stripped
    base = _LETTER_DIGIT_RE.sub(" ", base)
    parts = [p for p in re.split(r"[-_\s]+", base) if p]
    parts = [p[0].upper() + p[1:] for p in parts]
    return " ".join(parts) or model_id


def slot_env_for(capabilities: list[str]) -> str:
    """Variável de ambiente do slot de sessão para as capabilities de um
    modelo (mesma tabela de slots que config.py já expõe — não cria slots
    novos)."""
    caps = set(capabilities)
    for cap, env in _SLOT_ENV_PRIORITY:
        if cap in caps:
            return env
    return _DEFAULT_SLOT_ENV


def installed_ids(runner=None) -> set[str]:
    """IDs instalados agora (via `ollama list`). Nunca faz pull. Falha
    silenciosa (set vazio) se o Ollama não responder — mesmo padrão de
    degradação usada em `agent/doctor.py`."""
    run = runner or (lambda: subprocess.run(
        ["ollama", "list"], capture_output=True, text=True, timeout=10))
    try:
        result = run()
    except Exception:
        return set()
    if result.returncode != 0:
        return set()
    lines = result.stdout.strip().splitlines()
    ids = set()
    for line in lines[1:]:  # primeira linha é o cabeçalho (NAME ID SIZE MODIFIED)
        parts = line.split()
        if not parts:
            continue
        name = parts[0]
        ids.add(name)
        # o catálogo nem sempre escreve a tag ":latest" explicitamente (ex.:
        # "cy4k:latest" escreve-a, entradas hf.co/... mais recentes não) —
        # aceitar as duas formas evita falsos "não instalado".
        if name.endswith(":latest"):
            ids.add(name[: -len(":latest")])
    return ids


@dataclass
class MenuItem:
    id: str
    display_name: str
    capabilities: list[str]
    status: str
    use: str
    memory_gb: int
    node: str
    latency: str
    installed: bool
    is_auto: bool = False

    @property
    def selectable(self) -> bool:
        return self.is_auto or (self.installed and self.status != "RETIRED")


def _auto_item() -> MenuItem:
    return MenuItem(id=AUTO_ID, display_name="AUTO", capabilities=[], status="AUTO",
                     use="Router automático — escolhe modelo, capacidade e placement por tarefa "
                         "(comportamento actual do `ai`, sem alterações)",
                     memory_gb=0, node="-", latency="-", installed=True, is_auto=True)


def build_items(catalog: ModelCatalog, *, context: Optional[str] = None,
                 installed: Optional[set[str]] = None) -> list[MenuItem]:
    """Gera os itens do menu a partir do catálogo — nada hardcoded. `context`
    filtra por uma capability do catálogo (ex.: "SECURITY"); `installed`
    permite injectar o resultado de `installed_ids()` (testável sem Ollama
    real). Devolve sempre AUTO em primeiro lugar."""
    if installed is None:
        installed = installed_ids()
    items = [_auto_item()]
    status_order = {"PRIMARY": 0, "SECONDARY": 1, "SPECIALIST": 2, "EXPERIMENTAL": 3, "RETIRED": 4}
    rows = []
    for m in catalog.models:
        caps = [c for c in m["capabilities"] if c in CHAT_CAPABILITIES]
        if not caps:
            continue
        if context and context not in caps:
            continue
        is_installed = m["id"] in installed
        rows.append(MenuItem(
            id=m["id"], display_name=pretty_name(m["id"]), capabilities=caps,
            status=m["status"], use=m.get("use", ""), memory_gb=m.get("memory_gb", 0),
            node=m.get("node", ""), latency=m.get("latency", ""), installed=is_installed,
        ))
    rows.sort(key=lambda it: (not it.installed, status_order.get(it.status, 9), it.display_name))
    items.extend(rows)
    return items


def available_contexts(catalog: ModelCatalog) -> list[tuple[str, str]]:
    """Lista (capability, rótulo) só para capabilities que existem mesmo no
    catálogo actual — dinâmico, não uma lista fixa de todas as CONTEXT_LABELS."""
    caps_present = set()
    for m in catalog.models:
        caps_present.update(c for c in m["capabilities"] if c in CHAT_CAPABILITIES)
    return [(cap, CONTEXT_LABELS.get(cap, cap)) for cap in CHAT_CAPABILITIES if cap in caps_present]


def find_item(catalog: ModelCatalog, model_id: str, *,
              installed: Optional[set[str]] = None) -> Optional[MenuItem]:
    """Localiza um item do menu por id exacto (usado por `--model`). Devolve
    None se o id não existir no catálogo."""
    for item in build_items(catalog, installed=installed):
        if item.id == model_id:
            return item
    return None


def override_env_for(item: MenuItem) -> dict[str, str]:
    """Override de sessão para este item — um dict puro, nunca aplicado aqui.
    AUTO devolve {} (sem override, comportamento actual preservado)."""
    if item.is_auto:
        return {}
    return {slot_env_for(item.capabilities): item.id}
