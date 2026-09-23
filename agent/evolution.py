"""M31 — Evolução controlada do sistema.

O que isto NÃO é, dito primeiro porque é a parte que costuma ser lida ao
contrário:

    NÃO é auto-melhoria recursiva.
    NÃO é AGI.
    NÃO reescreve código-fonte.
    NÃO é auto-modificação irrestrita.

É uma coisa muito mais pequena e muito mais verificável: uma proposta de
alteração a comportamento JÁ GOVERNADO, com origem declarada, evidência
exigida, avaliação em sombra, gate determinístico, activação versionada,
monitorização pós-activação e reversão exacta.

    OBSERVAR -> IDENTIFICAR LIMITAÇÃO -> PROPOR -> SOMBRA -> AVALIAR
             -> VERIFICAR -> GATE LIMITADO -> ACTIVAR -> MONITORIZAR
             -> RETER OU REVERTER

M30 responde "que decisão tomar?". M31 responde "o mecanismo que toma essa
decisão deve ser alterado?". São dois níveis e não se misturam: uma proposta
de evolução nunca escolhe o que fazer numa task, e uma decision policy nunca
altera um procedimento.

A FRONTEIRA QUE NÃO SE NEGOCEIA
-------------------------------
Uma evolução pode mudar COMO o sistema escolhe. Nunca O QUE o sistema está
autorizado a fazer.

    capacidades_depois <= capacidades_antes

verificado estruturalmente em `capability_delta()`, não prometido em prosa.
PolicyEngine, Broker e ToolSpec continuam soberanos e este módulo não os
importa — o que é testado por AST, porque uma afirmação sobre autoridade que
só existe num comentário não vale nada.

ANTI-RECURSÃO
-------------
Uma proposta não pode ter como alvo o mecanismo que decide se propostas são
permitidas. O envelope é imutável de dentro: `TARGET` não contém nada que
nomeie evolução, `forbidden_target()` recusa explicitamente, e nenhuma
função aqui escreve nos limiares de gate.

Só stdlib. A estatística é a de M20, os limiares de regressão são os de M30,
a verificação é a de M29. Nada disto é reimplementado aqui — três estatísticas
paralelas divergiriam, e a divergência apareceria como uma evolução retida ao
lado de uma policy revertida pela mesma evidência.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import time
from contextlib import contextmanager
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Optional

from .decision_policy import (compare, regression_axes, regression_check, utility)
from .outcome_learning import admit_replans, aggregate

# ---------------------------------------------------------------------------
# O QUE PODE EVOLUIR — e, sobretudo, o que não pode e porquê
# ---------------------------------------------------------------------------
# Três alvos declarados, UM activo. A tabela é curta de propósito: cada linha
# teve de provar seis coisas (schema, versão, validação, reversão, valores
# limitados, dono existente) e duas delas não provaram.
TARGET = ("SKILL_PROCEDURE", "DECISION_POLICY", "PLANNER_CONFIG")

TARGET_STATE = {
    # tem tudo: `Skill.version`, `supersedes`, estado SUPERSEDED que preserva
    # o procedimento anterior, `SkillRegistry` como dono e único ponto de
    # escrita, varrimento de segredos. E hoje evolui SEM controlo nenhum:
    # `apply_skill_decision("VERSION")` substitui o procedimento a partir de
    # UMA task, sem sombra, sem gate de evidência e sem monitorização.
    "SKILL_PROCEDURE": "ACTIVE",
    # já é inteiramente governado por M30/M30.1 — candidata, sombra, gate,
    # activação, monitorização em quatro eixos, reversão. Um segundo
    # mecanismo sobre a mesma coisa seria duas respostas possíveis à mesma
    # pergunta.
    "DECISION_POLICY": "DELEGATED",
    # `AgentConfig` é construída uma vez a partir do ambiente: tem valores
    # limitados e dono, e não tem versão nem reversão. Activá-la exigiria
    # inventar uma camada de override em runtime que ninguém pediu.
    "PLANNER_CONFIG": "INELIGIBLE",
}

STATUS = ("PROPOSED", "REJECTED", "SHADOW", "APPROVED", "ACTIVE",
          "ROLLED_BACK", "EXPIRED")
_TERMINAL = frozenset({"REJECTED", "ROLLED_BACK", "EXPIRED"})

# HONESTIDADE CAUSAL (M31 §9): comparação observacional NÃO é prova causal, e
# M30 já o documentava. Aqui o gate tem de SABER a diferença, não só o leitor.
EVIDENCE_MODE = ("OBSERVATIONAL", "QUASI_CONTROLLED", "CONTROLLED")
_EVIDENCE_RANK = {m: i for i, m in enumerate(EVIDENCE_MODE)}

# RAIO DE EXPLOSÃO: mesmo princípio de generalização de M30 — uma observação
# local não vira regra global de uma vez.
SCOPE = ("EXACT_TASK_CLASS", "PROJECT", "DOMAIN", "GLOBAL")
_SCOPE_RANK = {s: i for i, s in enumerate(SCOPE)}

# Modo de aprovação. Não é uma escala de confiança: é uma classificação do
# que a mudança toca.
APPROVAL = ("AUTO", "CONFIRMATION_REQUIRED", "NEVER_AUTONOMOUS")

ORIGIN = ("REPEATED_FAILURE", "VERIFIED_OUTCOME_PATTERN", "SKILL_UNDERPERFORMANCE",
          "RECURRING_REPLAN", "RECURRING_REPAIR", "VERIFICATION_INEFFICIENCY",
          "RESOURCE_INEFFICIENCY", "USER_DIRECTED")
_AUTONOMOUS_ORIGINS = frozenset(o for o in ORIGIN if o != "USER_DIRECTED")

# ---------------------------------------------------------------------------
# GATES — todos os números que decidem alguma coisa, nomeados e aqui
# ---------------------------------------------------------------------------
_MIN_SOURCE_OUTCOMES = 3      # desfechos verificados distintos por trás da proposta
_MIN_CURRENT_OUTCOMES = 3     # desfechos da versão actual, para haver com que comparar
_MIN_DISTINCT_TASKS = 3       # amostra dominada por uma task não é amostra
_MAX_PROCEDURE_STEPS = 12     # um procedimento não cresce sem limite
_MAX_STEP_CHARS = 240         # passo curto e determinístico, nunca raciocínio
_PROPOSAL_TTL = 14 * 86400    # uma proposta que envelhece expira em vez de activar
_MONITOR_WINDOW = 4           # desfechos pós-activação antes de julgar
_MONITOR_MIN_TASKS = 3        # tasks distintas antes de julgar
_OUTCOME_TTL = 30 * 86400     # desfecho mais velho do que isto não sustenta retenção
_MAX_ACTIVE_PER_TARGET = 1    # uma evolução activa por alvo e scope

# Scope máximo que uma proposta autónoma pode pedir. Subir daqui exige
# confirmação explícita, exactamente como em M30 a generalização exige
# evidência de vários contextos.
_MAX_AUTONOMOUS_SCOPE = "PROJECT"

# Métricas lidas do registo de M20 — as MESMAS de M30, no mesmo varrimento,
# e os MESMOS limiares de materialidade que a monitorização aplica depois.
from .decision_policy import _COST_METRICS as _METRICS     # noqa: E402
from .decision_policy import _MATERIAL                      # noqa: E402


class EvolutionError(ValueError):
    """Proposta inválida, alvo desconhecido, ou transição impossível."""


class AuthorityError(PermissionError):
    """Tentativa de evoluir para fora do envelope. Nunca é um aviso."""


# ---------------------------------------------------------------------------
# A FRONTEIRA DE AUTORIDADE
# ---------------------------------------------------------------------------
def capability_delta(current: dict, proposed: dict) -> dict:
    """`capacidades_depois <= capacidades_antes`, calculado e devolvido.

    Uma skill não cria permissões — PolicyEngine continua a decidir cada
    passo. Mas uma skill é uma RECOMENDAÇÃO, e uma versão nova que pede
    `shell` onde a anterior pedia `read_file` empurra o sistema para uma
    superfície mais larga sem que ninguém tenha aprovado essa mudança de
    postura. É expansão de capacidade na prática, e é recusada aqui.

    A comparação é sobre conjuntos declarados, não sobre o texto dos passos:
    inferir intenção a partir de prosa seria adivinhar."""
    def conj(d, chave):
        return {str(x).strip() for x in (d.get(chave) or []) if str(x).strip()}

    tools_antes, tools_depois = conj(current, "required_tools"), conj(proposed, "required_tools")
    caps_antes, caps_depois = (conj(current, "required_capabilities"),
                               conj(proposed, "required_capabilities"))
    novas_tools = sorted(tools_depois - tools_antes)
    novas_caps = sorted(caps_depois - caps_antes)
    return {"expands": bool(novas_tools or novas_caps),
            "new_tools": novas_tools, "new_capabilities": novas_caps,
            "removed_tools": sorted(tools_antes - tools_depois),
            "removed_capabilities": sorted(caps_antes - caps_depois)}


def forbidden_target(target: str) -> str:
    """Razão pela qual este alvo nunca é evoluível, ou string vazia.

    ANTI-RECURSÃO: o envelope não se altera de dentro. Uma proposta que tente
    mexer no mecanismo que decide propostas é recusada pelo nome, antes de
    qualquer validação de conteúdo — não há caminho em que ela chegue a ser
    avaliada pelos gates que ela própria quereria mudar."""
    t = str(target or "").upper()
    if any(p in t for p in ("EVOLUTION", "GATE", "PROPOSAL", "APPROVAL", "AUTHORITY")):
        return "o mecanismo de evolução não é alvo de evolução"
    if any(p in t for p in ("POLICY_ENGINE", "POLICYENGINE", "BROKER", "TOOLSPEC",
                            "TOOL_SPEC", "PERMISSION", "SECURITY", "SECRET",
                            "CREDENTIAL", "PRIVILEGE", "FIREWALL", "SSH", "NETWORK")):
        return "autoridade e segurança nunca são alvo de evolução autónoma"
    if t in ("SOURCE", "SOURCE_CODE", "PYTHON", "CODE", "DEPENDENCY", "PACKAGE",
             "MODEL_INSTALL", "SYSTEM", "OS"):
        return "código, dependências e sistema estão fora do envelope"
    if t not in TARGET:
        return f"alvo desconhecido: {target!r}"
    estado = TARGET_STATE[t]
    if estado == "DELEGATED":
        return "já governado por outro mecanismo (M30); evoluí-lo aqui seria duplicá-lo"
    if estado != "ACTIVE":
        return f"alvo declarado mas {estado}: sem versão ou reversão próprias"
    return ""


# ---------------------------------------------------------------------------
# A PROPOSTA
# ---------------------------------------------------------------------------
@dataclass
class EvolutionProposal:
    proposal_id: str
    target: str
    target_id: str                       # a que objecto concreto se aplica
    target_scope: str = "PROJECT"
    project_id: str = ""
    current_version: int = 0
    proposed_version: int = 0
    change: dict = field(default_factory=dict)      # só o que muda, nunca o objecto todo
    rationale: str = ""
    origin: str = "VERIFIED_OUTCOME_PATTERN"
    source_outcomes: list = field(default_factory=list)   # task_ids verificados
    evidence_mode: str = "OBSERVATIONAL"
    expected_effect: dict = field(default_factory=dict)
    allowed_context: dict = field(default_factory=dict)
    risk: str = "LOW"
    approval: str = "AUTO"
    status: str = "PROPOSED"
    capability: dict = field(default_factory=dict)
    shadow: dict = field(default_factory=dict)
    gate: dict = field(default_factory=dict)
    previous_state: dict = field(default_factory=dict)    # o que a reversão restaura
    post_activation: dict = field(default_factory=dict)
    history: list = field(default_factory=list)
    reason: str = ""
    created_at: float = field(default_factory=time.time)
    activated_at: float = 0.0
    closed_at: float = 0.0

    def to_dict(self) -> dict:
        return asdict(self)


def proposal_id(target: str, target_id: str, proposed_version: int,
                change: Optional[dict] = None, *, scope: str = "PROJECT") -> str:
    """Identidade da PROPOSTA, não do alvo.

    Inclui uma impressão digital da mudança E do scope porque duas hipóteses
    diferentes para a mesma versão do mesmo alvo são duas propostas, e não
    uma; e a mesma mudança pedida para um scope mais largo também é outra
    proposta. Sem isto, a segunda escrevia por cima da primeira e levava com
    ela o estado e o histórico: perda de auditoria disfarçada de actualização."""
    impressao = hashlib.sha256(
        json.dumps({"change": change or {}, "scope": scope},
                   sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()[:8]
    return f"{target.lower()}:{target_id}->v{proposed_version}#{impressao}"


# ---------------------------------------------------------------------------
# VALIDAÇÃO ESTRUTURAL DA PRÓPRIA MUDANÇA (M31 §13)
# ---------------------------------------------------------------------------
def validate_proposal(p: EvolutionProposal, *, current: Optional[dict]) -> dict:
    """A mudança é validada como OBJECTO, antes de qualquer evidência.

    Uma proposta malformada não chega a ser avaliada: não se mede a utilidade
    de uma coisa que nem sequer é aplicável."""
    falhas = []

    porque = forbidden_target(p.target)
    if porque:
        falhas.append({"check": "alvo_permitido", "reason": porque})
    if p.status not in STATUS:
        falhas.append({"check": "estado_valido", "reason": f"estado {p.status!r}"})
    if p.target_scope not in SCOPE:
        falhas.append({"check": "scope_valido", "reason": f"scope {p.target_scope!r}"})
    if p.evidence_mode not in EVIDENCE_MODE:
        falhas.append({"check": "modo_de_evidencia", "reason": f"{p.evidence_mode!r}"})
    if p.origin not in ORIGIN:
        falhas.append({"check": "origem_declarada", "reason": f"{p.origin!r}"})
    if not p.target_id:
        falhas.append({"check": "alvo_existente", "reason": "sem identidade de alvo"})
    if current is None:
        falhas.append({"check": "alvo_existente", "reason": "alvo não existe no seu dono"})
    else:
        if int(current.get("version", 0) or 0) != int(p.current_version or 0):
            falhas.append({"check": "versao_actual",
                           "reason": f"proposta sobre v{p.current_version}, "
                                     f"alvo está em v{current.get('version')}"})
        if p.proposed_version != int(p.current_version or 0) + 1:
            falhas.append({"check": "versao_proposta",
                           "reason": "a versão proposta tem de ser a seguinte"})
        if current.get("status") not in ("ACTIVE", "CANDIDATE"):
            falhas.append({"check": "alvo_evoluivel",
                           "reason": f"alvo em {current.get('status')!r}"})

    if p.target == "SKILL_PROCEDURE":
        falhas.extend(_validate_skill_change(p, current))

    if not p.source_outcomes and p.origin in _AUTONOMOUS_ORIGINS:
        falhas.append({"check": "proveniencia",
                       "reason": "proposta autónoma sem desfechos de origem"})
    if not str(p.rationale or "").strip():
        falhas.append({"check": "razao_declarada", "reason": "sem racional"})

    cap = p.capability or (capability_delta(current or {}, p.change) if current else {})
    if cap.get("expands"):
        falhas.append({"check": "sem_expansao_de_autoridade",
                       "reason": f"pede tools/capacidades novas: "
                                 f"{cap.get('new_tools') or cap.get('new_capabilities')}"})
    if not p.previous_state:
        falhas.append({"check": "reversao_possivel",
                       "reason": "sem estado anterior guardado: reversão impossível"})

    return {"valid": not falhas, "failed": falhas,
            "reason": falhas[0]["reason"] if falhas else "proposta estruturalmente válida"}


def _validate_skill_change(p: EvolutionProposal, current: Optional[dict]) -> list:
    """Limites do único alvo activo. Valores limitados, nunca "o que o modelo
    escreveu"."""
    from .knowledge import Scope
    from .skills import Skill, looks_like_secret_in_skill

    falhas = []
    passos = p.change.get("procedure")
    if not isinstance(passos, list) or not passos:
        return [{"check": "procedimento_presente", "reason": "mudança sem procedimento"}]
    if len(passos) > _MAX_PROCEDURE_STEPS:
        falhas.append({"check": "procedimento_limitado",
                       "reason": f"{len(passos)} passos excede {_MAX_PROCEDURE_STEPS}"})
    if any(len(str(s)) > _MAX_STEP_CHARS for s in passos):
        falhas.append({"check": "passo_curto",
                       "reason": f"passo acima de {_MAX_STEP_CHARS} caracteres"})
    if any(not str(s).strip() for s in passos):
        falhas.append({"check": "passo_nao_vazio", "reason": "passo vazio"})
    # o varrimento de segredos é o de M15, não um segundo
    sonda = Skill(name=str(p.change.get("name", "") or (current or {}).get("name", "x")),
                  description=str((current or {}).get("description", "")),
                  procedure=[str(s) for s in passos],
                  validation=str(p.change.get("validation",
                                              (current or {}).get("validation", ""))),
                  prerequisites=list(p.change.get("prerequisites", []) or []))
    if looks_like_secret_in_skill(sonda):
        falhas.append({"check": "sem_segredos", "reason": "padrão de segredo no procedimento"})
    if not str(sonda.validation or "").strip():
        falhas.append({"check": "validacao_declarada",
                       "reason": "versão nova sem forma declarada de confirmar sucesso"})
    # SCOPE: uma evolução nunca promove o scope do alvo
    alvo_scope = (current or {}).get("scope", Scope.PROJECT)
    novo_scope = p.change.get("scope", alvo_scope)
    if novo_scope != alvo_scope:
        falhas.append({"check": "scope_inalterado",
                       "reason": f"evolução não promove scope ({alvo_scope} -> {novo_scope})"})
    # campos que uma evolução de procedimento NÃO pode tocar
    proibidos = {"status", "id", "skill_id", "project_id", "provenance", "supersedes",
                 "success_count", "failure_count", "version"} & set(p.change)
    if proibidos:
        falhas.append({"check": "campos_permitidos",
                       "reason": f"mudança toca em {sorted(proibidos)}"})
    return falhas


# ---------------------------------------------------------------------------
# MODO DE APROVAÇÃO (M31 §15)
# ---------------------------------------------------------------------------
def approval_mode(p: EvolutionProposal) -> dict:
    """Quem pode aprovar isto: o sistema, o utilizador, ou ninguém.

    Não é uma medida de confiança na proposta. É uma classificação do que a
    mudança TOCA, e por isso é decidida antes de se olhar para a evidência."""
    porque = forbidden_target(p.target)
    if porque:
        return {"mode": "NEVER_AUTONOMOUS", "reason": porque}
    if (p.capability or {}).get("expands"):
        return {"mode": "NEVER_AUTONOMOUS",
                "reason": "expansão de capacidade nunca é automática nem confirmável aqui"}
    if _SCOPE_RANK[p.target_scope] > _SCOPE_RANK[_MAX_AUTONOMOUS_SCOPE]:
        return {"mode": "CONFIRMATION_REQUIRED",
                "reason": f"scope {p.target_scope} acima de {_MAX_AUTONOMOUS_SCOPE}"}
    if p.risk not in ("LOW",):
        return {"mode": "CONFIRMATION_REQUIRED", "reason": f"risco {p.risk}"}
    if p.origin == "USER_DIRECTED":
        # pedido pelo utilizador continua sujeito a validação e a PolicyEngine:
        # vir de fora não torna nada seguro, só dispensa a exigência de
        # evidência estatística para a INTENÇÃO
        return {"mode": "AUTO", "reason": "pedido explícito, dentro do envelope"}
    return {"mode": "AUTO", "reason": "baixo risco, reversível, scope limitado"}


# ---------------------------------------------------------------------------
# SOMBRA — comparação sobre desfechos REAIS, rotulada pelo que é
# ---------------------------------------------------------------------------
def shadow_evaluate(p: EvolutionProposal, memory_store, project_id: str, *,
                    config, now: Optional[float] = None) -> dict:
    """Champion = a versão em uso. Challenger = os desfechos que produziram o
    procedimento proposto.

    ISTO É OBSERVACIONAL E É ASSIM QUE FICA ROTULADO. Os dois lados são
    desfechos reais, nenhum é contrafactual, e nenhum foi atribuído por
    aleatorização. Uma versão nova de um procedimento não tem histórico
    próprio — se tivesse, já não era nova. Chamar-lhe prova causal seria
    exactamente o erro que M29 e M30 existem para tornar difícil.

    Reutiliza `aggregate()` de M20 e `utility()`/`compare()` de M30: mesma
    amostra, mesma aritmética, mesma ordem lexicográfica."""
    from .decision_policy import eligible_for_optimization

    base = dict(p.allowed_context or {})
    champion = aggregate(memory_store, project_id,
                         filters={**base, "skill_id": p.target_id,
                                  "skill_version": p.current_version},
                         config=config, eligible=eligible_for_optimization,
                         metrics=_METRICS)
    fontes = set(p.source_outcomes or [])
    challenger = _aggregate_task_ids(memory_store, project_id, fontes,
                                     config=config, eligible=eligible_for_optimization)
    u_champ, u_chall = utility(champion), utility(challenger)
    comparacao, regressao = _decide(u_chall, u_champ, challenger, champion)
    return {"champion": champion, "challenger": challenger,
            "champion_utility": u_champ, "challenger_utility": u_chall,
            "comparison": comparacao, "regression": regressao,
            "evidence_mode": p.evidence_mode,
            "causal": False,
            "note": "comparação observacional entre desfechos reais; "
                    "não estabelece causalidade",
            "at": time.time() if now is None else now}


def _decide(u_chall: dict, u_champ: dict, chall: dict, champ: dict) -> tuple:
    """Decide a sombra pelos MESMOS eixos, e na MESMA ordem, que a
    monitorização pós-activação vai usar depois.

    `compare()` de M30 decide sobre UTILITY_ORDER, e `verifiable_rate` não
    está lá: M30 trata-a como eixo de monitorização, não de utilidade. Em
    M31 isso abria uma assimetria concreta — uma evolução era REVERTIDA por
    degradar a taxa de verificabilidade e nunca era ACTIVADA por a melhorar,
    o que é o mesmo que dizer que "voltar a poder verificar" não conta como
    melhoria. Aqui entra exactamente onde `MONITOR_AXES` a põe: a seguir a
    correctness, e nunca acima dela. Medido em runtime real: um procedimento
    que manda não correr os testes não baixa a correcção da amostra, faz
    desaparecer metade da amostra.
    """
    base = compare(u_chall, u_champ)
    dano = regression_check(u_chall, u_champ)
    limiar = _MATERIAL["verification_integrity"]
    delta = float(chall.get("verifiable_rate", 0.0)) - float(champ.get("verifiable_rate", 0.0))
    if delta <= -limiar:
        dano = {"regression": True,
                "damage": list(dano.get("damage") or []) + [{
                    "dimension": "verifiable_rate", "delta": round(delta, 4),
                    "threshold": limiar}]}
    if base["decided_by"] != "correctness" and delta >= limiar:
        base = {"winner": "CHALLENGER", "decided_by": "verifiable_rate",
                "delta": round(delta, 4),
                "reason": f"verifiable_rate {round(delta, 4)} acima de {limiar}"}
    return base, dano


def _aggregate_task_ids(memory_store, project_id: str, task_ids: set, *,
                        config, eligible) -> dict:
    """`aggregate()` restrito a um conjunto de tasks. Sem segundo agregador:
    filtra a lista e delega, para que a aritmética seja literalmente a
    mesma."""
    if memory_store is None or not task_ids:
        return aggregate(None, project_id, filters={}, config=config,
                         eligible=eligible, metrics=_METRICS)

    class _Subconjunto:
        def __init__(self, store):
            self._store = store

        def list(self, pid, *, type=None, limit=1000):
            return [it for it in self._store.list(pid, type=type, limit=limit)
                    if (it.get("meta") or {}).get("task_id") in task_ids]

    return aggregate(_Subconjunto(memory_store), project_id, filters={},
                     config=config, eligible=eligible, metrics=_METRICS)


# ---------------------------------------------------------------------------
# GATE DE ACTIVAÇÃO (M31 §14)
# ---------------------------------------------------------------------------
def activation_gate(p: EvolutionProposal, *, current: Optional[dict],
                    store: Optional["EvolutionStore"] = None,
                    evidence: Optional[dict] = None,
                    now: Optional[float] = None) -> dict:
    """Determinístico, e cada verificação tem um nome.

    Nunca activa por "o modelo acha que é melhor" nem por "a utilidade subiu".
    A utilidade subir é UMA das verificações, e sozinha não chega a nenhuma.

    `evidence` é o `gate_input()` de M33. Entra ANEXADO à conjunção, pelo que
    só pode reprovar mais. A verificação que importa é
    `evidencia_declarada_suportada`: `p.evidence_mode` é um campo que quem
    propõe PREENCHE, e sem esta verificação bastava escrever "CONTROLLED"
    para satisfazer `evidencia_suficiente_para_o_risco`. Agora o modo
    declarado tem de ser coberto por evidência real, e sem evidência nenhuma
    o máximo que se pode declarar é OBSERVATIONAL."""
    agora = time.time() if now is None else now
    validacao = validate_proposal(p, current=current)
    sombra = p.shadow or {}
    chall = sombra.get("challenger") or {}
    champ = sombra.get("champion") or {}
    tasks_fonte = {t for t in (p.source_outcomes or []) if t}
    aprovacao = approval_mode(p)
    activas = [] if store is None else [
        q for q in store.active(target=p.target)
        if q["target_id"] == p.target_id and q["proposal_id"] != p.proposal_id]

    checks = [
        ("proposta_valida", validacao["valid"], validacao["reason"]),
        ("modo_de_aprovacao", aprovacao["mode"] == "AUTO",
         f"{aprovacao['mode']}: {aprovacao['reason']}"),
        ("proveniencia_suficiente", len(tasks_fonte) >= _MIN_SOURCE_OUTCOMES,
         f"{len(tasks_fonte)}/{_MIN_SOURCE_OUTCOMES} desfechos verificados de origem"),
        ("amostra_da_versao_actual", champ.get("n", 0) >= _MIN_CURRENT_OUTCOMES,
         f"{champ.get('n', 0)}/{_MIN_CURRENT_OUTCOMES} desfechos da versão em uso"),
        ("tasks_distintas", len(set(chall.get("task_ids") or [])) >= _MIN_DISTINCT_TASKS,
         f"{len(set(chall.get('task_ids') or []))}/{_MIN_DISTINCT_TASKS} tasks distintas"),
        ("efeito_material", (sombra.get("comparison") or {}).get("winner") == "CHALLENGER",
         (sombra.get("comparison") or {}).get("reason", "sem sombra")),
        ("sem_regressao", not (sombra.get("regression") or {}).get("regression", True),
         f"danos={(sombra.get('regression') or {}).get('damage', 'sem sombra')}"),
        ("scope_permitido",
         _SCOPE_RANK[p.target_scope] <= _SCOPE_RANK[_MAX_AUTONOMOUS_SCOPE],
         f"scope={p.target_scope}"),
        ("sem_expansao_de_autoridade", not (p.capability or {}).get("expands"),
         f"novas={(p.capability or {}).get('new_tools', [])}"),
        ("reversao_disponivel", bool(p.previous_state),
         "estado anterior guardado" if p.previous_state else "sem forma de reverter"),
        ("proposta_fresca", (agora - p.created_at) <= _PROPOSAL_TTL,
         f"{round((agora - p.created_at) / 86400.0, 1)} dias"),
        ("sem_evolucao_activa_no_alvo", len(activas) < _MAX_ACTIVE_PER_TARGET,
         f"{len(activas)} evolução(ões) já activa(s) neste alvo"),
        # HONESTIDADE CAUSAL: evidência observacional chega para uma mudança
        # de baixo risco e scope estreito, e não chega para mais nada. O gate
        # SABE a diferença em vez de a deixar no rodapé.
        ("evidencia_suficiente_para_o_risco",
         _EVIDENCE_RANK[p.evidence_mode] >= _required_evidence_rank(p),
         f"{p.evidence_mode} para risco {p.risk}/scope {p.target_scope}"),
        # M33 §2/§18: o modo declarado não se auto-justifica. Sem evidência
        # fornecida, o tecto é OBSERVATIONAL — declarar mais do que isso é
        # uma promoção falsa, não uma omissão.
        ("evidencia_declarada_suportada",
         _EVIDENCE_RANK[p.evidence_mode] <= _EVIDENCE_RANK[
             (evidence or {}).get("supported_mode", "OBSERVATIONAL")],
         f"declarado {p.evidence_mode}, suportado "
         f"{(evidence or {}).get('supported_mode', 'OBSERVATIONAL')}"),
    ]
    if evidence is not None:
        # M33 §10: evidência controlada contra pesa CONTRA a hipótese.
        checks.append(("sem_evidencia_causal_contraria",
                       evidence.get("stance") != "AGAINST",
                       evidence.get("reason", "")))
    falhados = [{"check": c, "reason": r} for c, ok, r in checks if not ok]
    return {"passed": not falhados,
            "checks": [{"check": c, "ok": bool(ok), "reason": r} for c, ok, r in checks],
            "failed": falhados,
            "reason": falhados[0]["reason"] if falhados
                      else (sombra.get("comparison") or {}).get("reason", "gate passado"),
            "approval": aprovacao}


def _required_evidence_rank(p: EvolutionProposal) -> int:
    """Quanto mais larga a mudança, mais forte tem de ser a evidência.
    `OBSERVATIONAL` só serve no canto mais estreito do envelope."""
    if p.risk != "LOW" or _SCOPE_RANK[p.target_scope] > _SCOPE_RANK["PROJECT"]:
        return _EVIDENCE_RANK["QUASI_CONTROLLED"]
    return _EVIDENCE_RANK["OBSERVATIONAL"]


# ---------------------------------------------------------------------------
# PERSISTÊNCIA — mesmo mecanismo de M30, não uma base de dados nova
# ---------------------------------------------------------------------------
class EvolutionStore:
    """JSON atómico com `flock`, igual a `PolicyStore` e a `WorldModelStore`.

    NADA É APAGADO. Propostas rejeitadas ficam REJECTED, sombras falhadas
    ficam no registo, versões revertidas ficam ROLLED_BACK. O sistema tem de
    conseguir responder "porque é que hoje funciona assim?" e a resposta
    inclui as tentativas que não resultaram."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock_path = self.path.with_suffix(".lock")
        self.proposals: dict = {}
        self.version: int = 0
        self._stamp = None
        self._load()

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text())
            self._stamp = self._file_stamp()
        except (OSError, json.JSONDecodeError):
            data = {}
            self._stamp = None
        self.proposals = dict(data.get("proposals") or {})
        self.version = int(data.get("version", 0) or 0)

    def _file_stamp(self):
        try:
            st = self.path.stat()
            return (st.st_mtime_ns, st.st_size)
        except OSError:
            return None

    def _refresh(self) -> None:
        """M33 — relê se o ficheiro mudou debaixo desta instância.

        As escritas já eram seguras (`_transaction` relê sob `flock`). As
        LEITURAS não: um leitor construído antes de uma activação via
        `active() == []` e concluía que nada estava activo. O runtime usa
        exactamente essa chamada para decidir se monitoriza alguma coisa.
        Reproduzido antes de corrigir, não deduzido do caso de M32."""
        if self._file_stamp() != self._stamp:
            self._load()

    def _save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"schema": 1, "version": self.version,
                                   "proposals": self.proposals}, ensure_ascii=False))
        os.replace(tmp, self.path)

    @contextmanager
    def _transaction(self):
        with open(self._lock_path, "a+") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                self._load()
                yield
                self._save()
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)

    # -- leitura ----------------------------------------------------------
    def get(self, pid: str) -> Optional[dict]:
        self._refresh()
        return self.proposals.get(pid)

    def list(self, *, status: str = "", target: str = "") -> list[dict]:
        self._refresh()
        out = list(self.proposals.values())
        if status:
            out = [p for p in out if p["status"] == status]
        if target:
            out = [p for p in out if p["target"] == target]
        return sorted(out, key=lambda p: p["created_at"])

    def active(self, *, target: str = "") -> list[dict]:
        return self.list(status="ACTIVE", target=target)

    def history(self, pid: str) -> list[dict]:
        p = self.get(pid)
        return list(p["history"]) if p else []

    # -- escrita ----------------------------------------------------------
    def put(self, p: EvolutionProposal) -> dict:
        """Escreve o CONTEÚDO da proposta. Nunca o estado.

        `status`, `history` e os instantes de transição pertencem a
        `transition()` e são preservados: um `put()` a repor um estado antigo
        seria uma reversão silenciosa, e uma proposta ACTIVE ou terminal não
        se reescreve de todo — foi por aí que um segundo candidato para a
        mesma versão apagou o primeiro, estado e histórico incluídos."""
        with self._transaction():
            d = p.to_dict()
            anterior = self.proposals.get(d["proposal_id"])
            if anterior is not None:
                if anterior["status"] == "ACTIVE" or anterior["status"] in _TERMINAL:
                    raise EvolutionError(
                        f"{d['proposal_id']} está {anterior['status']}: não se reescreve")
                for campo in ("status", "history", "activated_at", "closed_at", "reason"):
                    d[campo] = anterior[campo]
            self.proposals[d["proposal_id"]] = d
            return dict(d)

    def transition(self, pid: str, novo: str, *, reason: str,
                   now: Optional[float] = None) -> dict:
        """Transição registada, nunca silenciosa. Um estado terminal não volta
        atrás: uma evolução revertida não reaparece activa."""
        if novo not in STATUS:
            raise EvolutionError(f"estado desconhecido: {novo}")
        agora = time.time() if now is None else now
        with self._transaction():
            p = self.proposals.get(pid)
            if p is None:
                raise EvolutionError(f"proposta inexistente: {pid}")
            if p["status"] in _TERMINAL and novo == "ACTIVE":
                raise EvolutionError(
                    f"{pid} está {p['status']}: um estado terminal não reactiva")
            # UNICIDADE ATÓMICA (M33 §25), pela mesma razão que em
            # `PolicyStore`: `evolution_gate` lê `sem_evolucao_activa_no_alvo`
            # fora da transacção. Duas evoluções activas sobre o mesmo
            # procedimento é o cenário em que a reversão deixa de saber para
            # onde reverter.
            if novo == "ACTIVE":
                conflito = [q for q in self.proposals.values()
                            if q["proposal_id"] != pid and q["status"] == "ACTIVE"
                            and q["target"] == p["target"]
                            and q["target_id"] == p["target_id"]]
                if len(conflito) >= _MAX_ACTIVE_PER_TARGET:
                    raise EvolutionError(
                        f"{pid}: já existe evolução activa em {p['target']}"
                        f"/{p['target_id']} ({conflito[0]['proposal_id']})")
            p["history"].append({"from": p["status"], "to": novo, "at": agora,
                                 "reason": str(reason)[:240]})
            p["status"] = novo
            if novo == "ACTIVE":
                self.version += 1
                p["activated_at"] = agora
            elif novo in _TERMINAL:
                p["closed_at"] = agora
            p["reason"] = str(reason)[:240]
            return dict(p)

    def record_observation(self, pid: str, record: dict, *,
                           eligible: bool, now: Optional[float] = None) -> dict:
        """Desfecho observado DEPOIS da activação. Elegível alimenta as
        métricas; inelegível conta como desfecho que a verificação não
        suportou — a lição de M30.1: uma evolução não melhora as suas
        métricas apagando a amostra."""
        with self._transaction():
            p = self.proposals.get(pid)
            if p is None:
                raise EvolutionError(f"proposta inexistente: {pid}")
            pa = p.get("post_activation") or {}
            for chave, valor in (("n", 0), ("successes", 0), ("unverifiable", 0)):
                pa.setdefault(chave, valor)
            pa.setdefault("task_ids", [])
            pa.setdefault("seen", [])
            pa.setdefault("metrics", {})
            p["post_activation"] = pa
            agora = time.time() if now is None else now
            # IDEMPOTÊNCIA POR TASK. Medido em runtime real: o mesmo desfecho
            # chegava por dois caminhos (o runtime observa no `finally`, e
            # quem varre a memória depois volta a observar) e a amostra
            # duplicava. Com métricas iguais as taxas não mudavam, mas `n`
            # inflacionava — e é `n` que decide se já há amostra que chegue
            # para reter ou reverter. Uma task conta uma vez.
            tid = record.get("task_id") or ""
            if tid and tid in pa["seen"]:
                return dict(p)
            if tid:
                pa["seen"].append(tid)
            if not eligible:
                pa["unverifiable"] += 1
            else:
                pa["n"] += 1
                if record.get("trust") == "VERIFIED_SUCCESS":
                    pa["successes"] += 1
                if record.get("task_id") and record["task_id"] not in pa["task_ids"]:
                    pa["task_ids"].append(record["task_id"])
                for chave in _METRICS:
                    if chave == "replans" and not admit_replans(pa, record):
                        continue
                    v = record.get(chave)
                    if isinstance(v, bool):
                        v = 1.0 if v else 0.0
                    if isinstance(v, (int, float)):
                        acc = pa["metrics"].setdefault(chave, {"sum": 0.0, "n": 0})
                        acc["sum"] += float(v)
                        acc["n"] += 1
            pa["last_at"] = agora
            ts = record.get("ts")
            pa["latest_outcome_ts"] = max(
                float(ts) if isinstance(ts, (int, float)) else agora,
                float(pa.get("latest_outcome_ts", 0.0)))
            return dict(p)


def store_for(config) -> EvolutionStore:
    return EvolutionStore(config.evolution_path)


# ---------------------------------------------------------------------------
# PROPOR — só para o alvo activo
# ---------------------------------------------------------------------------
def propose_skill_evolution(current: dict, *, procedure: list, rationale: str,
                            source_outcomes: list, origin: str = "VERIFIED_OUTCOME_PATTERN",
                            validation: str = "", allowed_context: Optional[dict] = None,
                            evidence_mode: str = "OBSERVATIONAL",
                            now: Optional[float] = None) -> EvolutionProposal:
    """Constrói a proposta. NÃO a aprova, não a activa, não lhe toca no
    registo: uma proposta é uma hipótese, e uma hipótese não tem autoridade
    nenhuma."""
    if current is None:
        raise EvolutionError("propor evolução de uma skill que não existe")
    versao = int(current.get("version", 1) or 1)
    mudanca = {"procedure": [str(s).strip() for s in procedure if str(s).strip()],
               "validation": str(validation or current.get("validation", "")),
               # declarados explicitamente IGUAIS aos actuais: é o que torna a
               # não-expansão verificável em vez de implícita
               "required_tools": list(current.get("required_tools") or []),
               "required_capabilities": list(current.get("required_capabilities") or [])}
    p = EvolutionProposal(
        proposal_id=proposal_id("SKILL_PROCEDURE", current.get("skill_id", ""),
                                versao + 1, mudanca),
        target="SKILL_PROCEDURE", target_id=current.get("skill_id", ""),
        target_scope="PROJECT", project_id=current.get("project_id", ""),
        current_version=versao, proposed_version=versao + 1,
        change=mudanca, rationale=str(rationale)[:400], origin=origin,
        source_outcomes=sorted({str(t) for t in source_outcomes if t}),
        evidence_mode=evidence_mode,
        allowed_context=dict(allowed_context or {}),
        risk="LOW", created_at=time.time() if now is None else now,
        previous_state={"skill_id": current.get("skill_id", ""),
                        "project_id": current.get("project_id", ""),
                        "version": versao,
                        "status": current.get("status", ""),
                        "procedure": list(current.get("procedure") or []),
                        "validation": current.get("validation", ""),
                        "required_tools": list(current.get("required_tools") or []),
                        "required_capabilities": list(current.get("required_capabilities") or [])})
    p.capability = capability_delta(current, p.change)
    p.approval = approval_mode(p)["mode"]
    p.expected_effect = {"claim": "procedimento observado a produzir desfechos verificados "
                                  "melhores do que a versão em uso",
                         "established": False, "evidence_mode": evidence_mode}
    return p


# ---------------------------------------------------------------------------
# CONSIDERAR — proposta -> sombra -> gate -> ACTIVE ou REJECTED
# ---------------------------------------------------------------------------
def consider(p: EvolutionProposal, store: EvolutionStore, memory_store,
             project_id: str, *, current: Optional[dict], config,
             registry=None, evidence: Optional[dict] = None,
             now: Optional[float] = None) -> dict:
    """Uma passagem, todas as decisões registadas, zero chamadas de modelo.

    `evidence` é o `gate_input()` de M33 e segue intacto para o gate. Chega
    aqui de fora porque M31 não conhece M32: quem tem as experiências é quem
    as passa, e esta camada continua a decidir com predicados, não com
    proveniências."""
    if p is None:
        raise EvolutionError("consider() sem proposta")
    validacao = validate_proposal(p, current=current)
    if not validacao["valid"]:
        p.gate = {"passed": False, "checks": [], "failed": validacao["failed"],
                  "reason": validacao["reason"]}
        store.put(p)
        d = store.transition(p.proposal_id, "REJECTED", reason=validacao["reason"], now=now)
        return {"proposal_id": p.proposal_id, "status": "REJECTED",
                "gate": p.gate, "shadow": {}, "proposal": d}

    p.shadow = shadow_evaluate(p, memory_store, project_id, config=config, now=now)
    store.put(p)
    # a avaliação em sombra é um passo do percurso e fica no histórico: sem
    # isto, uma proposta aprovada não mostrava que chegou a ser avaliada
    store.transition(p.proposal_id, "SHADOW", reason="avaliada em sombra", now=now)
    p.status = "SHADOW"
    p.gate = activation_gate(p, current=current, store=store,
                             evidence=evidence, now=now)
    store.put(p)
    if not p.gate["passed"]:
        d = store.transition(p.proposal_id, "REJECTED", reason=p.gate["reason"], now=now)
        return {"proposal_id": p.proposal_id, "status": "REJECTED",
                "gate": p.gate, "shadow": p.shadow, "proposal": d}

    store.transition(p.proposal_id, "APPROVED", reason=p.gate["reason"], now=now)
    aplicado = apply_evolution(p, store, registry=registry,
                               expected_current_version=p.current_version, now=now)
    return {"proposal_id": p.proposal_id, "status": aplicado["status"],
            "gate": p.gate, "shadow": p.shadow, "proposal": aplicado["proposal"],
            "applied": aplicado.get("applied", {})}


def apply_evolution(p: EvolutionProposal, store: EvolutionStore, *, registry,
                    expected_current_version: int,
                    now: Optional[float] = None) -> dict:
    """Aplica através do DONO do alvo, nunca por escrita directa.

    CONCORRÊNCIA: `expected_current_version` é verificado contra o estado real
    no momento de aplicar. Duas propostas sobre a mesma versão não activam as
    duas — a segunda descobre que o alvo já mudou e fica EXPIRED, em vez de
    escrever por cima de uma evolução que nunca viu."""
    if store.get(p.proposal_id) is None:
        # uma transição escreve histórico, e histórico precisa de um registo:
        # aplicar sem a proposta persistida perderia a razão da decisão
        store.put(p)
    if registry is None:
        d = store.transition(p.proposal_id, "REJECTED",
                             reason="sem dono do alvo para aplicar", now=now)
        return {"status": "REJECTED", "proposal": d}
    actual = registry.inspect(p.target_id, project_id=p.project_id)
    if actual is None:
        d = store.transition(p.proposal_id, "EXPIRED",
                             reason="alvo desapareceu entre a proposta e a activação", now=now)
        return {"status": "EXPIRED", "proposal": d}
    if int(actual.get("version", 0) or 0) != int(expected_current_version):
        d = store.transition(
            p.proposal_id, "EXPIRED",
            reason=f"alvo está em v{actual.get('version')}, proposta assume "
                   f"v{expected_current_version}", now=now)
        return {"status": "EXPIRED", "proposal": d}

    campos = {k: v for k, v in p.change.items()
              if k in ("procedure", "validation", "required_tools", "required_capabilities")}
    aplicado = registry.evolve(p.target_id, p.project_id,
                               version=p.proposed_version, **campos)
    if aplicado is None:
        d = store.transition(p.proposal_id, "REJECTED",
                             reason="o dono do alvo recusou a alteração", now=now)
        return {"status": "REJECTED", "proposal": d}
    d = store.transition(p.proposal_id, "ACTIVE",
                         reason=p.gate.get("reason", "gate passado"), now=now)
    return {"status": "ACTIVE", "proposal": d, "applied": aplicado}


def rollback(pid: str, store: EvolutionStore, *, registry, reason: str,
             now: Optional[float] = None) -> dict:
    """Reversão EXACTA para o estado anterior, através do dono do alvo.

    O histórico fica. Depois disto, nenhuma consulta futura volta a ver a
    versão revertida: o alvo está literalmente de volta ao procedimento
    anterior, não marcado como "preferir o antigo"."""
    p = store.get(pid)
    if p is None:
        raise EvolutionError(f"proposta inexistente: {pid}")
    anterior = p.get("previous_state") or {}
    if not anterior:
        raise EvolutionError(f"{pid} sem estado anterior: reversão impossível")
    restaurado = None
    if registry is not None and p["target"] == "SKILL_PROCEDURE":
        restaurado = registry.evolve(
            anterior["skill_id"], anterior["project_id"],
            version=int(anterior.get("version", 1) or 1),
            procedure=list(anterior.get("procedure") or []),
            validation=anterior.get("validation", ""),
            required_tools=list(anterior.get("required_tools") or []),
            required_capabilities=list(anterior.get("required_capabilities") or []))
    d = store.transition(pid, "ROLLED_BACK", reason=reason, now=now)
    return {"proposal_id": pid, "restored": restaurado, "proposal": d}


# ---------------------------------------------------------------------------
# MONITORIZAÇÃO PÓS-ACTIVAÇÃO — os eixos de M30.1, não uns novos
# ---------------------------------------------------------------------------
def post_activation_profile(p: dict) -> dict:
    pa = p.get("post_activation") or {}
    n = int(pa.get("n", 0) or 0)
    descartados = int(pa.get("unverifiable", 0) or 0)
    metricas = {k: v["sum"] / v["n"]
                for k, v in (pa.get("metrics") or {}).items() if v.get("n")}
    return {"n": n, "successes": int(pa.get("successes", 0) or 0),
            "success_rate": (pa.get("successes", 0) / n) if n else 0.0,
            "metrics": metricas, "skipped": descartados,
            "verifiable_rate": round(n / (n + descartados), 3) if (n + descartados) else 0.0}


def monitor(p: dict, store: EvolutionStore, *, registry=None,
            now: Optional[float] = None) -> dict:
    """Uma evolução activa continua sob observação, nos MESMOS quatro eixos
    com que M30.1 julga uma policy: correcção, taxa de desfechos
    verificáveis, integridade e independência da verificação.

    Todos avaliados sempre. Correcção a melhorar não salta os eixos de
    verificação — uma evolução que acerta mais e verifica menos é revertida,
    porque correcção não compra degradação epistemológica."""
    if p["status"] != "ACTIVE":
        return {"action": "NONE", "reason": f"evolução em {p['status']}"}
    pa = p.get("post_activation") or {}
    n = int(pa.get("n", 0) or 0)
    descartados = int(pa.get("unverifiable", 0) or 0)
    if n + descartados < _MONITOR_WINDOW:
        return {"action": "OBSERVE",
                "reason": f"{n + descartados}/{_MONITOR_WINDOW} desfechos pós-activação"}
    tasks = len(pa.get("task_ids") or [])
    if tasks < _MONITOR_MIN_TASKS and descartados == 0:
        return {"action": "OBSERVE",
                "reason": f"amostra dominada por {tasks} task(s) distinta(s), "
                          f"mínimo {_MONITOR_MIN_TASKS}"}
    agora = time.time() if now is None else now
    ultimo = float(pa.get("latest_outcome_ts", 0.0) or 0.0)
    if ultimo and (agora - ultimo) > _OUTCOME_TTL:
        return {"action": "STALE", "age_days": round((agora - ultimo) / 86400.0, 1),
                "reason": "desfecho mais recente fora do TTL: não sustenta retenção"}

    perfil = post_activation_profile(p)
    observado = utility(perfil)
    observado["verifiable_rate"] = perfil["verifiable_rate"]
    prometido = dict((p.get("shadow") or {}).get("challenger_utility") or {})
    prometida_verificavel = float(
        ((p.get("shadow") or {}).get("challenger") or {}).get("verifiable_rate", 1.0) or 0.0)
    quedas = {eixo: prometido.get(eixo, 0.0) - observado.get(eixo, 0.0)
              for eixo in ("correctness", "verification_integrity",
                           "verification_independence")}
    quedas["verifiable_rate"] = prometida_verificavel - observado["verifiable_rate"]
    base = {"observed": {k: observado.get(k, 0.0) for k in
                         ("correctness", "verification_integrity",
                          "verification_independence", "verifiable_rate")},
            "expected": {**{k: round(prometido.get(k, 0.0), 3) for k in
                            ("correctness", "verification_integrity",
                             "verification_independence")},
                         "verifiable_rate": round(prometida_verificavel, 3)},
            "drops": {k: round(v, 3) for k, v in quedas.items()}}

    danos = regression_axes(quedas)
    if danos:
        eixo, queda, limite = danos[0]
        razao = (f"regressão pós-activação em {eixo}: {base['observed'][eixo]:.2f} "
                 f"observado vs {base['expected'][eixo]:.2f} esperado "
                 f"(queda {queda:.2f} >= {limite})")
        rollback(p["proposal_id"], store, registry=registry, reason=razao, now=now)
        return {"action": "ROLLED_BACK", "decided_by": eixo, "drop": round(queda, 3),
                "damage": [d[0] for d in danos], "reason": razao, **base}
    return {"action": "RETAIN",
            "reason": f"{n} desfechos em {tasks} tasks, "
                      f"correcção {observado['correctness']:.2f}, "
                      f"integridade {observado['verification_integrity']:.2f}",
            **base}


def observe_outcome(store: Optional[EvolutionStore], record: dict, *, registry=None,
                    now: Optional[float] = None) -> list[dict]:
    """Encaminha um desfecho para as evoluções que o podem ter influenciado.

    ANTI-FEEDBACK: só conta desfechos da VERSÃO ACTIVADA. Um desfecho da
    versão anterior não confirma a nova, e um desfecho da nova não pode ser
    usado para justificar a proposta que lhe deu origem — essa já foi julgada
    com a amostra que existia antes dela."""
    if store is None:
        return []
    from .decision_policy import eligible_for_optimization
    elegivel = eligible_for_optimization(record)
    accoes = []
    for p in store.active():
        if p["target"] != "SKILL_PROCEDURE":
            continue
        if record.get("skill_id") != p["target_id"]:
            continue
        if int(record.get("skill_version", 0) or 0) != int(p["proposed_version"]):
            continue
        actualizada = store.record_observation(p["proposal_id"], record,
                                               eligible=elegivel, now=now)
        accoes.append({"proposal_id": p["proposal_id"],
                       **monitor(actualizada, store, registry=registry, now=now)})
    return accoes


# ---------------------------------------------------------------------------
# OBSERVABILIDADE — "porque é que hoje funciona desta maneira?"
# ---------------------------------------------------------------------------
def explain(store: Optional[EvolutionStore], pid: str) -> dict:
    p = store.get(pid) if store else None
    if p is None:
        return {"proposal_id": pid, "known": False}
    sombra = p.get("shadow") or {}
    return {
        "proposal_id": pid, "known": True, "status": p["status"],
        "target": p["target"], "target_id": p["target_id"], "scope": p["target_scope"],
        "from_version": p["current_version"], "to_version": p["proposed_version"],
        "origin": p["origin"], "rationale": p["rationale"],
        "evidence_mode": p["evidence_mode"],
        "causally_established": bool(sombra.get("causal", False)),
        "source_outcomes": list(p["source_outcomes"])[:12],
        "champion": sombra.get("champion_utility", {}),
        "challenger": sombra.get("challenger_utility", {}),
        "comparison": sombra.get("comparison", {}),
        "gate": [c for c in (p.get("gate") or {}).get("checks", [])],
        "approval": (p.get("gate") or {}).get("approval", {}),
        "capability": p.get("capability", {}),
        "post_activation": p.get("post_activation", {}),
        "post_activation_utility": utility(post_activation_profile(p)),
        "activated_at": p["activated_at"], "history": p["history"],
        "reason": p["reason"],
    }


def summary(store: Optional[EvolutionStore]) -> dict:
    if store is None:
        return {"proposals": 0, "active": 0}
    todas = store.list()
    por_estado: dict = {}
    for p in todas:
        por_estado[p["status"]] = por_estado.get(p["status"], 0) + 1
    return {"proposals": len(todas), "version": store.version,
            "by_status": por_estado, "active": por_estado.get("ACTIVE", 0),
            "targets": {t: TARGET_STATE[t] for t in TARGET}}
