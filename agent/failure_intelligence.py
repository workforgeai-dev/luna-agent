"""LUNA FAILURE INTELLIGENCE, SELF-REPAIR & OUTCOME-DRIVEN RECOVERY (missão M19):
observar uma falha != diagnosticá-la != ter uma hipótese de reparação != ter
uma causa VERIFICADA. Este módulo separa explicitamente os quatro, nunca
tratando "o comando falhou" como "o comando estava errado" sem evidência.

Composição, nunca substituição: reusa `agent/epistemic.py` inteiro para a
progressão MODEL_INFERENCE -> TOOL_RESULT -> DETERMINISTIC_CHECK ->
EVIDENCE_SUPPORTED (a mesma máquina de Claim/Evidence da M12/M13, nunca uma
segunda), `agent/simulation.py` para efeito/transação/rollback (M18, nunca
reimplementado), `agent/execution_controller.py` para estagnação/checkpoints
(M17, nunca duplicado), `agent/adaptive_planner.py::classify_outcome()`/
`replan()` para a camada de falha ao nível da TASK (M16, nunca uma segunda
taxonomia), `PolicyEngine.decide()` para AUTORIZAR qualquer reparação (a
MESMA autoridade de qualquer tool call, nunca um "modo de reparação"
privilegiado).

Self-repair != self-modification (limite não negociável): este módulo NUNCA
edita código-fonte, PolicyEngine, permissões, fronteiras de confiança ou
pesos de modelo — só parâmetros/estratégia/estado recuperável de UMA task,
sempre dentro dos MESMOS controlos de tool/policy que qualquer acção normal.

Ownership: este módulo é dono de classificação de falha, diagnóstico,
selecção de estratégia de reparação, protecção de ciclo de reparação, e
verificação de reparação — NUNCA de autorização (PolicyEngine), estratégia
de planeamento (adaptive_planner.py), progresso de longo horizonte
(execution_controller.py), ou persistência de memória/skills (essas
permanecem exclusivamente em memory_governance.py/skill_governance.py; este
módulo só PRODUZ candidatos para elas, nunca escreve directamente)."""
from __future__ import annotations

import difflib
import re
import time
from pathlib import Path
from typing import Any, Optional

from .contracts import Decision, StepStatus

# ---------------------------------------------------------------------------
# Taxonomia de falha (brief M19, +RESOURCE na M21) — 19 classes, cada uma com
# uma diferença REAL de comportamento de reparação (ver select_repair()).
# CONCURRENCY e MODEL não têm detector dedicado nesta plataforma: CONCURRENCY
# porque o runtime é de um único processo por task (sem sinal real de
# concorrência); MODEL porque o único sinal candidato ("stderr vazio") se
# revelou um falso positivo para tools legítimas como `run` (ver correcção em
# classify_failure()) — sem um sinal estrutural fiável, uma falha "sem erro
# de tool" cai em UNKNOWN, nunca é adivinhada como MODEL. Ambas mantidas no
# vocabulário porque o brief as exige explicitamente e para que um futuro
# detector tenha um nome estável para escrever — ver LIMITATIONS em
# docs/LUNA-FAILURE-INTELLIGENCE.md.
#
# RESOURCE (M21) É diferente de MODEL/CONCURRENCY: TEM um sinal estrutural
# fiável para um subconjunto real de falhas de recurso — mensagens de
# esgotamento de memória/disco que o Ollama/SO devolvem em texto estável
# (ver _RESOURCE_PATTERNS). Fora desse subconjunto (acelerador indisponível,
# worker desligado — conceitos sem sonda viva nesta plataforma de single-
# machine, ver docs/LUNA-RESOURCE-AWARE-DISTRIBUTED.md) não há detector: cai
# em UNKNOWN, nunca é adivinhada como RESOURCE só por texto vago.
# ---------------------------------------------------------------------------
FAILURE_CLASS = (
    "TRANSIENT", "INFRASTRUCTURE", "RESOURCE", "TOOL", "MODEL", "ARGUMENT",
    "PRECONDITION", "AUTHORIZATION", "CONFIRMATION", "VALIDATION", "EVIDENCE",
    "STALE_STATE", "CONCURRENCY", "IDEMPOTENCY", "PROCEDURAL", "PLAN",
    "TRANSACTION", "EXTERNAL_STATE", "REMOTE", "MEDIA", "UNKNOWN",
)

REPAIR_STRATEGY = (
    "RETRY", "REVALIDATE", "CORRECT_ARGUMENTS", "REFRESH_STATE", "REPEAT_SIMULATION",
    "ALTERNATIVE_TOOL", "MODIFY_PLAN", "APPLY_COMPENSATION", "TEAM_REVIEW", "RESEARCH",
    "ESCALATE", "STOP",
)

REPAIR_OUTCOME = ("REPAIR_CONFIRMED", "REPAIR_SUPPORTED", "REPAIR_UNVERIFIED", "REPAIR_FAILED")

# nunca recebem uma acção de reparação injectada — a classificação por si só
# já é a resposta completa (ver select_repair()). Isto é reforçado duplamente:
# nem sequer há um call site em runtime.py para DENY/confirmação recusada
# (ver docs, secção REPAIR SAFETY) — este conjunto é a segunda camada, para
# quando alguém chamar select_repair() directamente (testes, futura reutilização).
_NEVER_REPAIR_CLASSES = {"AUTHORIZATION", "CONFIRMATION"}

_INFRA_PATTERNS = re.compile(
    r"timeout|connection refused|econnrefused|network is unreachable|"
    r"temporarily unavailable|dns|no route to host|servi[çc]o indispon[íi]vel", re.I)
_ARG_PATTERNS = re.compile(
    r"n[ãa]o [ée] ficheiro|not a file|invalid argument|argumento inv[áa]lido|"
    r"missing required|obrigat[óo]rio|fora do projeto|fora do projecto", re.I)
# subconjunto NARROW e evidence-backed de falha de recurso (brief M21: "Do
# not classify all failures as resource failures based on vague wording.
# Only use evidence-backed classifications.") — mensagens reais de
# esgotamento de memória/disco (Ollama devolve "model requires more system
# memory..." quando o modelo não cabe; o OOM-killer do kernel devolve
# "signal: killed"), nunca inferida de "timeout" genérico (isso continua
# INFRASTRUCTURE) nem de "acelerador indisponível"/"worker desligado" (sem
# sonda viva nesta plataforma — ver comentário do FAILURE_CLASS acima).
_RESOURCE_PATTERNS = re.compile(
    r"out of memory|oom-?killed|cannot allocate memory|"
    r"requires more (?:system )?memory|insufficient memory|memory exhausted|"
    r"no space left on device|disk quota exceeded|mem[óo]ria insuficiente", re.I)
# missão M22/M23: marcador PRÓPRIO (nunca inferido de texto livre vindo da
# rede ou do SO) — quem executa fora desta máquina prefixa TODA a falha
# (gate rejeitado, dispatch falhado, resultado não verificado/adulterado)
# com "[REMOTE_FAILED]" antes de chegar aqui. Mesma disciplina de
# "[PRECONDITION_FAILED]": um marcador que só o NOSSO próprio código produz
# é evidência estrutural fiável, texto de erro arbitrário vindo da rede
# nunca é. O sufixo opcional ":RAZÃO" (ex.: NONCE_MISMATCH, REPLAY, GATE)
# distingue a causa em observabilidade — nunca muda a classificação
# (continua sempre REMOTE, reparação continua ESCALATE, ver select_repair()).
# M23.2: o único produtor deste marcador saiu com a geração de media, por
# isso a classe está hoje SEM produtor no core. Fica na taxonomia de
# propósito — é genérica (qualquer execução fora desta máquina, incluindo
# MCP), e há registos históricos em state/ classificados como REMOTE que
# deixariam de ser legíveis se a classe desaparecesse.
_REMOTE_PATTERNS = re.compile(r"\[REMOTE_FAILED(?::[A-Z_]+)?\]")

# único caso real de ALTERNATIVE_TOOL (ver build_repair_action()): doc_read
# falhado sobre uma extensão de texto simples, onde read_file é equivalente.
# Definida aqui (não só perto de build_repair_action()) porque
# classify_failure() também precisa dela — sem isto, a classe TOOL só era
# alcançável com spec=None, e agent/runtime.py intercepta esse caso ANTES
# de chamar _on_step_failure() (tool desconhecida nunca chega à failure
# intelligence), o que deixava ALTERNATIVE_TOOL testada mas inatingível a
# partir do loop real (achado do verifier).
_DOC_TO_READABLE_EXT = (".txt", ".md", ".csv", ".json", ".log")

_MAX_REPAIRS_HISTORY = 20
_MAX_EVIDENCE_PER_STEP = 4


def state(task) -> dict:
    """Efémero em task.context['failure'] — mesmo padrão de ['executive']/
    ['team']/['planning']/['execution']/['epistemic']. Bounded: `repairs`
    nunca cresce sem limite (ver record_repair_attempt())."""
    return task.context.setdefault("failure", {
        "diagnoses": {}, "repairs": [], "attempts_by_cause": {},
        "evidence_gathered": {}, "pending_repair_action": None,
    })


def _cause_suffix(step) -> str:
    """Discriminante determinístico de causa para um passo que executou mesmo
    um processo. Sem ele, todo o `run` que falhe sem stderr colapsa na mesma
    chave `run:UNKNOWN:` — um erro de recolha do pytest, um usage error e um
    "nenhum teste recolhido" partilhavam orçamento de reparação, e o segundo
    de QUALQUER um deles escalava por causa do primeiro de OUTRO.

    O exit code, e não o comando, porque a chave tem de ser estável entre
    tentativas: o executor varia as flags (`-q`, `-x`, caminho) da mesma
    sonda, e um comando cru na chave reiniciava a contagem a cada variação,
    que é exactamente o que a protecção de ciclo existe para impedir.
    Calculado AQUI e não nos chamadores porque os quatro call sites têm de
    produzir a mesma chave — se record_repair_attempt() gravasse uma e
    select_repair() lesse outra, `attempts` ficava em zero para sempre."""
    rc = getattr(step, "exit_code", None)
    if step.tool != "run" or rc is None:
        return ""
    return f"exit{rc}"


def cause_key(step, failure_class: str, cause: str = "") -> str:
    """Assinatura de CAUSA (não de erro cru como execution_controller.py) —
    duas reparações com argumentos DIFERENTES mas a mesma causa diagnosticada
    partilham esta chave, o que a assinatura tool:erro[:120] de M17 não
    capta (ver docs, secção LOOP PROTECTION)."""
    return f"{step.tool}:{failure_class}:{cause or _cause_suffix(step)}"[:160]


# ---------------------------------------------------------------------------
# CLASSIFICAÇÃO — determinística, a partir de sinais JÁ estruturados
# (Decision/StepStatus/M18 simulation+transaction/ToolSpec.idempotent).
# Texto livre do erro só entra como ÚLTIMO recurso (padrões conhecidos,
# nunca autoritativo) — nunca decide sozinho quando um sinal estrutural
# já responde.
# ---------------------------------------------------------------------------
def classify_failure(task, step, *, spec=None) -> str:
    """Classificação ao nível do PASSO. Falhas ao nível da TASK (PLAN/
    VALIDATION/PROCEDURAL/EVIDENCE) são cobertas por
    classify_task_failure_class(), que reusa agent/adaptive_planner.py::
    classify_outcome() — nunca duplicada aqui."""
    if step.decision == Decision.DENY:
        return "AUTHORIZATION"
    if step.status == StepStatus.SKIPPED and "não confirmado" in (step.error or ""):
        return "CONFIRMATION"
    if spec is None:
        return "TOOL"
    sim_data = getattr(step, "simulation", None) or {}
    if sim_data and sim_data.get("ok") is False:
        if "[PRECONDITION_FAILED]" in (step.error or ""):
            return "PRECONDITION"
        return "EVIDENCE"
    txn = getattr(step, "transaction", None) or {}
    if txn.get("committed") and isinstance(txn.get("verification"), dict) \
            and not txn["verification"].get("ok", True):
        return "TRANSACTION"
    if step.ok is False and getattr(spec, "idempotent", None) is False and _same_call_attempted_before(task, step):
        return "IDEMPOTENCY"
    err = (step.error or "")
    if _REMOTE_PATTERNS.search(err):
        return "REMOTE"
    if _RESOURCE_PATTERNS.search(err):
        return "RESOURCE"
    # M26: antes de INFRASTRUCTURE de propósito. Um timeout a transcrever duas
    # horas de áudio não é uma falha de rede e não se resolve a repetir: precisa
    # de segmentação. Tratar falhas de media como falhas genéricas era
    # exactamente o que produzia RETRY cego sobre ficheiros corrompidos.
    from .modality import MEDIA_TOOLS, media_failure_kind
    if media_failure_kind(err, step.tool):
        return "MEDIA"
    if _INFRA_PATTERNS.search(err):
        return "INFRASTRUCTURE"
    if _ARG_PATTERNS.search(err):
        return "ARGUMENT"
    if step.tool == "doc_read" and str((step.args or {}).get("path", "")).lower().endswith(_DOC_TO_READABLE_EXT):
        # único caso real de TOOL/ALTERNATIVE_TOOL com spec resolvida (não
        # tool desconhecida): o parser Docling falhou sobre uma extensão de
        # texto simples onde read_file é equivalente — o mesmo caso NARROW
        # que build_repair_action() já sabia construir, mas que nunca era
        # alcançado a partir do loop real (achado do verifier: `spec is
        # None` nunca chega aqui, porque runtime.py intercepta tool
        # desconhecida ANTES de chamar _on_step_failure()).
        return "TOOL"
    # NB: stderr vazio NÃO é sinal de MODEL — muitas tools legítimas (run,
    # p.ex.) escrevem tudo em stdout num falhanço real e determinístico
    # (ex.: um `pytest` que reporta um teste falhado de facto). Tratar isso
    # como MODEL levava a RETRY cego de falhas que nunca vão mudar de
    # resultado (ver regressão corrigida: probe steps e comandos como
    # `false`). Sem sinal estrutural positivo, cai em UNKNOWN — que gera
    # RESEARCH/evidência, nunca uma reexecução automática.
    #
    # M26: uma falha de media com mensagem que nenhum padrão reconhece cai aqui,
    # e não na cascata acima. É deliberado: um "não é ficheiro" do media_probe é
    # um erro de ARGUMENTO e deve ser tratado como tal — só o que sobra ao fim de
    # todas as classificações genéricas é que passa a MEDIA.
    if step.tool in MEDIA_TOOLS:
        return "MEDIA"
    return "UNKNOWN"


def _same_call_attempted_before(task, step) -> bool:
    for s in task.steps:
        if s is step:
            continue
        if s.tool == step.tool and s.args == step.args:
            return True
    return False


def classify_task_failure_class(task) -> Optional[str]:
    """Falha ao nível da TASK — envolve agent/adaptive_planner.py::
    classify_outcome() (M16, já produz none/conflicting_evidence/
    validation_failure/procedural_failure/insufficient_evidence/
    genuine_plan_failure a partir de task.validation+epistemic), nunca
    reimplementada. Mapeamento 1:1 para o vocabulário FAILURE_CLASS desta
    missão — sem isto, M19 teria duas taxonomias paralelas para a mesma
    pergunta ('porque é que esta task não passou?')."""
    from .adaptive_planner import classify_outcome
    outcome = classify_outcome(task)
    return {
        "none": None,
        "validation_failure": "VALIDATION",
        "procedural_failure": "PROCEDURAL",
        "genuine_plan_failure": "PLAN",
        "insufficient_evidence": "EVIDENCE",
        "conflicting_evidence": "EVIDENCE",
    }.get(outcome, "UNKNOWN")


# ---------------------------------------------------------------------------
# EVIDÊNCIA + DIAGNÓSTICO — reusa agent/epistemic.py inteiro. A "causa
# seleccionada" é sempre um Claim epistémico (subject=passo, value=classe) —
# o seu `status` (FACT/EVIDENCE_SUPPORTED/INFERENCE/ASSUMPTION/UNCERTAIN/
# UNKNOWN/CONFLICTING) é QUEM decide se a causa é CONFIRMED/SUPPORTED/
# PLAUSIBLE/UNRESOLVED — nunca um score inventado por este módulo.
# ---------------------------------------------------------------------------
def gather_evidence(task, step, failure_class: str, *, spec, tctx) -> list[dict]:
    """Só leitura — nunca side effects para diagnosticar (brief: "do not
    perform side effects merely to diagnose"). Bounded e deduplicado por
    passo (state(task)['evidence_gathered']) — não repete a mesma sondagem
    sem razão."""
    from . import epistemic
    st = state(task)
    gathered_kinds = st["evidence_gathered"].setdefault(str(step.n), [])
    evidence_ids = []
    path = str((step.args or {}).get("path", ""))

    if failure_class in ("PRECONDITION", "STALE_STATE", "ARGUMENT") and path and "path_exists" not in gathered_kinds:
        gathered_kinds.append("path_exists")
        try:
            p = tctx.resolve(path)
            exists = p.exists()
        except Exception:  # noqa: BLE001 - resolução falhada é ela própria evidência
            exists = False
        ev = epistemic.register_evidence(
            task, type="DETERMINISTIC_CHECK", source=f"failure_intelligence:path_exists:{step.n}",
            reference="", source_quality="DIRECT_OBSERVATION",
            provenance={"exists": exists})
        evidence_ids.append(ev["id"])

    if failure_class in ("TOOL", "INFRASTRUCTURE", "RESOURCE") and "tool_result" not in gathered_kinds \
            and len(gathered_kinds) < _MAX_EVIDENCE_PER_STEP:
        gathered_kinds.append("tool_result")
        ev = epistemic.evidence_from_tool_result(task, step)
        evidence_ids.append(ev["id"])

    return evidence_ids


def diagnose(task, step, failure_class: str, *, spec, tctx) -> dict:
    """Regista/actualiza um Claim epistémico por PASSO falhado
    (subject=f"causa do passo {n}", value=failure_class) e liga-lhe a
    evidência recolhida. Devolve o explain() estruturado (status/confidence/
    evidence/contradictions) — a única fonte de verdade para "o que sabemos
    de facto" (WHAT DO WE ACTUALLY KNOW?, secção FAILURE ANALYSIS OUTPUT)."""
    from . import epistemic
    subject = f"causa do passo {step.n}"
    evidence_ids = gather_evidence(task, step, failure_class, spec=spec, tctx=tctx)
    existing = epistemic.find_claim(task, subject=subject)
    if existing is not None and existing["value"] == failure_class:
        claim = existing
        for eid in evidence_ids:
            epistemic.add_evidence_to_claim(task, claim["id"], eid)
    else:
        claim = epistemic.register_claim(task, subject=subject, value=failure_class,
                                         evidence_ids=evidence_ids, basis="OBSERVED")
    result = epistemic.explain(task, claim["id"])
    state(task)["diagnoses"][str(step.n)] = {"claim_id": claim["id"], "failure_class": failure_class,
                                             "status": result.get("status", "UNKNOWN")}
    return result


# status epistémico -> força de confiança na causa (brief: CONFIRMED/
# SUPPORTED/PLAUSIBLE/UNRESOLVED). Reusa EPISTEMIC_STATUS literalmente —
# nunca um segundo vocabulário de confiança.
_STATUS_TO_CAUSE_STRENGTH = {
    "FACT": "CONFIRMED", "EVIDENCE_SUPPORTED": "SUPPORTED",
    "INFERENCE": "PLAUSIBLE", "ASSUMPTION": "PLAUSIBLE",
    "UNCERTAIN": "PLAUSIBLE", "UNKNOWN": "UNRESOLVED", "CONFLICTING": "UNRESOLVED",
}


def cause_strength(diagnosis: dict) -> str:
    return _STATUS_TO_CAUSE_STRENGTH.get(diagnosis.get("status", "UNKNOWN"), "UNRESOLVED")


# ---------------------------------------------------------------------------
# INVESTIGAÇÃO DETERMINÍSTICA DE UMA CAUSA NÃO ESTABELECIDA (missão M36.3b).
#
# RESEARCH era uma deliberação sem efeito: escolhida para UNKNOWN à primeira
# ocorrência, não produzia acção nenhuma (build_repair_action() devolve None),
# o runtime não tinha ramo para ela, e o único efeito real era gastar uma
# tentativa do orçamento — a segunda ocorrência da MESMA causa escalava e
# matava o nó. Contrato novo: RESEARCH só pode ser escolhido se existir uma
# investigação concreta que possa produzir informação NOVA, e essa
# investigação corre mesmo.
#
# A ÚNICA sonda que sobrevive ao critério "informação nova, determinística,
# sem efeito externo, semanticamente específica, já disponível no sistema":
#
#   path_exists   input:  step.args['path'] + ToolContext.resolve()
#                 output: o caminho existe no mundo, agora
#                 novo?   sim — é observação do MUNDO, não do texto do erro,
#                         que é tudo o que classify_failure() viu
#                 muda a classe: ausente -> PRECONDITION (e daí
#                         REVALIDATE/CORRECT_ARGUMENTS, reparações reais)
#
# Auditadas e REJEITADAS de propósito (não basta ser possível):
#   stdout_scan         REMOVIDA na auditoria de M36.3b, depois de ter existido
#                       aqui. Corria a cascata de padrões de classify_failure() sobre step.output e a
#                       auditoria produziu contra-exemplos reproduzíveis: uma
#                       configuração ecoada ("Config aplicada: timeout=30s") e
#                       uma linha de documentação ("se vir 'connection
#                       refused', verifique o serviço") eram convertidas em
#                       INFRASTRUCTURE e escolhiam reparação (REFRESH_STATE, ou
#                       RETRY em tools read_only), gastando orçamento de causa.
#                       O defeito não é de padrões: stdout é um canal SEM
#                       contrato — mistura output funcional, eco de
#                       configuração, documentação e diagnóstico, e o sistema
#                       não tem nenhuma marca estruturada que os separe (o
#                       único parser estruturado de stdout é
#                       _is_red_test_result(), que reconhece um resultado de
#                       TESTES, não uma causa de falha, e já corre antes de
#                       tudo isto). Uma investigação automática não pode
#                       converter texto incidental em causa forte o bastante
#                       para seleccionar reparação; sem fonte estruturada que
#                       distinga diagnóstico de eco, a única resposta correcta
#                       é não investigar. stdout continua visível como
#                       contexto/diagnóstico onde já estava (Step.output,
#                       history, evidência de passo) — só deixou de
#                       RECLASSIFICAR automaticamente um UNKNOWN.
#   exit_code sozinho   já é consumido por _cause_suffix() (chave de causa) e
#                       por _is_red_test_result(); um rc isolado não nomeia
#                       causa nenhuma, e rc=127/126 trazem sempre texto no
#                       stderr, que a cascata já leu;
#   releitura de step.error  é exactamente o input de classify_failure() —
#                       relê-lo produziria uma evidência sem uma única
#                       observação nova (no-op research com outro nome);
#   pesquisa via LLM    proibida pelo brief e pela arquitectura: research
#                       reúne observações, não gera hipóteses.
#
# A evidência produzida aqui é SEMPRE observação (DETERMINISTIC_CHECK /
# DIRECT_OBSERVATION) do passo e do mundo — nunca evidência de VERIFICAÇÃO
# (M29/M36): investigar porque é que um passo falhou não pode, em nenhum
# caminho, tornar um requisito verificado.
# ---------------------------------------------------------------------------
def available_investigations(task, step, *, tctx=None) -> list[str]:
    """Sondas determinísticas APLICÁVEIS a este passo e ainda por correr.
    Predicado puro: não escreve estado, não toca no mundo. Lista vazia
    significa literalmente "não há nada novo a observar" — e é isso que
    select_repair() exige antes de poder escolher RESEARCH."""
    done = state(task)["evidence_gathered"].get(str(step.n), [])
    out = []
    if tctx is not None and str((step.args or {}).get("path", "")).strip() \
            and "path_exists" not in done:
        out.append("path_exists")
    return out


def investigate_unknown(task, step, *, spec, tctx) -> dict:
    """Corre as sondas aplicáveis e devolve
    {'probes', 'findings', 'evidence_ids', 'reclassified'}.

    Só leitura, mesma regra de gather_evidence() ("do not perform side
    effects merely to diagnose"): nunca reexecuta a tool, nunca chama o
    modelo. `reclassified` é a classe que a OBSERVAÇÃO suporta, ou None
    quando as sondas correram e não encontraram nada — e nesse caso o
    chamador tem de escalar, não pode fingir que investigou outra vez."""
    from . import epistemic
    st = state(task)
    kinds = st["evidence_gathered"].setdefault(str(step.n), [])
    probes = available_investigations(task, step, tctx=tctx)
    ev_ids, findings, reclass = [], [], None
    for probe in probes:
        if probe == "path_exists":
            kinds.append("path_exists")
            path = str((step.args or {}).get("path", ""))
            try:
                exists = tctx.resolve(path).exists()
            except Exception:  # noqa: BLE001 - resolução falhada é ela própria evidência
                exists = False
            ev = epistemic.register_evidence(
                task, type="DETERMINISTIC_CHECK",
                source=f"failure_intelligence:research:path_exists:{step.n}",
                reference="", source_quality="DIRECT_OBSERVATION",
                provenance={"path": path, "exists": exists})
            ev_ids.append(ev["id"])
            findings.append(f"path_exists({path})={exists}")
            if not exists and reclass is None:
                reclass = "PRECONDITION"
    return {"probes": probes, "findings": findings, "evidence_ids": ev_ids,
            "reclassified": reclass}


def research_count(task, cause_key_: str) -> int:
    return state(task).setdefault("research_by_cause", {}).get(cause_key_, 0)


def record_research(task, cause_key_: str) -> int:
    """Uma causa é investigada UMA vez. Sem este contador, RESEARCH deixar de
    gastar orçamento de reparação (que é o correcto: não executou reparação
    nenhuma) abriria um ciclo infinito de investigar a mesma causa."""
    rb = state(task).setdefault("research_by_cause", {})
    rb[cause_key_] = rb.get(cause_key_, 0) + 1
    return rb[cause_key_]


# ---------------------------------------------------------------------------
# SELECÇÃO DE REPARAÇÃO — guardas determinísticas explícitas, NUNCA um
# "repair score" único (brief). O modelo pode propor (ver
# propose_hypothesis_via_model, usado só quando UNRESOLVED); a arquitectura
# decide sempre.
# ---------------------------------------------------------------------------
def select_repair(task, step, failure_class: str, diagnosis: dict, *, config, spec=None, tctx=None) -> dict:
    """Devolve {'strategy': ..., 'reason': ...}. Nunca escolhe RETRY para uma
    tool não-idempotente já tentada (a própria classificação já teria virado
    IDEMPOTENCY antes de aqui chegar — dupla protecção)."""
    st = state(task)
    ck = cause_key(step, failure_class)
    attempts = st["attempts_by_cause"].get(ck, 0)
    researched = research_count(task, ck)
    strength = cause_strength(diagnosis)

    if failure_class in _NEVER_REPAIR_CLASSES:
        return {"strategy": "STOP", "reason": f"{failure_class}: nunca gera reparação que contorne policy/confirmação"}

    max_attempts = getattr(config, "max_repair_attempts_per_cause", 2)
    if attempts >= max_attempts:
        return {"strategy": "ESCALATE",
               "reason": f"causa '{ck}' já reparada {attempts}x sem sucesso — orçamento de reparação esgotado"}

    if failure_class == "IDEMPOTENCY":
        return {"strategy": "ESCALATE", "reason": "tool não-idempotente já tentada — repetir cegamente é inseguro"}

    if failure_class in ("INFRASTRUCTURE", "TRANSIENT"):
        eff_ok = spec is None or getattr(spec, "read_only", False) or getattr(spec, "idempotent", None) is True
        if eff_ok:
            return {"strategy": "RETRY", "reason": "falha com padrão transitório/infraestrutura; tool idempotente/read-only"}
        return {"strategy": "REFRESH_STATE", "reason": "falha transitória mas tool não-idempotente — revalida antes de repetir"}

    if failure_class == "PRECONDITION":
        if strength in ("CONFIRMED", "SUPPORTED"):
            return {"strategy": "CORRECT_ARGUMENTS", "reason": "precondição real confirmada; tenta corrigir o argumento"}
        return {"strategy": "REVALIDATE", "reason": "precondição falhou sem confirmação suficiente ainda"}

    if failure_class == "ARGUMENT":
        return {"strategy": "CORRECT_ARGUMENTS", "reason": "erro sugere argumento inválido"}

    if failure_class == "MEDIA":
        # M26: a sub-classe vive em agent/modality.py para não inchar
        # FAILURE_CLASS com doze entradas que só interessam a media. Cada uma
        # pede resposta diferente — é a razão de existir da classe.
        from .modality import classify_media_failure, media_failure_kind
        kind = media_failure_kind(step.error or "", step.tool) \
            or classify_media_failure(step.error or "")
        return {"MODEL_UNAVAILABLE": {"strategy": "ESCALATE",
                                      "reason": "modelo/motor de media indisponível — o operador tem de o resolver"},
                "TOOL_UNAVAILABLE": {"strategy": "ESCALATE",
                                     "reason": "binário de extracção em falta — instalar, não repetir"},
                "CORRUPT": {"strategy": "STOP",
                            "reason": "ficheiro corrompido: repetir a extracção dá sempre o mesmo"},
                "DECODE": {"strategy": "STOP",
                           "reason": "o ficheiro não decodifica — não é falha transitória"},
                "UNSUPPORTED_FORMAT": {"strategy": "CORRECT_ARGUMENTS",
                                       "reason": "formato/língua não suportado pela tool escolhida"},
                "TOO_LARGE": {"strategy": "MODIFY_PLAN",
                              "reason": "media acima do limite — processar por segmentos"},
                "TIMEOUT": {"strategy": "MODIFY_PLAN",
                            "reason": "extracção não coube no tempo — segmentar em vez de repetir inteiro"},
                "OCR_EMPTY": {"strategy": "STOP",
                              "reason": "ausência de texto é um RESULTADO, não uma falha a reparar"},
                "NO_SPEECH": {"strategy": "STOP",
                              "reason": "ausência de fala é um RESULTADO, não uma falha a reparar"},
                "TRANSCRIPT_EMPTY": {"strategy": "ALTERNATIVE_TOOL",
                                     "reason": "transcrição vazia — tentar outra via de extracção"},
                }.get(kind, {"strategy": "ESCALATE",
                             "reason": f"falha de media não classificada ({kind}) — observar antes de repetir"})

    if failure_class == "STALE_STATE":
        return {"strategy": "REFRESH_STATE", "reason": "estado pode ter mudado externamente desde a decisão"}

    if failure_class == "EXTERNAL_STATE":
        return {"strategy": "REPEAT_SIMULATION", "reason": "execução divergiu do que a simulação assumiu"}

    if failure_class == "TRANSACTION":
        txn = getattr(step, "transaction", None) or {}
        if txn.get("compensation_available") or txn.get("rollback_available"):
            return {"strategy": "APPLY_COMPENSATION", "reason": "efeito parcial com compensação disponível"}
        return {"strategy": "ESCALATE", "reason": "efeito parcial sem compensação confiável — observar e replanear"}

    if failure_class == "TOOL":
        return {"strategy": "ALTERNATIVE_TOOL", "reason": "tool falhou; verificar alternativa autorizada"}

    if failure_class in ("VALIDATION", "PROCEDURAL", "PLAN"):
        return {"strategy": "MODIFY_PLAN", "reason": f"{failure_class}: abordagem procedural precisa de mudar"}

    if failure_class == "EVIDENCE":
        # M36.3b: a escada RESEARCH -> TEAM_REVIEW passa a andar com o
        # contador de INVESTIGAÇÃO, não com o de reparações executadas —
        # research deixou de gastar attempts_by_cause e, sem isto, EVIDENCE
        # devolvia RESEARCH para sempre. `attempts` continua a contar para
        # quem já tentou reparar esta causa por outra via.
        if attempts >= 1 or researched >= 1:
            return {"strategy": "TEAM_REVIEW", "reason": "evidência insuficiente após pesquisa — pede revisão independente"}
        probes = available_investigations(task, step, tctx=tctx)
        if not probes:
            # mesma regra de UNKNOWN: RESEARCH exige investigação a sério.
            return {"strategy": "TEAM_REVIEW",
                    "reason": "evidência insuficiente e sem investigação determinística aplicável — "
                              "pede revisão independente"}
        return {"strategy": "RESEARCH",
                "reason": "evidência insuficiente — investigação determinística disponível: "
                          + ", ".join(probes)}

    if failure_class == "MODEL":
        # mesmo gate de idempotência de INFRASTRUCTURE/TRANSIENT acima —
        # classify_failure() não produz MODEL hoje (ver LIMITATIONS), mas se
        # um futuro detector a produzir, nunca deve poder RETRY às cegas
        # sobre uma tool não-idempotente só porque esta classe "parece"
        # inofensiva.
        eff_ok = spec is None or getattr(spec, "read_only", False) or getattr(spec, "idempotent", None) is True
        if eff_ok:
            return {"strategy": "RETRY", "reason": "sem erro de tool; resposta do modelo pode ter sido espúria"}
        return {"strategy": "REFRESH_STATE", "reason": "resposta do modelo pode ter sido espúria; tool não-idempotente — revalida antes de repetir"}

    if failure_class == "CONCURRENCY":
        return {"strategy": "REFRESH_STATE", "reason": "possível alteração concorrente — revalida antes de repetir"}

    if failure_class == "REMOTE":
        # missão M22: NUNCA retry cego. Não temos ainda um protocolo de
        # recuperação de estado remoto (brief: "before retry, determine
        # whether job started/completed/outputs exist" — sem isso resolvido,
        # ESCALATE é a única resposta honesta, seja o gate que rejeitou o
        # dispatch, um timeout com estado desconhecido, ou um resultado
        # rejeitado por integridade/identidade (security-relevant, nunca
        # reparado automaticamente).
        return {"strategy": "ESCALATE",
               "reason": "falha do remote worker — sem protocolo de recuperação de estado remoto nesta "
                         "missão, nunca reexecutar cegamente (brief M22: observe/escalate)"}

    if failure_class == "RESOURCE":
        # nunca RETRY cego (brief M21: "never blindly retry on the same
        # saturated placement") — REFRESH_STATE força uma nova leitura do
        # snapshot de recursos (agent/resources.py) antes de qualquer
        # repetição, mesmo para tools read-only/idempotentes.
        return {"strategy": "REFRESH_STATE",
               "reason": "possível esgotamento de recursos — revalida headroom antes de repetir"}

    # UNKNOWN — M36.3b: RESEARCH só se houver mesmo o que investigar.
    if strength == "UNRESOLVED" and attempts == 0 and researched == 0:
        probes = available_investigations(task, step, tctx=tctx)
        if probes:
            return {"strategy": "RESEARCH",
                    "reason": "causa não estabelecida — investigação determinística disponível: "
                              + ", ".join(probes)}
        return {"strategy": "ESCALATE",
                "reason": "causa não estabelecida e sem investigação determinística aplicável — "
                          "nada de novo a observar sobre este passo"}
    if strength == "UNRESOLVED" and researched >= 1:
        return {"strategy": "ESCALATE",
                "reason": "investigação determinística já corrida e a causa continua por estabelecer"}
    return {"strategy": "ESCALATE", "reason": "causa desconhecida sem evidência adicional disponível"}


# ---------------------------------------------------------------------------
# CONSTRUÇÃO DE ACÇÃO — só para estratégias que produzem uma tool call REAL,
# que passa pelo MESMO _execute() (policy -> simulate -> execute -> verify)
# que qualquer outra acção. MODIFY_PLAN/TEAM_REVIEW/RESEARCH/ESCALATE/STOP
# nunca chegam aqui (o chamador trata-as sem tool call).
# ---------------------------------------------------------------------------
def _suggest_corrected_path(step, tctx) -> Optional[str]:
    """Correcção determinística de UM caso real: erro de escrita/typo no
    nome do ficheiro, quando exactamente uma entrada do directório-pai é
    suficientemente parecida (difflib, mesmo limiar de dedup de
    agent/memory_governance.py::_DUP_RATIO, ligeiramente mais permissivo por
    operar sobre nomes de ficheiro curtos, não frases)."""
    path = str((step.args or {}).get("path", ""))
    if not path:
        return None
    try:
        target = tctx.resolve(path)
        entries = [e.name for e in target.parent.iterdir()] if target.parent.is_dir() else []
    except Exception:  # noqa: BLE001
        return None
    matches = difflib.get_close_matches(target.name, entries, n=1, cutoff=0.75)
    if not matches or matches[0] == target.name:
        return None
    corrected = target.parent / matches[0]
    try:
        rel = corrected.relative_to(tctx.working_directory.resolve())
    except ValueError:
        return None
    return str(rel)


# Ferramentas cuja SAÍDA é uma lista de caminhos do sistema de ficheiros — a
# única evidência determinística de ONDE um ficheiro realmente está. `find_files`
# emite um caminho absoluto (-type f) por linha; nenhuma outra tool do core emite
# caminhos puros (`grep` intercala `caminho:linha:`, `list_dir` devolve basenames
# de UM directório). Deliberadamente estreito: correcção por evidência forte, não
# por adivinhação de formato.
_PATH_EVIDENCE_TOOLS = ("find_files",)


def _path_from_evidence(task, step, tctx) -> Optional[str]:
    """B2 — corrige um caminho ERRADO (directório trocado, prefixo duplicado)
    usando SÓ evidência já recolhida: a saída de um `find_files` bem-sucedido
    ANTERIOR que descobriu o ficheiro. Não adivinha, não chama o modelo, não
    reexecuta a tool, não relaxa o confinamento (o candidato passa por
    tctx.resolve(), que rejeita fuga do workspace, e a acção volta a passar pelo
    MESMO policy->simulate->execute->verify). Corrige apenas quando existe
    EXACTAMENTE UM candidato EXISTENTE cujo basename coincide (brief B2, cenário
    E: "corrigir apenas se houver evidência suficiente para determinar o caminho
    correcto"; 0 ou >1 candidatos = ambiguidade -> não corrige, cenário I)."""
    target = str((step.args or {}).get("path", ""))
    if not target:
        return None
    want = Path(target).name
    base = tctx.working_directory.resolve()
    try:
        failed_resolved = tctx.resolve(target)
    except Exception:  # noqa: BLE001
        failed_resolved = None
    candidates: set[str] = set()
    for s in task.steps:
        if s is step or s.ok is not True or s.tool not in _PATH_EVIDENCE_TOOLS:
            continue
        for line in (s.output or "").splitlines():
            cand = line.strip()
            if not cand or Path(cand).name != want:
                continue
            try:
                p = tctx.resolve(cand)   # rejeita candidatos fora do workspace
            except Exception:  # noqa: BLE001
                continue
            if p.is_file() and p != failed_resolved:
                candidates.add(str(p.relative_to(base)))
    if len(candidates) != 1:
        return None
    return next(iter(candidates))


def build_repair_action(task, step, strategy: str, *, spec, tctx) -> Optional[dict]:
    if strategy == "RETRY":
        return {"tool": step.tool, "args": dict(step.args or {}),
               "thought": f"[m19-repair:RETRY] repete passo {step.n} (falha classificada como transitória)"}
    if strategy == "CORRECT_ARGUMENTS":
        # Evidência de descoberta (B2) primeiro — é forte (o ficheiro foi mesmo
        # encontrado); só depois o typo aproximado no directório-pai.
        corrected = _path_from_evidence(task, step, tctx)
        origem = "caminho correcto na evidência de descoberta anterior"
        if corrected is None:
            corrected = _suggest_corrected_path(step, tctx)
            origem = "correspondência aproximada no directório"
        if corrected is None:
            return None
        new_args = dict(step.args or {})
        new_args["path"] = corrected
        return {"tool": step.tool, "args": new_args,
               "thought": f"[m19-repair:CORRECT_ARGUMENTS] '{step.args.get('path','')}' -> '{corrected}' ({origem})"}
    if strategy == "REVALIDATE":
        path = str((step.args or {}).get("path", ""))
        if not path:
            return None
        try:
            parent = str(tctx.resolve(path).parent.relative_to(tctx.working_directory.resolve()))
        except Exception:  # noqa: BLE001
            return None
        return {"tool": "list_dir", "args": {"path": parent or "."},
               "thought": f"[m19-repair:REVALIDATE] confirma o estado real de '{parent}' antes de decidir"}
    if strategy == "REFRESH_STATE":
        return {"tool": "list_dir", "args": {"path": "."},
               "thought": "[m19-repair:REFRESH_STATE] revalida o estado do projecto antes de repetir"}
    if strategy == "ALTERNATIVE_TOOL":
        if step.tool == "doc_read":
            path = str((step.args or {}).get("path", ""))
            if path.lower().endswith(_DOC_TO_READABLE_EXT):
                return {"tool": "read_file", "args": {"path": path},
                       "thought": "[m19-repair:ALTERNATIVE_TOOL] doc_read falhou; read_file é equivalente para texto simples"}
        return None
    return None   # MODIFY_PLAN/TEAM_REVIEW/RESEARCH/ESCALATE/STOP/APPLY_COMPENSATION/REPEAT_SIMULATION: sem tool call directo daqui


# ---------------------------------------------------------------------------
# LOOP PROTECTION — orçamento por CAUSA (não por assinatura tool:erro crua,
# que M17 já cobre) porque CORRECT_ARGUMENTS muda os argumentos a cada
# tentativa: duas tentativas com args DIFERENTES da MESMA causa nunca
# disparariam agent/execution_controller.py::detect_stagnation() (chaves de
# assinatura distintas), mas continuam a ser a mesma causa por reparar.
# ---------------------------------------------------------------------------
def record_repair_attempt(task, step, failure_class: str, strategy: str, *, outcome: str = "",
                          counts: bool = True) -> dict:
    """`counts=False` regista a deliberação no histórico de reparações sem
    gastar orçamento (M36.3b): `attempts_by_cause` é o orçamento de ACÇÕES DE
    REPARAÇÃO, e uma investigação read-only não reparou nada. O sítio onde a
    investigação é contada é `research_by_cause` — separado de propósito, para
    que "já tentei consertar 2x" e "já observei 1x" nunca se confundam."""
    st = state(task)
    ck = cause_key(step, failure_class)
    if counts:
        st["attempts_by_cause"][ck] = st["attempts_by_cause"].get(ck, 0) + 1
    entry = {"step": step.n, "tool": step.tool, "failure_class": failure_class,
             "cause_key": ck, "strategy": strategy, "outcome": outcome, "ts": time.time()}
    st["repairs"].append(entry)
    if len(st["repairs"]) > _MAX_REPAIRS_HISTORY:
        del st["repairs"][: len(st["repairs"]) - _MAX_REPAIRS_HISTORY]
    return entry


def resolve_pending_repair_verification(task, step) -> Optional[str]:
    """Chamado para CADA Step real anexado a task.steps (todos os ramos de
    agent/runtime.py::_execute()) — se o passo ANTERIOR injectou uma acção
    de reparação (ver after_step_failure()), este É o passo que a executou;
    verify_repair() decide REPAIR_CONFIRMED/SUPPORTED/UNVERIFIED/FAILED a
    partir do resultado REAL desse passo (nunca 'returncode 0 = reparado').
    Sem marcador pendente, não faz nada (custo zero no caminho normal)."""
    st = state(task)
    ck = st.get("pending_repair_verify_ck")
    if not ck:
        return None
    st["pending_repair_verify_ck"] = None
    outcome = verify_repair(task, step)
    for entry in reversed(st["repairs"]):
        if entry.get("cause_key") == ck and not entry.get("outcome"):
            entry["outcome"] = outcome
            break
    return outcome


def repair_loop_detected(task, step, failure_class: str, *, config) -> bool:
    st = state(task)
    ck = cause_key(step, failure_class)
    return st["attempts_by_cause"].get(ck, 0) >= getattr(config, "max_repair_attempts_per_cause", 2)


# ---------------------------------------------------------------------------
# VERIFICAÇÃO DE REPARAÇÃO — nunca "returncode 0 = reparado". Reusa a MESMA
# máquina epistémica: uma reparação é FACT/EVIDENCE_SUPPORTED (CONFIRMED/
# SUPPORTED), INFERENCE/ASSUMPTION/UNCERTAIN (UNVERIFIED) ou o repair_step
# falhou de facto (FAILED) — nunca inventado por fora dessa progressão.
# ---------------------------------------------------------------------------
def verify_repair(task, repair_step) -> str:
    from . import epistemic
    if repair_step.ok is False:
        return "REPAIR_FAILED"
    txn = getattr(repair_step, "transaction", None) or {}
    verification = txn.get("verification") if isinstance(txn.get("verification"), dict) else None
    subject = f"reparação do passo {repair_step.n}"
    if verification is not None:
        ev_type, quality = "DETERMINISTIC_CHECK", ("DIRECT_OBSERVATION" if verification.get("ok") else "UNVERIFIED")
        ev = epistemic.register_evidence(task, type=ev_type, source=f"m19:verify:{repair_step.n}",
                                         source_quality=quality, provenance={"ok": verification.get("ok")})
        value = "OK" if verification.get("ok") else "FALHOU"
    else:
        ev = epistemic.evidence_from_tool_result(task, repair_step)
        value = "OK" if repair_step.ok else "FALHOU"
    claim = epistemic.register_claim(task, subject=subject, value=value, evidence_ids=[ev["id"]], basis="OBSERVED")
    status = epistemic.explain(task, claim["id"]).get("status", "UNKNOWN")
    if value == "FALHOU":
        return "REPAIR_FAILED"
    return {"FACT": "REPAIR_CONFIRMED", "EVIDENCE_SUPPORTED": "REPAIR_SUPPORTED"}.get(status, "REPAIR_UNVERIFIED")


# ---------------------------------------------------------------------------
# ORQUESTRAÇÃO — ponto único chamado por agent/runtime.py::_execute() nos
# dois sítios onde uma tentativa de execução REAL falhou (bloqueio de
# simulação M18, e falha de spec.run()). DENY/confirmação recusada/tool
# desconhecida NUNCA chamam esta função — a fronteira "reparação nunca
# contorna policy/confirmação" fica garantida por AUSÊNCIA de call site, não
# só por um `if` interno (ver docs, secção REPAIR SAFETY).
# ---------------------------------------------------------------------------
# A sonda como PROGRAMA invocado: no início do comando ou de um segmento
# (`;`/`&&`/`||`/pipe), possivelmente com caminho (`.venv/bin/pytest`), ou a
# seguir a `-m`/`run`/`exec` (`python -m pytest`, `uv run pytest`). NÃO casa
# "pytest" como argumento no meio (`pip install pytest-xdist`, `grep -l pytest`).
# Mesmas duas sondas que `is_probe_step()` reconhece para `run`, mas exigindo
# posição de programa — é só isso que esta constante acrescenta.
_PROBE_INVOCATION = re.compile(
    r"(?:^|[;&|]\s*|\s(?:-m|run|exec)\s+)(?:[\w./-]*/)?(?:pytest3?|py_compile)(?:\s|$)")


def _is_red_test_result(step) -> bool:
    """Uma sonda de testes que CORREU e reportou testes vermelhos (rc=1) é um
    resultado de validação, não uma falha reparável do passo.

    A taxonomia deste módulo é ao nível do PASSO; "os testes falham" é um
    facto de VALIDATION ao nível da TASK, que classify_task_failure_class()
    já cobre e que o docstring de classify_failure() proíbe duplicar aqui. Sem
    esta porta, todo o pytest vermelho entrava como UNKNOWN, gastava RESEARCH
    à primeira ocorrência e ESCALATE à segunda — e ESCALATE mata o nó.

    Estreita de propósito, e as quatro condições são todas necessárias:

      is_probe_step     um `run` qualquer com rc=1 não é um veredicto de teste;
      invoca a sonda    `is_probe_step()` aceita QUALQUER comando que contenha a
                        substring "pytest" — o que lá basta (só decide se uma
                        sonda falhada conta como defeito do entregável) mas aqui
                        não: `pip install pytest-xdist` ou `grep -l pytest *.py`
                        a falhar a sério com rc=1 e stderr vazio (o pip escreve
                        erros em stdout) ficariam engolidos para sempre. Exige-se
                        que "pytest" seja o programa invocado, não uma palavra no
                        meio dos argumentos. `is_probe_step()` NÃO é alterada:
                        esta é uma condição mais forte só para esta porta;
      exit_code == 1    rc=2/4/5 são a sonda a NÃO produzir veredicto, e essas
                        continuam a ter direito a failure intelligence;
      error vazio       preserva a precedência de tudo o que já é classificado
                        a partir de step.error. Um pytest morto a meio por OOM,
                        por [REMOTE_FAILED] ou por timeout traz texto no
                        stderr, e continua a ser RESOURCE/REMOTE/INFRASTRUCTURE
                        como sempre foi.

    As restantes classes que não dependem de step.error não são alcançáveis
    aqui: um passo recusado pela simulação traz `[CLASS]` em step.error e nem
    chega a executar (logo exit_code é None), TRANSACTION exige
    `committed` verdadeiro (que um passo falhado não tem), e IDEMPOTENCY exige
    `spec.idempotent is False`, que a tool `run` não declara."""
    from .validation import is_probe_step
    return (getattr(step, "exit_code", None) == 1
            and not (step.error or "").strip()
            and is_probe_step(step)
            and bool(_PROBE_INVOCATION.search((step.args or {}).get("command", ""))))


# M36.3b: o orçamento por causa conta REPARAÇÕES EXECUTADAS. Estas três não
# reparam nada: RESEARCH observa (e tem o seu próprio contador,
# research_by_cause), ESCALATE/STOP são desfechos — a causa deixa de ser
# reparável, e gastar orçamento a registar isso só servia para condenar a
# ocorrência SEGUINTE de uma causa que já tinha sido encerrada. Tudo o resto
# (RETRY/CORRECT_ARGUMENTS/REVALIDATE/REFRESH_STATE/ALTERNATIVE_TOOL com acção
# real, MODIFY_PLAN, TEAM_REVIEW, APPLY_COMPENSATION) continua a contar.
_NON_REPAIRING_STRATEGIES = ("RESEARCH", "ESCALATE", "STOP")


def after_step_failure(task, step, *, spec, tctx, config) -> dict:
    if step.ok is not False:
        return {"strategy": "NONE"}
    if _is_red_test_result(step):
        # NONE antes de qualquer escrita de estado: sem record_repair_attempt(),
        # sem entrada em attempts_by_cause, e runtime.py devolve-se a si mesmo
        # antes de emitir failure.diagnosed (ver _on_step_failure).
        return {"strategy": "NONE", "reason": "sonda de testes com veredicto vermelho "
                                              "(rc=1) — resultado de validação, não falha do passo"}
    failure_class = classify_failure(task, step, spec=spec)
    diagnosis = diagnose(task, step, failure_class, spec=spec, tctx=tctx)
    decision = select_repair(task, step, failure_class, diagnosis, config=config, spec=spec, tctx=tctx)
    strategy = decision["strategy"]
    research = None
    if strategy == "RESEARCH":
        # M36.3b, evidence-first: causa por estabelecer -> reunir evidência
        # determinística -> reclassificar -> voltar a escolher. A investigação
        # corre AQUI e AGORA; não fica uma intenção pendente que ninguém
        # executa, que era exactamente o defeito. Sem consumo de orçamento:
        # não houve reparação nenhuma, só observação. Consequência do
        # contrato: RESEARCH nunca sai desta função — ou virou uma reparação
        # real (reclassificada), ou virou ESCALATE/TEAM_REVIEW.
        research = investigate_unknown(task, step, spec=spec, tctx=tctx)
        record_research(task, cause_key(step, failure_class))
        if research["reclassified"]:
            failure_class = research["reclassified"]
            diagnosis = diagnose(task, step, failure_class, spec=spec, tctx=tctx)
        decision = select_repair(task, step, failure_class, diagnosis, config=config, spec=spec, tctx=tctx)
        strategy = decision["strategy"]
    if repair_loop_detected(task, step, failure_class, config=config) and strategy not in ("ESCALATE", "STOP"):
        strategy = "ESCALATE"
        decision = {"strategy": strategy, "reason": "orçamento de reparação por causa esgotado"}
    action = None
    if strategy in ("RETRY", "CORRECT_ARGUMENTS", "REVALIDATE", "REFRESH_STATE", "ALTERNATIVE_TOOL"):
        action = build_repair_action(task, step, strategy, spec=spec, tctx=tctx)
        if action is None:
            strategy = "ESCALATE"
            decision = {"strategy": strategy, "reason": f"sem acção determinística disponível para {decision['strategy']}"}
    ck = cause_key(step, failure_class)
    record_repair_attempt(task, step, failure_class, strategy,
                          counts=strategy not in _NON_REPAIRING_STRATEGIES)
    if action is not None:
        # B2: a reparação pertence à folha do passo que repara (ligação
        # estrutural pelo n do passo, nunca pela ordem em que chega).
        action["_repair_of"] = step.n
        st = state(task)
        st["pending_repair_action"] = action
        st["pending_repair_verify_ck"] = ck
    return {"strategy": strategy, "reason": decision.get("reason", ""), "failure_class": failure_class,
           "cause_strength": cause_strength(diagnosis), "action": action,
           "research": research}


def consume_pending_repair_action(task) -> Optional[dict]:
    st = state(task)
    action = st.get("pending_repair_action")
    st["pending_repair_action"] = None
    return action


# ---------------------------------------------------------------------------
# VIOLAÇÃO DE CONTRATO DO PLANEADOR (missão M36.3b). Uma acção vazia ou
# impossível de parsear é um defeito do PLANEADOR, e a taxonomia deste módulo
# é ao nível do PASSO — por isso NÃO ganha uma FAILURE_CLASS nova e NÃO entra
# em attempts_by_cause: não existe Step, não existe tool, não existe causa de
# passo a reparar. Fica observável no MESMO estado (task.context['failure']),
# com contador próprio, e é o único sítio em todo o módulo que é alimentado
# sem um Step falhado.
#
# O contador daqui é HISTÓRICO (diagnóstico, inspecção, `ai job show`), NUNCA
# o orçamento activo de uma deliberação (auditoria de M36.3b). O orçamento é
# sempre LOCAL a quem está a produzir as acções — a corrida do runtime, ou um
# papel do Team — porque duas unidades de deliberação independentes não
# partilham a culpa de um planeador: um papel esgotado por violações de outro
# papel, ou uma task retomada que nasce já esgotada pelo estado da corrida
# anterior, são ambos falsos esgotamentos. Por isso este módulo NÃO exporta
# nenhum predicado "esgotado?" sobre o estado: exporta só o limite.
# ---------------------------------------------------------------------------
_MAX_PLANNER_VIOLATIONS = 3


def _planner_violations(task) -> dict:
    return state(task).setdefault("planner_violations",
                                  {"total": 0, "consecutive": 0, "last": {}})


def record_planner_violation(task, *, kind: str, reason: str, after_steps: int = 0) -> dict:
    pv = _planner_violations(task)
    pv["total"] += 1
    pv["consecutive"] += 1
    pv["last"] = {"kind": kind, "reason": reason[:200], "after_steps": after_steps, "ts": time.time()}
    return pv


def clear_planner_violations(task) -> None:
    """Uma acção válida fecha a série: o contador é de violações CONSECUTIVAS
    (mesma disciplina de execution_controller.consecutive_failures), nunca um
    total que condenasse uma task longa por duas más respostas distantes."""
    pv = state(task).get("planner_violations")
    if pv:
        pv["consecutive"] = 0


def planner_violation_limit(config) -> int:
    """Limite de violações CONSECUTIVAS por unidade de deliberação. Ponto
    único: runtime (`AgentRuntime._execute`) e Team (`_run_role`) leem-no
    daqui, cada um contra o SEU contador local — é o que garante que os dois
    caminhos têm o mesmo contrato sem partilharem orçamento."""
    return getattr(config, "max_planner_violations", _MAX_PLANNER_VIOLATIONS)


# ---------------------------------------------------------------------------
# APRENDIZAGEM ORIENTADA A DESFECHO -> M14 (nunca escreve memória
# directamente: produz um MemoryCandidate e reusa evaluate_candidate()/
# promote() já existentes). M19 NUNCA cria/activa skills — um passo de
# reparação bem-sucedido é só mais um Step em task.steps, por isso
# agent/skill_governance.py::extract_procedure() (M15, inalterado) já o
# inclui automaticamente quando a task completa e valida — sem wiring novo.
# ---------------------------------------------------------------------------
def consider_failure_outcomes(task, store) -> list[dict]:
    """Chamado do finally block de AgentRuntime.run(), ao lado de
    consider_task_outcome()/consider_skill_outcome() já existentes (M14/M15).
    Só produz candidato para reparações VALIDADAS (REPAIR_CONFIRMED/
    REPAIR_SUPPORTED) — nunca por um único REPAIR_UNVERIFIED/FAILED
    (overgeneralização proibida pelo brief)."""
    if store is None or not isinstance(getattr(task, "context", None), dict):
        return []
    repairs = state(task).get("repairs", [])
    validated = [r for r in repairs if r.get("outcome") in ("REPAIR_CONFIRMED", "REPAIR_SUPPORTED")]
    if not validated:
        return []
    from .memory_governance import candidate_from_repair_outcome, evaluate_candidate, promote
    promoted = []
    for r in validated[-3:]:   # bounded: no máximo 3 candidatos por task, mais recentes
        candidate = candidate_from_repair_outcome(
            task, failure_class=r["failure_class"], strategy=r["strategy"], outcome=r["outcome"],
            step_n=r["step"])
        if candidate is None:
            continue
        decision = evaluate_candidate(candidate, store)
        item = promote(decision, store)
        if item is not None:
            promoted.append(item.payload())
    return promoted


# ---------------------------------------------------------------------------
# RECUPERAÇÃO HISTÓRICA (só consultiva — nunca execução cega, brief secção
# SIMILAR FAILURE RETRIEVAL: "current-state validation is mandatory").
# ---------------------------------------------------------------------------
def search_similar_failures(memory_store, project_id: str, failure_class: str, tool: str) -> list[dict]:
    if memory_store is None or not project_id:
        return []
    try:
        chunks = memory_store.search(f"falha {tool} {failure_class}", project_id=project_id,
                                     types=["LESSON", "EPISODIC"], top_k=3)
    except Exception:  # noqa: BLE001 - memória indisponível nunca bloqueia o diagnóstico
        return []
    return [{"text": c.text[:300], "source": c.source, "confidence": c.provenance().get("confidence", "")}
           for c in chunks]
