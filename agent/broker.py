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

RESOURCE-AWARE PLACEMENT (missão M21): `decide()` continua PURA/0-I/O —
NUNCA lê recursos. `resource_aware_placement()` é uma segunda função pura,
separada, que recebe um `Plan` já decidido MAIS um WorldSnapshot já
observado pelo chamador (runtime.py faz o I/O via agent/world.py::
snapshot(), o mesmo cache/TTL de sempre) e decide se o MODELO escolhido cabe
no headroom actual — nunca decide capability, nunca troca de placement por
si (LOCAL continua a única máquina de execução real nesta missão: decisão
explícita do utilizador de não ligar `experiments/media-worker-um790/` a
`agent/` core — ver docs/LUNA-RESOURCE-AWARE-DISTRIBUTED.md, LIMITATIONS).
Falta de memória conhecida é HARD CONSTRAINT (nunca ultrapassada); dentro
disso, trocar para um modelo mais leve da MESMA capability é SOFT
PREFERENCE — nunca aplicada quando o modelo foi pinado explicitamente pelo
operador (`model_explicit=True`, ver `agent/catalog.py::
model_overrides_from_catalog()`)."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Optional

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


# ---------------------------------------------------------------------------
# RESOURCE-AWARE PLACEMENT (missão M21) — ver docstring do módulo. Nunca
# chamado por decide() nem de dentro dele; sempre uma segunda chamada
# explícita do runtime, DEPOIS de decide() e DEPOIS de observar o World
# Model (I/O sempre no chamador, nunca aqui).
# ---------------------------------------------------------------------------
_STATUS_TIERS = ("PRIMARY", "SECONDARY", "SPECIALIST")


@dataclass
class PlacementDecision:
    model: str                    # modelo final (pode ter sido rebaixado por falta de headroom)
    requirement_class: str        # LOW | MODERATE | HIGH (agent/resources.py::REQUIREMENT_CLASS)
    fits: Optional[bool]          # None = UNKNOWN (sem leitura de recursos ou modelo fora do catálogo)
    hard_blocked: bool            # True = falta memória conhecida e nenhum alternativo da mesma capability cabe
    downgraded: bool              # True = modelo trocado por um mais leve da MESMA capability (soft preference)
    reason: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def requirement_class_for(plan: Plan) -> str:
    """Categoria GROSSEIRA de recurso da TASK (brief M21: nunca inventar um
    nº exacto de GB por task) — a partir só de campos que o Plan já tem,
    nunca uma segunda estimativa de complexidade. MEDIA e PARALLEL_CANDIDATE
    (>=3 capabilities compostas em DEEP) são as únicas formas conhecidas de
    carga pesada nesta plataforma; DEEP simples é moderado; FAST é leve."""
    if plan.exec_class == "MEDIA" or plan.placement == "PARALLEL_CANDIDATE":
        return "HIGH"
    if plan.mode == "DEEP":
        return "MODERATE"
    return "LOW"


def _lighter_alternative(models: list[dict], capability: str, *, exclude_id: str,
                         max_memory_gb: float) -> Optional[dict]:
    """Réplica LOCAL da ordem PRIMARY->SECONDARY->SPECIALIST de
    ModelCatalog.for_capability() (que devolve só o MELHOR, nunca uma
    lista) — precisamos de iterar candidatos até encontrar um que caiba,
    nunca o primeiro cego. EXPERIMENTAL fica de fora por omissão, mesma
    postura conservadora do catálogo ('nunca por acidente')."""
    cap = capability.upper()
    for tier in _STATUS_TIERS:
        for m in models:
            if m["id"] == exclude_id or m["status"] != tier:
                continue
            if cap not in [c.upper() for c in m["capabilities"]]:
                continue
            mem = m.get("memory_gb")
            if mem is not None and mem <= max_memory_gb:
                return m
    return None


def resource_aware_placement(plan: Plan, snap, *, catalog=None, config=None,
                             model_explicit: bool = False) -> PlacementDecision:
    """Extensão PURA sobre um Plan já decidido — recebe o WorldSnapshot já
    observado pelo chamador (nunca observa de novo aqui: um único ponto de
    leitura por decisão, o mesmo TTL de agent/world.py::snapshot()).

    HARD CONSTRAINT: memória mínima conhecida insuficiente para o modelo
    escolhido. Só troca entre modelos da MESMA capability (plan.capabilities)
    — nunca muda de capability, nunca escolhe outro placement, nunca usa
    headroom como razão para ignorar uma capability em falta (o inverso
    disso nunca acontece aqui: esta função não decide capability).

    model_explicit=True (operador pinou o modelo via --model/ENV, ver
    agent/catalog.py::model_overrides_from_catalog()): NUNCA troca
    silenciosamente — hard_blocked=True com o modelo original intacto; o
    chamador decide (falhar claramente ou avançar com aviso), nunca move
    trabalho para um modelo diferente do que o operador pediu.

    Sem leitura fiável de recursos (snapshot sem MachineState.resources,
    resources.available=False, ou modelo fora do catálogo): fits=None
    (UNKNOWN) — decisão original do broker mantida intacta, NUNCA tratado
    como "cabe" nem "não cabe" (nunca inventar escassez nem abundância)."""
    from .catalog import ModelCatalog
    req_class = requirement_class_for(plan)
    reserve_gb = float(getattr(config, "resource_headroom_reserve_gb", 4.0)) if config is not None else 4.0

    laptop = snap.machines.get("LAPTOP") if hasattr(snap, "machines") else None
    resources = getattr(laptop, "resources", None) if laptop is not None else None
    available_gb = getattr(resources, "memory_available_gb", None) if resources is not None else None

    cat = catalog or ModelCatalog()
    entry = next((m for m in cat.models if m["id"] == plan.model), None)
    needed_gb = entry.get("memory_gb") if entry else None

    if available_gb is None or needed_gb is None:
        return PlacementDecision(
            model=plan.model, requirement_class=req_class, fits=None,
            hard_blocked=False, downgraded=False,
            reason="sem leitura fiável de recursos ou modelo fora do catálogo — UNKNOWN, decisão original mantida")

    fits = (available_gb - reserve_gb) >= needed_gb
    if fits:
        return PlacementDecision(
            model=plan.model, requirement_class=req_class, fits=True,
            hard_blocked=False, downgraded=False,
            reason=f"headroom suficiente ({available_gb:.1f}GB - {reserve_gb:.1f}GB reserva >= {needed_gb}GB)")

    if model_explicit:
        return PlacementDecision(
            model=plan.model, requirement_class=req_class, fits=False,
            hard_blocked=True, downgraded=False,
            reason=f"modelo pinado explicitamente ({plan.model}) não cabe no headroom actual — nunca trocado silenciosamente")

    max_gb = available_gb - reserve_gb
    for cap in plan.capabilities:
        alt = _lighter_alternative(cat.models, cap, exclude_id=plan.model, max_memory_gb=max_gb)
        if alt is not None:
            return PlacementDecision(
                model=alt["id"], requirement_class=req_class, fits=True,
                hard_blocked=False, downgraded=True,
                reason=(f"{plan.model} não cabia ({needed_gb}GB > headroom disponível) — "
                       f"rebaixado para {alt['id']} ({alt['memory_gb']}GB) na mesma capability {cap}"))

    return PlacementDecision(
        model=plan.model, requirement_class=req_class, fits=False,
        hard_blocked=True, downgraded=False,
        reason=f"{plan.model} não cabe no headroom actual ({needed_gb}GB necessários) e nenhum alternativo da mesma capability cabe")


def remote_effective_placement(plan: Plan, gate_approved: bool) -> str:
    """Decisão final de placement quando o Broker sugeriu REMOTE_CANDIDATE
    (missão M22): só promove a REMOTE se o Remote Worker Gate (agent/
    remote_worker.py::remote_worker_gate(), avaliado pelo chamador — I/O
    sempre fora deste módulo puro) aprovou explicitamente. Caso contrário
    fica LOCAL — nunca falha a task só por o candidato remoto não estar
    disponível (mesma postura de degradação controlada do resto da
    plataforma). Não cria RemoteBroker: é só mais uma função pura aqui,
    consumindo um resultado já calculado."""
    if plan.placement != "REMOTE_CANDIDATE":
        return plan.placement
    return "REMOTE" if gate_approved else "LOCAL"


def migration_gate(task, *, destination: str = "") -> dict:
    """Portão de segurança para migração de placement (brief M21). Decisão
    explícita do utilizador nesta missão: não existe uma segunda infra de
    execução ligada a `agent/` core (`experiments/media-worker-um790/` fica
    prototype isolado — ver docs/LUNA-RESOURCE-AWARE-DISTRIBUTED.md,
    LIMITATIONS). Por isso esta função NUNCA aprova migração real hoje —
    devolve sempre approved=False — mas a lógica de segurança real (M18:
    nunca reexecutar um efeito PREPARED-mas-não-COMMITTED noutro lado) já
    corre e é testada, para que a FORMA da decisão já exista quando/se uma
    segunda infra for ligada numa missão futura, sem fingir uma capacidade
    que não existe agora."""
    for step in getattr(task, "steps", None) or []:
        txn = getattr(step, "transaction", None) or {}
        if txn.get("prepared") and txn.get("committed") is None:
            return {"approved": False, "destination": destination,
                   "reason": f"passo {step.n}: transacção PREPARED sem COMMIT — estado ambíguo, "
                             f"nunca replay directo noutro placement (M18)"}
    return {"approved": False, "destination": destination, "reason": "no_live_second_placement"}
