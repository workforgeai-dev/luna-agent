"""LUNA EPISTEMIC LAYER (missão M12): impede a Luna de tratar `plausible` como
`verified` e `claim` como `fact`. Vive em `task.context["epistemic"]` — mesmo
padrão de `task.context["executive"]`/`["team"]`/`["world"]` (efémero, nunca
escrito em agent/memory.py — Fase 20: Epistemic State != Memory).

Não duplica o que já existe (auditoria M12 Fase 0):
  - `agent/validation.py::Check` já distingue "execution" de "content" —
    reutilizado como evidência DETERMINISTIC_CHECK, nunca reimplementado.
  - `agent/team.py::task.context["team"]["conflicts"]` já é um contradiction
    engine primitivo (CRITIC levanta, `_round_verifier` resolve por
    `validate()`, nunca por votação) — este módulo NÃO o substitui; para
    claims registados aqui, `detect_contradictions()` segue a MESMA regra
    ("nunca resolver por consenso/votação").
  - `agent/knowledge.py::Chunk.provenance()` já é proveniência estruturada de
    RAG/memória/documentos — reutilizada por referência, nunca copiada.
  - `agent/world.py::ServiceState/MachineState` já têm `source`+`observed_at`
    — envolvidos (wrapped) como evidência WORLD_OBSERVATION, não duplicados.

Regra dura do brief: nunca um "truth score" opaco. `evaluate_claim()` devolve
sempre uma estrutura explicável (contagens + razão), nunca só um número.
"""
from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from typing import Any, Optional

EPISTEMIC_STATUS = ("FACT", "EVIDENCE_SUPPORTED", "INFERENCE", "ASSUMPTION",
                    "UNCERTAIN", "UNKNOWN", "CONFLICTING")
SOURCE_QUALITY = ("DIRECT_OBSERVATION", "PRIMARY_SOURCE", "RELIABLE_SECONDARY",
                  "SECONDARY", "UNVERIFIED", "UNKNOWN")
# Só os tipos que este código realmente produz (auditoria Fase 0/3) — não a
# enumeração gigante do brief. Novo tipo só quando houver um produtor real.
EVIDENCE_TYPE = ("USER_STATEMENT", "WORLD_OBSERVATION", "TOOL_RESULT",
                 "DETERMINISTIC_CHECK", "RAG_RESULT", "DOCUMENT", "MEMORY",
                 "MODEL_INFERENCE", "WEB_SOURCE")
FRESHNESS = ("FRESH", "AGING", "STALE", "UNKNOWN")

# TTL por tipo (Fase 11: "não aplicar TTL universal") — segundos até AGING;
# STALE a partir de 3x isto. WORLD_OBSERVATION usa a mesma escala do TTL do
# World Model (M11); MEMORY/USER_STATEMENT envelhecem devagar (semanas);
# MODEL_INFERENCE envelhece depressa (é derivado, depende do contexto que já
# pode ter mudado).
_TTL_SECONDS = {
    "WORLD_OBSERVATION": 30, "TOOL_RESULT": 3600, "DETERMINISTIC_CHECK": 3600,
    "RAG_RESULT": 86400, "DOCUMENT": 86400, "MEMORY": 604800,
    "USER_STATEMENT": 604800, "MODEL_INFERENCE": 1800,
    # M25: uma fonte externa envelhece na escala de um documento. O que impede
    # a falsa actualidade não é este TTL — é `observed_at` ser a data de
    # PUBLICAÇÃO (agent/research.py::Source.observed_at), pelo que uma página
    # antiga lida hoje entra já como STALE, e uma sem data conhecida como
    # UNKNOWN. Nunca FRESH por ter sido descarregada agora.
    "WEB_SOURCE": 86400,
}
_AGING_FACTOR = 3

# Fase 4: qualidade da fonte NUNCA determina verdade automaticamente — só
# entra como factor em evaluate_claim(). Confiança de memória (M10/M12: o
# campo confidence de MemoryItem, agora transportado por Chunk.provenance())
# mapeia para qualidade de fonte, não para status directamente.
_MEMORY_CONFIDENCE_TO_QUALITY = {
    "CONFIRMED": "PRIMARY_SOURCE", "USER_STATED": "RELIABLE_SECONDARY",
    "INFERRED": "SECONDARY", "MODEL_INFERRED": "UNVERIFIED",
}

# D1/D2: confianças de memória cuja proveniência é SUFICIENTEMENTE DETERMINADA
# para apoiar a resposta no caminho generalizado (`register_answer_claim` com
# `force`). São exactamente as que `_MEMORY_CONFIDENCE_TO_QUALITY` leva a uma
# `source_quality` que `status_from_evidence_list` conta como `quality_ok`
# (RELIABLE_SECONDARY/PRIMARY_SOURCE) — a mesma taxonomia, não uma segunda.
_DETERMINED_MEMORY = {"CONFIRMED", "USER_STATED"}
# H1/P1: classes de `Step.risk` (contracts.RiskLevel) que são OBSERVAÇÃO e
# podem apoiar a resposta factual; tudo o que tem efeito fica de fora.
_OBSERVATION_RISKS = {"READ_ONLY", "EXTERNAL"}


@dataclass
class Evidence:
    id: str
    type: str                        # ver EVIDENCE_TYPE
    source: str                      # curto: "doctor:LLM" | "validation:pytest" | "task:step:3"
    reference: str = ""              # pointer para o original (nunca copia o conteúdo)
    source_quality: str = "UNKNOWN"  # ver SOURCE_QUALITY — nunca decide status por si só
    provenance: dict = field(default_factory=dict)
    observed_at: float = 0.0
    retrieved_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Claim:
    id: str
    subject: str                     # o que se afirma, ex.: "UM790 disponível"
    value: str = ""                  # o valor afirmado, ex.: "AVAILABLE" — permite detectar
                                     # contradição real (mesmo subject, value diferente)
    status: str = "UNKNOWN"          # ver EPISTEMIC_STATUS
    basis: str = "OBSERVED"          # OBSERVED|INFERRED|ASSUMED — origem declarada (Fase 6/13)
    evidence_ids: list = field(default_factory=list)
    scope: dict = field(default_factory=dict)      # ex.: {"machine": "LAPTOP"} — Fase 10
    valid_from: Optional[float] = None              # Fase 9
    valid_until: Optional[float] = None
    contradictions: list = field(default_factory=list)   # ids de outros claims em conflito
    observed_at: float = 0.0
    created_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def state(task) -> dict:
    """Mesmo padrão de agent/team.py/executive.py/world.py: efémero em
    task.context['epistemic'], nunca em agent/memory.py (Fase 20)."""
    return task.context.setdefault("epistemic", {"claims": {}, "evidence": {}})


def _new_id(prefix: str, existing: dict) -> str:
    return f"{prefix}{len(existing) + 1}"


def register_evidence(task, *, type: str, source: str, reference: str = "",
                      source_quality: str = "UNKNOWN", provenance: Optional[dict] = None,
                      observed_at: Optional[float] = None) -> dict:
    """Fase 3: nunca guarda segredos (source/reference passam por
    redact_secrets — defesa em profundidade, mesma disciplina da M10/M11)."""
    from .knowledge import redact_secrets
    st = state(task)
    now = time.time()
    ev = Evidence(id=_new_id("ev", st["evidence"]), type=type,
                 source=redact_secrets(source), reference=redact_secrets(reference),
                 source_quality=source_quality, provenance=provenance or {},
                 observed_at=observed_at if observed_at is not None else now, retrieved_at=now)
    st["evidence"][ev.id] = ev.to_dict()
    return st["evidence"][ev.id]


def register_claim(task, *, subject: str, value: str = "", evidence_ids=(),
                   scope: Optional[dict] = None, basis: str = "OBSERVED",
                   valid_from: Optional[float] = None, valid_until: Optional[float] = None) -> dict:
    """Fase 1: status NUNCA é passado directamente por quem chama — é sempre
    recomputado por evaluate_claim() a partir da evidência (Fase 21: nenhum
    caminho de código pode atribuir FACT a um claim sem evidência real).

    M13 Fase 10/11: `subject`/`value` agora podem vir de produção real
    (task.request/task.result, texto do utilizador/LLM) em vez de só valores
    de teste controlados — passam por redact_secrets() pela mesma razão de
    register_evidence() (defesa em profundidade, nunca persistir uma
    credencial ecoada por um tool/RAG/LLM)."""
    from .knowledge import redact_secrets
    st = state(task)
    now = time.time()
    claim = Claim(id=_new_id("cl", st["claims"]), subject=redact_secrets(subject),
                 value=redact_secrets(value),
                 basis=basis, evidence_ids=list(evidence_ids), scope=scope or {},
                 valid_from=valid_from, valid_until=valid_until,
                 observed_at=now, created_at=now)
    st["claims"][claim.id] = claim.to_dict()
    evaluate_claim(task, claim.id)
    return st["claims"][claim.id]


def find_claim(task, *, subject: str, value: str = "") -> Optional[dict]:
    """Fase 14: para corroboração real — antes de criar um claim novo,
    procura se já existe um com o mesmo subject (e value, quando dado), para
    ACRESCENTAR evidência em vez de criar um segundo claim desligado do
    primeiro."""
    for c in state(task)["claims"].values():
        if c["subject"] == subject and (not value or c["value"] == value):
            return c
    return None


def add_evidence_to_claim(task, claim_id: str, evidence_id: str) -> dict:
    """Fase 14: corroboração — uma segunda fonte a apoiar o MESMO claim
    (nunca resolvida por votação; só aumenta `supporting`, recomputado por
    evaluate_claim() com as mesmas regras de sempre)."""
    st = state(task)
    claim = st["claims"][claim_id]
    if evidence_id not in claim["evidence_ids"]:
        claim["evidence_ids"].append(evidence_id)
    evaluate_claim(task, claim_id)
    return st["claims"][claim_id]


def freshness_of(evidence: dict, *, now: Optional[float] = None) -> str:
    """Fase 11: TTL por TIPO, nunca universal."""
    if not evidence.get("observed_at"):
        return "UNKNOWN"
    now = time.time() if now is None else now
    ttl = _TTL_SECONDS.get(evidence.get("type", ""), _TTL_SECONDS["MODEL_INFERENCE"])
    age = now - evidence["observed_at"]
    if age <= ttl:
        return "FRESH"
    if age <= ttl * _AGING_FACTOR:
        return "AGING"
    return "STALE"


def _scopes_compatible(a: dict, b: dict) -> bool:
    """Fase 10: dois claims só se contradizem se o scope for compatível — um
    claim sem scope declarado é genérico (compatível com qualquer scope
    concreto); dois claims com scopes diferentes e explícitos não colidem."""
    if not a or not b:
        return True
    return all(a.get(k) == v for k, v in b.items() if k in a)


def _windows_overlap(a: dict, b: dict) -> bool:
    """Fase 9: sem janela declarada, assume-se válido "agora" — só claims
    com janelas EXPLICITAMENTE disjuntas escapam à contradição."""
    a_from, a_until = a.get("valid_from"), a.get("valid_until")
    b_from, b_until = b.get("valid_from"), b.get("valid_until")
    if a_until is not None and b_from is not None and a_until < b_from:
        return False
    if b_until is not None and a_from is not None and b_until < a_from:
        return False
    return True


def detect_contradictions(task) -> list[dict]:
    """Fase 8: CLAIM A->X vs CLAIM B->Y com o mesmo subject/scope/janela
    temporal e value DIFERENTE => CONFLICTING. Nunca por votação (mesma
    regra que agent/team.py já usa) — resolve-se só com nova evidência,
    verificação, resolução de fonte/tempo/scope (Fase 9/10)."""
    st = state(task)
    claims = st["claims"]
    found = []
    ids = list(claims)
    for i, ida in enumerate(ids):
        a = claims[ida]
        for idb in ids[i + 1:]:
            b = claims[idb]
            if a["subject"] != b["subject"] or a["value"] == b["value"] or not a["value"] or not b["value"]:
                continue
            if not _scopes_compatible(a["scope"], b["scope"]):
                continue
            if not _windows_overlap(a, b):
                continue
            if idb not in a["contradictions"]:
                a["contradictions"].append(idb)
            if ida not in b["contradictions"]:
                b["contradictions"].append(ida)
            found.append({"a": ida, "b": idb, "subject": a["subject"]})
    return found


def _confidence_label(*, verified: bool, supporting: int, contradicting: int,
                      quality_ok: bool, direct: bool = False) -> dict:
    """Fase 7 (regra fundamental): NUNCA um número opaco — sempre etiqueta +
    razão explicável a partir das contagens reais."""
    if contradicting:
        return {"label": "conflicting", "why": f"{contradicting} evidência(s) em conflito"}
    if verified:
        return {"label": "strong", "why": "verificação determinística independente"}
    if direct:
        return {"label": "qualified", "why": "observação directa (sem verificação cruzada)"}
    if supporting >= 2 and quality_ok:
        return {"label": "qualified", "why": f"{supporting} evidências corroborantes, fonte razoável"}
    if supporting >= 1:
        return {"label": "weak", "why": f"{supporting} evidência, sem verificação independente"}
    return {"label": "none", "why": "sem evidência"}


def status_from_evidence_list(evidences: list, *, basis: str = "OBSERVED",
                              contradicting: int = 0, now: Optional[float] = None) -> dict:
    """Mesmas regras de _status_from_evidence(), sobre uma lista de evidência
    solta em vez de um claim dentro de uma task.

    Existe porque o World Model (M27) é PERSISTENTE e o epistemic é efémero
    por task: sem isto, M27 teria de reimplementar estas regras e passaria a
    haver duas taxonomias de confiança a divergir com o tempo. Aqui há uma só,
    e é esta. Função pura: não escreve em lado nenhum."""
    supporting = len(evidences)
    verified = any(e["type"] == "DETERMINISTIC_CHECK"
                  and e["source_quality"] in ("DIRECT_OBSERVATION", "PRIMARY_SOURCE")
                  for e in evidences)
    direct = any(e["source_quality"] == "DIRECT_OBSERVATION" for e in evidences)
    quality_ok = any(e["source_quality"] in ("DIRECT_OBSERVATION", "PRIMARY_SOURCE",
                                             "RELIABLE_SECONDARY") for e in evidences)
    only_model_inference = evidences and all(e["type"] == "MODEL_INFERENCE" for e in evidences)
    freshnesses = [freshness_of(e, now=now) for e in evidences]
    freshness = "UNKNOWN"
    if freshnesses:
        order = {"FRESH": 0, "AGING": 1, "STALE": 2, "UNKNOWN": 3}
        freshness = min(freshnesses, key=lambda f: order[f])

    if contradicting:
        status = "CONFLICTING"
    elif not evidences:
        status = "UNKNOWN"
    elif only_model_inference:
        # Fase 13 (obrigatório): output de LLM nunca é FACT — fica sempre
        # INFERENCE/ASSUMPTION, independentemente de quantas vezes se repita.
        status = "ASSUMPTION" if basis == "ASSUMED" else "INFERENCE"
    elif (verified and direct) or (verified and quality_ok):
        status = "FACT"
    elif verified or quality_ok:
        status = "EVIDENCE_SUPPORTED"
    elif basis == "ASSUMED":
        status = "ASSUMPTION"
    elif basis == "INFERRED":
        status = "INFERENCE"
    else:
        status = "UNCERTAIN"

    confidence = _confidence_label(verified=verified, supporting=supporting,
                                   contradicting=contradicting, quality_ok=quality_ok, direct=direct)
    return {"status": status, "supporting": supporting, "contradicting": contradicting,
            "verified": verified, "freshness": freshness, "confidence": confidence}


def _status_from_evidence(task, claim_id: str, *, now: Optional[float] = None) -> dict:
    """Recomputa status+explicação de UM claim a partir da SUA evidência e
    do SEU campo `contradictions` já actualizado — nunca chama
    detect_contradictions() (isso é global, feito uma vez por
    evaluate_claim(), nunca por claim)."""
    st = state(task)
    claim = st["claims"][claim_id]
    evidences = [st["evidence"][eid] for eid in claim["evidence_ids"] if eid in st["evidence"]]
    result = status_from_evidence_list(evidences, basis=claim["basis"],
                                       contradicting=len(claim["contradictions"]), now=now)
    claim["status"] = result["status"]
    return {"claim_id": claim_id, **result}


def evaluate_claim(task, claim_id: str, *, now: Optional[float] = None) -> dict:
    """Fase 7: a função central. Explica sempre — nunca um score isolado.
    Recomputa `status` a partir da evidência real; é a ÚNICA função pública
    que garante `claim['status']` consistente (Fase 21: sem caminho para
    "definir FACT à mão"). Recomputa TODOS os claims da task, não só
    `claim_id`: detect_contradictions() pode ter alterado o `contradictions`
    de OUTRO claim (ex.: um novo claim B contradiz um claim A já existente) —
    sem isto, A ficaria com `contradictions` actualizado mas `status`
    desactualizado (bug real, apanhado em desenvolvimento)."""
    st = state(task)
    detect_contradictions(task)
    for cid in st["claims"]:
        result = _status_from_evidence(task, cid, now=now)
        if cid == claim_id:
            out = result
    return out


def claim_from_world_service(task, service: dict, *, subject: str, value: str,
                             scope: Optional[dict] = None) -> dict:
    """Fase 16: World Model (M11) produz OBSERVATIONS; aqui interpretam-se
    como evidência WORLD_OBSERVATION (nunca duplica ServiceState/
    MachineState — só envolve por referência)."""
    ev = register_evidence(task, type="WORLD_OBSERVATION", source=f"world:{service['id']}",
                           reference=service.get("source", "doctor"),
                           source_quality="DIRECT_OBSERVATION",
                           provenance={"state": service.get("state") or service.get("availability"),
                                      "detail": service.get("detail", "")},
                           observed_at=service.get("observed_at"))
    return register_claim(task, subject=subject, value=value, evidence_ids=[ev["id"]],
                          scope=scope, basis="OBSERVED")


def claim_from_validation(task, check: dict, *, subject: str) -> dict:
    """Fase 12: validate() já é verificação determinística — eleva
    UNVERIFIED a FACT/EVIDENCE_SUPPORTED quando `ok` e `level=='content'`
    (verificação independente); `level=='execution'` só sobe a
    EVIDENCE_SUPPORTED (correu sem erro, conteúdo não provado — mesma
    semântica honesta de agent/validation.py).

    Idempotente por subject (M13 Fase 1): validate() pode correr mais que
    uma vez para a MESMA task (self-review repara e revalida) — uma segunda
    chamada com um `value` diferente (ex.: FAIL -> PASS depois de reparado)
    ACTUALIZA a mesma claim em vez de criar uma segunda que contradiria a
    primeira (seria um falso CONFLICTING: não são dois checks a discordar,
    é o MESMO check reavaliado depois de uma correcção real, Fase 9)."""
    quality = "PRIMARY_SOURCE" if check.get("level") == "content" else "RELIABLE_SECONDARY"
    value = "PASS" if check.get("ok") else "FAIL"
    existing = find_claim(task, subject=subject)
    if existing:
        if existing["value"] == value:
            return existing
        existing["value"] = value
        existing["evidence_ids"] = []
        ev = register_evidence(task, type="DETERMINISTIC_CHECK",
                               source=f"validation:{check.get('check', '')}",
                               source_quality=quality,
                               provenance={"level": check.get("level", ""), "ok": check.get("ok")})
        return add_evidence_to_claim(task, existing["id"], ev["id"])
    ev = register_evidence(task, type="DETERMINISTIC_CHECK",
                           source=f"validation:{check.get('check', '')}",
                           source_quality=quality,
                           provenance={"level": check.get("level", ""), "ok": check.get("ok")})
    return register_claim(task, subject=subject, value=value, evidence_ids=[ev["id"]], basis="OBSERVED")


def claim_from_llm(task, *, subject: str, value: str, basis: str = "INFERRED") -> dict:
    """Fase 13 (obrigatório): claim sugerido por um LLM nunca começa como
    FACT — só INFERENCE (basis='INFERRED') ou ASSUMPTION (basis='ASSUMED').
    Estruturalmente impossível chegar a FACT/EVIDENCE_SUPPORTED só com isto:
    evaluate_claim() só sobe além de INFERENCE/ASSUMPTION com evidência de
    outro tipo (Fase 21)."""
    if basis not in ("INFERRED", "ASSUMED"):
        basis = "INFERRED"
    ev = register_evidence(task, type="MODEL_INFERENCE", source="llm",
                           source_quality="UNVERIFIED")
    return register_claim(task, subject=subject, value=value, evidence_ids=[ev["id"]], basis=basis)


def evidence_from_chunk(task, chunk_provenance: dict) -> dict:
    """Fase 3/14: RAG/memória/documento -> evidência, reusando
    Chunk.provenance() directamente (nunca copiado/reinventado). Confiança
    de memória (CONFIRMED/USER_STATED/INFERRED/MODEL_INFERRED, M10) mapeia
    para source_quality — só um FACTOR, nunca decide o status por si (Fase 4).
    Extraída de claim_from_chunk() na M13 para ser reutilizável quando várias
    fontes corroboram o MESMO claim (register_answer_claim), sem duplicar
    esta lógica de classificação."""
    label = chunk_provenance.get("collection", "")
    ev_type = "MEMORY" if chunk_provenance.get("confidence") else (
        "DOCUMENT" if chunk_provenance.get("source_path") else "RAG_RESULT")
    quality = _MEMORY_CONFIDENCE_TO_QUALITY.get(chunk_provenance.get("confidence", ""), "SECONDARY")
    return register_evidence(task, type=ev_type, source=f"{ev_type.lower()}:{label}",
                             reference=chunk_provenance.get("chunk_id", ""),
                             source_quality=quality, provenance=dict(chunk_provenance))


def claim_from_chunk(task, chunk_provenance: dict, *, subject: str, value: str) -> dict:
    ev = evidence_from_chunk(task, chunk_provenance)
    return register_claim(task, subject=subject, value=value, evidence_ids=[ev["id"]], basis="OBSERVED")


def evidence_from_tool_result(task, step) -> dict:
    """Fase 2/15: resultado de tool -> evidência TOOL_RESULT, por REFERÊNCIA
    ao Step (task_id + índice), nunca copiando Step.output. Extraída de
    claim_from_tool_result() na M13 pela mesma razão de evidence_from_chunk()."""
    ok = getattr(step, "ok", None)
    quality = "PRIMARY_SOURCE" if ok else ("SECONDARY" if ok is None else "UNVERIFIED")
    return register_evidence(task, type="TOOL_RESULT", source=f"tool:{getattr(step, 'tool', '')}",
                             reference=f"task:{task.id}#step:{getattr(step, 'n', '')}",
                             source_quality=quality, provenance={"ok": ok})


def claim_from_tool_result(task, step, *, subject: str, value: str) -> dict:
    """Tool output não altera o truth state directamente: só entra como
    evidência a favor de UM claim explícito, sempre passado por
    evaluate_claim() (nunca 'se a tool disse ok, o claim é FACT' sem passar
    pela agregação)."""
    ev = evidence_from_tool_result(task, step)
    return register_claim(task, subject=subject, value=value, evidence_ids=[ev["id"]], basis="OBSERVED")


# Fase 3/4/7 (M13): capabilities cujo output vale a pena avaliar
# epistemicamente — nunca GENERAL/CONTENT/CODING/PM/OPS/VISION puros (Fase 6:
# "não executar avaliação epistemológica para todos os tokens de uma
# conversa", só claims relevantes).
_FACTUAL_CAPABILITIES = {"RESEARCH", "OSINT", "SECURITY", "DATA", "DOCS", "STUDY"}


def _answer_decidable(task, claim: dict) -> bool:
    """H1/P1: o claim da resposta só se liga ao critério de resposta quando a
    evidência DECIDE algo: apoiado (FACT/EVIDENCE_SUPPORTED) ou em conflito
    real (CONFLICTING). INFERENCE/ASSUMPTION (só texto do modelo ou fonte
    fraca) é falta de prova, não refutação: ligado, `evidence_from_claim` dava
    ok=False e o critério FAILED sem nada o desmentir."""
    return evaluate_claim(task, claim["id"])["status"] in ("FACT", "EVIDENCE_SUPPORTED",
                                                            "CONFLICTING")


def register_answer_claim(task, *, intent: str, capabilities, subject: str, value: str,
                          force: bool = False,
                          max_sources: int = 20, max_tool_evidence: int = 5) -> Optional[dict]:
    """Fase 3/4/7: liga RAG/research (Fase 3) e output do modelo (Fase 4) a
    UMA claim por task — nunca uma por chunk/frase (Fase 15 do brief: evitar
    "claim explosion"). `subject` é sempre `task.request` (mesma disciplina
    do M10: USER WORDING imutável); `value` é a resposta final do LLM, que
    nunca entra como FACT (claim_from_llm força INFERENCE/ASSUMPTION) — só
    sobe a EVIDENCE_SUPPORTED/FACT se `task.context['retrieved_sources']`
    (já recolhido por ContextProvider.gather(), Fase 3) ou os últimos passos
    de tool bem-sucedidos (Fase 2) tiverem qualidade suficiente.

    Idempotente por desenho (mesmo princípio de
    executive.py::_register_machine_claims, M12): se a claim já existe com o
    MESMO value (ex.: _self_review() volta a chamar isto sem o resultado ter
    mudado), não duplica evidência; só actualiza `value` in-place quando o
    LLM revê a resposta (mesma claim evolui, nunca um segundo claim
    "conflituoso" consigo própria — Fase 9). Quando o value MUDA, a evidência
    antiga é descartada em vez de mantida: evidência RAG/tool associada ao
    value anterior não pode continuar a "apoiar" um value diferente — a claim
    revista reconstrói a sua evidência a partir do estado ACTUAL da task,
    exactamente como uma claim nova."""
    factual = (intent in _FACTUAL_CAPABILITIES) or bool(set(capabilities or ()) & _FACTUAL_CAPABILITIES)
    if not value or not (factual or force):
        return None
    # D1/D2: `force` é o caminho generalizado — uma PERGUNTA factual fora das
    # capabilities factuais (ex.: rota CODING), disparado quando o Executive
    # declarou um critério de resposta. Aqui o ÚNICO apoio admissível é uma
    # fonte RECUPERADA, cuja relevância o mecanismo de recuperação já
    # determinou (`context.gather()` -> retrieved_sources). Um passo de tool
    # bem-sucedido NÃO é apoio: "corri um comando" não é "a resposta está
    # certa" (M36.2), e ligar `recent_ok_steps` no caminho generalizado seria
    # confabulação. Sem fonte determinável, não se cria claim nenhum — o
    # critério de resposta fica SEM RESULTADO e `gate_completion` bloqueia
    # honestamente, em vez de um claim só-MODEL_INFERENCE dar FAILED por
    # refutação que não houve.
    sources = list(task.context.get("retrieved_sources") or [])
    if force and not factual:
        # brief (regra memória/RAG): no caminho generalizado uma fonte
        # recuperada só apoia a resposta quando a proveniência está
        # SUFICIENTEMENTE DETERMINADA — memória CONFIRMED/USER_STATED. RAG,
        # documento e memória inferida ficam de fora: a sua relação com o claim
        # não é garantida pelo mecanismo actual, e não se generaliza a todo o
        # RAG antes de tempo. Sem fonte qualificada não se cria claim nenhum: o
        # critério de resposta fica POR PROVAR e `gate_completion` bloqueia como
        # UNCERTAIN — nunca uma refutação fabricada (FAILED) sobre uma resposta
        # que apenas não está bem apoiada (consistência com B3: "não encontrei"
        # bloqueia, não desmente).
        sources = [s for s in sources if isinstance(s, dict)
                   and s.get("confidence") in _DETERMINED_MEMORY]
        if not sources:
            return None
    existing = find_claim(task, subject=subject)
    if existing and existing["value"] == value:
        if _answer_decidable(task, existing):
            task.context["answer_claim_id"] = existing["id"]
        return existing
    if existing:
        existing["value"] = value
        existing["evidence_ids"] = []
        ev = register_evidence(task, type="MODEL_INFERENCE", source="llm:resposta-revista",
                               source_quality="UNVERIFIED")
        add_evidence_to_claim(task, existing["id"], ev["id"])
        claim = existing
    else:
        claim = claim_from_llm(task, subject=subject, value=value, basis="INFERRED")
    for src in sources[:max_sources]:
        ev = evidence_from_chunk(task, src)
        add_evidence_to_claim(task, claim["id"], ev["id"])
    # Passos de tool bem-sucedidos só apoiam a resposta em capabilities
    # FACTUAIS (RESEARCH/OSINT/…), onde "corri a ferramenta e obtive isto" É
    # a evidência da resposta. No caminho `force` (pergunta factual em rota
    # não-factual, ex.: CODING) NÃO se ligam: um `ls`/`grep` bem-sucedido não
    # prova que a resposta em linguagem natural está certa (M36.2, confabulação).
    # H1/P1: só OBSERVAÇÃO apoia a resposta. A classe vem do `Step.risk` que a
    # policy atribuiu ao passo (READ_ONLY: ler/listar/procurar; EXTERNAL: sonda
    # de rede/OSINT que observa o alvo). Um passo com efeito (SAFE_WRITE/
    # DESTRUCTIVE/PRIVILEGED, ex.: write_file do próprio agente) não é
    # observação independente (mesmo princípio de `data_obligations`); risco
    # desconhecido (None, passo sem decisão da policy) também não. E uma
    # observação sem output (list_dir de pasta vazia, B2 real) não observou nada.
    if factual:
        recent_ok_steps = [s for s in task.steps if getattr(s, "ok", None)
                           and getattr(s, "risk", None) in _OBSERVATION_RISKS
                           and (getattr(s, "output", "") or "").strip()][-max_tool_evidence:]
        for step in recent_ok_steps:
            ev = evidence_from_tool_result(task, step)
            add_evidence_to_claim(task, claim["id"], ev["id"])
    # H1/P1: sem apoio que decida (só MODEL_INFERENCE ou fonte fraca), o claim
    # não é marcado como o da resposta: o critério de resposta fica SEM
    # evidência (INSUFFICIENT -> UNCERTAIN), nunca "refutado" por um claim
    # INFERENCE com ok=False (FAILED fabricado). O claim continua registado.
    if not _answer_decidable(task, state(task)["claims"][claim["id"]]):
        task.context.pop("answer_claim_id", None)
        return state(task)["claims"][claim["id"]]
    # D1/D2: identifica ESTE claim como o da resposta final. `gather_evidence`
    # lê-o para dar à sua evidência a origem `claim:answer:<id>`, e o critério
    # de resposta (`_classify_criterion`) liga-se SÓ a essa sub-família — nunca
    # aos claims de mundo/failure_intelligence/validation que também têm origem
    # `claim:`. Sem isto, o critério de resposta era "verificado" por qualquer
    # claim da task (falso VERIFIED) ou entrava em conflito com claims de passo
    # UNKNOWN sem relação (falso CONFLICTING). É a mesma correcção de M35 para
    # `check:entregavel:<nome>`, uma família acima.
    task.context["answer_claim_id"] = claim["id"]
    return state(task)["claims"][claim["id"]]


def claim_from_team_conflict(task, conflict: dict, verdict: str) -> dict:
    """Fase 5: reusa o motor de contradição do Team Kernel
    (agent/team.py::task.context['team']['conflicts']) — nunca cria um
    segundo evidence board. Cada conflito que o VERIFIER resolve com
    validate() (nunca por consenso/votação, mesma regra de
    team.py::_round_verifier) vira um claim epistémico explicável: subject =
    o texto do conflito já escrito pelo CRITIC, value = RESOLVED/UNKNOWN
    (campo `conflict["status"]`, já decidido pelo team.py). Um verdict PASS
    é tratado como verificação determinística independente (PRIMARY_SOURCE);
    qualquer outro verdict fica sem evidência qualificada (UNVERIFIED) — "sem
    evidência suficiente para resolver", tal como o próprio Team Kernel já
    diz."""
    quality = "PRIMARY_SOURCE" if verdict == "PASS" else "UNVERIFIED"
    ev = register_evidence(task, type="DETERMINISTIC_CHECK", source="team:verifier",
                           source_quality=quality, provenance={"verdict": verdict})
    subject = f"conflito: {conflict['claim'][:120]}"
    existing = find_claim(task, subject=subject)
    if existing:
        existing["value"] = conflict["status"]
        existing["evidence_ids"] = []
        return add_evidence_to_claim(task, existing["id"], ev["id"])
    return register_claim(task, subject=subject, value=conflict["status"],
                          evidence_ids=[ev["id"]], basis="OBSERVED")


def explain(task, claim_id: str) -> dict:
    """Fase 24: "porque razão a Luna acredita isto?" — estruturado, nunca
    chain-of-thought (não inclui Step.description/thought nem prompt/reasoning
    do LLM, só referências a evidência e a sua proveniência)."""
    st = state(task)
    claim = st["claims"].get(claim_id)
    if not claim:
        return {}
    result = evaluate_claim(task, claim_id)
    evidences = [st["evidence"][eid] for eid in claim["evidence_ids"] if eid in st["evidence"]]
    return {
        "subject": claim["subject"], "value": claim["value"], "status": result["status"],
        "confidence": result["confidence"], "freshness": result["freshness"],
        "verified": result["verified"],
        "evidence": [{"type": e["type"], "source": e["source"],
                     "observed_at": e["observed_at"],
                     "freshness": freshness_of(e)} for e in evidences],
        "contradictions": list(claim["contradictions"]),
    }
