"""LUNA ADAPTIVE PLANNER (missão M16): decide COMO uma task deve ser resolvida
ANTES da execução — composição, nunca substituição, de tudo o que já existe
(agent/executive.py, agent/broker.py, agent/team.py, agent/skill_governance.py,
agent/epistemic.py, agent/world.py). Este módulo não introduz um segundo
scheduler, um segundo motor de equipa nem um segundo sistema de skills: só
decide, a partir de sinais REAIS já produzidos por esses módulos, qual
estratégia aplicar — e regista quando/porque um replaneamento aconteceu.

    ROUTE + BROKER PLAN (já decididos em AgentRuntime.run(), antes da Task
    entrar em team_mode ou não)
     -> assess_complexity()      (LIGHT|MODERATE|COMPLEX, dimensões interpretáveis)
     -> _evaluate_skill_reuse()  (ADOPT|ADAPT|BASELINE|REJECT — nunca executa a skill)
     -> _decide_team()           (reusa agent/team.py::team_worth_it(), nunca
                                   um segundo "complexity > X => TEAM")
     -> decide_strategy()        -> PlanningDecision, guardada em task.context["planning"]

Ownership (nunca cruzado): EXECUTIVE continua dono do goal/success_criteria/
uncertainty; TEAM continua dona da mecânica de coordenação multi-agente;
BROKER continua dono de modelo/placement/mode; SKILLS continua dona do
schema/armazenamento de procedimentos. Este módulo só decide COMO resolver o
objectivo já estabelecido — nunca reescreve o que esses módulos já decidiram."""
from __future__ import annotations

import re
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Optional

STRATEGIES = ("DIRECT", "SKILL_REUSE", "PLAN", "RESEARCH_FIRST", "TEAM", "TEAM_WITH_SKILL", "REPLAN")
COMPLEXITY = ("LIGHT", "MODERATE", "COMPLEX")
PLANNING_DEPTH = ("DIRECT", "LIGHT", "FULL")
SKILL_ACTIONS = ("", "ADOPT", "ADAPT", "BASELINE", "REJECT")
EVIDENCE_REQUIREMENT = ("NONE", "VERIFY", "GATHER")

# domínios cujo trabalho depende fundamentalmente de evidência externa
# verificável (mesmo espírito de agent/broker.py::_HEAVY, mas aqui usado só
# para decidir se "gather evidence first" faz sentido, nunca para mode/placement).
_EVIDENCE_DOMAINS = {"RESEARCH", "OSINT", "DATA", "SECURITY", "DOCS", "STUDY"}


@dataclass
class PlanningDecision:
    strategy: str = "PLAN"                 # ver STRATEGIES
    planning_depth: str = "LIGHT"          # ver PLANNING_DEPTH
    complexity: str = "MODERATE"           # ver COMPLEXITY
    team_mode: bool = False
    skill_id: str = ""
    skill_action: str = ""                 # ver SKILL_ACTIONS
    evidence_requirement: str = "NONE"     # ver EVIDENCE_REQUIREMENT
    verification_level: str = "STANDARD"   # STANDARD|STRICT
    plan_version: int = 1
    previous_strategy: str = ""
    rationale: list = field(default_factory=list)   # tags curtas, determinísticas — nunca prosa do LLM
    signals: dict = field(default_factory=dict)      # snapshot dos sinais que geraram a decisão
    history: list = field(default_factory=list)      # ver record_plan_version()
    last_updated: float = field(default_factory=time.time)
    # missão M20: explicabilidade do ajuste aprendido aplicado (ou não) a
    # esta decisão — {} quando `memory_store` não foi passado a
    # decide_strategy() (comportamento idêntico ao pré-M20) ou quando não
    # havia evidência suficiente. Nunca um score — sempre a estrutura
    # completa devolvida por agent/outcome_learning.py::explain()/
    # team_learning_adjustment()/skill_learning_adjustment().
    learning_adjustment: dict = field(default_factory=dict)
    # missão M30: que policies de decisão ACTIVAS influenciaram esta decisão,
    # com o id, a versão, o scope e a amostra que as sustenta. {} quando
    # `policy_store` não foi passado (idêntico ao pré-M30) ou quando nenhuma
    # policy activa se aplicava. Nunca um booleano "foi optimizado": a
    # pergunta útil é QUAL decisão mudou, com que evidência e desde quando.
    policy: dict = field(default_factory=dict)
    # missão M26: que modalidades a task exige, quais estão extraíveis nesta
    # máquina e quais estão BLOCKED. Estrutura completa de
    # agent/modality.py::modality_plan() — nunca um booleano "é multimodal",
    # porque a decisão útil é *qual* modalidade falta e porquê.
    modality: dict = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _count_action_verbs(text: str):
    from .broker import _count_action_verbs as _cav
    return _cav(text)


def assess_complexity(task, *, route, broker_plan, config) -> tuple[str, dict]:
    """Missão M16 Fase 2: dimensões interpretáveis, cada uma um booleano com
    nome próprio (nunca um score opaco) — a contagem das que disparam mapeia
    para uma escala de 3 valores. Reusa exclusivamente sinais que outros
    módulos já calculam (routing/broker/executive/world); não inventa
    nenhuma métrica nova de "inteligência da task"."""
    from .broker import _HEAVY
    from .executive import capability_readiness, state as executive_state
    ex_state = executive_state(task)
    try:
        readiness = capability_readiness(task, config)
        capability_gap = not readiness.get("all_ready", True)
    except Exception:  # noqa: BLE001 - World Model indisponível nunca bloqueia a decisão
        capability_gap = False
    signals = {
        "multi_capability": len(route.capabilities) >= 2,
        "deep_mode": broker_plan.mode == "DEEP",
        "media": broker_plan.exec_class == "MEDIA",
        "heavy_domain": route.intent in _HEAVY,
        "action_verbs_2plus": _count_action_verbs(task.request) >= 2,
        "ambiguous_goal": ex_state.get("goal_confidence") in ("AMBIGUOUS", "UNKNOWN"),
        "open_questions": bool(ex_state.get("open_questions")),
        "capability_gap": capability_gap,
    }
    n = sum(1 for v in signals.values() if v)
    complexity = "LIGHT" if n <= 1 else ("MODERATE" if n <= 3 else "COMPLEX")
    return complexity, signals


def _planning_depth(complexity: str, *, ambiguous: bool) -> str:
    if complexity == "COMPLEX":
        return "FULL"
    if complexity == "MODERATE" or ambiguous:
        return "LIGHT"
    return "DIRECT"


def _evidence_requirement(route, *, ambiguous: bool) -> str:
    if route.intent not in _EVIDENCE_DOMAINS:
        return "NONE"
    return "GATHER" if ambiguous else "VERIFY"


# Fase 4: prefixo comum de autoria de failure_modes ("não aplicar quando/se
# ...") não conta como sinal — sem isto, QUALQUER failure_mode bateria por
# via das palavras de ligação, nunca pelo conteúdo real da condição.
_SKILL_BOILERPLATE_WORDS = {"não", "aplicar", "quando", "está", "isto", "isso",
                           "para", "ficheiro", "sempre", "nunca"}


_WORD = re.compile(r"[^\W\d_]+", re.UNICODE)


def _significant_words(text: str) -> set:
    return {w for w in _WORD.findall((text or "").lower())
           if len(w) >= 5 and w not in _SKILL_BOILERPLATE_WORDS}


def _indisponivel(e: Exception) -> dict:
    """M34: a store de desfechos não respondeu.

    NÃO é o mesmo que "não há evidência", e é por isso que não se devolve um
    perfil vazio: um perfil vazio faz o planeador concluir INSUFFICIENT_DATA,
    que é uma afirmação sobre o MUNDO. Isto é uma afirmação sobre a
    INFRAESTRUTURA, e fica registada como tal na decisão.

    Medido: com o túnel do UM790 em baixo (Qdrant inacessível),
    `decide_strategy` levantava `KnowledgeUnavailable` e TODAS as tasks
    falhavam no planeamento — apesar de o `ai doctor` anunciar que o RAG
    degrada para vazio. A degradação existia na leitura de RAG, não aqui."""
    return {"unavailable": True, "gate": "UNAVAILABLE",
            "error": f"{type(e).__name__}: {e}"[:200]}


def _evaluate_skill_reuse(task, *, route, registry, complexity: str,
                          memory_store=None, config=None) -> tuple[Optional[dict], str, list, dict]:
    """Missão M16 Fase 4: avalia a skill ACTIVE já candidatada por
    agent/skill_governance.py::recommend_skill() (mesma correspondência
    semântica, nunca reimplementada aqui) contra sinais ACTUAIS da task —
    nunca aceita cegamente uma correspondência superficial. Nunca escreve em
    SkillRegistry; só lê e decide.

    Missão M20 (aditivo): quando `memory_store` é dado, um perfil contextual
    (skill_id + domínio, agent/outcome_learning.py::skill_learning_adjustment())
    pode subir BASELINE->ADOPT ou descer ADOPT->BASELINE — NUNCA toca em
    REJECT/ADAPT (sinais estruturais, mais fortes do que taxa histórica) e
    NUNCA actua sem evidência SUPPORTED/STRONG (brief: "sufficient evidence
    required"). `memory_store=None` (omisso) devolve exactamente o
    comportamento pré-M20."""
    if registry is None:
        return None, "", [], {}
    from .skill_governance import recommend_skill
    skill = recommend_skill(task, registry, route=route)
    if skill is None:
        return None, "", [], {}
    reasons = []
    request_words = _significant_words(task.request)
    for fm in skill.get("failure_modes", []) or []:
        overlap = _significant_words(fm) & request_words
        if overlap:
            return skill, "REJECT", [f"failure_mode match ({', '.join(sorted(overlap))}): {fm[:80]}"], {}
    world_tools = (task.context.get("world") or {}).get("tools", {}) if isinstance(task.context, dict) else {}
    missing_tools = [t for t in skill.get("required_tools", []) or [] if t not in world_tools]
    if missing_tools:
        return skill, "REJECT", [f"required tool unavailable: {', '.join(missing_tools[:3])}"], {}
    required_caps = skill.get("required_capabilities", []) or []
    if complexity == "COMPLEX" or len(route.capabilities) > max(1, len(required_caps)):
        reasons.append("task excede o âmbito de capabilities da skill — usada como base, não literal")
        return skill, "ADAPT", reasons, {}
    if skill.get("success_count", 0) >= 2 and skill.get("failure_count", 0) == 0:
        reasons.append(f"skill v{skill.get('version', 1)} com {skill['success_count']} reutilizações validadas")
        action = "ADOPT"
    else:
        reasons.append("skill relevante mas sem histórico suficiente para adopção directa")
        action = "BASELINE"

    learning = {}
    if memory_store is not None and config is not None:
        from .outcome_learning import skill_learning_adjustment
        try:
            adjustment, learning = skill_learning_adjustment(
                task, skill_id=skill.get("skill_id", ""), route=route, store=memory_store,
                config=config)
        except Exception as e:  # noqa: BLE001 - ver _indisponivel()
            adjustment, learning = "", _indisponivel(e)
            reasons.append(f"M34: evidência de skill não consultável ({type(e).__name__})")
        if adjustment == "FAVOR_ADOPT" and action == "BASELINE":
            action = "ADOPT"
            reasons.append("M20: evidência contextual SUPORTADA favorece adopção")
        elif adjustment == "FAVOR_BASELINE" and action == "ADOPT":
            action = "BASELINE"
            reasons.append("M20: evidência contextual SUPORTADA desaconselha adopção directa")
    return skill, action, reasons, (learning or {})


def _decide_team(task, *, route, broker_plan, complexity: str, ambiguous: bool,
                 skill_action: str, memory_store=None, config=None) -> tuple[bool, dict, dict]:
    """Missão M16 Fase 3: NUNCA 'complexity > X => TEAM'. Reusa
    agent/team.py::team_worth_it() com ganhos ESTIMADOS a partir de sinais
    deterministicamente disponíveis ANTES da execução (ambiguidade,
    heterogeneidade de domínio, dificuldade de verificação esperada,
    ausência de skill validada) — não medidos (isso só é possível depois de
    correr, ver tests/benchmark_adaptive_planner.py). O tamanho de equipa
    candidato vem de decide_team(), nunca reinventado aqui.

    Missão M20 (aditivo): quando `memory_store` é dado, um delta BOUNDED
    (+-0.2) de agent/outcome_learning.py::team_learning_adjustment() soma-se
    a `quality_gain` ANTES de team_worth_it() decidir — nunca substitui o
    cálculo de custo/benefício já existente, só ajusta um dos seus inputs
    com evidência contextual validada. Nunca lê latência (por construção:
    o delta só depende de success_rate/gate — nunca optimiza velocidade à
    custa de correcção verificada). `memory_store=None` devolve exactamente
    o comportamento pré-M20."""
    from .team import decide_team, team_worth_it
    roles = decide_team(route, broker_plan, force=False)
    quality_gain = (0.3 if len(route.capabilities) >= 2 else 0.0) \
        + (0.2 if route.intent in {"SECURITY", "OSINT", "RESEARCH", "DATA", "DOCS", "CONTENT"} else 0.0)
    learning = {}
    if memory_store is not None and config is not None:
        from .outcome_learning import team_learning_adjustment
        try:
            delta, learning = team_learning_adjustment(
                task, route=route, complexity=complexity, store=memory_store, config=config)
        except Exception as e:  # noqa: BLE001 - ver _indisponivel()
            delta, learning = 0.0, _indisponivel(e)
        quality_gain = max(0.0, quality_gain + delta)
    verification_gain = {"COMPLEX": 0.3, "MODERATE": 0.15, "LIGHT": 0.0}[complexity]
    completeness_gain = (0.2 if ambiguous else 0.0) + (0.2 if skill_action in ("", "REJECT") else 0.0)
    resource_cost = max(0, len(roles) - 1)
    result = team_worth_it(quality_gain=quality_gain, verification_gain=verification_gain,
                           completeness_gain=completeness_gain, latency_penalty_s=0.0,
                           resource_cost=resource_cost)
    return bool(result["worth_it"]), result, (learning or {})


def decide_strategy(task, *, route, broker_plan, config, skill_registry=None,
                    memory_store=None, policy_store=None,
                    experiment_store=None) -> PlanningDecision:
    """Ponto único de decisão — chamado uma vez por task em AgentRuntime.run(),
    ANTES do branch team_mode (agent/runtime.py). Escreve o resultado em
    task.context['planning'] (mesma convenção de task.context['executive']/
    task.context['team']); nunca decide autorização (PolicyEngine), modelo
    (Broker) nem correcção (validation.py) — só a estratégia.

    Missão M20 (aditivo, `memory_store=None` por omissão — comportamento
    IDÊNTICO ao pré-M20 quando omisso): evidência de desfecho validada
    (agent/outcome_learning.py) pode ajustar a avaliação de skill/equipa
    ANTES do override explícito ser lido abaixo — os `if explicit_single /
    elif team_force` continuam a vencer sempre, por construção (aprendizagem
    nunca substitui BASELINE + override, só ADITIVA sobre o baseline
    automático)."""
    complexity, signals = assess_complexity(task, route=route, broker_plan=broker_plan, config=config)
    ambiguous = bool(signals.get("ambiguous_goal") or signals.get("open_questions"))
    depth = _planning_depth(complexity, ambiguous=ambiguous)
    evidence_requirement = _evidence_requirement(route, ambiguous=ambiguous)

    skill, skill_action, skill_reasons, skill_learning = _evaluate_skill_reuse(
        task, route=route, registry=skill_registry, complexity=complexity,
        memory_store=memory_store, config=config)
    if skill is not None and skill_action != "REJECT" and isinstance(task.context, dict):
        task.context.setdefault("skill", {})["recommended"] = skill

    # team_mode ausente (chave nunca escrita) conta como AUTO, nunca como
    # single implícito — mesma convenção já documentada em agent/jobs.py
    # ("AUTO por omissão... deixa decide_team() decidir") e em
    # agent/cli.py ("team_mode = 0 if args.single else 1"): SÓ 0 explícito
    # (--single) é single; qualquer outra coisa (1, ausente) é candidato a
    # AUTO. Em produção esta chave é SEMPRE escrita por TaskManager.create()
    # (cli.py/jobs.py); ausente só acontece em tasks construídas à mão nos
    # testes, onde este comportamento é o mesmo default já adoptado.
    team_state = task.context.get("team_mode") if isinstance(task.context, dict) else None
    team_force = bool(task.context.get("team_force")) if isinstance(task.context, dict) else False
    explicit_single = (team_state == 0)
    rationale = list(skill_reasons)
    team_learning = {}
    if explicit_single:
        team_mode = False
        rationale.append("--single explícito: planner nunca sobrepõe")
    elif team_force:
        team_mode = True
        rationale.append("--team explícito: planner nunca sobrepõe")
    else:
        team_mode, team_eval, team_learning = _decide_team(
            task, route=route, broker_plan=broker_plan, complexity=complexity, ambiguous=ambiguous,
            skill_action=skill_action, memory_store=memory_store, config=config)
        rationale.append(f"AUTO team: worth_it={team_mode} benefit={team_eval['benefit']} "
                         f"cost={team_eval['cost']}")
        signals["team_eval"] = team_eval

    if skill_action in ("ADOPT", "ADAPT", "BASELINE"):
        strategy = "TEAM_WITH_SKILL" if team_mode else "SKILL_REUSE"
    elif evidence_requirement == "GATHER":
        strategy = "RESEARCH_FIRST"
    elif team_mode:
        strategy = "TEAM"
    elif complexity == "LIGHT" and not ambiguous:
        strategy = "DIRECT"
    else:
        strategy = "PLAN"
    rationale.append(f"complexity={complexity} depth={depth} evidence={evidence_requirement}")

    # M26: requisitos de modalidade. Determinístico (extensões + palavras do
    # pedido), nunca inferência de modelo sobre o que "provavelmente" é preciso.
    # Uma modalidade BLOCKED aparece aqui e na rationale para que a resposta
    # possa dizer o que falta, em vez de substituir a extracção por palpite.
    from .modality import modality_plan
    modality = modality_plan(task.request, config, artifacts=list(task.artifacts or []))
    if modality["multimodal"]:
        rationale.append("modalidades=" + ",".join(m for m in modality["required"] if m != "TEXT"))
    if modality["blocked"]:
        rationale.append("modalidade BLOCKED: " + modality["reason"])
    # Só media perceptual eleva a verificação. DOCUMENT e DATA já são extraídos
    # deterministicamente; IMAGE/AUDIO/VIDEO passam por modelos, e é aí que uma
    # interpretação pode ser confundida com leitura se ninguém verificar.
    perceptual = bool({"IMAGE", "AUDIO", "VIDEO"} & set(modality["required"]))
    if perceptual:
        rationale.append("verificação STRICT: evidência perceptual precisa de confirmação")

    learning_adjustment = {k: v for k, v in {"team": team_learning, "skill": skill_learning}.items() if v}
    verification_level = "STRICT" if (complexity == "COMPLEX" or perceptual
                                      or route.intent in _EVIDENCE_DOMAINS) else "STANDARD"

    # missão M30: consulta às policies de decisão ACTIVAS. Aditivo e
    # conservador, exactamente como M20: `policy_store=None` reproduz o
    # comportamento pré-M30 linha a linha.
    #
    # A recomendação aplica-se SÓ onde o baseline automático decidiu. Um
    # override explícito do utilizador (--single/--team) já venceu acima e
    # continua a vencer; uma modalidade perceptual ou um domínio de evidência
    # que exigem STRICT nunca são baixados por histórico, porque a razão para
    # verificar mais não é estatística, é estrutural. Uma policy aprendida
    # NUNCA sobe a autoridade de nada: o que sai daqui continua sujeito a
    # PolicyEngine, Broker e ToolSpec como antes de M30 existir.
    policy_applied = {}
    experiment_applied = {}
    contexto = {"domain": route.intent, "complexity": complexity,
                "ambiguous": bool(ambiguous)}
    if policy_store is not None:
        from .decision_policy import consult as _consult
        for dim, rec in _consult(policy_store, task, context=contexto).items():
            if not rec.get("applied"):
                rationale.append(f"policy {dim} não aplicada: {rec.get('blocked_reason', '')}")
                continue
            if dim == "team_mode" and not (explicit_single or team_force):
                team_mode = bool(rec["choice"])
                policy_applied[dim] = rec
            elif dim == "skill_action" and skill_action in ("ADOPT", "BASELINE"):
                skill_action = rec["choice"]
                policy_applied[dim] = rec
            elif dim == "verification_level" and verification_level == "STANDARD":
                # só SOBE. Baixar verificação por histórico seria deixar a
                # optimização decidir quanta prova é precisa, e não é dela.
                if rec["choice"] == "STRICT":
                    verification_level = "STRICT"
                    policy_applied[dim] = rec
        for dim, rec in policy_applied.items():
            rationale.append(f"policy v{rec['version']} {dim}={rec['choice']} "
                             f"(scope={rec['scope']}, n={rec['n']})")
        if policy_applied and isinstance(task.context, dict):
            task.context["decision_policy"] = {
                "version": max(r["version"] for r in policy_applied.values()),
                "applied": {d: r["policy_id"] for d, r in policy_applied.items()}}
    # missão M32: ATRIBUIÇÃO EXPERIMENTAL. Aditiva e conservadora, como M30:
    # `experiment_store=None` reproduz o comportamento pré-M32 linha a linha.
    #
    # Corre DEPOIS da policy e vence-a na dimensão sob teste, de propósito: se
    # a policy activa impusesse o seu valor, o braço deixava de ser atribuído
    # e a experiência media a policy, não a hipótese. É também por isso que o
    # valor aplicado vem do braço, nunca da recomendação.
    #
    # A atribuição acontece AQUI, antes de executar: um braço decidido depois
    # de haver desfecho seria escolher o resultado.
    if experiment_store is not None:
        from .experiment import apply_assignment as _atribuir
        experiment_applied = _atribuir(
            experiment_store, task, context=contexto,
            current={"team_mode": team_mode, "skill_action": skill_action,
                     "verification_level": verification_level})
        for dim, at in experiment_applied.items():
            if dim == "team_mode" and not (explicit_single or team_force):
                team_mode = bool(at["value"])
            elif dim == "skill_action" and skill_action in ("ADOPT", "BASELINE"):
                skill_action = at["value"]
            elif dim == "verification_level" and at["value"] == "STRICT":
                # a mesma regra de M30: só SOBE. Uma experiência não é licença
                # para verificar menos, e `verification_downgrade()` já recusa
                # o desenho que o tentasse.
                verification_level = "STRICT"
            else:
                continue
            rationale.append(f"experiência {at['experiment_id']} braço {at['arm']}: "
                             f"{dim}={at['value']}")
        if experiment_applied and isinstance(task.context, dict):
            task.context["experiment"] = {
                d: {"experiment_id": a["experiment_id"], "arm": a["arm"],
                    "stratum": a["stratum"], "value": a["value"]}
                for d, a in experiment_applied.items()}

    if policy_store is not None or experiment_applied:
        # a estratégia é recalculada depois da policy e da experiência: aplicar
        # uma recomendação a team_mode/skill_action e deixar a strategy antiga
        # produziria um plano incoerente com a própria decisão
        if skill_action in ("ADOPT", "ADAPT", "BASELINE"):
            strategy = "TEAM_WITH_SKILL" if team_mode else "SKILL_REUSE"
        elif evidence_requirement == "GATHER":
            strategy = "RESEARCH_FIRST"
        elif team_mode:
            strategy = "TEAM"
        elif complexity == "LIGHT" and not ambiguous:
            strategy = "DIRECT"
        else:
            strategy = "PLAN"

    decision = PlanningDecision(
        modality=modality,
        strategy=strategy, planning_depth=depth, complexity=complexity, team_mode=team_mode,
        skill_id=(skill or {}).get("skill_id", ""), skill_action=skill_action,
        evidence_requirement=evidence_requirement,
        verification_level=verification_level,
        rationale=rationale, signals=signals, learning_adjustment=learning_adjustment,
        policy=policy_applied)
    return decision


# -- outcome classification + plan versioning --------------------------------

# Missão M16 Fase 10: taxonomia de outcome do brief, restrita ao que
# AgentRuntime._self_review() consegue de facto observar — infra/model/
# tool/confirmation_wait/transient_interruption já saem do fluxo ANTES de
# chegar aqui (agent/runtime.py::run() só chama _self_review() quando a task
# terminou a execução sem excepção e não ficou PAUSED/WAITING_CONFIRMATION/
# CANCELLED; ver comentário em run()). Inventar uma dessas classes aqui seria
# fingir um sinal que não existe neste ponto do pipeline.
#
# "conflicting_evidence" NUNCA entra em RETRYABLE_OUTCOMES: uma ronda de
# reparação (_execute() outra vez, mesmo plano) não resolve um conflito de
# evidência — isso exigiria equipa/verificação adicional, não repetição.
# Continua classificado (Fase 8: "epistemic uncertainty affects decisions")
# para observabilidade; quem já resolve isto honestamente no fim é
# agent/executive.py::sync_completion_from_task() (nunca COMPLETE em
# silêncio com claim CONFLICTING) — este módulo não duplica esse gate.
RETRYABLE_OUTCOMES = {"validation_failure", "procedural_failure", "insufficient_evidence"}
OUTCOME_CLASSES = ("none", "conflicting_evidence") + tuple(sorted(RETRYABLE_OUTCOMES | {"genuine_plan_failure"}))


def classify_outcome(task) -> str:
    """Missão M16 Fase 8/10: classifica PORQUE a validação não passou (ou,
    mesmo com PASS, porque a resposta final ainda está epistemicamente em
    aberto) — a partir exclusivamente de agent/validation.py::validate()
    (task.validation) e agent/epistemic.py::find_claim() (task.context
    ['epistemic']), sem novo mecanismo de verificação. Determina se
    _self_review() deve sequer tentar reparar (RETRYABLE_OUTCOMES) ou se o
    plano em si está errado/a incerteza não é reparável por repetição
    (genuine_plan_failure/conflicting_evidence).

    Um defeito de CONTEÚDO concreto (py_compile/pytest/media a falhar) vence
    sempre um conflito epistémico da claim: reparar o defeito é possível e
    útil independentemente do estado da claim (verificado pelo verifier
    adversarial da M16 — um FAIL com check de conteúdo E claim CONFLICTING
    em simultâneo, ex.: equipa em desacordo sobre a resposta MAS o código
    escrito não compila, tem de continuar reparável; classificar isso como
    'conflicting_evidence' primeiro deixava um defeito óbvio por corrigir)."""
    validation = getattr(task, "validation", None) or {}
    verdict = validation.get("verdict", "")
    checks = validation.get("checks", [])
    if any(not c.get("ok", True) and c.get("level") == "content" for c in checks):
        return "validation_failure"
    if verdict in ("PASS", "EXECUTED"):
        from .epistemic import find_claim
        answer_claim = find_claim(task, subject=task.request)
        if answer_claim is not None and answer_claim.get("status") == "CONFLICTING":
            return "conflicting_evidence"
        # missão M29: um veredicto limpo com os CRITÉRIOS DE SUCESSO por
        # provar não é "none". É aqui que a verificação chega a M19 (via
        # classify_task_failure_class) e a M16/M28 (que replaneiam só o scope
        # afectado, nunca o objectivo inteiro) — sem uma segunda taxonomia:
        # o resultado entra no vocabulário que já existe.
        from .verification import verification_outcome
        v = verification_outcome(task)
        if v is not None:
            return v
        return "none"
    if any(not c.get("ok", True) for c in checks):
        return "procedural_failure"
    if verdict == "PARTIAL":
        return "insufficient_evidence"
    return "genuine_plan_failure"


def record_plan_version(task, *, trigger: str, reason: str) -> None:
    """Missão M16 Fase 9: regista uma ronda de revisão (self-review,
    deliberação de equipa) no histórico, nunca apagando o que lá está. Só
    regista se decide_strategy() já correu para esta task
    (task.context['planning'] existe) — nunca cria estado de planning fora do
    ciclo normal. Reusa agent/executive.py::record_replan() para a
    observabilidade genérica (recovery_actions); a estratégia fica rotulada
    REPLAN (ronda de reparação — não uma nova decisão do zero).

    M36.3c: uma ronda de revisão NÃO é um replaneamento material. Reexecuta o
    MESMO plano, por isso não avança `plan_version` (o epoch do plano
    executável, que M29 usa para obsolescência), não entra no orçamento
    `max_replans` e não tem `material_key`: não é uma identidade de plano, e
    não pode alimentar a detecção de ciclos. A obsolescência da verificação
    depois de uma revisão que executa passos é explícita em
    `AgentRuntime._self_review()` (`verification.invalidate`)."""
    if not isinstance(task.context, dict) or "planning" not in task.context:
        return
    pl = task.context["planning"]
    pl.setdefault("history", []).append({
        "version": pl.get("plan_version", 1), "strategy": pl.get("strategy", ""),
        "trigger": trigger, "reason": reason[:200], "ts": time.time(),
        "scope": "REVIEW", "material": False,
    })
    # o rótulo REPLAN não é uma estratégia: a identidade real fica em
    # previous_strategy, e uma segunda revisão não a pode apagar
    if pl.get("strategy") != "REPLAN":
        pl["previous_strategy"] = pl.get("strategy", "")
    pl["strategy"] = "REPLAN"
    pl["last_updated"] = time.time()


def material_replans(planning: Optional[dict]) -> list:
    """M36.3c: a população AUTORITATIVA de replaneamentos materiais — cada
    entrada do histórico que avançou `plan_version`, seja estratégia (M17) ou
    estrutura hierárquica (M28). Revisões e recomputações sem mudança ficam no
    histórico, mas não contam aqui: é isto que `max_replans` consome."""
    return [h for h in (planning or {}).get("history", []) if h.get("material") is True]


def record_structural_replan(task, *, trigger: str, reason: str, scope: str,
                             node_id: str, hierarchy_version: int) -> None:
    """M36.3c: a hierarquia (M28) mudou o plano executável sem mudar a
    estratégia. Mesmo histórico, mesmo epoch: `plan_version` avança uma vez,
    e a verificação anterior fica obsoleta. A identidade do evento é
    (scope, node_id, hierarchy_version); não leva `material_key`, porque a
    chave de estratégia não mudou e a detecção de ciclos é sobre estratégias
    (a escalada de nós tem a sua, em `hierarchy.localise_failure`)."""
    if not isinstance(task.context, dict) or "planning" not in task.context:
        return
    pl = task.context["planning"]
    pl.setdefault("history", []).append({
        "version": pl.get("plan_version", 1), "strategy": pl.get("strategy", ""),
        "trigger": trigger, "reason": reason[:200], "ts": time.time(),
        "scope": scope, "material": True, "node_id": node_id,
        "hierarchy_version": hierarchy_version,
    })
    pl["plan_version"] = pl.get("plan_version", 1) + 1
    pl["last_updated"] = time.time()


# -- replaneamento real (missão M17) -----------------------------------------

# chaves cuja mudança conta como "decisão de planeamento materialmente
# diferente" — nunca latência/rationale/signals (esses variam sempre, mesmo
# sem nada de substantivo ter mudado; comparar por eles fabricaria versões
# novas em quase todas as chamadas).
_MATERIAL_KEYS = ("strategy", "complexity", "skill_id", "skill_action", "team_mode",
                 "evidence_requirement")


def _material_key(planning: dict) -> tuple:
    # M36.3c: REPLAN é o rótulo de uma ronda de revisão (record_plan_version),
    # nunca devolvido por decide_strategy(); a estratégia em vigor é a anterior.
    # Sem isto, qualquer replan depois de uma revisão parecia material.
    chave = {k: planning.get(k) for k in _MATERIAL_KEYS}
    if chave["strategy"] == "REPLAN":
        chave["strategy"] = planning.get("previous_strategy", "")
    return tuple(chave[k] for k in _MATERIAL_KEYS)


def replan(task, *, trigger: str, reason: str, route, broker_plan, config,
          skill_registry=None, memory_store=None, structural: Optional[dict] = None) -> dict:
    """Missão M17 Fase A (preflight M16): torna REPLAN real. Antes desta
    missão, `record_plan_version()` só registava que uma ronda de reparação
    aconteceu — NUNCA recomputava a decisão de planeamento. Isto corrige
    isso: recomputa `decide_strategy()` com os sinais ACTUAIS (mundo/
    epistémico/skill podem ter mudado desde a decisão original) e só
    incrementa `plan_version` quando algo MATERIALMENTE mudou (`_MATERIAL_KEYS`)
    — nunca fabrica uma versão nova sem mudança real (`replanned=False` é o
    resultado normal e correcto quando o plano continua válido).

    NÃO regenera `task.plan` (isso é decisão de `AgentRuntime._replan()`, que
    chama `_plan()` outra vez SÓ quando este devolve `replanned=True` —
    ownership: este módulo decide ESTRATÉGIA, nunca executa nem gera plano).

    Protecção contra ciclos (`v1 -> v2 -> v3 -> v1 -> ...`): se a nova chave
    material já apareceu antes no histórico E nada progrediu entretanto
    (mesmo `plan_version` sem novos passos DONE desde então — verificado pelo
    chamador via `steps_done`), o chamador deve tratar `loop_detected=True`
    como razão para parar de replanear automaticamente, nunca este módulo a
    decidir isso sozinho (não tem acesso a steps aqui por desenho: mantém a
    decisão de quando ESCALAR fora do planner, em execution_controller.py).

    M36.3c: `structural` ({scope, node_id, hierarchy_version}) é uma mudança
    hierárquica SUBTREE/GOAL já aplicada pelo chamador. Com estratégia
    material, é o MESMO evento (uma entrada, um incremento); sem ela, a
    mudança estrutural continua material e é registada por
    `record_structural_replan()` — `replanned=False` (não há estratégia nova
    que regenere `task.plan`), `material=True` (o epoch avançou)."""
    old = task.context.get("planning") if isinstance(task.context, dict) else None
    if not isinstance(old, dict) or not old:
        return {"replanned": False, "material": False, "reason": "sem decisão de planeamento prévia"}
    old_key = _material_key(old)
    new_decision = decide_strategy(task, route=route, broker_plan=broker_plan, config=config,
                                   skill_registry=skill_registry, memory_store=memory_store)
    new_dict = new_decision.to_dict()
    new_key = _material_key(new_dict)
    material = old_key != new_key
    # só identidades reais de plano: entradas de revisão/estruturais não têm
    # material_key, e uma tupla vazia não é um plano já visto
    prior_keys = {tuple(h["material_key"]) for h in old.get("history", []) if h.get("material_key")}
    loop_detected = material and new_key in prior_keys

    if not material and structural:
        record_structural_replan(task, trigger=trigger, reason=reason, **structural)
        pl = task.context["planning"]
        return {"replanned": False, "material": True, "strategy": pl.get("strategy", ""),
               "scope": structural["scope"],
               "reason": "mudança hierárquica sem mudança de estratégia"}

    pl = task.context.setdefault("planning", {})
    history_entry = {"version": pl.get("plan_version", 1), "strategy": pl.get("strategy", ""),
                     "material_key": list(old_key), "trigger": trigger, "reason": reason[:200],
                     "ts": time.time(), "material": material, "scope": "STRATEGY",
                     **(structural or {})}
    pl.setdefault("history", []).append(history_entry)

    if not material:
        pl["last_updated"] = time.time()
        return {"replanned": False, "material": False, "strategy": pl.get("strategy", ""),
               "reason": "sinais recomputados sem mudança material — plano mantido"}

    new_dict["plan_version"] = pl.get("plan_version", 1) + 1
    new_dict["previous_strategy"] = old_key[0]   # estratégia real, nunca o rótulo REPLAN
    new_dict["history"] = pl["history"]
    # observabilidade hierárquica (M28): não é contabilidade, mas não se perde
    # com a substituição; `material_replans()` continua a ler só `history`
    if "hierarchical_replans" in pl:
        new_dict["hierarchical_replans"] = pl["hierarchical_replans"]
    # L4.3: o plano original é ledger, não decisão de estratégia
    if "original_plan" in pl:
        new_dict["original_plan"] = pl["original_plan"]
    task.context["planning"] = new_dict
    return {"replanned": True, "material": True, "loop_detected": loop_detected,
           "strategy": new_dict["strategy"], "previous_strategy": new_dict["previous_strategy"]}
