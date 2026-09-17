"""Broker de decisão do orquestrador (fonte ÚNICA de política de execução).

Um só módulo decide, a partir da Route do routing.py:
  mode      -> FAST | DEEP (orçamento de validação/self-review; utilizador força
               com `ai --fast` / `ai --deep`)
  model     -> modelo por capability (planner/executor usam o modelo da rota)
  placement -> LOCAL | REMOTE_CANDIDATE | PARALLEL_CANDIDATE (laptop vs UM790)
  agents    -> número MÍNIMO de agentes (1 por omissão; 2 só em DEEP composto)

Regras (medidas, não estéticas):
  - SIMPLE -> 1 agente, FAST: uma pergunta simples nunca vira task de 20 passos.
  - SECURITY usa cy4k (Q4_K, 100% GPU, 61 tok/s): benchmark 2026-09-17 desta
    máquina — cy4k 2.3s vs qwen3.6 3.9s em Q&A de segurança, JSON estruturado
    válido em ambos; qwen3.6 mantém planning/coding geral (plano 4.1s vs 10.9s).
  - REMOTE/UM790 é CANDIDATO para heavy/batch/indexing/research histórico —
    nunca por defeito numa mensagem interactiva; o runtime/doctor decide quando
    o túnel está saudável (degradação local provada nos testes existentes).
  - PARALLEL_CANDIDATE só em DEEP com >=3 capabilities (síntese no self-review).

Determinístico e offline (sem LLM router): decisão ~0ms, auditável por teste.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .routing import Route

# domínios que, em DEEP, justificam contexto maior e self-review reforçado
_HEAVY = {"SECURITY", "OSINT", "RESEARCH", "DATA", "DOCUMENTS"}
# placement: pesquisa/indexação pesada -> candidato remote; resto -> local-first.
# DATA/analysis local NÃO é candidate por defeito (CSV/Parquet no laptop é rápido;
# remote só quando o dataset é grande e o utilizador o indica).
_REMOTE_PREF = {"OSINT", "RESEARCH"}


@dataclass
class Plan:
    mode: str                    # FAST | DEEP
    model: str                   # modelo do planner/executor para esta rota
    placement: str               # LOCAL | REMOTE_CANDIDATE | PARALLEL_CANDIDATE
    agents: int                  # 1 = especialista único (o mínimo possível)
    capabilities: list[str] = field(default_factory=list)
    reason: str = ""

    def to_dict(self) -> dict:
        return {"mode": self.mode, "model": self.model, "placement": self.placement,
                "agents": self.agents, "capabilities": self.capabilities,
                "reason": self.reason}


def model_for(intent: str, *, general: str, security: str) -> str:
    """Modelo por capability. (vision já é escolhido na camada LLM por task=.)"""
    if intent == "SECURITY":
        return security
    return general


def _count_action_verbs(text: str) -> int:
    """Nº de verbos de acção DISTINTOS no pedido. >=2 => tarefa multi-passo
    (mesmo mono-capability): merece DEEP (mais validação/self-review)."""
    from .routing import _ACTION
    return len({m.group(0).lower() for m in _ACTION.finditer(text or "")})


def decide(route: Route, *, general: str, security: str,
           force_mode: str = "", surface: str = "ai", text: str = "") -> Plan:
    """Decide a execução. `force_mode` = 'fast' | 'deep' (flag do utilizador)."""
    intent = route.intent
    caps = route.capabilities or ["GENERAL"]
    model = model_for(intent, general=general, security=security)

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
    if mode == "DEEP" and len(caps) >= 3:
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
                capabilities=caps, reason=reason)
