"""LUNA EXECUTIVE (missão M10): estado cognitivo estruturado da missão, ACIMA
da execução existente — nunca a substitui. Coordena TaskManager/AgentRuntime/
TeamCoordinator/Broker/PolicyEngine; não é um segundo scheduler, um segundo
sistema de plano, de validação ou de memória.

Vive em `task.context["executive"]` — mesmo padrão de `task.context["team"]`
em agent/team.py (auditoria M10 Fase 0: é o artefacto mais próximo que já
existe). Desaparece com o lifecycle da Task; memória de longo prazo continua
exclusivamente em agent/memory.py, sujeita à sua própria governance — este
módulo NUNCA escreve lá (missão M10 Fase 4).

Campos deliberadamente mínimos (missão M10 Fase 1): só o que a auditoria
mostrou estar em falta. NÃO duplicados aqui, porque já existem noutro lado
e o Executive lê-os por referência: `plan` (Task.plan), `decisions` (por
passo em Step.decision; do broker em task.context["exec_plan"]), `evidence`
(Step.output/task.context["retrieved_sources"]), `validation` (Task.validation),
`models_used`/`tools_used` (Task.agents/Task.model/Task.tools).
"""
from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from typing import Any

GOAL_CONFIDENCE = ("KNOWN", "INFERRED", "AMBIGUOUS", "UNKNOWN")
UNCERTAINTY = ("KNOWN", "SUPPORTED", "INFERRED", "UNCERTAIN", "UNKNOWN", "CONFLICTING")
COMPLETION_STATE = ("IN_PROGRESS", "COMPLETE", "PARTIAL", "BLOCKED", "FAILED",
                    "UNCERTAIN", "CONFLICTING")

# success criteria mínimos por domínio (routing.py::Route.intent) — missão M10
# Fase 3. Determinístico, sem LLM (Fase 22: preferir lógica determinística
# quando chega). Não inventa um segundo critério de verificação: só NOMEIA,
# antes da execução, o que agent/validation.py::validate() já vai medir
# objectivamente depois (pytest/py_compile/media checks/passos sem falha).
_SUCCESS_CRITERIA_BY_DOMAIN = {
    "CODING": ["testes automatizados passam", "comportamento pedido funciona"],
    "DATA": ["cálculo/validação de dados confirmado de forma independente"],
    "RESEARCH": ["perguntas necessárias respondidas", "fontes verificáveis citadas"],
    "DOCS": ["artefacto existe", "conteúdo validado contra o pedido"],
    "SECURITY": ["análise pedida concluída", "achados validados"],
    "OSINT": ["achados verificáveis, com proveniência"],
    "CONTENT": ["artefacto de media existe e decodifica correctamente"],
}
_DEFAULT_SUCCESS_CRITERIA = ["execução concluída sem falhas não corrigidas"]

# Task.status -> completion_state quando a task termina (missão M10 Fase 15,
# versão mínima: só REFLECTE a decisão já tomada por runtime.py/validation.py,
# nunca decide sozinho — evita um segundo sistema de stop conditions).
_VERDICT_TO_COMPLETION = {"PASS": "COMPLETE", "EXECUTED": "COMPLETE",
                          "PARTIAL": "PARTIAL", "FAIL": "FAILED"}


@dataclass
class ExecutiveState:
    goal: str = ""
    goal_confidence: str = "UNKNOWN"           # KNOWN|INFERRED|AMBIGUOUS|UNKNOWN
    success_criteria: list[str] = field(default_factory=list)
    open_questions: list[str] = field(default_factory=list)
    uncertainty: str = "UNKNOWN"               # ver UNCERTAINTY
    completion_state: str = "IN_PROGRESS"      # ver COMPLETION_STATE
    current_phase: str = "PLANNING"
    next_action: str = ""
    recovery_actions: list[dict] = field(default_factory=list)
    last_updated: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "ExecutiveState":
        known = set(cls.__dataclass_fields__)
        return cls(**{k: v for k, v in (d or {}).items() if k in known})


def state(task) -> dict:
    """Estado partilhado em task.context['executive'] — mesmo padrão de
    agent/team.py::_team_state. Cria com omissões na primeira leitura."""
    return task.context.setdefault("executive", ExecutiveState().to_dict())


def establish_goal(task, route) -> dict:
    """Missão M10 Fase 2/3: separa USER WORDING (task.request, imutável) de
    USER GOAL (interpretação, com confiança marcada). Determinístico — a
    força do sinal de routing já disponível é o único critério, sem chamada
    LLM extra só para isto (Fase 22)."""
    from .knowledge import redact_secrets
    st = state(task)
    # Fase 23: o goal é um NOVO caminho de exibição (--verbose, Fase 18) do
    # texto do pedido — redige segredos colados por engano, mesma função já
    # usada para logs/erros. task.request em si não é tocado (continua fonte
    # única e intacta; isto é só a cópia derivada para o Executive State).
    st["goal"] = redact_secrets(task.request)
    if route.forced or route.matched:
        st["goal_confidence"] = "KNOWN"        # sinal textual ou domínio forçado explícito
    elif route.intent and route.intent != "GENERAL":
        st["goal_confidence"] = "INFERRED"     # capability implícita, sem sinal literal
    elif task.request.strip():
        st["goal_confidence"] = "AMBIGUOUS"    # GENERAL sem nenhum sinal: pedido em aberto
    else:
        st["goal_confidence"] = "UNKNOWN"
    st["success_criteria"] = list(_SUCCESS_CRITERIA_BY_DOMAIN.get(route.intent, _DEFAULT_SUCCESS_CRITERIA))
    # M34.1: o PEDIDO pode declarar que a condição esperada é negativa —
    # "confirma que o teste falha e reporta", "detecta a vulnerabilidade e
    # documenta-a". Os critérios por domínio são positivos por construção, e
    # sem isto uma task cujo produto É documentar uma falha nunca tinha um
    # critério que a descrevesse: a falha esperada só podia ser lida como
    # entregável quebrado. O critério continua a ser VERIFICADO por evidência
    # (agent/verification.py::verify_criterion) — isto só o NOMEIA.
    from .verification import criterion_polarity, direct_evidence, negative_clause
    polaridade, razao = criterion_polarity(task.request)
    if polaridade == "NEGATIVE":
        # só a CLÁUSULA negativa: nomear o critério com o pedido inteiro faz
        # com que ele passe a exigir evidência de tudo o que lá esteja escrito
        criterio = ("resultado negativo esperado, observado e reportado: "
                    + redact_secrets(negative_clause(task.request))[:160])
        # Um conjunto de critérios não pode contradizer-se a si próprio: se o
        # pedido declara que a observação esperada é negativa, o critério de
        # domínio que exige a MESMA observação positiva não é do utilizador —
        # foi atribuído pelo domínio. Sai, e fica registado que saiu.
        conflituosos = set(direct_evidence(criterio))
        mantidos, caidos = [], []
        for c in st["success_criteria"]:
            if conflituosos & set(direct_evidence(c)):
                caidos.append(c)
            else:
                mantidos.append(c)
        st["success_criteria"] = mantidos + [criterio]
        st["criteria_dropped"] = [
            {"criterion": c, "reason": f"contradiz a polaridade declarada no pedido ({razao})"}
            for c in caidos]
    elif "world:" in direct_evidence(task.request):
        # M34.1: um pedido sobre ESTADO DO MUNDO (serviço, porta, "a correr",
        # disponível) só se prova observando o estado real. A tabela por
        # domínio é genérica e nunca o nomeia, e o resultado era que a via de
        # verificação WORLD_STATE — escrita, testada e documentada — nunca
        # tinha um critério para verificar. Quem decide se o critério se
        # cumpre continua a ser `verify_criterion()`, contra evidência real.
        st["success_criteria"].append(
            "estado real observado conforme pedido: "
            + redact_secrets(task.request.strip())[:160])
    # missão M10 Fase 9: pedido AMBÍGUO/UNKNOWN é informação em falta que
    # MATERIALMENTE afecta o resultado — marcado como open_question em vez de
    # perguntado ao utilizador de imediato. Não existe hoje um mecanismo de
    # pergunta interactiva a meio da task (nenhuma tool "ask_user"); a ordem
    # de recuperação autónoma preferencial (ficheiros locais > memória >
    # projecto > RAG > tools locais > tools autorizadas > web) já é a ordem
    # natural do loop ReAct existente (PolicyEngine exige CONFIRM para
    # tools EXTERNAL/web, nunca para leitura local) — não duplicado aqui.
    # Ficará por resolver autonomamente durante a execução; se continuar por
    # resolver no fim, sync_completion_from_task() nunca marca COMPLETE em
    # silêncio (Fase 17).
    if st["goal_confidence"] in ("AMBIGUOUS", "UNKNOWN") and task.request.strip():
        note = ("pedido " + ("ambíguo" if st["goal_confidence"] == "AMBIGUOUS" else "vazio") +
                " — sem sinal de domínio claro; a interpretar com a informação disponível")
        if note not in st["open_questions"]:
            st["open_questions"].append(note)
    st["last_updated"] = time.time()
    return st


# missão M13 Fase 6/7: status epistémico (agent/epistemic.py) do claim da
# resposta final -> vocabulário de incerteza do Executive (M10). Não é um
# segundo mecanismo: é a mesma escala (KNOWN/SUPPORTED/INFERRED/UNCERTAIN/
# UNKNOWN/CONFLICTING) já usada abaixo para o veredicto de validate(), só que
# mais específica (reflecte se a RESPOSTA em si tem evidência real, não só se
# os passos correram sem falhar).
_EPISTEMIC_TO_UNCERTAINTY = {
    "FACT": "KNOWN", "EVIDENCE_SUPPORTED": "SUPPORTED", "INFERENCE": "INFERRED",
    "ASSUMPTION": "UNCERTAIN", "UNCERTAIN": "UNCERTAIN", "UNKNOWN": "UNKNOWN",
    "CONFLICTING": "CONFLICTING",
}


def assess_uncertainty(task) -> str:
    """Missão M10 Fase 10: incerteza estruturada, derivada do que JÁ existe
    (conflitos da equipa, confiança do goal, veredicto de validate()) — nunca
    um número de confiança inventado sem base real. Ordem de severidade:
    conflito aberto (equipa OU epistémico) > goal desconhecido > goal
    ambíguo/pergunta em aberto > claim epistémico da resposta final (M13,
    quando existe — mais específico) > veredicto de validate() (fallback)."""
    st = state(task)
    conflicts = (task.context.get("team") or {}).get("conflicts", [])
    from .epistemic import find_claim
    answer_claim = find_claim(task, subject=task.request)
    if (any(c.get("status") == "OPEN" for c in conflicts)
            or (answer_claim and answer_claim["status"] == "CONFLICTING")):
        return "CONFLICTING"
    if st.get("goal_confidence") == "UNKNOWN":
        return "UNKNOWN"
    if st.get("goal_confidence") == "AMBIGUOUS" or st.get("open_questions"):
        return "UNCERTAIN"
    if answer_claim:
        return _EPISTEMIC_TO_UNCERTAINTY.get(answer_claim["status"], "UNCERTAIN")
    verdict = (task.validation or {}).get("verdict", "")
    return {"PASS": "KNOWN", "EXECUTED": "SUPPORTED", "PARTIAL": "INFERRED",
           "FAIL": "UNCERTAIN"}.get(verdict, st.get("uncertainty", "UNKNOWN"))


# risco (agent/contracts.py::RiskLevel, decidido pelo PolicyEngine) -> razão
# de atenção humana (missão M10 Fase 16). Só classifica o que a policy JÁ
# decidiu — nunca uma segunda regra de permissão.
_ATTENTION_REASON_BY_RISK = {"DESTRUCTIVE": "irreversible-action",
                             "PRIVILEGED": "policy-required", "EXTERNAL": "policy-required"}


def attention_reason(task) -> str:
    """Missão M10 Fase 16: classifica PORQUE a task está a pedir atenção
    humana — lê Step.risk/pending_confirmation já decididos pelo
    PolicyEngine (nunca inventa uma regra de permissão nova). 'material-
    ambiguity'/'unresolvable-uncertainty' vêm do próprio Executive State
    (open_questions/uncertainty), nunca da policy. String vazia quando não
    há nenhuma razão para interromper — a task pode continuar sozinha."""
    pc = task.pending_confirmation or {}
    if pc:
        return _ATTENTION_REASON_BY_RISK.get(pc.get("risk", ""), "policy-required")
    st = state(task)
    if st.get("uncertainty") == "CONFLICTING":
        return "unresolvable-uncertainty"
    if st.get("open_questions"):
        return "material-ambiguity"
    return ""


def proactive_origin(task) -> dict:
    """Missão M24: esta task nasceu de um watch? Devolve a proveniência
    estruturada (watch_id, tipo, gatilho, tipo de evidência, authority) ou {}
    para uma task do utilizador.

    Leitura pura de `task.context['proactive']`, escrito por agent/watch.py na
    criação — não é um segundo estado nem altera a semântica do goal: o goal
    continua a ser o pedido da task (M10 Fase 2). O que isto acrescenta é a
    resposta a "porque é que estou a fazer isto sem ninguém mo ter pedido
    agora", que o Executive precisa de saber para avaliar a incerteza com
    honestidade (a condição observada está em open_questions, e a evidência
    correspondente em agent/epistemic.py)."""
    ctx = task.context if isinstance(task.context, dict) else {}
    prov = ctx.get("proactive") or {}
    return dict(prov) if prov.get("origin") == "PROACTIVE" else {}


def should_stop(task) -> tuple[bool, str]:
    """Missão M10 Fase 15: pergunta directa — a LUNA deve parar agora? Não
    decide nada novo: lê TaskState.terminal (o mecanismo real de paragem já
    em runtime.py) + completion_state já sincronizado por
    sync_completion_from_task(). Os únicos loops de reparação (_self_review/
    _round_deliberation) já são bounded por desenho (uma ronda, orçamento de
    passos) — isto só torna a razão de parar visível, nunca continua "porque
    ainda pode melhorar"."""
    from .contracts import TaskState
    if task.status.terminal:
        return True, state(task).get("completion_state", "COMPLETE")
    if task.status == TaskState.WAITING_CONFIRMATION:
        return True, "BLOCKED"
    return False, "IN_PROGRESS"


def quality_gate_summary(task) -> dict:
    """Missão M10 Fase 17: resumo agregado do quality gate — NUNCA decide
    COMPLETED/FAILED (isso continua exclusivamente em AgentRuntime.run(), a
    partir de agent/validation.py::validate()). Só reflecte num único sítio
    os sinais que já existem: veredicto de validate(), completion_state,
    uncertainty, success_criteria declarados à partida (Fase 3). Sem segundo
    sistema de validação.

    Missão M29: os `success_criteria` deixam de ser só listados. Quando há
    verificação, cada critério vem com o estado com que foi verificado, e
    `unverified_criteria` nomeia os que ninguém provou — o resumo passa a
    distinguir "correu" de "está correcto"."""
    st = state(task)
    validation = task.validation or {}
    out = {
        "goal_satisfied": st.get("completion_state") == "COMPLETE",
        "success_criteria": list(st.get("success_criteria", [])),
        "validation_verdict": validation.get("verdict", ""),
        "uncertainty": st.get("uncertainty", "UNKNOWN"),
        "open_questions": list(st.get("open_questions", [])),
        "unresolved_checks": [c.get("detail", c.get("check", "")) for c in validation.get("checks", [])
                              if not c.get("ok", True)],
    }
    from .verification import criteria_summary
    out.update(criteria_summary(task))
    return out


def note_world_model_gap(task, facts: dict) -> str:
    """Missão M27: uma dependência conhecida do projeto que está EM BAIXO, ou
    cujo estado deixou de ser conhecido, vira pergunta em aberto.

    Mesmo mecanismo e mesma razão de note_modality_gap(): é `open_questions`,
    não um segundo sistema de bloqueio. O que se evita aqui é o falso estado
    corrente a entrar em silêncio no plano — uma dependência observada
    disponível há três dias não é uma dependência disponível, e planear como
    se fosse é exactamente o erro que M27 tem de tornar visível.

    Devolve a nota registada, ou "" quando não há lacuna."""
    if not facts or not facts.get("known"):
        return ""
    partes = []
    if facts.get("blocked"):
        partes.append("indisponível: " + ", ".join(sorted(d["name"] for d in facts["blocked"])))
    if facts.get("unknown"):
        partes.append("estado desconhecido: " +
                      ", ".join(sorted(d["name"] for d in facts["unknown"])))
    if not partes:
        return ""
    nota = ("dependências do projeto por confirmar (" + "; ".join(partes) +
            ") — o que depender delas fica por verificar")
    st = state(task)
    if nota not in st["open_questions"]:
        st["open_questions"].append(nota)
        st["last_updated"] = time.time()
    return nota


def note_modality_gap(task, modality_plan: dict) -> str:
    """Missão M26.1: uma modalidade EXIGIDA sem extractor disponível vira uma
    pergunta em aberto do Executive.

    Não é um mecanismo novo: é o mesmo `open_questions` de sempre, e é isso que
    faz `sync_completion_from_task()` recusar marcar COMPLETE em silêncio e
    `attention_reason()` dizer porquê. Sem isto, uma task que precisa de ver uma
    imagem e não tem com que a ler terminava como qualquer outra, e a resposta
    passava a ser inferência apresentada como leitura — a substituição
    silenciosa que o brief proíbe.

    Devolve a nota registada, ou "" quando não há lacuna."""
    if not modality_plan or not modality_plan.get("blocked"):
        return ""
    nota = ("modalidade sem extractor disponível: " +
            (modality_plan.get("reason") or ", ".join(modality_plan["blocked"])) +
            " — o que depender desta modalidade fica por verificar")
    st = state(task)
    if nota not in st["open_questions"]:
        st["open_questions"].append(nota)
        st["last_updated"] = time.time()
    return nota


def required_capabilities(task) -> list[str]:
    """Missão M10 Fase 14: o Executive só DECLARA/LÊ capabilities já resolvidas
    por agent/routing.py::route() (persistidas em task.context['routed'] por
    AgentRuntime.run(), antes de qualquer plano) — nunca escolhe modelo, nunca
    reimplementa routing. Model/placement continuam exclusivamente resolvidos
    por agent/broker.py::decide() (task.context['exec_plan']); tool/permissão
    continuam exclusivamente em agent/tools.py/agent/policy.py."""
    return list((task.context.get("routed") or {}).get("capabilities", []))


def capability_readiness(task, config) -> dict:
    """Missão M11 Fase 14/16: "já sei o suficiente?" — cruza as capabilities
    já exigidas por required_capabilities() com o World Model
    (agent/world.py::snapshot()/capability_providers()) para saber se cada
    uma tem um provider REALMENTE disponível agora (não só metadata
    estática do catálogo). Só informa (Fase 17): não escolhe modelo, não
    despoleta fallback sozinho — fica disponível para o Executive/CLI
    decidirem o que fazer com a lacuna. Sem chamada LLM; o único custo é o
    snapshot do World Model (cacheado, TTL configurável).

    Vocabulário de capabilities (routing.py::CAPABILITIES) e do MODEL-CATALOG
    não coincidem por completo (auditoria M11 Fase 0): OSINT/STUDY/PM/CONTENT
    não têm entrada especializada própria — são servidas pelo modelo GENERAL,
    sem gap real. Por isso só entra em `missing` uma capability que TEM
    provider(es) no catálogo mas nenhum instalado agora — zero providers no
    catálogo não é "em falta", é "sem modelo especializado, cai no GENERAL"."""
    from .world import capability_providers, snapshot
    snap = snapshot(config)
    caps = {}
    missing = []
    for cap in required_capabilities(task):
        result = capability_providers(cap, snap)
        caps[cap] = result
        if result["providers"] and not result["any_available"]:
            missing.append(cap)
    _register_machine_claims(task, snap)
    return {"capabilities": caps, "missing": missing, "all_ready": not missing}


def _register_machine_claims(task, snap) -> None:
    """Missão M12 Fase 16/17: cada máquina do World Model (M11) vira um claim
    epistémico explicável — "MACHINE UM790 availability" com a sua própria
    evidência WORLD_OBSERVATION, nunca duplicando ServiceState/MachineState.
    Idempotente: a MESMA observação em cache (snapshot() reusa até ao TTL) não
    infla `supporting` artificialmente — só uma observação genuinamente NOVA
    (observed_at diferente) conta como corroboração."""
    from .epistemic import add_evidence_to_claim, claim_from_world_service, find_claim, state as epi_state
    for mid, m in snap.machines.items():
        subject = f"MACHINE {mid} availability"
        service = {**m.to_dict(), "state": m.availability}
        existing = find_claim(task, subject=subject)
        if not existing:
            claim_from_world_service(task, service, subject=subject, value=m.availability)
            continue
        last_ev_id = existing["evidence_ids"][-1] if existing["evidence_ids"] else None
        last_ev = epi_state(task)["evidence"].get(last_ev_id) if last_ev_id else None
        if last_ev and last_ev["observed_at"] == m.observed_at:
            continue    # mesma observação em cache — nunca conta duas vezes
        from .epistemic import register_evidence
        ev = register_evidence(task, type="WORLD_OBSERVATION", source=f"world:{mid}",
                               reference=m.source, source_quality="DIRECT_OBSERVATION",
                               provenance={"state": m.availability}, observed_at=m.observed_at)
        existing["value"] = m.availability
        add_evidence_to_claim(task, existing["id"], ev["id"])


def execution_strategy(task) -> dict:
    """Missão M10 Fase 13: LEITURA do que o Broker/decide_team()/JobManager já
    decidiram — nunca uma segunda decisão. As 8 categorias do brief (DIRECT/
    LIGHT TEAM/SPECIALIST TEAM/DEEP TEAM/BACKGROUND JOB/INTERACTIVE/OFFLINE/
    ONLINE) não são mutuamente exclusivas: são 3 eixos independentes já
    decididos algures — composition (Broker + decide_team), mode (JobManager),
    placement (Broker). `decide_team()` continua o único sítio que decide
    composição; NENHUM sinal novo (uncertainty/ambiguity/conflicting-evidence/
    task-impact/compute) foi adicionado à sua decisão nesta missão — a M9 já
    mediu que os 7 workloads testados não mostraram ganho mensurável ao
    activar equipas maiores, e esta missão não repete essa aposta sem provar
    primeiro que vale o custo (ver Fase 22)."""
    exec_plan = task.context.get("exec_plan") or {}
    mode = exec_plan.get("mode", "")
    n_roles = len((task.context.get("team") or {}).get("agents") or []) or exec_plan.get("agents", 1)
    if not task.context.get("team_mode"):
        composition = "DIRECT"
    elif n_roles <= 3:
        composition = "LIGHT_TEAM"
    elif mode == "DEEP":
        composition = "DEEP_TEAM"
    else:
        composition = "SPECIALIST_TEAM"
    return {
        "composition": composition,
        "mode": "BACKGROUND_JOB" if task.context.get("job") else "INTERACTIVE",
        "placement": "OFFLINE" if exec_plan.get("placement", "LOCAL") == "LOCAL" else "ONLINE",
    }


def plan_progress(task) -> dict:
    """Missão M10 Fase 11: leitura agregada do progresso — NÃO um estado novo
    persistido (Task.plan/Task.steps continuam a ser a fonte única; auditoria
    M10 Fase 0 confirmou que o resume já usa campos estruturados, nunca
    transcript). Os itens de Task.plan são texto solto do planner
    (agent/planner.py), sem correspondência garantida 1:1 com Task.steps (uma
    tool call pode cobrir vários itens do plano ou vice-versa) — por isso só
    reporta CONTAGENS reais, nunca uma correspondência item-a-item inventada."""
    steps = task.steps
    return {
        "plan_items": len(task.plan),
        "steps_total": len(steps),
        "steps_done": sum(1 for s in steps if s.status.value == "DONE"),
        "steps_failed_unrecovered": sum(1 for s in steps if s.ok is False and s.status.value == "FAILED"),
        "blocked": task.pending_confirmation is not None,
    }


def record_replan(task, *, reason: str) -> None:
    """Missão M10 Fase 12: torna visível que uma ronda de reparação/
    replaneamento ocorreu — NÃO decide nem executa nada (isso continua em
    AgentRuntime._self_review() e agent/team.py::_round_deliberation(), que já
    preservam trabalho concluído/evidência válida por desenho, nunca reiniciam
    do zero). Só regista, para observabilidade e para o quality gate saber que
    o resultado final passou por pelo menos uma correcção."""
    st = state(task)
    st["recovery_actions"].append({"reason": reason[:200], "ts": time.time()})
    st["last_updated"] = time.time()


def update_phase(task, phase: str, *, next_action: str = "") -> None:
    st = state(task)
    st["current_phase"] = phase
    if next_action:
        st["next_action"] = next_action
    st["last_updated"] = time.time()


def sync_completion_from_task(task) -> None:
    """Missão M10 Fase 15 (versão mínima): traduz TaskState + veredicto de
    validate() para completion_state — nunca decide por si, só espelha a
    decisão já tomada em runtime.py/validation.py (sem segundo gate).

    O downgrade CONFLICTING/UNCERTAIN só se aplica quando completion_state
    partiu de COMPLETE (verdict PASS/EXECUTED) — para PARTIAL/FAILED não há
    "COMPLETE em silêncio" a mascarar, por isso completion_state fica como
    está. `uncertainty` (abaixo, incondicional) continua a reflectir
    CONFLICTING correctamente em qualquer veredicto."""
    from .contracts import TaskState
    st = state(task)
    verdict = (task.validation or {}).get("verdict", "")
    if task.status == TaskState.COMPLETED:
        st["completion_state"] = _VERDICT_TO_COMPLETION.get(verdict, "COMPLETE")
        # Nunca COMPLETE em silêncio com ambiguidade/conflito por resolver.
        # Mesma ordem de severidade de assess_uncertainty(): conflito aberto
        # (Fase 15, sem VERIFIER para o resolver com evidência determinística)
        # pesa mais do que uma pergunta em aberto (Fase 9/17) — por isso o
        # conflito é verificado primeiro, independentemente do resultado do
        # downgrade anterior.
        if st["completion_state"] == "COMPLETE":
            conflicts = (task.context.get("team") or {}).get("conflicts", [])
            # missão M13 Fase 7 (final answer gate): uma resposta cuja claim
            # epistémica ficou CONFLICTING nunca é COMPLETE em silêncio —
            # mesmo downgrade que já existia para conflitos da equipa, agora
            # também para o claim da própria resposta final.
            from .epistemic import find_claim
            answer_claim = find_claim(task, subject=task.request)
            if (any(c.get("status") == "OPEN" for c in conflicts)
                    or (answer_claim and answer_claim["status"] == "CONFLICTING")):
                st["completion_state"] = "CONFLICTING"
            elif st.get("open_questions"):
                st["completion_state"] = "UNCERTAIN"
        # missão M29: até aqui, `success_criteria` eram texto LISTADO e nunca
        # verificado — um veredicto EXECUTED, cujas próprias limitations dizem
        # "conteúdo NÃO verificado independentemente", chegava a COMPLETE com
        # o critério declarado por provar. Se M29 correu nesta task, quem
        # decide COMPLETE é a verificação dos critérios, não o facto de os
        # passos terem corrido. Sem estado de verificação, nada muda.
        if st["completion_state"] == "COMPLETE":
            from .verification import verification_completion
            v = verification_completion(task)
            if v is not None and v["completion_state"] != "COMPLETE":
                st["completion_state"] = v["completion_state"]
                st["verification_reason"] = v["reason"]
    elif task.status == TaskState.FAILED:
        st["completion_state"] = "FAILED"
    elif task.status in (TaskState.WAITING_CONFIRMATION, TaskState.PAUSED):
        st["completion_state"] = "BLOCKED"
    elif task.status == TaskState.CANCELLED:
        st["completion_state"] = "BLOCKED"
    else:
        st["completion_state"] = "IN_PROGRESS"
    st["uncertainty"] = assess_uncertainty(task)
    st["last_updated"] = time.time()


def recall_memory(task, memory_store, *, query: str = "") -> list[dict]:
    """M14 Fase 20: "o que já sabemos?" sem chamada LLM — consulta
    directamente a MESMA agent/memory.py::MemoryStore do runtime, scoped ao
    projecto da task (nunca outro projecto). `query` por omissão é o pedido
    actual. Cada entrada inclui `freshness` (agent/memory.py::freshness()),
    para o Executive/CLI distinguirem "ainda válido" de "provavelmente
    desactualizado" sem reimplementar a lógica de expiração."""
    if memory_store is None:
        return []
    project_id = getattr(task, "project", "") or ""
    if not project_id:
        return []
    from .memory import freshness as _freshness
    try:
        chunks = memory_store.search(query or task.request, project_id=project_id)
    except Exception:
        return []
    out = []
    for c in chunks:
        prov = c.provenance()
        # search() só devolve status=ACTIVE (agent/memory.py::MemoryStore.search()
        # já filtra), por isso mem_status vazio (RAG/documentos, sem este
        # conceito) é tratado como ACTIVE para efeitos de freshness — nunca
        # como STALE por omissão de um campo que não se aplica.
        pl = {"created_at": c.created_at, "expires_at": c.expires_at,
             "status": prov.get("mem_status") or "ACTIVE"}
        out.append({"content": c.text, "confidence": prov.get("confidence", ""),
                   "freshness": _freshness(pl), "provenance": prov})
    return out


def known_procedure_for(task, skill_registry, *, route=None) -> Optional[dict]:
    """M15 Fase 23: "já tenho um procedimento validado para isto?" — consulta
    directamente a colecção `ai_skills` (agent/skill_governance.py::
    recommend_skill), nunca o transcript histórico inteiro. Só devolve
    skills ACTIVE (já com pelo menos uma reutilização validada, Fase 5);
    CANDIDATE fica de fora — ainda não é conhecimento suficientemente
    estabelecido para o Executive o apresentar como "procedimento conhecido"."""
    if skill_registry is None:
        return None
    from .skill_governance import recommend_skill
    from .routing import route as _route_fn
    r = route or _route_fn(task.request)
    return recommend_skill(task, skill_registry, route=r)
