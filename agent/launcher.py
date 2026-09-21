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

# Slots de MODELO DE TEXTO que AgentConfig lê do ambiente (config.py) — todos
# interpermutáveis (pedir a um deles o trabalho de outro é só usar um modelo
# mais/menos especializado para texto, nunca uma falha técnica). Uma selecção
# explícita define TODOS estes de uma vez para o MESMO id: "o modelo que eu
# escolhi" tem de ganhar em qualquer caminho de texto que a sessão use (chat
# one-shot `_chat()` com task="general", agent/task via
# `runtime._llm_task_for` com task="security"/"planning"). Isto corrige um bug
# real: só definir o slot dedicado (ex.: só AI_MODEL_SECURITY) deixava
# `_chat()` (que usa sempre task="general") a ignorar por completo um modelo
# SECURITY escolhido explicitamente sempre que o pedido caísse no fast-path de
# chat. Excluía AI_MODEL_MEDIA (backend de geração de media, fora do âmbito do
# chat/agent que este launcher selecciona) — essa variável deixou de existir
# na M23.2, mas o teste de regressão que a mantém fora das listas fica.
TEXT_MODEL_ENVS = ("AI_MODEL_GENERAL", "AI_MODEL_CODING", "AI_MODEL_PLANNER",
                   "AI_MODEL_SECURITY", "AI_MODEL_HEAVY")

# AI_MODEL_VISION fica FORA de TEXT_MODEL_ENVS de propósito: ao contrário dos
# slots de texto (todos interpermutáveis), este exige um modelo com suporte
# multimodal REAL (projector de imagem) para a tool `mediatools._image_describe`
# — um modelo SECURITY/CODING-only não "responde pior", falha mesmo a processar
# bytes de imagem. Por isso só entra no override quando o modelo escolhido tem
# mesmo a capability VISION (ver `override_env_for`); caso contrário mantém-se
# no valor por omissão/persistente, que continua a ser vision-capable.
SESSION_MODEL_ENVS = TEXT_MODEL_ENVS + ("AI_MODEL_VISION",)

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
    AUTO devolve {} (sem override, comportamento actual preservado: resolução
    normal via `resolve_models()`/broker). Uma escolha explícita devolve todos
    os TEXT_MODEL_ENVS apontados para o mesmo id — precedência total nesta
    sessão, em qualquer caminho de texto (chat, agent/task). Reaproveita o
    contrato já existente em catalog.py ("ENV explícito tem sempre precedência
    sobre o catálogo") — não introduz nenhum mecanismo de resolução novo.

    AI_MODEL_VISION só entra no override quando o modelo escolhido tem mesmo a
    capability VISION: sobrepô-lo com um modelo SECURITY/CODING-only partiria a
    tool `_image_describe` (que precisa de um projector de imagem real) em vez
    de só usar um modelo "menos ideal" — ao contrário dos slots de texto, aqui
    não há degradação graciosa, há falha técnica."""
    if item.is_auto:
        return {}
    overrides = {env: item.id for env in TEXT_MODEL_ENVS}
    if "VISION" in item.capabilities:
        overrides["AI_MODEL_VISION"] = item.id
    return overrides
