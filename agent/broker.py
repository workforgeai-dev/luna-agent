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
  MEDIA        trabalho de media de longa duração POR DEFINIÇÃO (transcodificar,
               transcrever, extrair frames de vídeo): devolve job_id + status +
               progress + artifact e o chat continua utilizável (fila local de
               jobs, agent/jobs.py). M23.2: já NÃO cobre geração — essa foi
               retirada (docs/LUNA-MEDIA-GENERATION-RETIREMENT.md); o que resta
               é percepção/conversão, e corre sempre LOCAL.

Determinístico e offline (sem LLM router): decisão ~0ms, auditável por teste.

RESOURCE-AWARE PLACEMENT (missão M21): `decide()` continua PURA/0-I/O —
NUNCA lê recursos. `resource_aware_placement()` é uma segunda função pura,
separada, que recebe um `Plan` já decidido MAIS um WorldSnapshot já
observado pelo chamador (runtime.py faz o I/O via agent/world.py::
snapshot(), o mesmo cache/TTL de sempre) e decide se o MODELO escolhido cabe
no headroom actual — nunca decide capability, nunca troca de placement por
si (LOCAL é a única máquina de execução real: a M23.2 retirou a geração de
media e com ela o único worker remoto que o core alguma vez despachou —
ver docs/LUNA-MEDIA-GENERATION-RETIREMENT.md).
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
# placement: pesquisa/indexação pesada -> candidato remote; resto -> local-first.
# DATA/analysis local NÃO é candidate por defeito (CSV/Parquet no laptop é
# rápido; remote só quando o dataset é grande e indicado). M23.2: CONTENT saiu
# desta preferência — era candidato remoto só por causa do MEDIA WORKER de
# geração, que já não existe.
_REMOTE_PREF = {"OSINT", "RESEARCH"}

# exec_class por capability (missão §22): trabalho de media é job longo;
# pesquisa profunda pode ir a batch; tudo o resto é interactivo.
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


def model_for(intent: str, *, general: str, security: str, coding: str = "") -> str:
    """Modelo por capability. (vision já é escolhido na camada LLM por task=.)
    M23.2: o slot `media` (AI_MODEL_MEDIA) desapareceu com a geração — era o
    endpoint do backend gerador e nenhum call site real o preenchia."""
    if intent == "SECURITY":
        return security
    if intent == "CODING" and coding:
        return coding
    return general


def _count_action_verbs(text: str) -> int:
    """Nº de verbos de acção DISTINTOS no pedido. >=2 => tarefa multi-passo
    (mesmo mono-capability): merece DEEP (mais validação/self-review)."""
    from .routing import _ACTION
    return len({m.group(0).lower() for m in _ACTION.finditer(text or "")})


def exec_class_for(intent: str, mode: str, surface: str = "ai") -> str:
    """Classe de execução (missão §22). MEDIA domina BATCH: transcodificar/
    transcrever um vídeo é sempre job de fundo; superfícies hack/osint mantêm a
    validação reforçada interactiva."""
    if intent in _MEDIA_CAPS or surface in ("content", "media"):
        return "MEDIA"
    if surface in ("osint", "hack"):
        return "INTERACTIVE"          # evidência/segurança: pipeline reforçado inline
    if mode == "DEEP" and intent in _BATCH_CAPS:
        return "BATCH"
    return "INTERACTIVE"


def decide(route: Route, *, general: str, security: str, coding: str = "",
           force_mode: str = "", surface: str = "ai", text: str = "") -> Plan:
    """Decide a execução. `force_mode` = 'fast' | 'deep' (flag do utilizador)."""
    intent = route.intent
    caps = route.capabilities or ["GENERAL"]
    model = model_for(intent, general=general, security=security, coding=coding)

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
    # M23.2: CONTENT/surface content já NÃO é REMOTE_CANDIDATE. O único motivo
    # para o ser era o MEDIA WORKER de geração (UM790), retirado; o trabalho de
    # media que resta (ffmpeg/faster-whisper/visão) é local por natureza.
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
                capabilities=caps, reason=reason,
                exec_class=exec_class_for(intent, mode, surface))


# ---------------------------------------------------------------------------
# RESOURCE-AWARE PLACEMENT (missão M21) — ver docstring do módulo. Nunca
# chamado por decide() nem de dentro dele; sempre uma segunda chamada
# explícita do runtime, DEPOIS de decide() e DEPOIS de observar o World
# Model (I/O sempre no chamador, nunca aqui).
# ---------------------------------------------------------------------------
_STATUS_TIERS = ("PRIMARY", "SECONDARY", "SPECIALIST")
# L4.2: versão da POLÍTICA de placement (muda quando os critérios mudam). A
# fingerprint por decisão junta a esta versão a configuração e os atributos
# estáticos do catálogo usados, para auditar "que regra escolheu isto".
PLACEMENT_POLICY_VERSION = "L4.2-1"
# dimensões do budget L4.1 que NÃO distinguem candidatos: o nº de passos,
# chamadas LLM, replans e tool executions não depende do modelo, e o custo em
# tokens por modelo não está medido (nunca inventado). Só elapsed_seconds tem
# um custo por candidato medido (cold_ttft_s no catálogo).
_NON_DISCRIMINATING_BUDGET = ("steps", "llm_calls", "tokens", "replans", "tool_executions",
                              "writes", "network_requests")


@dataclass
class PlacementDecision:
    model: str                    # modelo final, o que o runtime APLICA ao slot do LLM (L4.2: ACTIVE)
    requirement_class: str        # LOW | MODERATE | HIGH (agent/resources.py::REQUIREMENT_CLASS)
    fits: Optional[bool]          # memória do modelo final: None = UNKNOWN (sem leitura ou fora do catálogo)
    hard_blocked: bool            # True = nenhum candidato válido (outcome UNAVAILABLE)
    downgraded: bool              # True = modelo final != modelo do broker (mesma capability)
    reason: str = ""
    mode: str = "ACTIVE"          # L4.2: a decisão é consumida pelo runtime (já não SHADOW)
    outcome: str = "SELECTED"     # SELECTED | UNAVAILABLE
    capability: str = ""          # capability do slot LLM (nunca a capability da rota)
    broker_model: str = ""        # modelo que o broker/catálogo tinha escolhido
    candidates: list = field(default_factory=list)   # ids avaliados, por ordem de preferência
    rejected: list = field(default_factory=list)     # [{"id", "reason"}] (só ids e números)
    signals: dict = field(default_factory=dict)      # sinais observados (sem prompts/respostas)
    tie: dict = field(default_factory=dict)          # empate dentro do tier e como foi resolvido
    policy_version: str = PLACEMENT_POLICY_VERSION
    policy_fingerprint: str = ""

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


def _placement_norm(name: str) -> str:
    return name[:-len(":latest")] if name.endswith(":latest") else name


def _placement_fingerprint(*, capability: str, broker_model: str, explicit: bool,
                           reserve_gb: float, required_ctx: Optional[int],
                           entries: list[dict]) -> str:
    """Identifica a REGRA (versão + configuração + atributos estáticos do
    catálogo), nunca o estado observado: mesma fingerprint + mesmos sinais =
    mesma decisão."""
    import hashlib
    import json
    static = [{k: m.get(k) for k in ("id", "status", "capabilities", "memory_gb",
                                     "context_tokens", "cold_ttft_s")} for m in entries]
    blob = json.dumps({"v": PLACEMENT_POLICY_VERSION, "cap": capability, "broker": broker_model,
                       "explicit": explicit, "reserve_gb": reserve_gb,
                       "required_ctx": required_ctx, "entries": static},
                      sort_keys=True, ensure_ascii=True)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def resource_aware_placement(plan: Plan, snap, *, catalog=None, config=None,
                             model_explicit: bool = False, capability: Optional[str] = None,
                             installed: Optional[list[str]] = None,
                             resident: Optional[dict] = None,
                             budget_remaining: Optional[dict] = None,
                             required_ctx: Optional[int] = None,
                             exclude: Optional[dict] = None) -> PlacementDecision:
    """L4.2 ACTIVE: escolhe o modelo do slot LLM da task entre candidatos REAIS
    da MESMA capability, por restrições factuais. Função PURA: todo o I/O
    (WorldSnapshot, /api/tags, /api/ps, budget) é feito pelo chamador e passa
    aqui como dados; sem LLM, sem memória/RAG/preferências/histórico (nenhum
    é fonte factual de capacidade; ver test_m21_security Test03).

    Placement NÃO é autoridade de segurança: escolhe só entre modelos de chat
    da mesma capability. Nunca vê nem altera a política de ações, o scope L3,
    human_only, risk, ferramentas ou limites de budget.

    Candidatos: o modelo do broker primeiro (escolha do catálogo/operador),
    depois as entradas PRIMARY > SECONDARY > SPECIALIST da capability
    (EXPERIMENTAL/RETIRED nunca). Dentro do mesmo tier: residente primeiro,
    depois menor cold_ttft_s medido (medido antes de desconhecido), depois a
    ordem do catálogo. Ganha o PRIMEIRO candidato que passa todos os filtros:
      not_installed       instalado no Ollama (só quando a lista é conhecida)
      context_insufficient context_tokens < num_ctx pedido (só se ambos conhecidos)
      insufficient_memory memory_gb > MemAvailable + residentes recuperáveis
                          - reserva (residente = 0 GB novos; sem leitura = não avalia)
      elapsed_budget_insufficient  não residente e cold_ttft_s > elapsed restante
                          (só com residência conhecida e limite declarado)
      pinned_by_operator  operador pinou o slot: nenhum outro candidato
    Assim, com budget folgado ganha o candidato de tier mais alto (mais capaz)
    e com budget curto cai para o que cabe no tempo restante, sem nunca mexer
    no budget.

    Nenhum válido: outcome UNAVAILABLE, hard_blocked=True e o modelo do broker
    é mantido (fallback determinístico de sempre). A falha não é escondida: o
    evento fica registado e a execução falha visivelmente se o modelo não
    servir; a recuperação é do fallback L4.4 (runtime._fallback_gate).

    Modelo do broker fora do catálogo: atributos desconhecidos, nunca
    inventados; mantido com fits=None (UNKNOWN), sem alternativas.

    L4.4: `exclude` ({modelo: razão}) é o conjunto de candidatos que o
    FALLBACK já viu falhar nesta task ou que um placement anterior rejeitou;
    são rejeitados com essa razão ANTES de qualquer outro filtro, por isso um
    modelo excluído nunca volta a ser escolhido (nem como broker). Estado, não
    regra: fica nos sinais e fora da fingerprint."""
    from .catalog import ModelCatalog
    req_class = requirement_class_for(plan)
    reserve_gb = float(getattr(config, "resource_headroom_reserve_gb", 4.0)) if config is not None else 4.0

    laptop = snap.machines.get("LAPTOP") if hasattr(snap, "machines") else None
    resources = getattr(laptop, "resources", None) if laptop is not None else None
    available_gb = getattr(resources, "memory_available_gb", None) if resources is not None else None

    cat = catalog or ModelCatalog()
    broker_model = plan.model
    entry = next((m for m in cat.models if m["id"] == broker_model), None)
    if capability is None:
        declared = [c.upper() for c in entry["capabilities"]] if entry else []
        capability = next((c.upper() for c in plan.capabilities if c.upper() in declared),
                          declared[0] if declared else
                          (plan.capabilities[0].upper() if plan.capabilities else "GENERAL"))
    cap = capability.upper()

    have = {_placement_norm(n) for n in installed} if installed else None
    res = {_placement_norm(n): float(g) for n, g in resident.items()} if resident is not None else None
    remaining_elapsed = (budget_remaining or {}).get("elapsed_seconds")
    excl = {_placement_norm(k): v for k, v in (exclude or {}).items()}
    signals = {
        "memory_available_gb": None if available_gb is None else round(float(available_gb), 2),
        "reserve_gb": reserve_gb,
        "installed_known": have is not None,
        "resident_known": res is not None,
        "resident": sorted(res) if res is not None else None,
        "reclaimable_gb": round(sum(res.values()), 2) if res else 0.0,
        "required_ctx": required_ctx,
        "model_explicit": bool(model_explicit),
        "budget": {"elapsed_seconds_remaining": remaining_elapsed,
                   "non_discriminating": [d for d in _NON_DISCRIMINATING_BUDGET
                                          if d in (budget_remaining or {})]},
    }
    if excl:
        signals["excluded"] = sorted(excl)

    def _done(model, *, fits, outcome, reason, candidates, rejected, tie=None, entries=()):
        return PlacementDecision(
            model=model, requirement_class=req_class, fits=fits,
            hard_blocked=(outcome == "UNAVAILABLE"), downgraded=(model != broker_model),
            reason=reason, outcome=outcome, capability=cap, broker_model=broker_model,
            candidates=candidates, rejected=rejected, signals=signals, tie=tie or {},
            policy_fingerprint=_placement_fingerprint(
                capability=cap, broker_model=broker_model, explicit=bool(model_explicit),
                reserve_gb=reserve_gb, required_ctx=required_ctx, entries=list(entries)))

    if entry is None and _placement_norm(broker_model) in excl:
        why = excl[_placement_norm(broker_model)]
        return _done(broker_model, fits=None, outcome="UNAVAILABLE", candidates=[broker_model],
                     rejected=[{"id": broker_model, "reason": why}],
                     reason=f"modelo do broker fora do catálogo e excluído ({why}): sem alternativas")
    if entry is None:
        return _done(broker_model, fits=None, outcome="SELECTED", candidates=[broker_model],
                     rejected=[],
                     reason="modelo do broker fora do catálogo: atributos desconhecidos, "
                            "UNKNOWN, decisão original mantida")

    # candidatos: broker primeiro; depois a capability por tier com desempate factual
    def _rank(m):
        rid = _placement_norm(m["id"])
        resident_first = 0 if (res is not None and rid in res) else 1
        ttft = m.get("cold_ttft_s")
        return (resident_first, 0 if ttft is not None else 1, ttft or 0.0)

    pool = []
    for tier in _STATUS_TIERS:
        tier_models = [m for m in cat.models if m["status"] == tier and m["id"] != broker_model
                       and cap in [c.upper() for c in m["capabilities"]]]
        pool.extend(sorted(tier_models, key=_rank))     # sort estável: ordem do catálogo no empate
    ordered = [entry] + pool

    def _memory_fits(m) -> Optional[bool]:
        mem = m.get("memory_gb")
        if available_gb is None or mem is None:
            return None
        rid = _placement_norm(m["id"])
        if res is not None and rid in res:
            return True                                  # já residente: 0 GB novos
        reclaim = sum(res.values()) if res else 0.0      # o Ollama liberta residentes ociosos
        return (available_gb + reclaim - reserve_gb) >= mem

    def _reject_reason(m) -> Optional[str]:
        rid = _placement_norm(m["id"])
        if rid in excl:
            return excl[rid]
        if model_explicit and m is not entry:
            return "pinned_by_operator"
        if have is not None and rid not in have:
            return "not_installed"
        ctx = m.get("context_tokens")
        if required_ctx is not None and ctx is not None and ctx < required_ctx:
            return f"context_insufficient ({ctx} < {required_ctx})"
        if _memory_fits(m) is False:
            return f"insufficient_memory ({m.get('memory_gb')}GB)"
        if m is not entry and available_gb is not None and m.get("memory_gb") is None:
            return "memory_unknown"                      # alternativa nunca escolhida às cegas
        ttft = m.get("cold_ttft_s")
        if (remaining_elapsed is not None and res is not None and rid not in res
                and ttft is not None and remaining_elapsed < ttft):
            return f"elapsed_budget_insufficient (cold {ttft}s > {remaining_elapsed:.1f}s restantes)"
        return None

    candidates, rejected, valid = [], [], []
    for m in ordered:
        candidates.append(m["id"])
        why = _reject_reason(m)
        if why is None:
            valid.append(m)
        else:
            rejected.append({"id": m["id"], "reason": why})

    if not valid:
        return _done(broker_model, fits=_memory_fits(entry), outcome="UNAVAILABLE",
                     candidates=candidates, rejected=rejected, entries=ordered,
                     reason=(f"nenhum candidato {cap} válido "
                             f"({'; '.join(r['id'] + ': ' + r['reason'] for r in rejected)}) "
                             f"— {broker_model} mantido, falha visível na execução"))

    chosen = valid[0]
    tie = {}
    if chosen is not entry:
        same_tier = [m["id"] for m in valid if m["status"] == chosen["status"] and m is not entry]
        if len(same_tier) > 1:
            tie = {"tier": chosen["status"], "between": same_tier,
                   "broken_by": "resident > cold_ttft_s medido > ordem do catálogo"}
    if chosen is entry:
        reason = f"{broker_model} (escolha do broker) válido para {cap}"
    else:
        reason = (f"{broker_model} rejeitado ({rejected[0]['reason']}) — "
                  f"{chosen['id']} ({chosen['status']}) é o primeiro {cap} válido")
    return _done(chosen["id"], fits=_memory_fits(chosen), outcome="SELECTED",
                 candidates=candidates, rejected=rejected, tie=tie, entries=ordered,
                 reason=reason)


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
