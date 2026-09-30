"""LUNA SKILL GOVERNANCE (missão M15): a política de QUANDO uma skill nasce,
reforça, promove, degrada — nunca o schema/storage (isso é
`agent/skills.py`), mesma separação já estabelecida entre
`agent/memory_governance.py` e `agent/memory.py` (M14).

    TASK COMPLETED + validada
     -> skill_candidate_from_task()      (Fase 3/4: extracção determinística)
     -> gate de directiva/segredo/epistémico   (Fase 6/25, reusa M13/M14)
     -> find_matching_skill()             (Fase 8/9/23: já existe procedimento p/ isto?)
     -> reforça (mesma skill) OU cria CANDIDATE nova OU versiona (Fase 17)
     -> promove a ACTIVE só com reutilização validada (Fase 5)
     -> agent/skills.py::SkillRegistry    (único ponto de escrita)

DO NOT STORE BY DEFAULT continua a aplicar-se (mesmo princípio da M14): a
maioria das tasks não produz skill nenhuma — só quando há validação
determinística real (Fase 14) e, para domínios factuais, uma claim
epistémica que não seja CONFLICTING/UNKNOWN (Fase 6)."""
from __future__ import annotations

import difflib
import time
from dataclasses import dataclass
from typing import Optional

from .knowledge import Scope, looks_secret, redact_secrets
from .memory_governance import interpret_memory_directive
from .skills import (Skill, SkillRegistry, SecretInSkill, SkillError,
                     looks_like_secret_in_skill, ACTIVATION_THRESHOLD)

# Fase 6: mesmo conjunto de status epistémicos "fracos" da M13/M14 — nunca
# promove/cria a partir de CONFLICTING/UNKNOWN quando uma claim de resposta
# existe para o domínio.
_WEAK_EPISTEMIC_STATUS = {"CONFLICTING", "UNKNOWN"}

# Fase 5: "não fixar obrigatoriamente 3 vezes" — 2ª reutilização VALIDADA
# (success_count chega a 2, sem nenhuma falha registada) é suficiente para
# ACTIVE. Ponto de partida documentado, não uma lei física; ver Limitações.
# Limiar em agent/skills.py::ACTIVATION_THRESHOLD (fonte única; gate também no
# ponto de mutação set_status).

# Fase 17: procedimento "materialmente diferente" o suficiente para merecer
# nova versão em vez de reforçar a existente — texto do procedimento
# conjunto, mesma métrica de M14 (difflib), limiar mais permissivo porque
# procedimentos reais variam mais em redacção do que factos.
_VERSION_SIMILARITY_THRESHOLD = 0.6

# Fase 9/23: score mínimo de correspondência semântica para considerar uma
# skill existente "a mesma". O reranker real (agent/knowledge.py, cross-
# encoder via rerank_url) devolve um score NÃO limitado a [0,1] — é um logit
# de relevância, não uma similaridade de cosseno. Medido contra o Qdrant real
# (missão M15 Fase 27): um par quase-idêntico de texto pontua ~0.46/1.6-1.9,
# pares sem sobreposição lexical pontuam negativo (-0.8 a -3.5). Um threshold
# de 0.5 (assumido inicialmente como se fosse [0,1]) rejeitava até
# correspondências quase-idênticas — corrigido para 0.0 (fronteira natural
# "o reranker considera isto relevante" vs "não considera"), não recalibrado
# extensivamente contra tráfego de produção real (ver Limitações em
# docs/LUNA-SKILLS.md).
_MATCH_SCORE_THRESHOLD = 0.0


@dataclass
class SkillDecision:
    action: str            # CREATE | REINFORCE | VERSION | REJECT | SKIP
    reason: str
    skill: Optional[Skill] = None
    existing_id: str = ""


def _normalize(s: str) -> str:
    return " ".join((s or "").lower().split())


def _texts_equivalent(a: str, b: str, *, threshold: float) -> bool:
    an, bn = _normalize(a), _normalize(b)
    if not an or not bn:
        return False
    if an == bn:
        return True
    return difflib.SequenceMatcher(None, an, bn).ratio() >= threshold


def extract_procedure(task) -> list:
    """Fase 4: extracção DETERMINÍSTICA — nunca chain-of-thought, nunca o
    transcript inteiro. Só a sequência real de acções bem-sucedidas
    (`Step.tool`/`Step.description`, curto) + os checks de validação que
    passaram (a prova de que funcionou)."""
    from .contracts import StepStatus
    steps = []
    for s in getattr(task, "steps", []) or []:
        if getattr(s, "status", None) != StepStatus.DONE:
            continue
        tool = getattr(s, "tool", None) or "raciocínio"
        desc = (getattr(s, "description", "") or "").strip()[:100]
        line = f"{tool}: {desc}" if desc else tool
        steps.append(redact_secrets(line))
    for c in _content_checks(task):
        steps.append(redact_secrets(f"validar: {c.get('check', '')}"))
    return steps


def _content_checks(task) -> list:
    """Fase 14: só checks `level == "content"` contam como validação REAL
    (mesma distinção que agent/runtime.py já usa para 'entregável quebrado')
    — o check genérico "passos sem falha" (`level == "execution"`) corre em
    QUALQUER task, incluindo as puramente conversacionais/sem procedimento
    nenhum, e por si só não prova que algo reutilizável foi validado."""
    checks = (getattr(task, "validation", None) or {}).get("checks", [])
    return [c for c in checks if c.get("ok") and c.get("level") == "content"]


# Mesmo limiar de agent/memory_governance.py::_PROMOTABLE_EPISTEMIC_STATUS —
# a barra para "isto foi realmente validado" quando o domínio não tem checks
# de conteúdo próprios (agent/validation.py só os produz para código/media;
# RESEARCH/OSINT/DATA validam-se por evidência epistémica, não por
# py_compile/pytest — mesma distinção honesta já documentada em
# agent/validation.py: "não existe qualidade universal").
_STRONG_EPISTEMIC_STATUS = {"FACT", "EVIDENCE_SUPPORTED"}


def _has_real_validation(task) -> bool:
    """Fase 14 aplicado na CRIAÇÃO do candidato, não só na promoção a
    ACTIVE: real = check de CONTEÚDO (código/media) OU claim epistémica
    forte (pesquisa/OSINT/dados) — nunca o check genérico "passos sem
    falha", que corre em qualquer task e não prova nada."""
    if _content_checks(task):
        return True
    from .epistemic import find_claim
    claim = find_claim(task, subject=task.request)
    return claim is not None and claim.get("status") in _STRONG_EPISTEMIC_STATUS


def _validation_summary(task) -> str:
    passed = [c.get("check", "") for c in _content_checks(task)]
    if passed:
        return "confirma-se com: " + ", ".join(passed)
    from .epistemic import find_claim
    claim = find_claim(task, subject=task.request)
    if claim is not None and claim.get("status") in _STRONG_EPISTEMIC_STATUS:
        n_ev = len(claim.get("evidence_ids", []))
        return f"confirma-se com: claim epistémico {claim['status']} ({n_ev} evidência(s))"
    return ""


def skill_candidate_from_task(task, *, route) -> Optional[Skill]:
    """Fase 3/4/6/7: task COMPLETED + validada -> Skill CANDIDATE (nunca
    ACTIVE directamente — Fase 5 exige reutilização). `route` é o MESMO
    `Route` já computado por agent/routing.py (Fase 10: nunca um modelo/
    capability inventados aqui). `description` é sempre PROCEDURAL ("como
    fazer X"), nunca o texto da resposta (Fase 7: nunca misturar com
    semantic memory)."""
    from .contracts import TaskState
    if task.status != TaskState.COMPLETED:
        return None
    verdict = (getattr(task, "validation", None) or {}).get("verdict", "")
    if verdict not in ("PASS", "EXECUTED"):
        return None
    project_id = getattr(task, "project", "") or ""
    if not project_id:
        return None
    if interpret_memory_directive(task.request) == "DO_NOT_STORE":
        return None
    from .contracts import StepStatus
    if not any(getattr(s, "status", None) == StepStatus.DONE for s in getattr(task, "steps", []) or []):
        return None   # sem passos reais executados: nada de procedural a extrair
    if not _has_real_validation(task):
        # Fase 14 aplicado já na criação do candidato, não só na promoção a
        # ACTIVE: sem validação REAL (conteúdo, ou evidência epistémica
        # forte quando o domínio não tem checks de conteúdo), não há prova
        # de que o procedimento produziu algo correcto — só de que "não
        # rebentou" (o check genérico "passos sem falha" corre sempre e não
        # conta).
        return None
    procedure = extract_procedure(task)
    if not procedure:
        return None   # nada de procedural para aprender (ex.: task só de chat/consulta)

    domain = getattr(route, "intent", "") or "GENERAL"
    from .epistemic import find_claim
    answer_claim = find_claim(task, subject=task.request)
    if answer_claim is not None and answer_claim["status"] in _WEAK_EPISTEMIC_STATUS:
        # Fase 6: a resposta que este procedimento produziu está CONFLICTING/
        # UNKNOWN — não faz sentido aprender "como chegar lá" quando "lá"
        # ainda não está resolvido.
        return None

    subject = redact_secrets(task.request[:160])
    return Skill(
        name=f"{domain.lower()}: {subject[:60]}",
        description=f"Procedimento validado para pedidos como: {subject}",
        procedure=procedure, domain=domain, project_id=project_id, scope=Scope.PROJECT,
        triggers=[domain] + list(getattr(route, "capabilities", []) or []),
        required_capabilities=[domain], required_tools=sorted({
            getattr(s, "tool", None) for s in getattr(task, "steps", []) or []
            if getattr(s, "tool", None)}),
        prerequisites=[], validation=redact_secrets(_validation_summary(task)),
        failure_modes=[], provenance=[task.id], status="CANDIDATE", success_count=1)


def find_matching_skill(task, registry: Optional[SkillRegistry], *,
                        domain: Optional[str] = None, status: Optional[str] = None,
                        min_score: float = _MATCH_SCORE_THRESHOLD) -> Optional[dict]:
    """Fase 8/9/23: "já tenho um procedimento para isto?" — correspondência
    SEMÂNTICA (embedding real via SkillRegistry.search(), nunca só keyword
    matching, Fase 8), filtrada por domain/status quando dado. Nunca consulta
    o transcript histórico — só a colecção `ai_skills`."""
    if registry is None:
        return None
    project_id = getattr(task, "project", "") or ""
    if not project_id:
        return None
    from .knowledge import KnowledgeUnavailable
    try:
        hits = registry.search(task.request, project_id=project_id, domain=domain, status=status)
    except KnowledgeUnavailable:
        return None
    except Exception:  # noqa: BLE001 - skill lookup nunca deve bloquear a task
        return None
    if not hits:
        return None
    best = hits[0]
    if best.score < min_score:
        return None
    skill_id = best.chunk_id
    if not skill_id:
        return None
    return registry.inspect(skill_id, project_id=project_id)


def recommend_skill(task, registry: Optional[SkillRegistry], *, route) -> Optional[dict]:
    """Fase 9/22: recomendação SILENCIOSA — nunca escolhe tools/policy/
    security mode por si só (Fase 9), só devolve a skill ACTIVE mais
    relevante (se houver) para o domínio desta task, para ser injectada como
    contexto consultivo (agent/runtime.py) ou consultada pelo Executive."""
    domain = getattr(route, "intent", "") or None
    return find_matching_skill(task, registry, domain=domain, status="ACTIVE")


def format_skill_advisory(skill: dict) -> str:
    """Fase 22/30: texto CONSULTIVO para o mesmo mecanismo de fence_untrusted()
    já usado por RAG/memória — nunca um comando a executar automaticamente,
    só referência que o planner/executor pode escolher seguir ou ignorar
    (sujeito sempre a ToolSpec/PolicyEngine como qualquer outro passo)."""
    lines = [f"Procedimento conhecido (skill {skill.get('status', '')}, "
             f"v{skill.get('version', 1)}, {skill.get('success_count', 0)} reutilizações "
             f"validadas): {skill.get('description', '')}"]
    for i, step in enumerate(skill.get("procedure", []), 1):
        lines.append(f"  {i}. {step}")
    if skill.get("validation"):
        lines.append(f"Validação esperada: {skill['validation']}")
    for fm in skill.get("failure_modes", []):
        lines.append(f"NÃO aplicar se: {fm}")
    return "\n".join(lines)


def evaluate_skill_candidate(skill: Skill, registry: SkillRegistry) -> SkillDecision:
    """Fase 3/5/6/17/25: pipeline de decisão. NUNCA chama
    registry.add()/reinforce() — só decide; `apply_skill_decision()` executa."""
    if looks_like_secret_in_skill(skill):
        return SkillDecision("REJECT", "padrão de segredo detectado (Fase 25)", skill)
    if not skill.procedure:
        return SkillDecision("REJECT", "sem procedimento extraído", skill)

    existing = find_matching_skill(
        _FakeTaskForMatch(skill), registry, domain=skill.domain,
        min_score=_MATCH_SCORE_THRESHOLD)
    if existing is None:
        return SkillDecision("CREATE", "novo procedimento validado, sem correspondência prévia", skill)

    existing_status = existing.get("status", "")
    if existing_status in ("REJECTED",):
        # já foi rejeitada antes com o mesmo procedimento — não ressuscitar
        # silenciosamente sem uma razão nova (aqui, a mesma razão de
        # correspondência textual chegaria à mesma rejeição).
        return SkillDecision("SKIP", "já existe uma skill REJECTED equivalente", skill,
                             existing_id=existing.get("skill_id", ""))

    existing_procedure_text = " ".join(existing.get("procedure", []) or [])
    new_procedure_text = " ".join(skill.procedure)
    if _texts_equivalent(existing_procedure_text, new_procedure_text,
                         threshold=_VERSION_SIMILARITY_THRESHOLD):
        return SkillDecision("REINFORCE", "mesmo procedimento reutilizado com sucesso (Fase 5)",
                             skill, existing_id=existing.get("skill_id", ""))
    return SkillDecision("VERSION", "mesmo trigger/domínio, procedimento mudou (Fase 17)",
                         skill, existing_id=existing.get("skill_id", ""))


class _FakeTaskForMatch:
    """Adaptador mínimo: find_matching_skill() espera um objecto com
    `.request`/`.project` — reutiliza-se aqui para procurar por
    `skill.description` em vez de duplicar a lógica de busca."""
    def __init__(self, skill: Skill):
        self.request = skill.description
        self.project = skill.project_id


def apply_skill_decision(decision: SkillDecision, registry: SkillRegistry, *,
                         task_id: str = "") -> Optional[dict]:
    """Único ponto de escrita automática em SkillRegistry — mesma disciplina
    de agent/memory_governance.py::promote()."""
    if decision.action in ("REJECT", "SKIP"):
        return None
    skill = decision.skill
    try:
        if decision.action == "CREATE":
            registry.add(skill)
            return registry.inspect(skill.id, project_id=skill.project_id)
        if decision.action == "REINFORCE":
            updated = registry.reinforce(decision.existing_id, skill.project_id, task_id=task_id)
            if updated and updated.get("success_count", 0) >= ACTIVATION_THRESHOLD \
                    and updated.get("failure_count", 0) == 0 and updated.get("status") == "CANDIDATE" \
                    and (updated.get("validation") or "").strip():
                # Fase 14: sem validação declarada, uma skill NUNCA chega a
                # ACTIVE, por muitas reutilizações que tenha — fica CANDIDATE
                # indefinidamente até haver um `validation` real.
                updated = registry.set_status(decision.existing_id, skill.project_id, "ACTIVE")
            return updated
        if decision.action == "VERSION":
            old = registry.inspect(decision.existing_id, project_id=skill.project_id)
            registry.set_status(decision.existing_id, skill.project_id, "SUPERSEDED")
            new_version = old.get("version", 1) + 1 if old else skill.version
            skill.version = new_version
            skill.supersedes = decision.existing_id
            skill.success_count = 1     # Fase 17/M13-blocker-lesson: nunca herdar evidência
            skill.failure_count = 0     # do procedimento ANTERIOR — a nova versão começa do zero
            registry.add(skill)
            return registry.inspect(skill.id, project_id=skill.project_id)
    except (SecretInSkill, SkillError):
        return None
    return None


def record_skill_used_outcome(task, *, matched_skill: dict, registry: SkillRegistry,
                              succeeded: bool) -> Optional[dict]:
    """Fase 16: quando uma skill foi realmente OFERECIDA a esta task
    (recommend_skill() encontrou uma), o desfecho real da task retro-alimenta
    a skill — sucesso reforça (mesmo caminho de evaluate/apply acima, via
    REINFORCE), falha degrada. Uma skill ACTIVE que falha desce a DEPRECATED
    (Fase 16: nunca fica ACTIVE indefinidamente depois de deixar de
    funcionar)."""
    skill_id = matched_skill.get("skill_id", "")
    project_id = matched_skill.get("project_id", "")
    if not skill_id or not project_id:
        return None
    if succeeded:
        return registry.reinforce(skill_id, project_id, task_id=getattr(task, "id", ""))
    # Fase 15: um falhanço real observado é o único sinal fidedigno de
    # "quando NÃO usar" — nunca inventamos modos de falha hipotéticos.
    note = redact_secrets(f"falhou em pedido como: {task.request[:120]}")
    updated = registry.record_failure(skill_id, project_id, note=note)
    if updated and updated.get("status") == "ACTIVE":
        updated = registry.set_status(skill_id, project_id, "DEPRECATED")
    return updated


def consider_skill_outcome(task, registry: Optional[SkillRegistry], *, route) -> Optional[dict]:
    """Ponto de integração único chamado por agent/runtime.py::run() (mesmo
    `finally`, depois de agent/memory_governance.py::consider_task_outcome —
    Fase 3 continua sujeita ao MESMO 'DO NOT STORE BY DEFAULT': a maioria das
    tasks não produz nem reforça skill nenhuma."""
    if registry is None or not isinstance(getattr(task, "context", None), dict):
        return None
    from .contracts import TaskState
    # Fase 15/16: só COMPLETED/FAILED são desfechos REAIS do procedimento —
    # WAITING_CONFIRMATION/PAUSED/CANCELLED são estados normais do fluxo de
    # autonomia (ex.: passo intrusivo à espera de aprovação humana), nunca
    # uma falha do procedimento em si. Mesmo guard que
    # agent/memory_governance.py::consider_task_outcome() já aplica — sem
    # ele, uma pausa de rotina degradava uma skill ACTIVE para DEPRECATED
    # por um evento sem qualquer relação com a qualidade do procedimento
    # (achado real do verifier, missão M15).
    if task.status not in (TaskState.COMPLETED, TaskState.FAILED):
        return None
    matched = task.context.get("skill", {}).get("recommended")
    if matched:
        record_skill_used_outcome(task, matched_skill=matched, registry=registry,
                                  succeeded=(task.status == TaskState.COMPLETED))
    candidate = skill_candidate_from_task(task, route=route)
    if candidate is None:
        return None
    decision = evaluate_skill_candidate(candidate, registry)
    return apply_skill_decision(decision, registry, task_id=task.id)
