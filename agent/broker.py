"""Broker de decisão do orquestrador (fonte ÚNICA de política de execução).

Um só módulo decide, a partir da Route do routing.py:
  mode      -> FAST | DEEP (orçamento de validação/self-review; utilizador força
               com `ai --fast` / `ai --deep`)
  model     -> modelo por capability (planner/executor usam o modelo da rota)
  placement -> LOCAL | REMOTE_CANDIDATE | PARALLEL_CANDIDATE (laptop vs UM790)
  agents    -> número MÍNIMO de agentes (1 por omissão; 2 só em DEEP composto)
  exec_class-> INTERACTIVE | BATCH | MEDIA (missão §22)

Regras (medidas, não estéticas):
  - SIMPLE -> 1 agente, FAST: uma pergunta simples nunca vira task de 20 passos.
  - SECURITY usa cy4k (Q4_K, 100% GPU, 61 tok/s): benchmark 2026-09-17 desta
    máquina — cy4k 2.3s vs qwen3.6 3.9s em Q&A de segurança, JSON estruturado
    válido em ambos; qwen3.6 mantém planning/coding geral (plano 4.1s vs 10.9s).
  - REMOTE/UM790 é CANDIDATO para heavy/batch/indexing/research histórico e
    MEDIA (image/video generation) — nunca por defeito numa mensagem interactiva;
    o runtime/doctor decide quando o túnel está saudável (degradação local
    provada nos testes existentes).
  - PARALLEL_CANDIDATE só em DEEP com >=3 capabilities (síntese no self-review).

exec_class (NOVO, missão §22/§23):
  INTERACTIVE  chat/coding/data/docs/ops — latência importa, corre inline.
  BATCH        research/osint DEEP pesado — pode correr em background sem
               bloquear o chat.
  MEDIA        geração imagem/vídeo/áudio — job de longa duração POR DEFINIÇÃO:
               devolve job_id + status + progress + artifact e o chat continua
               utilizável (fila local de jobs, agent/jobs.py).

Determinístico e offline (sem LLM router): decisão ~0ms, auditável por teste.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .routing import Route

# domínios que, em DEEP, justificam contexto maior e self-review reforçado
_HEAVY = {"SECURITY", "OSINT", "RESEARCH", "DATA", "DOCS", "CONTENT"}
# placement: pesquisa/indexação pesada e media generation -> candidato remote;
# resto -> local-first. DATA/analysis local NÃO é candidate por defeito (CSV/
# Parquet no laptop é rápido; remote só quando o dataset é grande e indicado).
_REMOTE_PREF = {"OSINT", "RESEARCH"}

# exec_class por capability (missão §22): media gera jobs longos; pesquisa
# profunda pode ir a batch; tudo o resto é interactivo.
_MEDIA_CAPS = {"CONTENT"}
_BATCH_CAPS = {"OSINT", "RESEARCH"}


@dataclass
class Plan:
    mode: str                    # FAST | DEEP
    model: str                   # modelo do planner/executor para esta rota
    placement: str               # LOCAL | REMOTE_CANDIDATE | PARALLEL_CANDIDATE
    agents: int                  # 1 = especialista único (o mínimo possível)
    capabilities: list[str] = field(default_factory=list)
    reason: str = ""
    exec_class: str = "INTERACTIVE"   # INTERACTIVE | BATCH | MEDIA

    def to_dict(self) -> dict:
        return {"mode": self.mode, "model": self.model, "placement": self.placement,
                "agents": self.agents, "capabilities": self.capabilities,
                "reason": self.reason, "exec_class": self.exec_class}


def model_for(intent: str, *, general: str, security: str, media: str = "") -> str:
    """Modelo por capability. (vision já é escolhido na camada LLM por task=.)
    CONTENT usa o slot media quando configurado; sem slot, cai no geral."""
    if intent == "SECURITY":
        return security
    if intent == "CONTENT" and media:
        return media
    return general


def _count_action_verbs(text: str) -> int:
    """Nº de verbos de acção DISTINTOS no pedido. >=2 => tarefa multi-passo
    (mesmo mono-capability): merece DEEP (mais validação/self-review)."""
    from .routing import _ACTION
    return len({m.group(0).lower() for m in _ACTION.finditer(text or "")})


def exec_class_for(intent: str, mode: str, surface: str = "ai") -> str:
    """Classe de execução (missão §22). MEDIA domina BATCH: geração de vídeo é
    sempre job; superfícies hack/osint mantêm a validação reforçada interactiva."""
    if intent in _MEDIA_CAPS or surface in ("content", "media"):
        return "MEDIA"
    if surface in ("osint", "hack"):
        return "INTERACTIVE"          # evidência/segurança: pipeline reforçado inline
    if mode == "DEEP" and intent in _BATCH_CAPS:
        return "BATCH"
    return "INTERACTIVE"


def decide(route: Route, *, general: str, security: str,
           force_mode: str = "", surface: str = "ai", text: str = "",
           media: str = "") -> Plan:
    """Decide a execução. `force_mode` = 'fast' | 'deep' (flag do utilizador).
    `media` = slot AI_MODEL_MEDIA (opcional; vazio -> general)."""
    intent = route.intent
    caps = route.capabilities or ["GENERAL"]
    model = model_for(intent, general=general, security=security, media=media)

    # --- FAST vs DEEP ---------------------------------------------------------
    if force_mode == "fast":
        mode = "FAST"
    elif force_mode == "deep":
        mode = "DEEP"
    else:
        # DEEP: rota composta (>=2 caps), domínio pesado, ou tarefa multi-passo
        # (>=2 verbos de acção distintos) mesmo mono-capability
        mode = "DEEP" if (len(caps) >= 2 or intent in _HEAVY
                          or _count_action_verbs(text) >= 2) else "FAST"

    # --- placement ------------------------------------------------------------
    if intent in _MEDIA_CAPS or surface in ("content", "media"):
        # media: UM790 MEDIA WORKER é o alvo natural (missão §12/§13) — candidato,
        # nunca obrigatório; sem túnel degrada para LOCAL (geração fica mais lenta
        # ou indisponível, o chat não falha).
        placement = "REMOTE_CANDIDATE"
    elif mode == "DEEP" and len(caps) >= 3:
        placement = "PARALLEL_CANDIDATE"
    elif intent in _REMOTE_PREF and mode == "DEEP":
        placement = "REMOTE_CANDIDATE"
    else:
        placement = "LOCAL"

    # --- agentes: o MÍNIMO possível ---------------------------------------------
    if mode == "FAST" or len(caps) <= 1:
        agents = 1
    elif len(caps) == 2:
        # um especialista com encadeamento basta (o runtime já reúne contexto/tools
        # das capabilities da rota) — multi-agente só quando compõe >= 3
        agents = 1
    else:
        agents = 2                   # coordenador+execução; síntese no self-review

    reason = f"intent={intent} caps={len(caps)} surface={surface}"
    # superfícies hack/osint nunca correm em FAST silencioso: são domínios de
    # verificação/evidência — a validação extra vale a latência.
    if surface in ("hack", "osint") and mode == "FAST" and intent == "GENERAL":
        mode = "DEEP"
        reason += " -> DEEP (superfície de segurança/investigação)"

    return Plan(mode=mode, model=model, placement=placement, agents=agents,
                capabilities=caps, reason=reason,
                exec_class=exec_class_for(intent, mode, surface))
