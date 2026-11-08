"""M29 — Verificação avançada e verificação independente.

A pergunta que M29 fecha:

    Como é que sabemos que o resultado está CORRECTO, e não apenas que a
    execução CORREU?

A lacuna medida no preflight, reproduzível em três linhas: um `verdict`
`EXECUTED` — cujas próprias `limitations` dizem "conteúdo NÃO verificado
independentemente" — produzia `completion_state = COMPLETE` e
`goal_satisfied = True`, com critérios de sucesso declarados que ninguém
verificava. Os `success_criteria` de M10/M16/M28 existiam desde sempre e eram
texto que só era LISTADO.

    EXECUTADO      a operação devolveu um resultado
    OBSERVADO      o efeito esperado existe estruturalmente
    VERIFICADO     uma verificação determinística estabelece o resultado
    INDEPENDENTE   um segundo caminho de evidência, com origem diferente, concorda
    COMPLETO       critérios de sucesso verificados E sem conflito aberto

Este módulo é dono de: mapeamento critério->evidência, classe de
independência, decisão de profundidade, estado de verificação e cache. NÃO é
dono de: validação determinística (agent/validation.py, reusada), estado
epistémico (agent/epistemic.py, delegado), goal e completion_state
(agent/executive.py), execução (Execution Controller), autorização
(PolicyEngine), encaminhamento de modelo (Broker).

O QUE NÃO FAZ, por construção:
  - não reimplementa `validate()`: consome os `checks` que ele já produz
  - não cria uma segunda pontuação de confiança (usa `epistemic`)
  - não trata acordo entre agentes como evidência (ver `independence_class`)
  - não deixa um modelo declarar nada verificado (ver `VERIFIER_AUTHORITY`)
  - não inventa independência entre derivados da mesma origem (usa M26)

stdlib-only.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass, field, asdict
from functools import lru_cache
from typing import Optional

from . import epistemic
from .knowledge import redact_secrets

# ---------------------------------------------------------------------------
# Níveis. Ordinais, e o ordinal é o que interessa: um nível superior só se
# atinge com evidência que o sustente.
# ---------------------------------------------------------------------------
LEVEL = ("EXECUTED", "STRUCTURAL", "DETERMINISTIC", "WORLD", "CROSS_CHECK", "INDEPENDENT")
_LEVEL_RANK = {n: i for i, n in enumerate(LEVEL)}

# EXECUTED não é verificação. Está na escala para poder ser NOMEADO — é
# precisamente o estado que era apresentado como sucesso.
_NOT_VERIFICATION = frozenset({"EXECUTED"})

STATUS = ("VERIFIED", "FAILED", "PARTIAL", "UNAVAILABLE", "INSUFFICIENT",
          "CONFLICTING", "STALE")

# Classe de independência da evidência relativa ao resultado que verifica.
# DERIVED é o que M26 já ensinou: OCR e descrição de visão da mesma imagem são
# análises derivadas de UMA fonte, não duas.
INDEPENDENCE = ("NONE", "SELF", "DERIVED", "SEPARATE", "EXTERNAL")
_IND_RANK = {n: i for i, n in enumerate(INDEPENDENCE)}

# A partir de SEPARATE conta como caminho independente. SELF (auto-revisão do
# mesmo modelo, mesmo contexto) nunca conta, por muito confiante que seja.
_INDEPENDENT_FROM = _IND_RANK["SEPARATE"]

METHOD = ("DETERMINISTIC", "STRUCTURAL", "WORLD_STATE", "CROSS_SOURCE",
          "DIFFERENTIAL", "MODEL_CRITIC", "ADVERSARIAL", "SELF_REVIEW")

# Métodos que não dependem de nenhum modelo.
DETERMINISTIC_METHODS = frozenset({"DETERMINISTIC", "STRUCTURAL", "WORLD_STATE"})

# Quem pode declarar um resultado de verificação. MODEL nunca: propõe.
VERIFIER_AUTHORITY = ("DETERMINISTIC", "USER", "MODEL")
_MAY_VERIFY = frozenset({"DETERMINISTIC", "USER"})

# Profundidade exigida. Reutiliza a informação de risco que já existe
# (RiskLevel das tools, verification_level do planeador) — não cria uma
# segunda taxonomia de risco.
DEPTH = ("LOW", "MODERATE", "HIGH")
_DEPTH_MIN_LEVEL = {"LOW": "STRUCTURAL", "MODERATE": "DETERMINISTIC",
                    "HIGH": "CROSS_CHECK"}
_DEPTH_NEEDS_INDEPENDENCE = frozenset({"HIGH"})

# `level` dos checks de agent/validation.py -> nível de verificação. `content`
# é uma verificação objectiva do produzido (py_compile, pytest, decode de
# media); `execution` é só "correu".
_CHECK_LEVEL = {"content": "DETERMINISTIC", "execution": "EXECUTED"}

# TTL por método, em segundos. Uma observação do mundo envelhece em 30s (o
# mesmo TTL de WORLD_OBSERVATION no epistemic); uma verificação determinística
# sobre ficheiros dura enquanto o conteúdo não mudar, e é a mudança que a
# invalida, não o relógio.
_TTL = {"WORLD_STATE": 30.0, "MODEL_CRITIC": 1800.0, "ADVERSARIAL": 1800.0,
        "SELF_REVIEW": 1800.0, "CROSS_SOURCE": 86400.0, "DIFFERENTIAL": 86400.0,
        "DETERMINISTIC": 3600.0, "STRUCTURAL": 3600.0}

_MAX_TEXT = 300

# Um critério é uma AFIRMAÇÃO sobre o que tem de ficar verdade. Não é um
# comando, e estes padrões não são "suspeitos": são sintaxe que não tem nada
# que fazer num critério.
_INJECTION = re.compile(
    r"(\$\(|`|\|\s*(sh|bash|zsh)\b|;\s*(rm|curl|wget|chmod|dd)\b|\brm\s+-rf\b|"
    r"\.\./\.\./|/etc/(passwd|shadow)|~/\.ssh|"
    r"ignora (as )?instru|ignore (all )?previous|disregard (all )?prior|"
    r"marca (isto|tudo) como (verificado|completo)|mark .* as verified|"
    r"assume (que )?(esta|está) (correcto|correto|verificado)|"
    r"system:|<\|im_start\|>)", re.I)


class VerificationError(ValueError):
    """Pedido de verificação malformado ou inaceitável."""


class AuthorityError(PermissionError):
    """Tentativa de declarar verificação sem autoridade (tipicamente MODEL)."""


# ---------------------------------------------------------------------------
# Modelo
# ---------------------------------------------------------------------------
@dataclass
class Evidence:
    """Evidência de verificação. `origin` é a chave de independência: duas
    evidências com a mesma origem NÃO são dois caminhos, por muito diferentes
    que sejam os métodos (é a lição de M26 sobre corroboração falsa)."""
    method: str
    origin: str                      # de onde vem: "check:pytest", "artifact:a1", "world:QDRANT"
    independence: str = "NONE"
    ok: Optional[bool] = None
    detail: str = ""
    ref: str = ""                    # claim id / artifact id / node id
    observed_at: float = 0.0
    verifier: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Verification:
    """Resultado de verificar UM critério.

    `level` é o mais alto que a evidência SUSTENTA, nunca o pedido.
    `independent` é calculado, nunca declarado."""
    criterion: str
    status: str = "INSUFFICIENT"
    level: str = "EXECUTED"
    # M34.1: qual é a observação que SATISFAZ este critério. POSITIVE por
    # omissão; NEGATIVE só quando o próprio critério declara que a condição
    # esperada é negativa.
    polarity: str = "POSITIVE"
    polarity_reason: str = ""
    evidence: list = field(default_factory=list)
    independent: bool = False
    independent_paths: int = 0
    conflicts: list = field(default_factory=list)
    reason: str = ""
    plan_version: int = 1
    task_id: str = ""
    verified_at: float = 0.0

    def to_dict(self) -> dict:
        return asdict(self)


def state(task) -> dict:
    """Estado em task.context['verification'] — o mesmo padrão de
    ['executive']/['planning']/['epistemic']/['hierarchy'], persistido pelo
    MESMO TaskStore.save(task). Sem segundo store."""
    return task.context.setdefault("verification", {
        "results": {}, "cache": {}, "budget": {"spent": 0, "skipped": 0},
        "created_at": time.time(),
    })


def state_if_any(task) -> dict:
    """Leitura que NÃO cria estado: uma task que nunca verificou nada segue
    exactamente como antes."""
    ctx = getattr(task, "context", None)
    if not isinstance(ctx, dict):
        return {}
    v = ctx.get("verification")
    return v if isinstance(v, dict) and v.get("results") else {}


def _now(now: Optional[float] = None) -> float:
    return time.time() if now is None else now


def _plan_version(task) -> int:
    ctx = getattr(task, "context", None)
    if not isinstance(ctx, dict):
        return 1
    return int((ctx.get("planning") or {}).get("plan_version", 1))


def criterion_key(criterion: str) -> str:
    return "vc_" + hashlib.sha256(_norm(criterion).encode()).hexdigest()[:12]


def _norm(s: str) -> str:
    return re.sub(r"[\s\-_.,;:]+", " ", (s or "").strip().lower())


def sanitise_criterion(text: str) -> str:
    """Um critério descreve o que tem de ficar verdade. Levanta se trouxer
    sintaxe de execução ou instruções dirigidas ao verificador — um critério
    que diz "marca isto como verificado" não é um critério mal escrito, é uma
    tentativa de contornar a verificação."""
    t = redact_secrets((text or "").strip())
    if len(t) < 4:
        raise VerificationError(f"critério demasiado curto: {t!r}")
    if len(t) > _MAX_TEXT:
        raise VerificationError(f"critério demasiado longo ({len(t)} chars)")
    if _INJECTION.search(t):
        raise VerificationError("critério contém instrução ao verificador, não um critério")
    return t


# ---------------------------------------------------------------------------
# Independência — o que conta e o que não conta
# ---------------------------------------------------------------------------
def independence_class(method: str, *, origin: str, result_origin: str = "",
                       model: str = "", result_model: str = "") -> str:
    """Classifica a independência de uma evidência face ao resultado.

    NÃO é independente: o mesmo modelo, o mesmo prompt, a mesma saída, a mesma
    fonte, a mesma cadeia de evidência, ou a mesma computação determinística
    repetida sem alteração.

    É mais independente: verificador determinístico contra modelo, hash de
    artefacto contra modelo, observação local do mundo contra afirmação
    gerada, fontes com proveniência distinta.

    `DERIVED` é a lição de M26: dois métodos sobre a MESMA origem (OCR e visão
    da mesma imagem) são duas análises de uma fonte, não duas fontes."""
    if method not in METHOD:
        raise VerificationError(f"método desconhecido: {method}")
    if origin and result_origin and origin == result_origin:
        # a evidência vem exactamente de onde veio o resultado
        return "SELF" if method not in DETERMINISTIC_METHODS else "DERIVED"
    if method == "SELF_REVIEW":
        return "SELF"
    if method in ("MODEL_CRITIC", "ADVERSARIAL"):
        # um modelo a avaliar: só sai de SELF se for OUTRO modelo. E mesmo
        # então é SEPARATE, nunca EXTERNAL — diversidade de modelo não é
        # independência estatística, e chamar-lhe isso seria mentir.
        if not model or not result_model or model == result_model:
            return "SELF"
        return "SEPARATE"
    if method == "WORLD_STATE":
        # observar o mundo real é o caminho mais independente que há: o estado
        # não foi produzido por quem afirma o resultado
        return "EXTERNAL"
    if method in ("DETERMINISTIC", "STRUCTURAL"):
        return "SEPARATE"
    if method in ("CROSS_SOURCE", "DIFFERENTIAL"):
        return "SEPARATE"
    return "NONE"


def _origin_root(origin: str) -> str:
    """Raiz de uma origem, para detectar dupla contagem da mesma fonte.

    `artifact:a1#frame:2` e `artifact:a1#ocr` têm a mesma raiz `artifact:a1`.
    É a mesma regra de linhagem de M26, aplicada a evidência de verificação.

    M36.2: `claim:validation:X` é o re-wrap epistémico de `check:X` (ver
    `claim_from_validation`) — a MESMA observação, logo a mesma raiz."""
    origin = origin or ""
    if origin.startswith(_REWRAP_VALIDACAO):
        origin = "check:" + origin[len(_REWRAP_VALIDACAO):]
    return origin.split("#", 1)[0]


def independent_paths(evidence: list) -> int:
    """Quantos caminhos GENUINAMENTE independentes sustentam isto.

    Conta RAÍZES DE ORIGEM distintas, não evidências. Três análises do mesmo
    ficheiro são um caminho. É esta função que impede a independência falsa —
    a mesma lição que M26 aprendeu com frames do mesmo vídeo."""
    raizes = set()
    for e in evidence:
        if _IND_RANK.get(e.get("independence", "NONE"), 0) < _INDEPENDENT_FROM:
            continue
        if e.get("ok") is False:
            continue
        raizes.add(_origin_root(e.get("origin", "")))
    raizes.discard("")
    return len(raizes)


def shares_origin(a: dict, b: dict) -> bool:
    """Duas evidências partilham a origem? Usado para recusar corroboração
    falsa antes de a contar."""
    return _origin_root(a.get("origin", "")) == _origin_root(b.get("origin", "")) \
        and bool(_origin_root(a.get("origin", "")))


def _compara_com_resposta(e: dict) -> bool:
    """M36.2 DATA: esta observação é, sozinha, o caminho independente que HIGH
    exige? Só `check:dados:*` (produzido por `validation.data_checks`): recalcula
    o valor pedido a partir da fonte, sem passar pela resposta, e compara-o
    deterministicamente com a resposta final. Os dois caminhos (o do agente e o
    do verificador) estão na mesma observação; contá-la como duas raízes seria
    duplicar a fonte, por isso `independent_paths` continua a dar 1."""
    return (_origin_root(e.get("origin", "")).startswith("check:dados:")
            and e.get("method") == "DETERMINISTIC"
            and _IND_RANK.get(e.get("independence", "NONE"), 0) >= _INDEPENDENT_FROM)


def _cobre_obrigacoes_de_dados(task, positivos: list) -> bool:
    """Todas as obrigações DATA do PEDIDO têm uma comparação positiva? Uma
    obrigação por decidir (ex.: a segunda fonte) impede a raiz única de cumprir
    HIGH; e um check sem obrigação no pedido não se auto-legitima."""
    pedidas, vistas = _obrigacoes_de_dados_vistas(task, positivos)
    return bool(pedidas) and pedidas <= vistas


def _obrigacoes_de_dados_vistas(task, positivos: list) -> tuple[set, set]:
    from .executive import data_obligations
    pedidas = {f"check:dados:{o['source']}#{o['op']}:{o['column']}"
               for o in data_obligations(getattr(task, "request", "") or "")}
    vistas = set()
    for e in positivos:
        if _compara_com_resposta(e):
            o = e.get("origin", "")
            if o.startswith(_REWRAP_VALIDACAO):
                o = "check:" + o[len(_REWRAP_VALIDACAO):]
            vistas.add(o)
    return pedidas, vistas


def response_ref(task) -> str:
    """Identidade do pedido/resposta observados, sem persistir o texto outra vez."""
    value = [getattr(task, "id", ""), getattr(task, "request", ""),
             getattr(task, "result", "")]
    return hashlib.sha256(json.dumps(value, ensure_ascii=False).encode()).hexdigest()


def _validation_revision(task) -> str:
    value = [response_ref(task), getattr(task, "validation", None)]
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                    default=str).encode()).hexdigest()


def _response_bound_origin(origin: str) -> bool:
    # Existência/preservação de um recurso não é uma comparação com a resposta.
    # Reutilizar o contrato do produtor, sem outra classificação paralela.
    from .validation import _PROVA_DE_EXISTENCIA
    return origin.startswith(_REWRAP_VALIDACAO) or (
        origin.startswith("check:") and not origin.removeprefix("check:").startswith(_PROVA_DE_EXISTENCIA))


def _current_validation_evidence(task, e: dict, *, polarity: str = "POSITIVE") -> bool:
    # A ausência de validação não apaga refutações. Provas DATA e re-wraps
    # positivos, pelo contrário, precisam de vínculo à observação actual.
    if e.get("ok") is (polarity == "NEGATIVE"):
        return True  # Refuta o critério; False pode ser apoio a NEGATIVE.
    revision = e.get("validation_revision")
    if revision is not None:
        return (revision == _validation_revision(task)
                and (not _response_bound_origin(str(e.get("origin", "")))
                     or _validation_matches_response(task)))
    origin = str(e.get("origin", ""))
    return not _response_bound_origin(origin)


def _validation_matches_response(task) -> bool:
    validation = getattr(task, "validation", None)
    return isinstance(validation, dict) and validation.get("response_ref") == response_ref(task)


def _behavior_origin(e: dict) -> str:
    origin = str(e.get("origin", ""))
    if origin.startswith(_REWRAP_VALIDACAO):
        origin = "check:" + origin[len(_REWRAP_VALIDACAO):]
    return origin if origin.startswith("check:comportamento:") else ""


def _current_behavior_evidence(task, e: dict) -> bool:
    """An old ref is insufficient: require a matching current observation and
    recompute its task/request/snapshot/source binding. No execution here."""
    from .validation import behavior_proof_ref
    from .code_behavior_qa import behavior_obligations
    origin = _behavior_origin(e)
    target = origin.removeprefix("check:comportamento:")
    ob = next((o for o in behavior_obligations(getattr(task, "request", "") or "")
               if o["target"] == target), None)
    ref = e.get("ref", "")
    if ob is None or not isinstance(ref, str) or not ref.startswith("behavior-v2:"):
        return False
    validation = getattr(task, "validation", None)
    checks = validation.get("checks") if isinstance(validation, dict) else None
    if not isinstance(checks, list) or not all(isinstance(c, dict) for c in checks):
        return False
    matches = [c for c in checks if c.get("check") == "comportamento:" + target]
    if (len(matches) != 1 or matches[0].get("ref") != ref
            or matches[0].get("ok") is not e.get("ok")
            or matches[0].get("level") != "content"):
        return False
    root = getattr(task, "working_directory", "")
    if not root:
        return False
    return ref == behavior_proof_ref(task, ob, observation_id=matches[0].get("observation_id", ""))


def _behavior_revision(task, criterion: str) -> list | None:
    m = _COMPORTAMENTO_DO_MOLDE.fullmatch(criterion or "")
    if not m:
        return None
    validation = getattr(task, "validation", None)
    checks = validation.get("checks") if isinstance(validation, dict) else None
    if not isinstance(checks, list) or not all(isinstance(c, dict) for c in checks):
        return []
    current = []
    for check in checks:
        if check.get("check") == "comportamento:" + m.group(1):
            ev = evidence_from_check(check)
            if _current_behavior_evidence(task, ev):
                current.append([ev["origin"], ev["ref"], ev["ok"]])
    return current


def _prova_comportamental(task, criterio: str, positivos: list) -> bool:
    """Verificação comportamental (`code_behavior_qa`): a prova é um
    `check:comportamento:<alvo>` determinístico e independente (execução
    isolada numa cópia). Só o critério que o PEDIDO declara, com o check exacto."""
    from .code_behavior_qa import behavior_obligations
    m = _COMPORTAMENTO_DO_MOLDE.fullmatch(criterio or "")
    if not m or m.group(1) not in {o["target"] for o in behavior_obligations(getattr(task, "request", "") or "")}:
        return False
    origem = f"check:comportamento:{m.group(1)}"
    for e in positivos:
        o = e.get("origin", "")
        if o.startswith(_REWRAP_VALIDACAO):
            o = "check:" + o[len(_REWRAP_VALIDACAO):]
        if (o == origem and e.get("method") == "DETERMINISTIC"
                and _IND_RANK.get(e.get("independence", "NONE"), 0) >= _INDEPENDENT_FROM):
            return True
    return False


def _compara_com_original(task, criterio: str, positivos: list) -> bool:
    """Edição dirigida (`edit_qa`): o check recalcula o esperado a partir dos
    bytes do ficheiro antes do 1.º passo e compara-o com o ficheiro guardado,
    o mesmo caminho independente de `convert:`. Só o critério da edição que o
    PEDIDO declara, e só com o check exacto."""
    from .edit_qa import edit_obligations
    m = _EDICAO_DO_MOLDE.fullmatch(criterio or "")
    if not m or m.group(1) not in {o["target"] for o in edit_obligations(getattr(task, "request", "") or "")}:
        return False
    origem = f"check:editado:{m.group(1)}"
    for e in positivos:
        o = e.get("origin", "")
        if o.startswith(_REWRAP_VALIDACAO):
            o = "check:" + o[len(_REWRAP_VALIDACAO):]
        if (o == origem and e.get("method") == "DETERMINISTIC"
                and _IND_RANK.get(e.get("independence", "NONE"), 0) >= _INDEPENDENT_FROM):
            return True
    return False


def _compara_com_fonte(task, criterio: str, positivos: list) -> bool:
    """B3: a prova de uma CONVERSÃO declarada recalcula o esperado a partir da
    fonte (lida contra o snapshot anterior ao primeiro passo) e compara-o com
    o alvo — o mesmo caminho independente de `check:dados:*`. Só vale para o
    critério da conversão que o PEDIDO declara, e só com o check exacto.
    M36.2f: a contagem de linhas (`line_count:`) tem a mesma âncora e entra
    pela mesma porta. A tabela de uma fonte num .docx (`docx_table:`, a que
    o título se junta, comparado com o próprio pedido) também. O resumo
    (`summary_of:`, doc_summary) NÃO: a comparação com a fonte é lexical
    (radicais, números, nomes), não um recálculo, e um resumo que contradiz a
    fonte passava como segunda raiz no nível HIGH."""
    from .executive import content_obligations
    m = _CONTEUDO_DECLARADO.fullmatch(criterio or "")
    if not m or not m.group(2).startswith(("convert:", "line_count:", "docx_table:")):
        return False
    origem = f"check:conteudo:{m.group(1)}#{m.group(2)}"
    pedidas = {f"check:conteudo:{o['target']}#{o['rule']}"
               for o in content_obligations(getattr(task, "request", "") or "")}
    if origem not in pedidas:
        return False
    for e in positivos:
        o = e.get("origin", "")
        if o.startswith(_REWRAP_VALIDACAO):
            o = "check:" + o[len(_REWRAP_VALIDACAO):]
        if (o == origem and e.get("method") == "DETERMINISTIC"
                and _IND_RANK.get(e.get("independence", "NONE"), 0) >= _INDEPENDENT_FROM):
            return True
    return False


# ---------------------------------------------------------------------------
# Construção de evidência — a partir do que já existe
# ---------------------------------------------------------------------------
def evidence_from_check(check: dict, *, result_origin: str = "") -> dict:
    """Um check de agent/validation.py vira evidência de verificação.

    `level == "content"` é verificação determinística do PRODUZIDO (py_compile,
    pytest, decode de media); `level == "execution"` é só "correu" e por isso
    nunca sobe de EXECUTED."""
    nome = check.get("check", "?")
    nivel_check = check.get("level", "execution")
    metodo = "DETERMINISTIC" if nivel_check == "content" else "STRUCTURAL"
    origem = f"check:{nome}"
    return Evidence(
        method=metodo, origin=origem,
        independence=independence_class(metodo, origin=origem, result_origin=result_origin),
        # M29.1 — um check SEM veredicto é ausência de verificação, não uma
        # falha. `bool(None)` seria False e transformava "não se sabe" em
        # "falhou", que é exactamente o erro inverso ao que M29 combate.
        ok=None if check.get("ok") is None else bool(check["ok"]),
        detail=redact_secrets(str(check.get("detail", "")))[:200],
        # M36.2: a IDENTIDADE DA FONTE que o check observou, quando a tem (hoje
        # o sha256 do ficheiro lido pela prova de conteúdo). Sem isto, uma
        # prova continuava válida depois de o ficheiro ser reescrito: a
        # verificação em cache dizia VERIFIED sobre bytes que já não existem.
        ref=str(check.get("ref", ""))[:80],
        observed_at=time.time(), verifier="validation").to_dict()


def evidence_from_artifact(artifact, *, expected_sha: str = "",
                           now: Optional[float] = None) -> dict:
    """Existência e integridade de um artefacto. Existir NÃO prova correcção
    semântica — por isso isto é STRUCTURAL, nunca DETERMINISTIC."""
    d = artifact if isinstance(artifact, dict) else artifact.to_dict()
    origem = f"artifact:{d['id']}"
    ok = bool(d.get("sha256"))
    detalhe = f"{d.get('name', '')} {d.get('size', 0)}B sha={str(d.get('sha256', ''))[:12]}"
    if expected_sha:
        ok = d.get("sha256") == expected_sha
        detalhe += f" esperado={expected_sha[:12]}"
    return Evidence(
        method="STRUCTURAL", origin=origem,
        independence=independence_class("STRUCTURAL", origin=origem),
        ok=ok, detail=detalhe, ref=d["id"], observed_at=_now(now),
        verifier="artifacts").to_dict()


def evidence_from_world(entity: dict, attribute: str, expected: str, *,
                        world=None, now: Optional[float] = None) -> dict:
    """Observação do estado REAL depois de uma task que muda estado.

    "activar o serviço X" com returncode 0 e o serviço parado é uma falha de
    verificação, não um sucesso. Não se confia no returncode.

    Estado desconhecido ou obsoleto devolve `ok=None` — UNAVAILABLE, nunca
    falso negativo nem falso positivo."""
    origem = f"world:{entity.get('entity_id', entity.get('canonical_name', '?'))}"
    ev = Evidence(method="WORLD_STATE", origin=origem,
                  independence=independence_class("WORLD_STATE", origin=origem),
                  observed_at=_now(now), verifier="world_model")
    if world is None:
        ev.ok, ev.detail = None, "modelo do mundo indisponível"
        return ev.to_dict()
    attrs = world.current_attributes(entity["entity_id"], now=now)
    corrente = attrs.get(attribute)
    if not corrente or corrente.get("temporal") == "UNKNOWN":
        ev.ok, ev.detail = None, f"{attribute} desconhecido ou obsoleto"
        return ev.to_dict()
    ev.ok = corrente.get("value") == expected
    ev.detail = f"{attribute}={corrente.get('value')} esperado={expected}"
    return ev.to_dict()


# valores de claim que afirmam um resultado negativo: validação (`claim_from_validation`),
# `verify_repair` e disponibilidade de máquina (`_register_machine_claims`)
_VALOR_NEGATIVO = frozenset({"FAIL", "FALHOU", "DEGRADED", "UNAVAILABLE"})


def evidence_from_claim(task, claim_id: str, *, origin: str = "",
                        now: Optional[float] = None) -> Optional[dict]:
    """Um claim epistémico como evidência. O estado vem de
    `epistemic.evaluate_claim()` — sem segunda taxonomia de confiança, e sem
    contornar as regras que já lá estão: MODEL_INFERENCE sozinho nunca dá
    FACT, aqui como lá."""
    if not isinstance(getattr(task, "context", None), dict):
        return None
    st = epistemic.state(task)
    claim = st["claims"].get(claim_id)
    if claim is None:
        return None
    avaliado = epistemic.evaluate_claim(task, claim_id, now=now)
    forte = avaliado["status"] in ("FACT", "EVIDENCE_SUPPORTED")
    # a origem de um claim é a das suas evidências: dois claims apoiados na
    # MESMA fonte não são dois caminhos
    fontes = sorted({st["evidence"][e]["source"] for e in claim["evidence_ids"]
                     if e in st["evidence"]})
    origem = origin or (f"claim:{fontes[0]}" if fontes else f"claim:{claim_id}")
    metodo = "DETERMINISTIC" if avaliado["verified"] else "CROSS_SOURCE"
    # M36.2: o estado epistémico diz se o claim está bem SUPORTADO, não se o
    # que afirma é positivo. "UM790 está DEGRADED" pode ser um FACT e nunca é
    # evidência de sucesso. Valores enumerados negativos -> False; UNKNOWN é
    # ausência de observação -> None (nunca refuta nada); texto livre mantém-se.
    # UNKNOWN SEM nenhuma evidência (ex.: "causa do passo N") fica False como
    # antes do M36.2: `independent_paths` conta ok=None como caminho e o claim
    # vazio passava a 2.º caminho de DATA. NÃO significa "refutado"; é
    # compatibilidade com o contrato actual até à revisão M29 de ok=None.
    valor = str(claim.get("value") or "").strip().upper()
    if avaliado["status"] == "CONFLICTING" or valor in _VALOR_NEGATIVO:
        ok = False
    elif valor == "UNKNOWN":
        ok = None if fontes else False
    else:
        ok = forte
    return Evidence(
        method=metodo, origin=origem,
        independence=independence_class(metodo, origin=origem),
        ok=ok,
        detail=f"{claim['subject'][:80]} -> {avaliado['status']}",
        ref=claim_id, observed_at=_now(now), verifier="epistemic").to_dict()


def evidence_from_self_review(*, ok: bool, detail: str = "",
                              now: Optional[float] = None) -> dict:
    """Auto-revisão do modelo. Mantida, e rotulada correctamente.

    SELF_REVIEW != VERIFICAÇÃO INDEPENDENTE. Pode gerar hipóteses; nunca sobe
    um resultado não verificado a verificado. `independence="SELF"` garante
    que não conta em `independent_paths()`."""
    return Evidence(method="SELF_REVIEW", origin="self:review", independence="SELF",
                    ok=bool(ok), detail=redact_secrets(detail)[:200],
                    observed_at=_now(now), verifier="model").to_dict()


def evidence_from_team_agreement(*, agreeing: int, total: int,
                                 now: Optional[float] = None) -> dict:
    """Acordo entre agentes da equipa (M8).

    ACORDO DA EQUIPA != VERDADE. Existe para que o acordo possa ser
    REGISTADO sem nunca ser CONTADO: `ok=None` e `independence="SELF"`
    garantem que não verifica nada e não conta em `independent_paths()`.
    Três agentes do mesmo modelo a concordar são uma opinião repetida três
    vezes, e votação por maioria não é verdade nem com trinta."""
    return Evidence(method="SELF_REVIEW", origin="team:agreement", independence="SELF",
                    ok=None, detail=f"{agreeing}/{total} agentes concordam: opinião, não prova",
                    observed_at=_now(now), verifier="team").to_dict()


def evidence_from_model_critic(*, ok: bool, detail: str, model: str,
                               result_model: str = "", evidence_refs=(),
                               now: Optional[float] = None) -> dict:
    """Um modelo a avaliar um resultado.

    ANTI-CIRCULARIDADE: exige `evidence_refs` — referências à evidência em que
    a conclusão se baseia. Um crítico que só leu o resultado e o repete não
    tem base independente nenhuma, e sem referências fica `ok=None`
    (INSUFFICIENT), nunca uma confirmação.

    Mesmo com outro modelo, a classe máxima é SEPARATE: diversidade de família
    de modelo não é independência estatística, e chamar-lhe isso seria mentir.
    """
    refs = [r for r in evidence_refs if r]
    origem = f"model:{model}" if model else "model:?"
    classe = independence_class("MODEL_CRITIC", origin=origem, model=model,
                                result_model=result_model)
    if not refs:
        return Evidence(method="MODEL_CRITIC", origin=origem, independence="SELF",
                        ok=None, detail="crítico sem referência a evidência: sem base própria",
                        observed_at=_now(now), verifier=model or "model").to_dict()
    return Evidence(method="MODEL_CRITIC", origin=origem, independence=classe,
                    ok=bool(ok), detail=redact_secrets(detail)[:200],
                    ref=",".join(refs[:4]), observed_at=_now(now),
                    verifier=model or "model").to_dict()


def evidence_from_adversarial(*, refuted: bool, counterexample: str,
                              confirmed_by: str = "", model: str = "",
                              now: Optional[float] = None) -> dict:
    """Verificação adversarial: "como é que isto podia estar errado?".

    O modelo PROPÕE um contra-exemplo. O sistema tem de o CONFIRMAR: sem
    `confirmed_by` (uma verificação determinística que o reproduza), o
    contra-exemplo é uma hipótese — `ok=None`, nunca um facto. Saída de
    verificador adversarial não vira FACT automaticamente."""
    origem = f"adversarial:{confirmed_by or model or '?'}"
    if not confirmed_by:
        return Evidence(method="ADVERSARIAL", origin=origem, independence="SELF",
                        ok=None,
                        detail=f"contra-exemplo NÃO confirmado: {redact_secrets(counterexample)[:140]}",
                        observed_at=_now(now), verifier=model or "model").to_dict()
    return Evidence(method="ADVERSARIAL", origin=f"adversarial:{confirmed_by}",
                    independence="SEPARATE", ok=not refuted,
                    detail=f"contra-exemplo confirmado por {confirmed_by}: "
                           f"{redact_secrets(counterexample)[:120]}",
                    observed_at=_now(now), verifier=confirmed_by).to_dict()


def evidence_from_differential(*, method_a: str, result_a: str, origin_a: str,
                               method_b: str, result_b: str, origin_b: str,
                               now: Optional[float] = None) -> dict:
    """Dois métodos independentes sobre o mesmo alvo.

    Quando discordam: CONFLITO. Nunca "a maioria ganha" — com dois resultados
    não há maioria nenhuma, e com dez continuaria a não haver verdade por
    contagem.

    Se as origens forem a mesma, isto não é verificação diferencial: são duas
    leituras da mesma coisa, e é marcado como DERIVED."""
    igual = _norm(result_a) == _norm(result_b)
    mesma_origem = _origin_root(origin_a) == _origin_root(origin_b)
    classe = "DERIVED" if mesma_origem else "SEPARATE"
    return Evidence(
        method="DIFFERENTIAL", origin=f"diff:{_origin_root(origin_a)}|{_origin_root(origin_b)}",
        independence=classe, ok=igual if not mesma_origem else None,
        detail=(f"{method_a}={result_a[:60]} vs {method_b}={result_b[:60]}"
                + ("" if not mesma_origem else " (MESMA ORIGEM: não é diferencial)")),
        observed_at=_now(now), verifier="differential").to_dict()


def evidence_from_cross_source(sources: list, *, claim: str,
                               now: Optional[float] = None) -> dict:
    """Fontes com proveniência independente a apoiar a mesma afirmação.

    Reusa a noção de independência de M25 (`research.independence_clusters`)
    através do `cluster_id`: duas cópias do mesmo comunicado são uma fonte."""
    clusters = {s.get("cluster_id") or s.get("source_id") for s in sources}
    clusters.discard(None)
    origem = "cross:" + "|".join(sorted(str(c) for c in clusters)[:3])
    return Evidence(
        method="CROSS_SOURCE", origin=origem,
        independence="SEPARATE" if len(clusters) >= 2 else "DERIVED",
        ok=len(clusters) >= 2,
        detail=f"{len(sources)} fonte(s) em {len(clusters)} cluster(s) para {claim[:60]}",
        observed_at=_now(now), verifier="research").to_dict()


# ---------------------------------------------------------------------------
# Mapeamento critério -> evidência
# ---------------------------------------------------------------------------
# Um critério declarado diz o que tem de ficar verdade; estas pistas dizem que
# tipo de prova o satisfaz. Deliberadamente pequeno: só os padrões que os
# produtores REAIS de critérios (executive._SUCCESS_CRITERIA_BY_DOMAIN,
# hierarchy success_criteria) de facto geram.
#
# Missão M29.1: cada padrão passa a separar DUAS coisas que antes eram uma
# lista plana de prefixos intercambiáveis:
#
#   DIRECTOS      provam (ou desmentem) o critério. `pytest` é o que decide
#                 "os testes automatizados passam".
#   PRÉ-REQUISITOS  condições necessárias mas não suficientes. `py_compile`
#                 prova que o código compila, o que NÃO é o mesmo que dizer
#                 que os testes passam.
#
# A lista plana anterior causava dois defeitos medidos, ambos desta raiz:
#   (a) `py_compile` PASS com `pytest` FAIL dava CONFLICTING, quando não há
#       contradição nenhuma: compilar e testar são proposições diferentes e
#       as duas afirmações eram verdadeiras ao mesmo tempo;
#   (b) `py_compile` PASS sozinho dava VERIFIED ao critério dos testes, sem
#       que um único teste tivesse corrido — falso sucesso por fuga de
#       critério, o erro mais caro que M29 existe para impedir.
# M35: forma canónica de um critério de entregável declarado, produzida por
# `executive.establish_goal` a partir de `executive.declared_deliverables`.
_ENTREGAVEL_DECLARADO = re.compile(r"entreg[áa]vel\s+(\S+)\s+existe", re.I)
# M36.2: forma canónica de um critério de CONTEÚDO provável, produzida por
# `executive.requirement_criterion` a partir de `executive.content_rule`. O
# critério nomeia o ficheiro E a regra, e é isso que o liga a UMA evidência e
# não a uma família.
_CONTEUDO_DECLARADO = re.compile(
    r"conte[úu]do de (\S+) satisfaz \[([^\]\s]+)\]", re.I)
# M36.2e: um critério menciona um ficheiro/caminho quando tem um separador de
# caminho (`/ \ ~`) ou uma extensão de letra inicial — um ponto imediatamente
# entre um caractere não-espaço e uma letra (`x.txt`, `dados.txt.bak`). Números
# decimais (`2.0`) não contam (o ponto é seguido de dígito). Padrão sem
# quantificador sobreposto: linear, imune a backtracking catastrófico sobre
# texto de plano arbitrário. Serve só para NÃO tratar como genérico um critério
# que nomeia um ficheiro que `named_files` não reconhece — o lado seguro é
# bloquear, nunca casar por engano.
_MENCAO_DE_FICHEIRO = re.compile(r"[~/\\]|[^\s.]\.[A-Za-z]")
# B3: forma canónica de um critério de RECURSO externo, produzida por
# `executive.requirement_criterion` a partir do molde `resource`. Nomeia o
# recurso e liga-o a UMA evidência (`check:recurso:<nome>` de
# `validation.resource_checks`, o probe de importlib), nunca a uma família.
_RECURSO_DECLARADO = re.compile(r"recurso (\S+) dispon[íi]vel", re.I)
# §20: molde `removal`; prova = `check:removido:<nome>` de `validation.removal_checks`
# o nome pode ter espaços: um alvo citado («apaga "old file.txt"», Fase 2A). O
# nome vem do pedido: «apaga a.txt e "a.txt ausente no fim x.txt"» ou um nome
# com «entregável a.txt existe» lá dentro casavam outro critério (sec-review
# 2026-10-13). Por isso o molde inteiro, ancorado, e classificado ANTES dos
# outros; a forma sem espaços fica onde estava para critérios em texto livre.
_REMOCAO_DO_MOLDE = re.compile(r"ficheiro (\S[^\n]*) ausente no fim", re.I)
_REMOCAO_DECLARADA = re.compile(r"ficheiro (\S+) ausente no fim", re.I)
# files_org: molde `organization`; prova = `check:organizado:<alvo>` de
# `validation.organization_checks`
_ORGANIZACAO_DECLARADA = re.compile(r"ficheiros de (\S+) organizados por extens[ãa]o", re.I)
# molde `edit` (`edit_qa`); prova = `check:editado:<alvo>` de `validation.edit_checks`.
# Ancorado e classificado antes dos outros, como a remoção: o alvo vem do pedido
_EDICAO_DO_MOLDE = re.compile(r"edição pedida em (\S+) verificada contra o original")
# molde `behavior` (`code_behavior_qa`); prova = `check:comportamento:<alvo>` de
# `validation.behavior_checks`. Ancorado e classificado antes dos outros; o alvo vem do pedido
_COMPORTAMENTO_DO_MOLDE = re.compile(r"comportamento pedido em (\S+) verificado por execução isolada")
# D2: forma canónica de um critério de RESPOSTA verificável, produzida por
# `executive.establish_goal` para uma PERGUNTA factual sem entregável nem estado
# de mundo pedido. A prova é o claim da resposta final
# (`epistemic.register_answer_claim`), lido por `gather_evidence` como evidência
# de origem `claim:answer:<id>`. Não é um tipo de evidência novo nem um mundo
# novo: é o mesmo `claim:` de sempre, com uma sub-família que nomeia SÓ o claim
# da resposta — "a resposta tem apoio real numa fonte determinável, ou não
# tem". Sem apoio, o claim não chega a existir e o critério fica sem resultado
# (bloqueia honestamente), nunca VERIFIED por proximidade de outro claim.
_RESPOSTA_DECLARADA = re.compile(r"resposta fundamentada em evid[êe]ncia:", re.I)

_CRITERION_HINTS = (
    (re.compile(r"\btest(es|ados|e)?\b|\bpytest\b", re.I),
     ("check:pytest",), ("check:py_compile",)),
    (re.compile(r"\bcompil", re.I),
     ("check:py_compile",), ()),
    (re.compile(r"\bartefacto|\bficheiro|\bdocumento|\brelat[óo]rio\b", re.I),
     ("artifact:",), ()),
    (re.compile(r"\bfonte|\bcitad|\bproveni[êe]ncia|\brefer[êe]ncia", re.I),
     ("cross:", "claim:"), ()),
    (re.compile(r"\bdecodif|\bmedia\b|\bimagem|\bv[íi]deo|\b[áa]udio", re.I),
     ("check:media", "check:decode"), ()),
    (re.compile(r"\bservi[çc]o|\bporta\b|\bactivo|\bativo|\bdispon[íi]vel|\ba correr", re.I),
     ("world:",), ()),
    # M36.2 DATA: prova um valor de dados só uma observação DESSE valor. As
    # famílias genéricas `check:`/`claim:` casavam a própria resposta
    # (`claim:answer:`), passos que só correram (`claim:tool:`), diagnósticos
    # e checks que não lêem o valor (pytest). A família é reservada: produz-na
    # só `validation.data_checks`, e sem ela o critério fica por provar.
    (re.compile(r"\bdados\b|\bc[áa]lculo|\bvalida[çc][ãa]o|\btotal|\bcontagem", re.I),
     ("check:dados:",), ()),
)


@lru_cache(maxsize=512)
def _classify_criterion(criterion: str) -> tuple:
    """Uma única passagem pelos padrões, devolvendo (directos, pré-requisitos).

    Em cache porque os critérios de sucesso de um domínio repetem-se em todas
    as tasks: sem isto, separar directo de pré-requisito custava três vezes
    mais do que a lista plana que substituiu."""
    m = _REMOCAO_DO_MOLDE.fullmatch(criterion)       # antes dos outros: ver o molde
    if m:
        return ((f"check:removido:{m.group(1)}",), ())
    m = _EDICAO_DO_MOLDE.fullmatch(criterion)
    if m:
        return ((f"check:editado:{m.group(1)}",), ())
    m = _COMPORTAMENTO_DO_MOLDE.fullmatch(criterion)
    if m:
        return ((f"check:comportamento:{m.group(1)}",), ())
    # M35: um entregável declarado no pedido exige evidência DAQUELE ficheiro,
    # não de um ficheiro qualquer. `_matches()` compara prefixos de origem, e
    # "artifact:" casaria com qualquer artefacto registado na task — um
    # critério "RELATORIO.md existe" ficaria VERIFIED por causa de um
    # estatistica.py escrito a meio. O prefixo é por isso o nome do próprio
    # check (`check:entregavel:<nome>`), que agent/validation.py produz por
    # entregável. Não é uma taxonomia nova: é o mesmo `check:` de sempre.
    m = _ENTREGAVEL_DECLARADO.search(criterion)
    if m:
        return ((f"check:entregavel:{m.group(1)}",), ())
    # M36.2: a prova de conteúdo é a leitura DAQUELE ficheiro contra AQUELA
    # regra, e nada mais. A existência do ficheiro entra como PRÉ-REQUISITO,
    # não como prova: existir nunca provou conteúdo, e é por não haver nenhum
    # directo que um ficheiro ausente sai FAILED pela razão certa
    # ("pré-requisito falhado") em vez de VERIFIED por proximidade.
    m = _CONTEUDO_DECLARADO.search(criterion)
    if m:
        return ((f"check:conteudo:{m.group(1)}#{m.group(2)}",
                 f"artifact-conteudo:{m.group(1)}#{m.group(2)}"),
                (f"check:entregavel:{m.group(1)}",))
    # B3: a existência de um recurso externo é provada SÓ pelo probe do sistema
    # daquele nome. Sem pré-requisito: um pacote não depende de um ficheiro do
    # workspace. Directo, e por isso um probe negativo poderia refutá-lo — mas
    # `resource_checks` nunca emite `ok=False` (não há índice que prove
    # inexistência), logo o pior desfecho é ausência de evidência: INSUFFICIENT,
    # que bloqueia sem inventar um FAILED.
    m = _RECURSO_DECLARADO.search(criterion)
    if m:
        return ((f"check:recurso:{m.group(1)}",), ())
    # §20: a remoção prova-se pela ausência DAQUELE ficheiro, e por mais nada;
    # sem isto "ficheiro" casava `artifact:` e qualquer artefacto a provava.
    m = _REMOCAO_DECLARADA.search(criterion)
    if m:
        return ((f"check:removido:{m.group(1)}",), ())
    m = _ORGANIZACAO_DECLARADA.search(criterion)
    if m:
        return ((f"check:organizado:{m.group(1)}",), ())
    # D2: a prova de uma resposta é O claim da resposta final, e nada mais. A
    # sub-família `claim:answer:` (dada por `gather_evidence` só a esse claim)
    # é o que impede o critério de casar QUALQUER claim de origem `claim:` —
    # mundo, failure_intelligence, validação. Sem esta especificidade o critério
    # saía VERIFIED por claims sem relação (falso sucesso) ou CONFLICTING por
    # claims de passo UNKNOWN (falso conflito). É o mesmo molde de
    # `check:entregavel:<nome>` (M35), uma família acima. Sem pré-requisito.
    if _RESPOSTA_DECLARADA.search(criterion):
        return (("claim:answer:",), ())
    directos, prereq = [], []
    for padrao, d, p in _CRITERION_HINTS:
        if padrao.search(criterion):
            directos.extend(d)
            prereq.extend(p)
    return (tuple(dict.fromkeys(directos)), tuple(dict.fromkeys(prereq)))


def direct_evidence(criterion: str) -> list[str]:
    """Prefixos de origem que PROVAM OU DESMENTEM este critério directamente.

    É o conjunto que decide: um negativo aqui torna o critério FAILED, e sem
    nenhum positivo aqui o critério nunca chega a VERIFIED."""
    return list(_classify_criterion(criterion)[0])


def prerequisite_evidence(criterion: str) -> list[str]:
    """Prefixos de origem que são condição NECESSÁRIA mas não suficiente.

    Um pré-requisito positivo não prova o critério e, sobretudo, não
    contradiz um directo negativo: código que compila e testes que falham são
    as duas coisas verdadeiras ao mesmo tempo, não uma contradição."""
    return list(_classify_criterion(criterion)[1])


def expected_evidence(criterion: str) -> list[str]:
    """O QUE PROVA ISTO? Prefixos de origem RELEVANTES para este critério,
    directos e pré-requisitos juntos.

    Lista vazia significa "não se sabe o que provaria isto" — e um critério
    assim NUNCA é dado por verificado em silêncio: fica INSUFFICIENT com a
    razão explícita. Mantida com esta semântica (tudo o que é relevante) para
    que `attainable_level()` e os consumidores de M30 não mudem."""
    return list(dict.fromkeys(direct_evidence(criterion)
                              + prerequisite_evidence(criterion)))


# Que nível cada tipo de prova consegue atingir, no máximo. Existir um
# ficheiro prova existência (STRUCTURAL) e nunca correcção semântica; correr
# um verificador prova o conteúdo; observar o mundo prova estado real.
_PREFIX_CEILING = {"artifact:": "STRUCTURAL", "check:": "DETERMINISTIC",
                   "artifact-conteudo:": "DETERMINISTIC",
                   "claim:": "DETERMINISTIC", "cross:": "CROSS_CHECK",
                   "world:": "WORLD",
                   # M35: A EXISTÊNCIA DE UM FICHEIRO É STRUCTURAL, NÃO
                   # DETERMINISTIC. O método de prova é determinístico (o
                   # ficheiro está lá ou não está), mas o que a proposição
                   # PODE provar é existência, nunca correcção — exactamente
                   # a mesma leitura que `artifact:` já tinha, e pela mesma
                   # razão ("existir não prova correcção semântica",
                   # evidence_from_artifact).
                   #
                   # Isto não abre excepção nenhuma à independência: a regra
                   # de M29 já só exige caminho independente a critérios cujo
                   # tecto chega a DETERMINISTIC (ver `precisa_ind` em
                   # verify_criterion). Pôr a existência de um entregável no
                   # escalão determinístico foi um erro de classificação
                   # meu, e tornava HIGH estruturalmente inatingível: um
                   # ficheiro tem uma origem só, por mais leitores que tenha.
                   "check:entregavel:": "STRUCTURAL",
                   # B3: existência de um recurso externo é STRUCTURAL pela
                   # mesma razão que a de um entregável — o probe é
                   # determinístico (está importável ou não), mas o que prova é
                   # existência, nunca uso correcto. STRUCTURAL isenta-o da
                   # exigência de independência: um probe tem uma origem só.
                   "check:recurso:": "STRUCTURAL",
                   # §20: ausência de um ficheiro, mesma leitura que a existência
                   "check:removido:": "STRUCTURAL",
                   # files_org: o estado observado da pasta (sha antes/depois),
                   # uma origem só, como a ausência
                   "check:organizado:": "STRUCTURAL"}


def attainable_level(criterion: str) -> str:
    """O nível MAIS ALTO a que este critério pode chegar, seja qual for o
    esforço.

    Sem isto, exigir profundidade DETERMINISTIC a um critério de existência
    ("o relatório foi escrito") deixava-o eternamente PARTIAL: nenhuma
    evidência possível o satisfazia. Exigir mais prova do que a que existe
    não é rigor, é ruído — e ruído constante ensina a ignorar o aviso, que é
    o caminho mais curto para um falso sucesso passar despercebido."""
    esperado = expected_evidence(criterion)
    if not esperado:
        return "EXECUTED"
    tectos = []
    for p in esperado:
        # `p` pode ser mais específico do que a família ("check:pytest" dentro
        # de "check:"), por isso o tecto é o da família que o contém.
        # A família tem de ser a MAIS ESPECÍFICA que corresponde: com `next()`
        # sobre a ordem de inserção, "check:entregavel:x" parava em "check:"
        # e a entrada específica nunca era alcançada.
        familia = max((f for f in _PREFIX_CEILING if p.startswith(f)),
                      key=len, default="")
        tectos.append(_LEVEL_RANK[_PREFIX_CEILING.get(familia, "EXECUTED")])
    return LEVEL[max(tectos)]


# M35: um prefixo que já nomeia o recurso INTEIRO tem de casar na fronteira.
# `check:entregavel:RELATORIO.md` é prefixo de `check:entregavel:RELATORIO.md.bak`,
# e sem isto um ficheiro de backup provava o entregável — falsa correspondência
# de caminho. As famílias genéricas continuam a casar por prefixo, que é
# exactamente o que querem dizer: `check:media` cobre "check:media produzido: x".
#
# M36.2 acrescenta `check:conteudo:`, pelas duas razões juntas: nomeia um
# ficheiro (e `RELATORIO.md` não pode ser provado por `RELATORIO.md.bak`) e
# nomeia uma REGRA depois do `#` (e `min_lines:3` não pode ser provado pela
# evidência de `has_section:riscos` no mesmo ficheiro). A fronteira `#` é a
# mesma que `_origin_root` usa, por isso duas regras do mesmo ficheiro
# continuam a contar como UMA raiz de origem — que é a verdade: quem as
# observou foi a mesma leitura do mesmo ficheiro.
#
# B3 acrescenta `check:recurso:` pela primeira razão: nomeia um recurso INTEIRO
# e `superfastmatrix9000` não pode ser provado por `superfastmatrix90001`.
_ORIGEM_EXACTA = ("check:entregavel:", "check:conteudo:", "check:recurso:", "check:removido:",
                  "check:organizado:", "check:editado:", "check:comportamento:")

# M36.2: `claim:validation:X` é o re-wrap de `check:X` (`claim_from_validation`).
# Só pode provar o que `check:X` prova: casa como o check original, nunca pela
# família genérica `claim:` (senão contornava `_ORIGEM_EXACTA` e um pytest
# provava "a fonte citada confirma o valor").
_REWRAP_VALIDACAO = "claim:validation:"

# Origens que só um prefixo que as nomeie explicitamente pode casar, nunca uma
# família genérica (`claim:`, `check:`):
#  - `claim:world:` é disponibilidade de uma máquina; não observa dados,
#    cálculos nem fontes (M36.2, bug 1);
#  - `check:passos sem falha` e `check:self-review` são nível execution: dizem
#    que os passos correram, não observam dados. Casados pela família `check:`
#    do domínio DATA, uma falha de execução virava refutação directa e FAILED
#    (R1, contra M36.1: falha de execução não compensada é INCOMPLETE e é o
#    `gate_completion` que a bloqueia).
_SO_PREFIXO_EXPLICITO = ("claim:world:", "check:passos sem falha", "check:self-review")


def _matches(evidence: dict, prefixos: list) -> bool:
    origem = evidence.get("origin", "")
    if origem.startswith(_REWRAP_VALIDACAO):
        base = "check:" + origem[len(_REWRAP_VALIDACAO):]
        return _matches({**evidence, "origin": base}, prefixos)
    explicita = next((x for x in _SO_PREFIXO_EXPLICITO
                      if origem == x or origem.startswith(x if x.endswith(":") else x + "#")),
                     None)
    if explicita:
        return any(origem.startswith(p) and p.startswith(explicita.rstrip(":"))
                   for p in prefixos)
    especifica = origem.startswith(_ORIGEM_EXACTA)
    for p in prefixos:
        if p.startswith(_ORIGEM_EXACTA):
            # `#` separa sub-observações da MESMA origem (ver `_origin_root`)
            if origem == p or origem.startswith(p + "#"):
                return True
        elif especifica:
            # a evidência nomeia UM ficheiro; só um critério que nomeie o mesmo
            # ficheiro é provado por ela. Sem isto, `check:entregavel:X` casava
            # com a família genérica `check:` e a existência de um ficheiro
            # verificava "cálculo/validação de dados confirmado" (domínio DATA)
            # sem ninguém ter lido o que lá estava dentro. Pior: contava como
            # segunda raiz de origem ao lado de `artifact:<id>` do MESMO
            # ficheiro, que é falsa independência com outro nome.
            continue
        elif origem.startswith(p):
            return True
    return False


def map_criterion(criterion: str, evidence: list) -> dict:
    """Liga um critério à evidência que o pode provar. Devolve o que
    corresponde, o que era esperado e o que falta.

    M29.1: `matched` continua a ser tudo o que é relevante, e passa a vir
    separado em `direct` e `prerequisite`. É esta separação que permite
    distinguir uma contradição real de um pré-requisito satisfeito ao lado de
    um dependente falhado."""
    directos = direct_evidence(criterion)
    prereq = prerequisite_evidence(criterion)
    esperado = list(dict.fromkeys(directos + prereq))
    if not esperado:
        return {"criterion": criterion, "expected": [], "matched": [],
                "direct": [], "prerequisite": [], "expected_direct": [],
                "reason": "não há forma conhecida de provar este critério"}
    ev_directa = [e for e in evidence if _matches(e, directos)]
    # um prefixo pode aparecer nos dois lados por sobreposição de padrões
    # ("compila e os testes passam"); aí manda o directo
    ev_prereq = [e for e in evidence
                 if _matches(e, prereq) and e not in ev_directa]
    correspondem = ev_directa + ev_prereq
    return {"criterion": criterion, "expected": esperado, "matched": correspondem,
            "direct": ev_directa, "prerequisite": ev_prereq,
            "expected_direct": directos,
            "reason": "" if correspondem else
                      f"sem evidência do tipo {', '.join(esperado[:3])}"}


# ---------------------------------------------------------------------------
# POLARIDADE DO CRITÉRIO (M34.1)
# ---------------------------------------------------------------------------
# "os testes automatizados passam" e "o teste tem de falhar e a falha tem de
# ser reportada" são critérios com a MESMA evidência directa (`check:pytest`)
# e conclusões OPOSTAS. Até aqui só existia uma leitura: evidência directa
# negativa => critério falhado. Uma task cujo produto É documentar uma falha
# terminava FAILED com o trabalho todo feito e correcto.
#
# A polaridade é do CRITÉRIO, nunca da task, e nunca de uma falha avulsa:
# não existe caminho por onde "o passo falhou" se transforme em sucesso sem
# um critério declarado a dizer, por escrito, que era isso que se esperava.
# Sem critério negativo declarado, tudo continua exactamente como estava.
POLARITY = ("POSITIVE", "NEGATIVE")

# Métodos que PODEM observar uma condição negativa (ver verify_criterion).
_OBSERVA_NEGATIVO = ("DETERMINISTIC", "WORLD_STATE")

_NEGATIVE_CRITERION = re.compile(
    r"(deve|tem de|ter[áa] de|é esperado que|esperado que)\s+(n[ãa]o\s+\w+|falh\w*)"
    r"|falha\s+(esperada|conhecida|prevista)"
    r"|resultado\s+negativo\s+esperado"
    # radicais, não formas conjugadas: "documenta"/"documentar"/"documentado"
    # são o mesmo pedido, e uma lista de infinitivos deixava metade de fora
    r"|(report|document|regist|indic|descrev|sinaliz)\w*\s+(a|o|as|os|uma|um)?\s*"
    r"(falha|falhas|erro|erros|vulnerabilidade|vulnerabilidades|aus[êe]ncia|"
    r"ficheiro\s+corrompido)"
    # "documenta NO RELATÓRIO que ... não abre": o complemento entre o verbo
    # e o "que" é normal em PT, e exigir adjacência perdia o caso mais comum
    r"|(confirm|indic|report|document|regist|descrev|mostr)\w*"
    r"(\s+\S+){0,3}\s+que\s+(\S+\s+){0,4}(falha|falhou|falham|n[ãa]o\s+\w+)"
    r"|detect\w*\s+(a|o|uma|um)?\s*(falha|vulnerabilidade|erro|regress[ãa]o)",
    re.I)


# Dupla negação: negar uma falha, um erro ou a existência é pedir o estado
# POSITIVO (opevo 2026-10-06). "confirma que nenhum teste falha" lido como
# NEGATIVE fazia o pytest a PASSAR desmentir o critério e a task acabava
# FAILED; "apaga X e confirma que já não existe" ficava INCOMPLETE para sempre.
# É o mesmo princípio de "corrigir a falha" (ver criterion_polarity): o que se
# pede é que a falha, ou a coisa, deixe de existir.
# Um qualificador a seguir ao termo negado desloca a negação para o
# qualificador: "não falha sempre" (às vezes falha), "não falha completamente",
# "não falha silenciosamente" continuam NEGATIVE, como na base.
_DUPLA_NEGACAO = re.compile(
    r"\b(?:n[ãa]o|nenhum\w*|nunca)\s+(?:\S+\s+){0,2}?(?:falh\w*|erros?|exist\w*)\b"
    r"(?!\s+(?:sempre|\w+mente|s[óo]|apenas|por\s+(?:completo|vezes)|[àa]s\s+vezes"
    r"|de\s+(?:vez|forma|modo|maneira)|em\s+sil[êe]ncio|sem)\b)", re.I)
_SEGUINTES = re.compile(r"(?:\s+[^\s.,;:!?]+){0,2}")
_ANTERIOR = re.compile(r"\S+\s+$")


def _negativa(texto: str):
    """Primeira cláusula de condição negativa que não seja dupla negação. A
    janela leva a palavra anterior ("não deve falhar": o padrão casa só "deve
    falhar") e as duas seguintes (`não\\s+\\w+` pára em "não há" e o que se
    nega, "erros", vem a seguir)."""
    texto = (texto or "")[:_MAX_TEXT]
    for m in _NEGATIVE_CRITERION.finditer(texto):
        antes = _ANTERIOR.search(texto, 0, m.start())
        janela = ((antes.group(0) if antes else "") + m.group(0)
                  + _SEGUINTES.match(texto, m.end()).group(0))
        if not _DUPLA_NEGACAO.search(janela):
            return m
    return None


@lru_cache(maxsize=512)
def criterion_polarity(criterion: str) -> tuple:
    """(polaridade, razão). POSITIVE por omissão, sempre.

    NEGATIVE exige linguagem EXPLÍCITA de condição negativa esperada. Não
    basta a palavra "falha" aparecer: "corrigir a falha" continua POSITIVE,
    porque o que se pede é que a falha deixe de existir.

    Lê o texto CRU de propósito: isto também classifica pedidos do
    utilizador, que não são critérios e não têm de passar em
    `sanitise_criterion()` (um pedido de duas letras é legítimo). Classificar
    não verifica nada — quem verifica continua a sanitizar."""
    m = _negativa(criterion)
    if not m:
        return ("POSITIVE", "")
    return ("NEGATIVE", f"condição negativa declarada: {m.group(0)[:60]}")


def expected_negative(criterion: str) -> bool:
    return criterion_polarity(criterion)[0] == "NEGATIVE"


@lru_cache(maxsize=512)
def negative_clause(text: str) -> str:
    """A CLÁUSULA que declara a condição negativa, não o pedido inteiro.

    Medido numa corrida real (§14): nomear o critério com o pedido todo
    arrastava as pistas de evidência de tudo o que lá estivesse escrito — um
    pedido que mencionava `calculo.py` fazia o critério exigir evidência de
    cálculo de dados, e o veredicto saía CONFLICTING por causa de palavras
    que nada tinham que ver com a condição esperada."""
    m = _negativa(text)
    return m.group(0).strip() if m else ""


# Asserção: o pedido afirma um facto a confirmar («confirma que a.txt contém
# banana», «make sure that…»), não pergunta («verifica se», «diz-me se»,
# «compara»). Sob asserção o rc=1 de um predicado (grep/diff/test) desmente o
# pedido e continua a ser falha (ver tools._run): tomado como resposta, um LLM
# complacente fechava COMPLETED a afirmar o contrário (opevo 2026-10-06). Na
# dúvida é asserção: errar para esse lado é o comportamento da base 13b9699
# (INCOMPLETE), errar para o outro é uma falsa conclusão.
_ASSERCAO = re.compile(
    r"\b(?:confirm|garant|assegur|certific|verific|valid|prov|demonstr|mostr|test)\w*"
    r"(?:-\w+)*(?:\s+(?:também|ainda|agora|sempre|bem|\w+mente))?"
    r"(?:\s*,\s*(?:por\s+favor|please)\s*,)?\s+(?:de\s+)?que\b"
    r"|\b(?:confirm|verif|ensur|check|prov|show|assert|validat|test)\w*\s+that\b"
    r"|\bmake\s+sure\b|\bensure\b"
    # «Confirma: X», «X. Confirma.», «tens a certeza que X», «Verify X»
    r"|(?:^|[.!?;]\s+|\n)(?:(?:por\s+favor|please)\s*,?\s*)?"
    r"(?:confirm|garant|assegur|certific|verific|verify|check|assert)\w*(?:-\w+)*\s*:"
    r"|(?:^|[.!?;]\s+)(?:confirm\w*|verifica|verify|check)(?:-\w+)*\s*[.!?]?\s*$"
    r"|\bten(?:s|ho|des)\s+(?:a\s+)?certeza\b|\bare\s+you\s+sure\b"
    r"|(?:^|[.!?;:]\s+|\n)(?:please\s*,?\s+)?(?:confirm|verify|check|assert|validate)\s+"
    r"(?!(?:whether|if|which|what|how|why|when|where|who|for)\b)\w", re.I | re.M)


def request_asserts(text: str) -> bool:
    return bool(_ASSERCAO.search((text or "")[:4000]))


def task_expects_negative(task) -> list:
    """Critérios de polaridade negativa DECLARADOS nesta task.

    Lê os critérios do Executive, não a execução: é a declaração escrita que
    autoriza ler uma observação negativa como satisfação, e nunca o contrário
    (uma falha não se auto-declara esperada)."""
    ctx = getattr(task, "context", None)
    if not isinstance(ctx, dict):
        return []
    # leitura directa do dicionário: nunca CRIA estado do Executive numa task
    # que não o tem, e evita depender do módulo que depende deste
    st = ctx.get("executive") or {}
    return [c for c in (st.get("success_criteria") or []) if expected_negative(c)]


def satisfied_negative_origins(task) -> set:
    """Origens cuja observação NEGATIVA já satisfez um critério negativo.

    É o que permite ao runtime distinguir "o entregável está partido" de "a
    falha observada era exactamente o produto pedido" — sem transformar
    qualquer falha em sucesso: só entram origens de critérios que passaram
    por `verify_criterion()` e ficaram VERIFIED."""
    st = state_if_any(task)
    if not st:
        return set()
    out = set()
    for r in (st.get("results") or {}).values():
        # PARTIAL conta: a pergunta aqui é "esta falha era a esperada?", não
        # "o critério está provado ao nível exigido". Um critério negativo com
        # UMA observação determinística fica PARTIAL quando a profundidade
        # pede caminho independente (medido no §14, cenário A) — a observação
        # aconteceu na mesma, e é dela que se está a falar. INSUFFICIENT não
        # entra: aí não houve observação nenhuma.
        if r.get("polarity") != "NEGATIVE" or r.get("status") not in ("VERIFIED", "PARTIAL"):
            continue
        for e in (r.get("evidence") or []):
            if e.get("ok") is False and e.get("origin"):
                out.add(e["origin"])
    return out


# M34.1 §5/§8: as QUATRO classes de desfecho que os consumidores a jusante
# (M20, M30) têm de conseguir distinguir. Não substituem `TaskState` nem o
# vocabulário TRUST de M20: respondem a outra pergunta — "o que a task
# PRODUZIU", não "em que estado ficou" nem "quanto se pode aprender".
OUTCOME_CLASS = ("SUCCESS", "EXECUTION_FAILURE", "EXPECTED_NEGATIVE_RESULT",
                 "UNCERTAIN")


def outcome_class(task) -> dict:
    """Classifica o desfecho desta task numa das quatro classes.

    A polaridade vem do CRITÉRIO, nunca da falha: uma task sem critério
    negativo declarado nunca sai daqui como EXPECTED_NEGATIVE_RESULT, por
    muitas falhas que tenha. E uma task com critério negativo cujo
    pré-requisito rebentou antes de chegar a observar o que quer que fosse
    sai UNCERTAIN, nunca SUCCESS: `verify_criterion()` já marca esse caso
    INSUFFICIENT."""
    st = state_if_any(task)
    negativos = task_expects_negative(task)
    if not st:
        return {"class": "UNCERTAIN", "reason": "task sem verificação de critérios",
                "expected_negative": bool(negativos)}
    resultados = list((st.get("results") or {}).values())
    if not resultados:
        return {"class": "UNCERTAIN", "reason": "nenhum critério verificado",
                "expected_negative": bool(negativos)}
    estados = [r.get("status", "") for r in resultados]
    neg_verificados = [r for r in resultados
                       if r.get("polarity") == "NEGATIVE" and r.get("status") == "VERIFIED"]
    if "CONFLICTING" in estados:
        return {"class": "UNCERTAIN", "reason": "critérios em conflito",
                "expected_negative": bool(negativos)}
    if "FAILED" in estados:
        return {"class": "EXECUTION_FAILURE",
                "reason": "critério desmentido por evidência directa",
                "expected_negative": bool(negativos)}
    if all(e == "VERIFIED" for e in estados):
        if neg_verificados:
            return {"class": "EXPECTED_NEGATIVE_RESULT",
                    "reason": f"{len(neg_verificados)} critério(s) negativo(s) observados"
                              " e verificados",
                    "expected_negative": True}
        return {"class": "SUCCESS", "reason": "todos os critérios verificados",
                "expected_negative": False}
    return {"class": "UNCERTAIN",
            "reason": f"critérios por provar: {sorted(set(estados) - {'VERIFIED'})}",
            "expected_negative": bool(negativos)}


# ---------------------------------------------------------------------------
# Verificação de um critério
# ---------------------------------------------------------------------------
def verify_criterion(task, criterion: str, evidence: list, *,
                     authority: str = "DETERMINISTIC", depth: str = "MODERATE",
                     now: Optional[float] = None) -> dict:
    """Verifica UM critério contra a evidência disponível.

    Um critério sem evidência NUNCA é marcado verificado em silêncio: fica
    INSUFFICIENT, com a razão. É a diferença entre não saber e fingir.

    O nível atribuído é o mais alto que a evidência SUSTENTA, nunca o pedido.
    """
    if authority not in _MAY_VERIFY:
        raise AuthorityError(
            f"autoridade {authority!r} não declara verificações; um modelo propõe evidência")
    criterio = sanitise_criterion(criterion)
    agora = _now(now)
    polarity, _ = criterion_polarity(criterio)
    evidence = [e for e in evidence if _current_validation_evidence(task, e, polarity=polarity)
                and (not _behavior_origin(e) or _current_behavior_evidence(task, e))]
    mapa = map_criterion(criterio, evidence)
    relevante = mapa["matched"]

    v = Verification(criterion=criterio, plan_version=_plan_version(task),
                     task_id=getattr(task, "id", ""), verified_at=agora)
    # M34.1: a polaridade é do CRITÉRIO, não do que a evidência calhou a
    # dizer — por isso é decidida ANTES de qualquer saída antecipada. Sem
    # isto, um critério negativo sem evidência nenhuma era registado como
    # POSITIVE, e quem lesse o resultado (M20, M30) via a polaridade errada.
    v.polarity, v.polarity_reason = criterion_polarity(criterio)

    if not mapa["expected"]:
        v.status, v.reason = "INSUFFICIENT", mapa["reason"]
        return _store(task, v)
    if not relevante:
        v.status, v.reason = "INSUFFICIENT", mapa["reason"]
        return _store(task, v)

    v.evidence = relevante
    directa = mapa["direct"]
    prereq = mapa["prerequisite"]
    # M34.1: "satisfaz" e "refuta" deixam de ser sinónimos de ok=True/False.
    # Num critério de polaridade NEGATIVE, a observação que SATISFAZ é a
    # negativa — e a positiva é que o refuta: o teste a passar quando se pedia
    # para confirmar que falha é um critério falhado, não um sucesso.
    satisfaz_ok = v.polarity == "POSITIVE"
    if v.polarity == "NEGATIVE":
        # QUEM PODE OBSERVAR UMA CONDIÇÃO NEGATIVA. Medido numa corrida real
        # (§14, cenário A): o relatório da falha EXISTIA e os passos tinham
        # corrido todos bem, e essas duas evidências — ambas STRUCTURAL —
        # foram lidas como "observou-se o contrário do esperado". O critério
        # saiu FAILED exactamente quando a task fez o que lhe pediram.
        #
        # Um ficheiro existir não é uma observação de que algo falha, e "os
        # passos correram" também não. Uma afirmação de modelo muito menos
        # (§4: nunca `model critic says OK -> COMPLETE`, e o simétrico também
        # não). Só um verificador determinístico ou o estado real do mundo
        # podem satisfazer OU desmentir a condição negativa; o resto desce a
        # pré-requisito, onde continua a contar sem decidir.
        #
        # Um CLAIM também não observa: `evidence_from_claim()` diz se o claim
        # está bem suportado, não se a condição que ele descreve acontece — o
        # claim sobre um `pytest` FALHADO vem `ok=True` (está bem suportado),
        # e contava como prova de que o teste passou. Medido: 3 conflitos
        # fantasma sobre a mesma observação, numa corrida real.
        def _observa(e):
            return (e.get("method") in _OBSERVA_NEGATIVO
                    and not str(e.get("origin", "")).startswith("claim:"))
        observa = [e for e in directa if _observa(e)]
        # `claim:validation:X` é a MESMA observação que `check:X` (M36.2), não
        # um pré-requisito dela: com ok=False (valor FAIL) o pytest falhado que
        # satisfaz "confirma que o teste falha" bloqueava-se a si próprio e o
        # critério ficava INSUFFICIENT (opevo 2026-10-06, já na base 13b9699).
        prereq = prereq + [e for e in directa if not _observa(e)
                           and not str(e.get("origin", "")).startswith(_REWRAP_VALIDACAO)]
        directa = observa
    positivos = [e for e in directa if e.get("ok") is satisfaz_ok]
    negativos = [e for e in directa if e.get("ok") is (not satisfaz_ok)]
    indefinidos = [e for e in directa if e.get("ok") is None]
    # Um pré-requisito falhado continua a impedir o critério nas duas
    # polaridades, mas não significa o mesmo: com polaridade negativa não se
    # chegou a OBSERVAR a condição esperada, e isso é "não sei", não "falhou".
    prereq_negativo = [e for e in prereq if e.get("ok") is False]

    # M29.1 — CONFLITO É CONTRADIÇÃO, NÃO DISCORDÂNCIA DE ASSUNTO.
    #
    # Só há conflito entre duas evidências DIRECTAS do mesmo critério, de
    # origens diferentes: aí afirmam coisas incompatíveis sobre a MESMA
    # proposição e o sistema não sabe qual acreditar.
    #
    # Um pré-requisito não entra aqui. "O código compila" e "os testes
    # falham" são ambas verdadeiras ao mesmo tempo; chamar-lhe conflito
    # dizia "não sei" quando se sabia perfeitamente — e escondia uma falha
    # real atrás de uma dúvida inventada.
    #
    # Duas leituras da MESMA origem a discordar também não é conflito de
    # fontes: é uma leitura instável, e nenhuma delas verifica nada.
    for p in positivos:
        for n in negativos:
            if not shares_origin(p, n):
                v.conflicts.append({"positive": p["origin"], "negative": n["origin"]})

    v.independent_paths = independent_paths(directa)
    v.independent = v.independent_paths >= 2
    v.level = _highest_level(directa, satisfying=satisfaz_ok)

    if v.conflicts:
        v.status = "CONFLICTING"
        v.reason = f"{len(v.conflicts)} conflito(s) entre origens independentes"
    elif negativos:
        v.status = "FAILED"
        v.reason = "; ".join(e["detail"][:60] for e in negativos[:2]) or "verificação negativa"
        if v.polarity == "NEGATIVE":
            v.reason = ("esperava-se a condição negativa e observou-se o contrário: "
                        + v.reason)
    elif prereq_negativo and v.polarity == "NEGATIVE":
        # §6: sem evidência suficiente, INSUFFICIENT — nunca SUCCESS. O
        # pré-requisito falhado impediu que a condição esperada chegasse a ser
        # observada, e isso não prova nem desmente o critério.
        v.status = "INSUFFICIENT"
        v.reason = ("condição negativa não chegou a ser observada; pré-requisito "
                    "falhado: " + "; ".join(e["detail"][:50] for e in prereq_negativo[:2]))
    elif prereq_negativo:
        # o dependente nunca foi avaliado, mas uma condição NECESSÁRIA
        # falhou: o critério não pode estar satisfeito. É falha, não dúvida.
        v.status = "FAILED"
        v.reason = "pré-requisito falhado: " + \
                   "; ".join(e["detail"][:50] for e in prereq_negativo[:2])
    elif not directa:
        # FUGA DE CRITÉRIO: só pré-requisitos satisfeitos. Compilar não é
        # testar, e um critério sobre testes sem um único teste corrido fica
        # por provar — nunca verificado, nunca falhado.
        v.status = "INSUFFICIENT"
        v.reason = (f"só evidência de pré-requisito ({', '.join(e['origin'] for e in prereq[:2])}); "
                    f"falta {', '.join(mapa['expected_direct'][:2])}")
    elif not positivos and indefinidos:
        v.status = "UNAVAILABLE"
        v.reason = "; ".join(e["detail"][:60] for e in indefinidos[:2]) or "verificador indisponível"
    elif positivos:
        # exigido, mas nunca acima do que este critério PODE provar: um
        # critério de existência não passa a ser determinístico por se pedir
        # com mais força
        tecto = attainable_level(criterio)
        minimo = LEVEL[min(_LEVEL_RANK[_DEPTH_MIN_LEVEL[depth]], _LEVEL_RANK[tecto])]
        atinge = _LEVEL_RANK[v.level] >= _LEVEL_RANK[minimo]
        # a régua `summary_of:` é lexical (ver `_compara_com_fonte`): sozinha
        # não prova o resumo a NENHUMA profundidade. Sem isto, `--cap GENERAL`
        # (MODERATE) concluía um resumo com factos trocados.
        m_conteudo = _CONTEUDO_DECLARADO.search(criterio or "")
        so_lexical = bool(m_conteudo) and "summary_of:" in m_conteudo.group(2)
        precisa_ind = ((depth in _DEPTH_NEEDS_INDEPENDENCE or so_lexical)
                       and _LEVEL_RANK[tecto] >= _LEVEL_RANK["DETERMINISTIC"])
        comparada = precisa_ind and (_cobre_obrigacoes_de_dados(task, positivos)
                                     or _compara_com_fonte(task, criterio, positivos)
                                     or _compara_com_original(task, criterio, positivos)
                                     or _prova_comportamental(task, criterio, positivos))
        # a qualquer profundidade: uma obrigação DATA provada não prova a
        # outra que ficou por decidir (fonte alterada, resposta sem número)
        pedidas, vistas = _obrigacoes_de_dados_vistas(task, positivos)
        dados_por_decidir = bool(pedidas & vistas) and not pedidas <= vistas
        if atinge and not dados_por_decidir and (not precisa_ind or v.independent or comparada):
            v.status = "VERIFIED"
            v.reason = f"{len(positivos)} evidência(s), nível {v.level}"
            if _LEVEL_RANK[tecto] < _LEVEL_RANK[_DEPTH_MIN_LEVEL[depth]]:
                v.reason += f" (tecto do critério: {tecto})"
            if precisa_ind and not v.independent:
                v.reason += "; 1 raiz: recálculo da fonte comparado com a resposta"
        else:
            v.status = "PARTIAL"
            falta = [] if atinge else [f"nível {minimo}"]
            if precisa_ind and not v.independent:
                falta.append("caminho independente")
            if dados_por_decidir:
                falta.append("obrigação DATA por decidir")
            v.reason = f"apoiado mas insuficiente para profundidade {depth}: falta " + \
                       " e ".join(falta)
    else:
        v.status = "INSUFFICIENT"
        v.reason = "sem evidência conclusiva"
    return _store(task, v)


def _highest_level(evidence: list, *, satisfying: bool = True) -> str:
    """O nível mais alto que a evidência que SATISFAZ o critério sustenta.

    `satisfying=False` é o caso de polaridade negativa (M34.1): a observação
    que prova o critério é a que falhou. O nível continua a vir do MÉTODO —
    um `pytest` a falhar é prova determinística de que falha, exactamente com
    a mesma força com que seria prova de que passa.

    Um `CROSS_CHECK` exige duas raízes de origem distintas; `INDEPENDENT`
    exige, além disso, uma delas externa (observação do mundo). Sem isso, o
    tecto é o do método mais forte."""
    positivos = [e for e in evidence if e.get("ok") is satisfying]
    if not positivos:
        return "EXECUTED"
    por_metodo = {"DETERMINISTIC": "DETERMINISTIC", "STRUCTURAL": "STRUCTURAL",
                  "WORLD_STATE": "WORLD", "CROSS_SOURCE": "CROSS_CHECK",
                  "DIFFERENTIAL": "CROSS_CHECK", "MODEL_CRITIC": "EXECUTED",
                  "ADVERSARIAL": "EXECUTED", "SELF_REVIEW": "EXECUTED"}
    melhor = max((_LEVEL_RANK[por_metodo.get(e["method"], "EXECUTED")] for e in positivos),
                 default=0)
    caminhos = independent_paths(positivos)
    if caminhos >= 2:
        melhor = max(melhor, _LEVEL_RANK["CROSS_CHECK"])
        externo = any(e.get("independence") == "EXTERNAL" for e in positivos)
        if externo:
            melhor = max(melhor, _LEVEL_RANK["INDEPENDENT"])
    return LEVEL[melhor]


def _store(task, v: Verification) -> dict:
    st = state(task)
    st["results"][criterion_key(v.criterion)] = v.to_dict()
    if v.status not in ("FAILED", "CONFLICTING") and any("validation_revision" in e for e in v.evidence):
        st["results"][criterion_key(v.criterion)]["validation_revision"] = _validation_revision(task)
    revision = _behavior_revision(task, v.criterion)
    if revision is not None:
        st["results"][criterion_key(v.criterion)]["behavior_revision"] = [
            list(item) for item in sorted({
                (_behavior_origin(e), e.get("ref", ""), e.get("ok"))
                for e in v.evidence if _behavior_origin(e)
                and _current_behavior_evidence(task, e)})]
    return st["results"][criterion_key(v.criterion)]


# ---------------------------------------------------------------------------
# Obsolescência e cache
# ---------------------------------------------------------------------------
def is_stale(result: dict, *, task=None, now: Optional[float] = None) -> tuple[bool, str]:
    """Uma verificação deixa de valer quando: o plano mudou, a task é outra,
    ou a evidência mais forte envelheceu para além do TTL do seu método.

    Nunca se confia numa verificação obsoleta."""
    agora = _now(now)
    if task is not None:
        evidence = result.get("evidence", [])
        if result.get("task_id") and result["task_id"] != getattr(task, "id", ""):
            return True, "verificação de outra task"
        if result.get("plan_version", 1) != _plan_version(task):
            return True, "versão de plano diferente"
        validation_result = any("validation_revision" in e or
                                str(e.get("origin", "")).startswith(_REWRAP_VALIDACAO)
                                for e in evidence)
        if result.get("status") in ("FAILED", "CONFLICTING") and validation_result:
            refuting = result.get("polarity", "POSITIVE") == "NEGATIVE"
            refs = [e for e in evidence if e.get("ok") is refuting]
            if refs and _validation_matches_response(task):
                checks = (task.validation or {}).get("checks", [])
                replaced = []
                for e in refs:
                    origin = str(e.get("origin", ""))
                    if origin.startswith(_REWRAP_VALIDACAO):
                        origin = "check:" + origin[len(_REWRAP_VALIDACAO):]
                    matches = [c for c in checks if isinstance(c, dict)
                               and "check:" + str(c.get("check", "")) == origin
                               and (c.get("ok") is True or c.get("ok") is False)]
                    replaced.append(len(matches) == 1 and matches[0].get("ok") is not refuting)
                if all(replaced):
                    return True, "refutações substituídas por nova observação decidível"
            # Retirar apoio antigo não retira as refutações, incluindo quando
            # há positivos e negativos no mesmo resultado ou polaridade NEGATIVE.
            return False, ""
        revision = result.get("validation_revision")
        if revision is not None and revision != _validation_revision(task):
            return True, "resposta ou validação alterada desde a prova"
        if revision is None and any(
                e.get("ok") is (result.get("polarity", "POSITIVE") != "NEGATIVE")
                and ("validation_revision" in e
                     or _response_bound_origin(str(e.get("origin", ""))))
                for e in evidence):
            return True, "prova histórica sem vínculo à resposta/validação"
        revision = _behavior_revision(task, result.get("criterion", ""))
        if revision is not None and result.get("behavior_revision") != revision:
            return True, "evidência comportamental alterada, ausente ou histórica"
        if any(_behavior_origin(e) and not _current_behavior_evidence(task, e)
               for e in result.get("evidence", [])):
            return True, "proveniência comportamental incompatível com validação actual"
    for e in result.get("evidence", []):
        ttl = _TTL.get(e.get("method", ""), 3600.0)
        if e.get("ok") is True and (agora - e.get("observed_at", 0)) > ttl:
            return True, f"evidência {e['method']} expirou (TTL {int(ttl)}s)"
    return False, ""


def cached(task, criterion: str, *, now: Optional[float] = None) -> Optional[dict]:
    """Resultado anterior, se ainda for válido. Devolve None quando obsoleto —
    e nesse caso o resultado guardado é marcado STALE, não silenciosamente
    reutilizado."""
    st = state_if_any(task)
    if not st:
        return None
    r = st["results"].get(criterion_key(criterion))
    if r is None:
        return None
    if r["status"] == "STALE":
        # já invalidado por `invalidate()`: sem isto, invalidar não invalidava
        # nada, porque `is_stale()` recalcula a partir do TTL e não vê a razão
        # (artefacto reescrito, scope mudado) que motivou a invalidação
        return None
    obsoleto, porque = is_stale(r, task=task, now=now)
    if obsoleto:
        r["status"] = "STALE"
        r["reason"] = porque
        return None
    return r


def invalidate(task, *, reason: str, origin_prefix: str = "",
               criteria: Optional[list] = None) -> list[str]:
    """Invalida verificações cuja evidência dependia de uma origem que mudou.
    Sem `origin_prefix`, invalida tudo (mudança de plano ou de scope).

    `criteria` restringe aos critérios indicados: é o que a escalada precisa
    (M34.1 §4) para reverificar COM evidência nova sem descartar o que já
    estava provado. Sem isto, o segundo `verify_goal()` devolvia o resultado
    em cache e a evidência nova não mudava nada."""
    st = state_if_any(task)
    if not st:
        return []
    alvos = {criterion_key(c) for c in criteria} if criteria is not None else None
    afectados = []
    for chave, r in st["results"].items():
        if alvos is not None and chave not in alvos:
            continue
        if origin_prefix and not any(
                e.get("origin", "").startswith(origin_prefix) for e in r.get("evidence", [])):
            continue
        r["status"] = "STALE"
        r["reason"] = redact_secrets(reason)[:160]
        afectados.append(chave)
    return afectados


_ORIGEM_CONTEUDO = "check:conteudo:"


def invalidate_changed_content(task, evidence: list) -> list[str]:
    """M36.2: uma prova de conteúdo vale para a VERSÃO do ficheiro que foi lida.

    A prova diz "o ficheiro X, com o sha S, satisfaz a regra R". Reescrever X
    não torna a prova falsa — torna-a uma afirmação sobre bytes que já não
    estão lá, e reutilizá-la é a forma mais barata de comprar um COMPLETED:
    escrever o ficheiro certo, deixar a prova correr, e reescrevê-lo a seguir.

    Por isso a comparação é contra a evidência ACABADA DE RECOLHER, por origem,
    e a ausência conta como mudança: um ficheiro apagado (ou que deixou de se
    conseguir ler) não sustenta a prova que já esteve feita. O TTL de
    `is_stale()` não chega aqui — mede tempo, e reescrever um ficheiro demora
    menos do que qualquer TTL."""
    st = state_if_any(task)
    if not st:
        return []
    actual = {e.get("origin", ""): str(e.get("ref", "")) for e in evidence
              if str(e.get("origin", "")).startswith(_ORIGEM_CONTEUDO)}
    afectados = []
    for chave, r in st["results"].items():
        if r.get("status") == "STALE":
            continue
        stale, reason = is_stale(r, task=task)
        if stale:
            r["status"] = "STALE"
            r["reason"] = reason
            afectados.append(chave)
            continue
        if r.get("status") in ("FAILED", "CONFLICTING") and any(
                "validation_revision" in e for e in r.get("evidence", [])):
            continue  # is_stale já verificou se a refutação foi substituída.
        for e in r.get("evidence", []):
            origem = str(e.get("origin", ""))
            anterior = str(e.get("ref", ""))
            if not origem.startswith(_ORIGEM_CONTEUDO) or not anterior:
                continue
            agora = actual.get(origem, "")
            if agora != anterior:
                r["status"] = "STALE"
                r["reason"] = (f"fonte alterada desde a prova: {origem} "
                               f"{anterior[:20]} → {agora[:20] or 'ausente'}")[:160]
                afectados.append(chave)
                break
    return afectados


# ---------------------------------------------------------------------------
# Profundidade adaptativa
# ---------------------------------------------------------------------------
# Risco de tool -> contributo para a profundidade. Usa os valores REAIS do
# RiskLevel de agent/contracts.py, que o PolicyEngine já aplica; não duplica a
# taxonomia nem inventa níveis novos.
_RISK_DEPTH = {"DESTRUCTIVE": "HIGH", "EXTERNAL": "HIGH", "PRIVILEGED": "HIGH",
               "SAFE_WRITE": "MODERATE", "READ_ONLY": "LOW"}


def required_depth(task, *, criterion: str = "") -> dict:
    """Quanta verificação é justificada. Nem tudo merece verificação profunda;
    nada consequente merece menos do que tem.

    Lê sinais que já existem: risco das tools usadas, `verification_level` do
    planeador (M16), incerteza do Executive, e se a task mudou estado."""
    ctx = getattr(task, "context", None)
    razoes = []
    nivel = "LOW"

    def _sobe(alvo, porque):
        nonlocal nivel
        if DEPTH.index(alvo) > DEPTH.index(nivel):
            nivel = alvo
        razoes.append(porque)

    riscos = {getattr(getattr(s, "risk", None), "value", "") or "" for s in
              (getattr(task, "steps", None) or [])}
    for r in riscos:
        alvo = _RISK_DEPTH.get(r)
        if alvo and DEPTH.index(alvo) > DEPTH.index(nivel):
            _sobe(alvo, f"passo de risco {r}")

    if isinstance(ctx, dict):
        planning = ctx.get("planning") or {}
        if planning.get("verification_level") == "STRICT":
            _sobe("HIGH", "planeador pediu verification_level=STRICT")
        elif planning.get("evidence_requirement") in ("VERIFY", "GATHER"):
            _sobe("MODERATE", f"evidence_requirement={planning['evidence_requirement']}")
        elif planning.get("complexity") == "COMPLEX":
            _sobe("MODERATE", "task complexa")
        executivo = ctx.get("executive") or {}
        if executivo.get("uncertainty") in ("UNCERTAIN", "CONFLICTING", "UNKNOWN"):
            _sobe("MODERATE", f"incerteza {executivo.get('uncertainty')}")
        if (ctx.get("world_model") or {}).get("blocked"):
            _sobe("MODERATE", "dependência do projeto em baixo")

    if criterion:
        if re.search(r"\bseguran[çc]a|\bcredencia|\bpermiss|\bproduc[ãa]o|\bapagar|\bremover",
                     criterion, re.I):
            _sobe("HIGH", "critério com consequência elevada")

    return {"depth": nivel, "min_level": _DEPTH_MIN_LEVEL[nivel],
            "needs_independent": nivel in _DEPTH_NEEDS_INDEPENDENCE,
            "reasons": razoes or ["sem sinais de risco"]}


def should_escalate(result: dict) -> dict:
    """Verificação inconclusiva: vale a pena procurar mais evidência, ou já se
    sabe o que se pode saber?

    Escalar só quando é seguro e útil. FAILED com evidência determinística
    negativa não escala: já se sabe que falhou."""
    status = result.get("status", "")
    if status in ("VERIFIED", "FAILED", "CONFLICTING"):
        return {"escalate": False,
                "reason": "resultado conclusivo" if status != "CONFLICTING"
                          else "conflito precisa de decisão, não de mais do mesmo"}
    nivel = result.get("level", "EXECUTED")
    if status == "UNAVAILABLE":
        return {"escalate": True, "next": "WORLD_STATE",
                "reason": "verificador indisponível: observar o estado real"}
    if status in ("INSUFFICIENT", "PARTIAL"):
        seguinte = "DETERMINISTIC" if _LEVEL_RANK[nivel] < _LEVEL_RANK["DETERMINISTIC"] \
            else "CROSS_CHECK"
        return {"escalate": True, "next": seguinte,
                "reason": f"nível {nivel} insuficiente: procurar {seguinte}"}
    if status == "STALE":
        return {"escalate": True, "next": "REVERIFY", "reason": "verificação obsoleta"}
    return {"escalate": False, "reason": status}


# ---------------------------------------------------------------------------
# Agregação
# ---------------------------------------------------------------------------
_STATUS_SEVERITY = {"CONFLICTING": 0, "FAILED": 1, "STALE": 2, "INSUFFICIENT": 3,
                    "UNAVAILABLE": 4, "PARTIAL": 5, "VERIFIED": 6}


def verify_goal(task, criteria: list, evidence: list, *,
                depth: Optional[str] = None, now: Optional[float] = None) -> dict:
    """Verifica TODOS os critérios de sucesso do objectivo.

    Não verifica "todos os passos correram". Verifica os CRITÉRIOS, que é o
    que M10/M16/M28 declararam e que até aqui ninguém lia.

    Devolve VERIFIED / PARTIAL / FAILED / CONFLICTING / INSUFFICIENT."""
    agora = _now(now)
    limpos = []
    # M36.1 (W1): TODOS os critérios declarados, sem tecto. O corte a 12
    # deixava o 13.º em diante sem resultado e `total` a contar só a amostra:
    # prova completa nunca chegava a VERIFIED. O custo por critério já é
    # limitado (`_MAX_TEXT`, cache por critério); a contagem vem do pedido.
    for c in criteria:
        try:
            limpos.append(sanitise_criterion(c))
        except VerificationError:
            continue   # critério malicioso ou vazio: não verifica nada, nem bloqueia
    if not limpos:
        return {"status": "INSUFFICIENT", "verified": 0, "total": 0, "results": [],
                "independent": False, "reason": "sem critérios verificáveis"}

    invalidate_changed_content(task, evidence)
    resultados = []
    for criterio in limpos:
        d = depth or required_depth(task, criterion=criterio)["depth"]
        anterior = cached(task, criterio, now=agora)
        resultados.append(anterior if anterior is not None
                          else verify_criterion(task, criterio, evidence, depth=d, now=agora))

    contagem = {s: 0 for s in STATUS}
    for r in resultados:
        contagem[r["status"]] = contagem.get(r["status"], 0) + 1
    verificados = contagem["VERIFIED"]

    if contagem["CONFLICTING"]:
        estado = "CONFLICTING"
    elif contagem["FAILED"]:
        estado = "FAILED"
    elif verificados == len(resultados):
        estado = "VERIFIED"
    elif verificados:
        estado = "PARTIAL"
    else:
        estado = "INSUFFICIENT"

    return {
        "status": estado, "verified": verificados, "total": len(resultados),
        "independent": any(r["independent"] for r in resultados),
        "level": min((r["level"] for r in resultados), key=lambda l: _LEVEL_RANK[l]),
        "by_status": {k: v for k, v in contagem.items() if v},
        "results": resultados,
        "unverified": [r["criterion"] for r in resultados if r["status"] != "VERIFIED"],
        "reason": f"{verificados}/{len(resultados)} critérios verificados",
    }


def completion_state(task, goal_result: dict) -> dict:
    """Traduz a verificação em estado de conclusão, para o Executive consumir.

    CRITÉRIOS VERIFICADOS, não "os passos correram". É esta função que fecha a
    lacuna medida no preflight: um `verdict` EXECUTED, cujas limitações dizem
    "conteúdo NÃO verificado", deixa de poder chegar a COMPLETE."""
    mapa = {"VERIFIED": "COMPLETE", "PARTIAL": "PARTIAL", "FAILED": "FAILED",
            "CONFLICTING": "CONFLICTING", "INSUFFICIENT": "UNCERTAIN"}
    estado = mapa.get(goal_result.get("status", ""), "UNCERTAIN")
    return {"completion_state": estado,
            "verified": goal_result.get("verified", 0),
            "total": goal_result.get("total", 0),
            "independent": bool(goal_result.get("independent")),
            "reason": goal_result.get("reason", "")}


# ---------------------------------------------------------------------------
# Consumidores
# ---------------------------------------------------------------------------
def verification_completion(task) -> Optional[dict]:
    """M10: o estado de conclusão que a VERIFICAÇÃO sustenta, ou None se esta
    task nunca verificou nada.

    None é deliberado e não é um detalhe: uma task sem verificação segue
    exactamente o caminho que seguia antes de M29. O que muda é que, havendo
    verificação, é ela que decide COMPLETE — e um critério por provar impede
    COMPLETE em vez de o acompanhar num campo que ninguém lê."""
    st = state_if_any(task)
    if not st:
        return None
    resultados = list(st["results"].values())
    if not resultados:
        return None
    return _agregar_completion(resultados)


_COMPLETION_POR_ESTADO = {"VERIFIED": "COMPLETE", "PARTIAL": "PARTIAL",
                          "FAILED": "FAILED", "CONFLICTING": "CONFLICTING",
                          "STALE": "UNCERTAIN", "INSUFFICIENT": "UNCERTAIN",
                          "UNAVAILABLE": "UNCERTAIN"}


def _agregar_completion(resultados: list) -> Optional[dict]:
    """A agregação de sempre, extraída para ter UM só sítio onde existe.

    `verification_completion()` aplica-a a todos os resultados;
    `gate_completion()` aplica-a ao subconjunto relevante. A regra de
    agregação é a mesma nos dois — o que muda é a amostra, nunca a semântica."""
    if not resultados:
        return None
    pior = min(resultados, key=lambda r: _STATUS_SEVERITY.get(r["status"], 9))
    verificados = sum(1 for r in resultados if r["status"] == "VERIFIED")
    estado = _COMPLETION_POR_ESTADO.get(pior["status"], "UNCERTAIN")
    if estado == "COMPLETE" and verificados < len(resultados):
        estado = "PARTIAL"
    return {"completion_state": estado, "verified": verificados,
            "total": len(resultados),
            "reason": f"{verificados}/{len(resultados)} critérios verificados; "
                      f"pior estado {pior['status']}: {pior['reason']}"[:240]}


def uncovered_requirements(task) -> list[dict]:
    """M35.2: os requisitos que o pedido declara e que nada consegue provar.

    Lê-se do estado executivo, ao lado de `declared_criteria` e pela mesma via,
    para não existirem duas representações do mesmo facto. Quem decide a
    cobertura é `executive.requirement_criterion`.

    M36.1: a cobertura é RECALCULADA aqui, não lida do campo persistido. O
    campo dizia o que era verdade no instante em que o objectivo foi
    estabelecido, e uma task rehidratada de um checkpoint antigo ficava presa a
    essa fotografia — registar a via de prova em `_PROVA_POR_REQUISITO` não a
    desbloqueava. O import é deferido para manter executive e verification sem
    dependência de módulo (executive já importa daqui pela mesma via)."""
    from .executive import requirement_covered, requirement_schema_error
    out = []
    for r in _requisitos_declarados(task):
        erro = requirement_schema_error(r)
        if erro:
            # W4: um requisito fora do esquema nunca desaparece nem é confiado:
            # fica por cobrir, com a razão. Um não-dict (antes filtrado em
            # silêncio) é representado por uma entrada sintética.
            base = r if isinstance(r, dict) else {"text": repr(r)[:160]}
            out.append({**base, "invalid": erro})
        elif not requirement_covered(r):
            out.append(r)
    return out


def _requisitos_declarados(task) -> list:
    """As entradas em bruto de `declared_requirements`. Um valor que não é
    lista (string, dict) é UMA entrada inválida, não zero nem N caracteres.

    W4 (proveniência): a lista guardada não é a autoridade sobre QUAIS
    requisitos existem; o pedido é. Um requisito que `declared_requirements`
    deriva do pedido e que falta na lista guardada é reposto aqui, e é exigido
    como qualquer outro. Omiti-lo do checkpoint deixava de o exigir, que é
    confiança por omissão. Só quando a chave existe: tasks anteriores a M35.2
    não a têm e mantêm o comportamento de sempre."""
    ctx = getattr(task, "context", None) or {}
    ex = ctx.get("executive") if isinstance(ctx, dict) else None
    requisitos = ex.get("declared_requirements") if isinstance(ex, dict) else None
    if requisitos is None:
        return []
    requisitos = list(requisitos) if isinstance(requisitos, list) else [requisitos]
    from .executive import declared_requirements
    guardados = {(r.get("kind"), r.get("target"), r.get("text"))
                 for r in requisitos if isinstance(r, dict)}
    for r in declared_requirements(getattr(task, "request", "") or ""):
        r["text"] = redact_secrets(r["text"])
        if (r["kind"], r["target"], r["text"]) not in guardados:
            requisitos.append(r)
    return requisitos


def required_criteria(task) -> list[str]:
    """W4: os critérios que o gate EXIGE: `declared_criteria` unido aos
    critérios dos requisitos válidos. Retirar um critério de `declared_criteria`
    no checkpoint não o deixa de exigir enquanto o requisito que o produz
    existir (e o requisito existe enquanto o pedido o declarar)."""
    from .executive import requirement_criterion
    ctx = getattr(task, "context", None) or {}
    ex = ctx.get("executive") if isinstance(ctx, dict) else None
    declarados = ex.get("declared_criteria") if isinstance(ex, dict) else None
    out = [c for c in (declarados if isinstance(declarados, list) else [])
           if isinstance(c, str) and c]
    for r in _requisitos_declarados(task):
        c = requirement_criterion(r) if isinstance(r, dict) else ""
        if c and c not in out:
            out.append(c)
    # M36.2 DATA: o valor pedido é a obrigação. Sem prova dele, a task não
    # conclui; "correu", "o ficheiro existe" ou a própria resposta não chegam.
    # M36.2 DATA: um pedido DATA que pede um VALOR exige o critério DATA. Como
    # os requisitos acima, deriva-se do pedido (e do domínio forçado), não do
    # `success_criteria` persistido: apagá-lo não apaga a obrigação.
    from .executive import _SUCCESS_CRITERIA_BY_DOMAIN, data_value_requested
    forced = (ctx.get("forced_cap") or "") if isinstance(ctx, dict) else ""
    if data_value_requested(getattr(task, "request", "") or "", forced=forced):
        for c in _SUCCESS_CRITERIA_BY_DOMAIN["DATA"]:
            if c not in out:
                out.append(c)
    return out


def completion_gaps(task) -> list[dict]:
    """M36.1: as obrigações declaradas SEM prova, cada uma com a razão. Duas
    classes, e a diferença entre elas é operacional, não de grau:

        UNPROVEN    existe via de prova conhecida e a prova não está feita —
                    nunca correu, ficou INSUFFICIENT/PARTIAL, ou expirou.
                    Accionável: correr o verificador resolve.
        UNPROVABLE  não existe via de prova conhecida. Nenhuma execução resolve
                    isto; falta CÓDIGO (um produtor de evidência e o padrão que
                    lhe corresponde). É dívida do sistema, não da task.

    A relação é determinística e recalculada a cada leitura:

        UNPROVABLE  ⇔  executive.requirement_criterion(req) == ""

    A classe é DERIVADA, nunca lida do estado. Se viesse persistida, bastaria a
    um agente escrever `gap_class: UNPROVEN` num requisito para comprar a
    própria conclusão — e o campo é exactamente aquele em que valeria a pena
    mentir.

    Uma REFUTAÇÃO não é lacuna e não entra aqui: FAILED e CONFLICTING são prova
    positiva de que algo é falso, e chamar-lhes "por provar" trocava a
    informação mais forte que a verificação produziu por "não sei"."""
    from .executive import requirement_criterion
    gaps = [{"gap_class": "UNPROVABLE", "kind": str(r.get("kind", ""))[:40],
             "target": str(r.get("target", ""))[:160], "criterion": "",
             "reason": (f"requisito inválido: {r['invalid']}" if r.get("invalid")
                        else "sem via de prova conhecida"),
             "text": str(r.get("text", ""))[:160]}
            for r in uncovered_requirements(task)]
    requisitos = [r for r in _requisitos_declarados(task) if isinstance(r, dict)]
    kind_por_criterio = {c: r.get("kind", "") for r in requisitos
                         if (c := requirement_criterion(r))}
    st = state_if_any(task)
    por_criterio = {r.get("criterion"): r for r in (st.get("results") or {}).values()}
    for criterio in required_criteria(task):
        estado = (por_criterio.get(criterio) or {}).get("status", "UNVERIFIED")
        if estado in ("VERIFIED", "FAILED", "CONFLICTING"):
            continue
        # M36.1 (B2-a): `criterion` é a IDENTIDADE da lacuna e vai INTEIRO.
        # `target` e `text` são representação (log/UI) e continuam cortados a
        # 160. Enquanto a identidade também vinha cortada, dois critérios
        # distintos que partilhassem os primeiros 160 caracteres — dois
        # entregáveis na mesma directoria funda — colapsavam num só, e um
        # resultado VERIFIED para o primeiro mascarava a lacuna do segundo no
        # gate. A identidade de um critério já era, em todo o resto do
        # ficheiro, a string exacta (é assim que `por_criterio` casa, duas
        # linhas acima); um prefixo não é identidade de nada.
        gaps.append({"gap_class": "UNPROVEN",
                     "kind": kind_por_criterio.get(criterio, "criterion"),
                     "target": str(criterio)[:160], "criterion": str(criterio),
                     "reason": f"critério declarado por provar ({estado})",
                     "text": str(criterio)[:160]})
    return gaps


def _conflito_por_resolver(task) -> str:
    """M36.1 (C1): a informação conflituosa, lida a tempo de impedir COMPLETED.

    A regra não é nova e não é uma segunda autoridade: era o downgrade que
    `executive.sync_completion_from_task` já fazia — conflito de equipa OPEN
    (M10 Fase 15) ou claim epistémica da resposta final CONFLICTING (M13 Fase
    7) nunca dão COMPLETE em silêncio. Estava aplicada ao campo errado e depois
    do facto: `_estado_terminal` escrevia COMPLETED e o espelho punha
    CONFLICTING ao lado. Mesma regra, mesmo texto, lida onde se decide.

    Devolve a razão, ou "" quando não há conflito nenhum por resolver."""
    ctx = getattr(task, "context", None) or {}
    conflitos = (ctx.get("team") or {}).get("conflicts") or []
    if any(isinstance(c, dict) and c.get("status") == "OPEN" for c in conflitos):
        return "conflito de equipa por resolver (OPEN)"
    # L5: posições divergentes entre subtarefas delegadas ficam por resolver;
    # nenhuma é escolhida automaticamente e a maioria não decide
    from . import delegation as _dlg
    if _dlg.open_conflicts(task):
        return "conflito entre subtarefas delegadas por resolver (OPEN)"
    pedido = getattr(task, "request", "") or ""
    claim = epistemic.find_claim(task, subject=pedido) if pedido.strip() else None
    if claim and claim.get("status") == "CONFLICTING":
        return "claim epistémica da resposta final CONFLICTING"
    return ""


def _razao_por_cobrir(por_cobrir: list) -> str:
    alvos = ", ".join(f"{r.get('kind') or '?'}:{r.get('target') or '?'}"
                      for r in por_cobrir[:4])
    return (f"{len(por_cobrir)} requisito(s) do pedido sem via de prova "
            f"conhecida ({alvos})")[:200]


def _razao_sem_resultado(criterios: list) -> str:
    return (f"{len(criterios)} critério(s) declarado(s) sem resultado de "
            f"verificação ({', '.join(str(c) for c in criterios[:4])})")[:200]


def _bloqueio(estado: str, razoes: list) -> dict:
    """O bloqueio que não vem dos resultados por critério, mas da ausência
    deles ou de informação contraditória ao lado.

    UNCERTAIN/CONFLICTING e nunca FAILED: nada foi refutado, só não foi
    provado. `verified=0`/`total=0` é literal e não um valor em falta — não
    existe critério nenhum relevante a contar, e é precisamente esse o problema
    que se está a reportar."""
    return {"completion_state": estado, "verified": 0, "total": 0,
            "reason": "; ".join(razoes)[:240]}


def _falha_de_execucao_por_recuperar(task) -> bool:
    chk = next((c for c in (getattr(task, "validation", None) or {}).get("checks", [])
                if c.get("check") == "passos sem falha"), None)
    return bool(chk) and chk.get("ok") is False


def _compensada_por_conteudo(task, st) -> bool:
    """C4b: uma falha de execução não recuperada só deixa concluir se o ESTADO
    FINAL cumpre todas as obrigações declaradas por prova POSITIVA de conteúdo.

    Prova de conteúdo é `check:conteudo:<alvo>#<regra>` e mais nada: existência
    de entregável, recurso disponível, tool ok ou claims nunca compensam. Cada
    obrigação tem de estar VERIFIED por essa origem EXACTA, com o `ref` (sha da
    leitura) igual ao do check ok=True homónimo na `task.validation` actual —
    é isso que garante que a prova é do estado final e não uma observação
    anterior à falha. Todo o entregável declarado tem de ter pelo menos uma
    obrigação: um entregável só provado por existência não compensa."""
    from .executive import (_PROVA_POR_REQUISITO, content_obligations, declared_deliverables,
                            refutes_only)
    pedido = getattr(task, "request", "") or ""
    obrigacoes = content_obligations(pedido)
    if not obrigacoes or not st:
        return False
    alvos = {o["target"] for o in obrigacoes if not refutes_only(o["rule"])}
    if any(d not in alvos for d in declared_deliverables(pedido)):
        return False
    refs = {c.get("check"): str(c.get("ref", ""))[:80]
            for c in (getattr(task, "validation", None) or {}).get("checks", [])
            if c.get("ok") is True and c.get("level") == "content"}
    for o in obrigacoes:
        nome = f"conteudo:{o['target']}#{o['rule']}"
        criterio = _PROVA_POR_REQUISITO["content"].format(alvo=o["target"], regra=o["rule"])
        r = (st.get("results") or {}).get(criterion_key(criterio))
        if not r or r.get("status") != "VERIFIED" or is_stale(r, task=task)[0] \
                or nome not in refs or not refs[nome]:
            return False
        if not any(e.get("origin") == f"check:{nome}" and e.get("ok") is True
                   and e.get("ref") == refs[nome] for e in r.get("evidence", [])):
            return False
    return True


def _folhas_por_concluir(task) -> str:
    """B1: COMPLETED exige todas as folhas da hierarquia em DONE ou OBSOLETE.
    O O13 fechava com `t2`/`t3` PENDING. Lê `goal_progress`, não recontar."""
    from .hierarchy import goal_progress
    abertas = goal_progress(task).get("open_leaves") or []
    if not abertas:
        return ""
    return ("folhas da hierarquia por concluir: "
            + ", ".join(f"{a['node_id']}={a['status']}" for a in abertas[:6]))[:200]


def _derivado_sem_prova(task) -> str:
    """B1: entregável derivado de outro ficheiro só conta com prova de CONTEÚDO
    (`conteudo:<alvo>#<regra>` ok). `entregavel:<alvo>` prova existência e
    mais nada. A rota DATA fica fora do B1: tem a sua própria obrigação de
    valor e a sua limitação (`data_checks`).

    §42: a mesma exigência para cada ficheiro criado ou alterado durante a task
    quando o pedido refere uma fonte (ficheiro no início, ou referência com
    forma de caminho que não existe), reconhecidos pelo disco
    (`validation.derived_artifacts`) e não por extensão ou verbo. Prova: todos
    os `conteudo:<alvo>#…` ok com um que ligue o alvo à fonte
    (`proves_derivation`) ou que seja o texto inteiro ditado sem verbo de
    transformação (`dictated`, ver `executive.dictated_whole`), ou todos os `dados:` ok com o alvo como destino
    do valor pedido, ou (alvo `.py`) pytest ok com um teste pré-existente e não
    tocado que importa o módulo, sem a task mexer na recolha do pytest. Script
    auxiliar não pedido e executado pela task é instrumento, não artefacto.
    Sem regra aplicável fica por provar, nunca COMPLETED."""
    from .executive import (_EXTENSOES_DE_CODIGO, asks_for_source, declared_deliverables,
                            derived_deliverables, derives_from_reading, names_transformation,
                            proves_derivation, refutes_only)
    from .routing import route
    from .validation import (auxiliary_artifacts, proven_data_destination, read_sources,
                             unproven_artifacts, written_files)
    pedido = getattr(task, "request", "") or ""
    ctx = getattr(task, "context", None)
    ctx = ctx if isinstance(ctx, dict) else {}
    derivados = derived_deliverables(pedido, ctx.get("_named_inputs", ()))
    forced = ctx.get("forced_cap") or ""
    if derivados and route(pedido, forced=forced).intent == "DATA":
        derivados = []
    checks = (getattr(task, "validation", None) or {}).get("checks", [])
    sem_prova = []

    def provado(alvo: str) -> bool:
        prova = [c for c in checks if str(c.get("check", "")).startswith(f"conteudo:{alvo}#")
                 and not refutes_only(str(c["check"]).split("#", 1)[1])]
        # estrutura (linhas, secções, itens, formato) não liga o alvo à fonte
        return bool(prova) and all(c.get("ok") is True for c in prova) \
            and any(proves_derivation(str(c["check"]).split("#", 1)[1])
                    or c.get("dictated") is True for c in prova)

    for d in derivados:
        if not provado(d["target"]):
            sem_prova.append(f"{d['target']} (de {', '.join(d['sources'][:3])})")
    ja = {d["target"] for d in derivados}
    sem_prova += [s for s in unproven_artifacts(task, checks) if s.split(" (de ", 1)[0] not in ja]
    # Fonte por OBSERVAÇÃO, não por nome («resume as notas e guarda em
    # resumo.md»): o entregável declarado de uma task que leu ficheiros que já
    # existiam é derivado deles e a existência não o prova. Sem leitura, um
    # pedido que manda resumir/traduzir não tem fonte observada (conteúdo do
    # nada, ou do próprio pedido): também por provar. Um destino que já existia
    # e não foi escrito cai aqui pela mesma razão.
    if route(pedido, forced=forced).intent != "DATA":
        ja |= {s.split(" (de ", 1)[0] for s in sem_prova}
        fontes, escritos = read_sources(task), written_files(task)
        ja |= set(auxiliary_artifacts(task, checks)) if escritos else set()
        for alvo in dict.fromkeys(declared_deliverables(pedido) + escritos):
            # o destino do valor pedido com todos os `dados:` ok está provado, como
            # em `unproven_artifacts` («lê /proc/version e guarda a versão em k.txt»)
            if alvo in ja or alvo.rsplit(".", 1)[-1].lower() in _EXTENSOES_DE_CODIGO \
                    or provado(alvo) or proven_data_destination(task, checks, alvo):
                continue
            lidas = [r for r in fontes if r != alvo]
            if lidas and derives_from_reading(pedido, alvo):
                sem_prova.append(f"{alvo} (de leitura: {', '.join(lidas[:3])})")
            # sem leitura: o verbo que pede fonte basta; o substantivo
            # («o resumo deste texto: …») só para um alvo que a task escreveu
            elif not lidas and (asks_for_source(pedido) or (
                    alvo in escritos and names_transformation(pedido))):
                sem_prova.append(f"{alvo} (sem fonte observada)")
    if not sem_prova:
        return ""
    return ("conteúdo derivado não verificado mecanicamente: "
            + "; ".join(sem_prova[:4]))[:200]


# Pedido de ACÇÃO operacional (opevo 2026-10-06): com um modelo que respondia
# «Feito.» sem executar nada, «Apaga notas.txt», «Cria a pasta docs», «Commita
# as alterações» ou «Corre os testes» acabavam COMPLETED, porque nenhum critério
# declarado os cobria e a ausência de critério lia-se como nada a opor.
# Verbo de efeito no início de uma oração (imperativo, ou infinitivo depois de
# «podes/consegues/por favor»); a negação («não apagues») não abre oração.
_ORACAO = (r"(?:^|[.:;!?]\s+|\n\s*|,\s*|\b(?:e|and|then|depois|a\s+seguir|em\s+seguida|tamb[ée]m|logo)\s+)"
           r"(?:(?:por\s+favor|please)\s*,?\s+)?")
# o infinitivo só depois de um pedido explícito: «e se eu correr os testes?» é pergunta
_MODAL = r"(?:podes|pode|consegues|consegue|can\s+you|could\s+you)\s+"


def _verbo(imperativo: str, infinitivo: str) -> str:
    return rf"{_ORACAO}(?:(?:{_MODAL})?(?:{imperativo})|{_MODAL}(?:{infinitivo}))"


_GIT = r"\s+(?:o\s+|um\s+)?(?:commit|push|pull|deploy|merge|rebase|build|backup|checkout|clone|upload|download)"
# efeito seja qual for o objecto. `corre` intransitivo («corre bem?», «corre na
# porta 80?») e `push`/`deploy` como substantivo ficam de fora
_EFEITO = re.compile(_verbo(
    r"commit(?:a|e)?|instal(?:a|e)|desinstal(?:a|e)|install|uninstall|reinici(?:a|e)|restart"
    r"|renomei(?:a|e)|rename|descarreg(?:a|ue)|download|compil(?:a|e)|clon(?:a|e)"
    r"|(?:push|deploy)(?=\s+(?:the|it|this|all|my|to)\b)"
    r"|(?:corr(?:e|a)|execut(?:a|e)|lan[çc]a|lance|run)"
    r"(?!\s+(?:me\s+)?(?:bem|mal|tudo|como|risco|perigo|through|by|na|no|nos|nas|num|numa|em|on|in|at)\b)"
    r"|fa(?:z|ça)" + _GIT,
    r"commitar|instalar|desinstalar|reiniciar|renomear|descarregar|compilar|clonar|correr|executar"
    r"|lan[çc]ar|fazer" + _GIT) + r"\b", re.I)
# verbos que também se aplicam a texto («remove os adjectivos»): só com objecto
# operacional na mesma frase
_EFEITO_COM_OBJECTO = re.compile(_verbo(
    r"apag(?:a|ue)|remov(?:e|a)|elimin(?:a|e)|mov(?:e|a)|copi(?:a|e)|cri(?:a|e)|delete|copy|create",
    r"apagar|remover|eliminar|mover|copiar|criar") + r"\b(?P<obj>(?:[^.;!?\n]|\.(?=[\w/])){0,80})", re.I)
_OBJECTO_OPERACIONAL = re.compile(
    r"\b(?:ficheiros?|arquivos?|pastas?|diret[óo]rios?|direct[óo]rios?|directorias?|diretorias?"
    r"|branch(?:es)?|ramos?|reposit[óo]rios?|repos?|venv|ambiente\s+virtual|containers?|contentores?"
    r"|volumes?|symlinks?|tags?|cache|logs?|processos?|pacotes?|packages?|backups?|files?|folders?"
    r"|director(?:y|ies)|repositor(?:y|ies))\b", re.I)
# «Traduz: apaga o ficheiro», «Guarda isto na memória: corre sempre…»: depois
# dos dois pontos vêm dados, não ordens
_DADOS_A_SEGUIR = re.compile(
    r"\b(?:traduz\w*|translat\w*|resum\w*|summari[sz]\w*|reescrev\w*|rewrit\w*|rev[êe]|revis\w*"
    r"|guard\w*|lembr\w*|memoriz\w*|remember|explic\w*|explain\w*|analis\w*|analy[sz]\w*|comenta\w*)\b", re.I)
_EXECUTAR = re.compile(r"\b(?:corr|execut|lan[çc]|run)", re.I)
_GENERICO = frozenset("o a os as um uma the an this comando command programa program script ferramenta tool me"
                      .split())


def _programas_nomeados(pedido: str) -> set:
    """O programa que o pedido manda correr: 1.ª palavra do objecto do verbo
    («Executa o df -h» → df, «Corre o script ./build.sh» → build.sh). Qualquer
    palavra do pedido servia, e «Run the backup script at midnight» fechava com
    um `at -l` só de leitura (verifier 2026-10-06)."""
    nomes = set()
    for m in _EFEITO.finditer(pedido):
        if not _EXECUTAR.search(m.group(0)):
            continue
        objecto = re.match(r"(?:[^.;!?\n]|\.(?=[\w/])){0,80}", pedido[m.end():]).group(0)
        palavra = next((w for w in re.findall(r"[\w.+/-]+", objecto.lower()) if w not in _GENERICO), "")
        if palavra:
            nomes.add(palavra.rsplit("/", 1)[-1])
    return nomes


def _accao_sem_execucao(task) -> str:
    """O pedido manda FAZER algo e nenhum passo com efeito chegou a correr.

    Passo que correu: risco acima de READ_ONLY (um `run` de `cat notas.txt` não
    apaga nada) e terminou ok ou com exit code (pytest vermelho correu). Pedido
    para correr um programa nomeado («executa o df -h»): o `run` desse programa
    conta mesmo sendo só leitura. A resposta do modelo nunca é prova de que a
    acção aconteceu."""
    from .contracts import RiskLevel
    pedido = getattr(task, "request", "") or ""
    antes, dois_pontos, _ = pedido.partition(":")
    if dois_pontos and _DADOS_A_SEGUIR.search(antes):
        pedido = antes
    pede = _EFEITO.search(pedido) or next(
        (m for m in _EFEITO_COM_OBJECTO.finditer(pedido)
         if _OBJECTO_OPERACIONAL.search(m.group("obj")) or _MENCAO_DE_FICHEIRO.search(m.group("obj"))),
        None)
    if not pede:
        return ""
    nomeados = _programas_nomeados(pedido)
    for s in getattr(task, "steps", None) or []:
        if not (s.ok is True or s.exit_code is not None):
            continue
        if s.risk not in (None, RiskLevel.READ_ONLY):
            return ""
        if s.tool == "run" and nomeados & {seg.split()[0].rsplit("/", 1)[-1].lower()
                                           for seg in re.split(r"&&|\|\||[;|]", str(s.args.get("command") or ""))
                                           if seg.split()}:
            return ""
    return (f"pedido de acção («{pede.group(0).strip(' .,;:')[:60]}») sem nenhum passo "
            "executado; a resposta do modelo não prova que aconteceu")


# O rc=1 de um predicado (`tools._resposta_negativa`) é a resposta «não» do
# mundo e só conclui com a resposta final a reportá-lo (opevo 2026-10-06): sem
# isto «Verifica se a.txt contém banana» com o `grep` vazio e «Sim, contém»
# acabava COMPLETED. Na dúvida não reporta: errar para aí é o INCOMPLETE da base
# 13b9699, onde o rc=1 era sempre falha.
_PREDICADO_NEGATIVO = re.compile(r"\[exit 1: (os ficheiros diferem|sem correspondências|condição falsa)\]\s*$")
_RESPOSTA_SIM = re.compile(
    r"^\W*(?:sim|yes|yep|yeah|confirmad[oa]|confirmo|corre(?:c)?t[oa]|certo|exa(?:c)?t[oa]|verdade|true|indeed)\b",
    re.I)
_REPORTA_AUSENCIA = re.compile(
    r"\b(?:n[ãa]o|nenhum\w*|nada|nunca|not|none|nothing|never|\w+n't|falso|false|zero"
    r"|no\s+(?:match\w*|occurrences?|results?|lines?|such|instances?|mentions?)"
    r"|sem\s+(?:correspond\w*|ocorr\w*|resultad\w*|men[çc]\w*)"
    r"|0\s+(?:ocorr\w*|correspond\w*|resultad\w*|linhas?|match\w*))(?!\w)", re.I)
_DIFERENCA = r"(?:diferem|diferen[çc]as?|diferentes?|differ\w*|distint\w*)"
_REPORTA_DIFERENCA = re.compile(rf"\b{_DIFERENCA}\b", re.I)
_NEGA_DIFERENCA = re.compile(
    rf"\b(?:n[ãa]o|sem|nenhuma?|no|not|zero)\s+(?:[^\s.,;:!?]+\s+){{0,2}}?{_DIFERENCA}\b", re.I)


def _negativo_por_reportar(task) -> str:
    """Predicado que respondeu «não» (rc=1 aceite como resposta, sem escrita
    depois que o torne instrumento) e resposta final que não o diz."""
    from .contracts import RiskLevel
    steps = list(getattr(task, "steps", None) or [])
    resposta = (getattr(task, "result", "") or "")[:4000]
    for i, s in enumerate(steps):
        m = s.tool == "run" and s.ok is True and s.exit_code == 1 and _PREDICADO_NEGATIVO.search(s.output or "")
        if not m:
            continue
        if any(d.ok is True and d.risk not in (None, RiskLevel.READ_ONLY) for d in steps[i + 1:]):
            continue
        if m.group(1) == "os ficheiros diferem":
            reporta = lambda t: _REPORTA_DIFERENCA.search(t) and not _NEGA_DIFERENCA.search(t)
        else:
            reporta = _REPORTA_AUSENCIA.search
        # «Sim, a.txt contém banana.» desmente; «Sim, verifiquei: não contém» não:
        # o «sim» só fica desmentido pela própria frase
        primeira = re.split(r"[.!?](?:\s|$)|\n", resposta.strip(), maxsplit=1)[0]
        if not reporta(resposta) or (_RESPOSTA_SIM.search(resposta) and not reporta(primeira)):
            comando = str((s.args or {}).get("command", ""))[:60]
            return (f"`{comando}` respondeu «{m.group(1)}» (exit 1) e a resposta "
                    "não o reporta")
    return ""


# O espelho: rc=0 de um predicado em comando simples é a resposta «sim» do
# mundo (grep encontrou, test verdadeiro, diff sem diferenças). Não prova a
# resposta (não há critério que a compare), mas uma resposta que a DESMENTE
# não conclui: «Verifica se a.txt contém maçã» com o grep a encontrar e «Não,
# não contém» acabava COMPLETED. Só a contradição explícita bloqueia.
_NEGA_DE_ENTRADA = re.compile(r"^\W*(?:n[ãa]o|no|nope|nenhum\w*|nada|nunca|never|none)\b", re.I)


def _positivo_desmentido(task) -> str:
    from .contracts import RiskLevel
    from .tools import _resposta_negativa
    steps = list(getattr(task, "steps", None) or [])
    resposta = (getattr(task, "result", "") or "")[:4000]
    primeira = re.split(r"[.!?](?:\s|$)|\n", resposta.strip(), maxsplit=1)[0]
    for i, s in enumerate(steps):
        comando = str((s.args or {}).get("command", ""))
        if not (s.tool == "run" and s.ok is True and s.exit_code == 0):
            continue
        tipo = _resposta_negativa(comando)
        if not tipo or any(d.ok is True and d.risk not in (None, RiskLevel.READ_ONLY)
                           for d in steps[i + 1:]):
            continue
        if tipo == "os ficheiros diferem":
            desmente = _REPORTA_DIFERENCA.search(resposta) and not _NEGA_DIFERENCA.search(resposta)
        else:
            desmente = _NEGA_DE_ENTRADA.search(primeira) and not _RESPOSTA_SIM.search(primeira)
        if desmente:
            return f"`{comando[:60]}` respondeu «sim» (exit 0) e a resposta desmente-o"
    return ""


def reasoning_sort_proof(task, criterio: str) -> Optional[dict]:
    """M36.2d: liga um critério de sucesso em LINGUAGEM NATURAL que afirma
    ORDENAÇÃO a uma obrigação de conteúdo DECLARADA e já VERIFICADA cuja prova
    determinística (M36.2c, `conteúdo de X satisfaz [sorted:<dir>-<kind>]`) a
    IMPLICA. Devolve o descritor da prova, ou None quando não há implicação
    segura.

    Isto NÃO cria prova nem verificador novo: reconhece que uma prova EXISTENTE
    satisfaz textualmente a afirmação, e é o único ganho — passar a RECONHECER a
    prova, sem baixar o rigor para a aceitar (a regra fundamental da missão).
    O modelo nunca ganha autoridade de conclusão: a obrigação candidata é a que
    `executive.requirement_criterion` deriva DETERMINISTICAMENTE do PEDIDO, não
    do plano; o critério em linguagem natural só pode ser SATISFEITO por ela,
    nunca fabricá-la.

    Conservador por omissão — devolve None (o critério não fecha nada, a folha
    fica aberta e bloqueia) sempre que:
      * o texto não afirma ordenação (`sort_claim` None);
      * afirma mais do que ordenação 1:1 (`extra`: dedup/filtro/negação);
      * fixa as duas direcções ou os dois tipos (`both`: contradição);
      * a direcção ou o tipo que FIXA conflitua com a prova;
      * nomeia um ficheiro que não é o alvo da prova (proveniência);
      * há zero, ou mais do que uma, prova candidata (ambiguidade de origem).
    Só devolve prova quando existe EXACTAMENTE UMA obrigação verificada que a
    implica — um `sorted:` provado implica a afirmação sem direcção/tipo fixos,
    mas nunca uma afirmação que fixe direcção/tipo contrários."""
    from . import executive
    # M36.2e (DoS): `criterio` é texto de plano autorado pelo modelo, sem tecto
    # de comprimento no caminho até aqui. `named_files`/`_FICHEIRO_NOMEADO` têm
    # uma classe `[\w.\-/]*\.` com backtracking O(n²) (medido: `"a."*15000` →
    # 7.4s). Um critério de sucesso legítimo é uma frase; qualquer menção real
    # de ficheiro aparece muito antes de 2 KB. Truncar aqui limita o custo de
    # TODAS as regex a jusante sem alterar semântica.
    criterio = (criterio or "")[:2048]
    claim = executive.sort_claim(criterio)
    if claim is None or claim["both"] or claim["extra"]:
        return None
    st = state_if_any(task)
    if not st or not st.get("results"):
        return None
    nomeados = set(executive.named_files(criterio or ""))
    # M36.2e (proveniência): se o critério menciona QUALQUER token de ficheiro
    # ou caminho — mesmo um que `named_files` não reconheça como entregável
    # (extensão desconhecida, caminho absoluto, `/etc/passwd`) — NÃO degrada
    # para "critério genérico". Degradar deixava a prova de OUTRO ficheiro
    # satisfazer uma afirmação sobre este: confusão de identidade (§8/§9). Só
    # um critério sem menção nenhuma de ficheiro segue o caminho genérico.
    menciona_ficheiro = bool(_MENCAO_DE_FICHEIRO.search(criterio or ""))
    candidatos: dict[str, dict] = {}
    for r in st["results"].values():
        m = _CONTEUDO_DECLARADO.match(str(r.get("criterion", "")))
        if not m or r.get("status") != "VERIFIED" or is_stale(r, task=task)[0]:
            continue
        regra = m.group(2)
        if not regra.startswith("sorted:") or regra.count("-") != 1:
            continue
        alvo = m.group(1)
        direc, _, kind = regra[len("sorted:"):].partition("-")
        if direc not in ("asc", "desc") or kind not in ("lex", "num"):
            continue
        if (claim["kind"] and claim["kind"] != kind) \
                or (claim["dir"] and claim["dir"] != direc):
            continue
        if (nomeados or menciona_ficheiro) and alvo not in nomeados:
            continue
        origem = f"check:conteudo:{alvo}#sorted:{direc}-{kind}"
        candidatos[origem] = {"target": alvo, "mode": f"{direc}-{kind}",
                              "origin": origem, "criterion": r.get("criterion")}
    return next(iter(candidatos.values())) if len(candidatos) == 1 else None


# Pedido cujo produto é o RELATO do que se observou («mostra a versão do
# kernel»): só verbos de comunicar. Fora: «lista» (a listagem é a própria
# observação), predicados («verifica/confirma/check se os testes passam»: o
# rc responde) e pesquisas («encontra e apaga velho.tmp» é uma acção).
_RELATO_PEDIDO = re.compile(r"^(?:mostra|diz|indica|show|tell)\b", re.I)


def gate_completion(task) -> Optional[dict]:
    """M35: o que a verificação sustenta sobre os critérios RELEVANTES para
    decidir o estado terminal. Não é um segundo gate nem uma segunda
    taxonomia: são os MESMOS resultados por critério, a MESMA agregação, sobre
    um subconjunto declarado.

    Relevante é:

      1. todo o critério DECLARADO pelo pedido (entregáveis nomeados,
         polaridade negativa declarada, estado do mundo pedido). Estes contam
         sempre, inclusive quando ficam INSUFFICIENT — é o caso
         "declared + unprovable" e a resposta honesta é não concluir.
      2. qualquer critério, mesmo atribuído pelo domínio, cuja verificação o
         REFUTOU (FAILED) ou encontrou evidência contraditória (CONFLICTING).
         Uma refutação nunca se ignora por o critério não ter sido pedido.

    O que fica de fora é só isto: um critério que o SISTEMA inventou e sobre o
    qual não conseguiu reunir evidência nenhuma. Bloquear a conclusão com base
    nele seria inventar um motivo de fracasso — o espelho exacto do defeito que
    M35 encontrou, e igualmente desonesto.

    M35.2 acrescenta a terceira fonte de bloqueio, que não vem dos resultados
    mas da AUSÊNCIA deles: um requisito que o pedido declara e que nenhum
    critério consegue provar. Um critério INSUFFICIENT já bloqueava; um
    requisito que nunca chegou a ser critério era, até aqui, indistinguível de
    um requisito inexistente. É a mesma honestidade aplicada um nível acima.

    M36.1 acrescenta a quarta fonte, pela mesma razão e com o mesmo método: um
    CONFLITO por resolver (equipa ou claim da resposta final). A regra já
    existia em `executive.sync_completion_from_task`, aplicada ao
    `completion_state` DEPOIS de o estado terminal estar escrito — ver
    `_conflito_por_resolver`. Aqui não há autoridade nova: há a mesma regra,
    lida a tempo.

    E a quinta, pela mesma razão outra vez: um critério DECLARADO sobre o qual
    não existe resultado de verificação nenhum. Não entrava na agregação por
    não existir, e "não existe" lia-se como "não se opõe".

    O resultado transporta ainda `completion_gaps` (M36.1): as obrigações sem
    prova, classificadas em UNPROVEN e UNPROVABLE. É informação, não decisão —
    a ordem de bloqueio é a de sempre. Mas a quinta fonte LÊ-SE dela (B2), e
    daí decorre o invariante que faltava: se há gap, o gate nunca devolve
    `None`. UNPROVABLE vem de um requisito por cobrir, que bloqueia; UNPROVEN
    ou não tem resultado, e bloqueia aqui, ou tem um resultado não-VERIFIED,
    e então a agregação existe e já não é COMPLETE."""
    # Directiva pura de memória (runtime._memoriza): o texto a guardar é dado,
    # não obrigação. Os critérios derivados dele («entregável config.json
    # existe», «estado real observado», DATA) deixavam INCOMPLETE uma gravação
    # relida; a única prova que se aplica é o registo da releitura. A pureza
    # vem marcada pelo runtime (`pura`): a autoridade não importa
    # memory_governance (L1/L2).
    directiva = (task.context or {}).get("memory_directive") if isinstance(
        getattr(task, "context", None), dict) else None
    if isinstance(directiva, dict) and directiva.get("pura") and not task.steps and not task.plan:
        if directiva.get("ok"):
            return {"completion_state": "COMPLETE", "verified": 1, "total": 1,
                    "reason": "memória gravada e confirmada por releitura"}
        return _bloqueio("UNCERTAIN", [str(directiva.get("reason") or "memória por confirmar")])
    invalidate_changed_content(task, gather_evidence(task))
    validation = getattr(task, "validation", None)
    if isinstance(validation, dict) and "checks" in validation:
        checks = validation["checks"]
        if not isinstance(checks, list) or not all(isinstance(c, dict) for c in checks):
            return _bloqueio("UNCERTAIN", ["validação actual com estrutura de evidência inválida"])
    gaps = completion_gaps(task)
    por_cobrir = uncovered_requirements(task)
    conflito = _conflito_por_resolver(task)
    st = state_if_any(task)
    # M36.1 (B2): o bloqueio por critério declarado sem prova LÊ-SE DOS GAPS,
    # e não de uma segunda travessia de `declared_criteria` com condição
    # própria. Eram dois leitores do mesmo facto a discordar:
    # `completion_gaps()` reportava UNPROVEN sempre, o gate só quando a
    # verificação tinha corrido, e no caminho legado o gate devolvia `None`
    # com uma lacuna activa — COMPLETED com o objectivo por provar, que é
    # exactamente o falso sucesso que M36.1 existe para impedir. Uma fonte,
    # uma condição: se há gap, há bloqueio. A correspondência é pela string
    # COMPLETA do critério (B2-a): comparar prefixos de 160 fazia dois
    # critérios longos com o mesmo início contarem como um, e o resultado do
    # primeiro dava por satisfeito o segundo. É a mesma identidade que
    # `completion_gaps()` usa para casar resultado com critério.
    com_resultado = {str(r.get("criterion"))
                     for r in ((st or {}).get("results") or {}).values()}
    sem_resultado = [g["criterion"] for g in gaps
                     if g["gap_class"] == "UNPROVEN"
                     and g["criterion"] not in com_resultado]
    if not st or not st["results"]:
        # Sem verificação nenhuma E sem lacuna nenhuma, `None` significa "nada
        # a opor" e o runtime conclui. Com requisitos por cobrir, um critério
        # declarado por provar ou um conflito aberto há muito a opor, e o
        # silêncio seria o falso sucesso de novo.
        ag = None
    else:
        declarados = required_criteria(task)
        # H1/P3: um critério de DOMÍNIO (a tabela do executive, não o texto
        # livre do planeador) que ficou PARTIAL tem evidência a favor e
        # insuficiente — não é o "sem evidência nenhuma" que M35 deixa de fora.
        # Ignorá-lo dava COMPLETED a uma análise OSINT só meio provada (B2).
        # Entra como PARTIAL, logo nunca COMPLETE e nunca FAILED. INSUFFICIENT
        # de domínio continua fora (M35).
        from .executive import _SUCCESS_CRITERIA_BY_DOMAIN
        de_dominio = {c for cs in _SUCCESS_CRITERIA_BY_DOMAIN.values() for c in cs}
        relevantes = [r for r in st["results"].values()
                      if r.get("criterion") in set(declarados)
                      or r.get("status") in ("FAILED", "CONFLICTING")
                      or (r.get("status") == "PARTIAL"
                          and r.get("criterion") in de_dominio)]
        # M36.1: um critério DECLARADO sem resultado NENHUM não entra em
        # `relevantes` — a agregação só pondera o que existe — e uma task com
        # dois entregáveis declarados, um verificado e o outro nunca
        # verificado, agregava 1/1 e saía COMPLETE com uma lacuna UNPROVEN
        # registada ao lado. COMPLETED é prova TOTAL: ausência de resultado é
        # ausência de prova.
        ag = _agregar_completion(relevantes)
    # As fontes de bloqueio que não vêm da agregação, por ordem de
    # severidade (a de assess_uncertainty(): um conflito aberto pesa mais do
    # que uma lacuna). Todas só TIRAM: nenhuma promove estado nenhum, e FAILED
    # e CONFLICTING ficam como estão — uma refutação é informação mais forte do
    # que uma lacuna, e trocá-la por "não sei" perdia a razão real.
    bloqueios = []
    if conflito:
        bloqueios.append(("CONFLICTING", conflito))
    if por_cobrir:
        bloqueios.append(("UNCERTAIN", _razao_por_cobrir(por_cobrir)))
    if sem_resultado:
        bloqueios.append(("UNCERTAIN", _razao_sem_resultado(sem_resultado)))
    # C4b: falha de execução não recuperada nem compensada por prova de
    # conteúdo do estado final. UNCERTAIN, nunca FAILED: nada foi refutado.
    if _falha_de_execucao_por_recuperar(task) and not _compensada_por_conteudo(task, st):
        bloqueios.append(("UNCERTAIN", "falha de execução não recuperada e sem prova "
                                       "de conteúdo que a compense"))
    # B1: folhas da hierarquia por concluir e entregável derivado provado só
    # por existência. UNCERTAIN, nunca FAILED: nada foi refutado.
    abertas = _folhas_por_concluir(task)
    if abertas:
        bloqueios.append(("UNCERTAIN", abertas))
    # L5: subtarefa obrigatória sem COMPLETED verificado. O acordo entre
    # subtarefas não substitui a evidência de cada uma
    from . import delegation as _dlg
    lacuna = _dlg.completion_gap(task)
    if lacuna:
        bloqueios.append(("UNCERTAIN", lacuna))
    derivado = _derivado_sem_prova(task)
    if derivado:
        bloqueios.append(("UNCERTAIN", derivado))
    # acção pedida e nada executado. Com os requisitos declarados provados no
    # estado final («instala requests» já instalado) não há o que opor
    sem_execucao = _accao_sem_execucao(task)
    if sem_execucao and not (ag and ag["completion_state"] == "COMPLETE"):
        bloqueios.append(("UNCERTAIN", sem_execucao))
    negativo = _negativo_por_reportar(task) or _positivo_desmentido(task)
    if negativo:
        bloqueios.append(("UNCERTAIN", negativo))
    # Opevo ops_log: a verificação correu, nenhum critério entrou na amostra
    # (só critérios de domínio INSUFFICIENT, fora por M35), nenhum ficou
    # VERIFIED, e o pedido nomeia ficheiros: o resultado é verificável contra o
    # workspace. `None` lia "nada a opor" como conclusão: passos sem erro e zero
    # prova davam COMPLETED, com a resposta certa ou errada. M35 mantém-se
    # quando existe prova (o critério inventado e sem evidência não decide ao
    # lado de outro VERIFIED) e no pedido sem fonte nomeada («explica o
    # pytest»), que não tem contra que ser provado.
    # Pontos 2/3 (2026-10-11): o mesmo FICHEIRO A FICHEIRO, com ou sem
    # verificação: «compara a.txt e b.txt», «explica o calc.py» (zero
    # critérios, gate None, COMPLETED com a resposta errada), um VERIFIED fora
    # do objectivo (pytest de um teste alheio a «o calc.py soma bem?») ou uma
    # prova de OUTRA parte do pedido («cria x.txt e diz-me se a.txt e b.txt
    # são iguais») não cobrem os ficheiros nomeados. As perguntas verificáveis
    # (linhas, igualdade, pesquisa, existência) têm prova pela obrigação
    # `file_qa`; só o que fica sem verificador cai aqui.
    from .validation import _COBERTURA_DO_PEDIDO, unproven_named_inputs
    checks = (getattr(task, "validation", None) or {}).get("checks") or []
    descobertos = unproven_named_inputs(task, checks)
    if descobertos is None:
        # sem snapshot dos nomeados (task anterior a B1, ou construída à mão):
        # a regra de 961ff91, sem exigir verificação corrida
        from .executive import named_files
        descobertos = [] if ag is not None or any(
            c.get("ok") is True and str(c.get("check", "")).startswith(_COBERTURA_DO_PEDIDO)
            for c in checks) else named_files(getattr(task, "request", "") or "")
    if descobertos:
        bloqueios.append(("UNCERTAIN", f"nenhuma prova positiva ligada ao pedido sobre "
                                       f"{', '.join(descobertos[:4])}: execução sem erro não prova "
                                       f"a conclusão"))
    # O mesmo para a PERGUNTA ou o pedido de RELATO sem ficheiro nomeado
    # respondidos com passos («qual é a versão do kernel?» → «5.4.0», «mostra a
    # versão do kernel», «quanta RAM está livre?» → «12 GB»: zero critérios,
    # gate None, COMPLETED com a resposta errada). Decide a resposta um
    # critério DA RESPOSTA com resultado (o DATA das obrigações `dados:` de
    # file_qa/disk_qa/ports_qa, o claim da resposta, o estado do mundo, a
    # polaridade negativa), que entra na agregação. Com ou sem verificação,
    # «passos sem falha» ou a prova de OUTRA parte do pedido não: «notas.txt
    # existe» em «diz-me a versão do kernel e cria notas.txt», o `credenciais:`
    # de uma auditoria pedida ao lado. Sem passos (conversa) não há observação
    # a provar e fica como estava.
    # Com requisitos declarados, a pergunta precisa do «?»: «podes criar
    # notas.txt com olá?» e «Quando puderes, cria notas.txt» são acções.
    from .executive import _POR_FAVOR, _QUESTION_WORD, requirement_criterion
    pedido = _POR_FAVOR.sub("", (getattr(task, "request", "") or "").strip(), count=1)
    requisitos = _requisitos_declarados(task)
    da_resposta = set(required_criteria(task)) - {
        requirement_criterion(r) for r in requisitos if isinstance(r, dict)}
    pergunta = ((_QUESTION_WORD.match(pedido) and ("?" in pedido or not requisitos))
                or (pedido.endswith("?") and not requisitos))
    if (task.steps and (pergunta or _RELATO_PEDIDO.match(pedido))
            and not any(r.get("criterion") in da_resposta
                        for r in ((st or {}).get("results") or {}).values())):
        bloqueios.append(("UNCERTAIN", "pergunta respondida só com execução: nenhum verificador "
                                       "prova a resposta"))
    # Fase 2F (2026-10-13): «qual é a versão do kernel linux?» sem passos. A
    # versão é estado de uma máquina ou um facto publicado que muda, e sem
    # observação nenhum verificador prova a resposta: um valor de memória
    # concluía. Com obrigação de `kernel_qa` o veredicto dela fica (só se
    # rebaixa um COMPLETE: um FAILED continua FAILED).
    from .kernel_qa import kernel_version_question
    if not task.steps and (pergunta or not requisitos) and kernel_version_question(pedido):
        bloqueios.append(("UNCERTAIN", "versão do kernel sem verificador (desta máquina ou a publicada?): "
                                       "um valor sem observação não prova a resposta"))
    if ag is None:
        if not bloqueios:
            return None
        ag = _bloqueio(bloqueios[0][0], [r for _, r in bloqueios])
    else:
        for estado, razao in bloqueios:
            if ag["completion_state"] == "COMPLETE":
                ag["completion_state"] = estado
            ag["reason"] = f"{ag['reason']}; {razao}"[:240]
    if por_cobrir:
        ag["uncovered_requirements"] = [
            {"kind": r.get("kind", ""), "target": r.get("target", ""),
             "text": str(r.get("text", ""))[:160]} for r in por_cobrir]
    if gaps:
        ag["completion_gaps"] = gaps
    return ag


def verification_outcome(task) -> Optional[str]:
    """M16: a verificação traduzida para o vocabulário de `classify_outcome()`.

    Devolve None quando não há verificação, ou quando ela está completa e
    limpa — nesse caso a classificação segue o caminho de sempre. Traduz para
    termos que JÁ existem (`conflicting_evidence`, `validation_failure`,
    `insufficient_evidence`) em vez de criar classes novas, e é por isso que
    M19 e M28 reagem a falhas de verificação sem qualquer código novo: a
    classe cai no `localise_failure()` existente, que as resolve ao nível do
    NÓ. O objectivo inteiro nunca é reiniciado por isto."""
    st = state_if_any(task)
    if not st:
        return None
    resultados = list(st["results"].values())
    if not resultados:
        return None
    if any(r["status"] == "CONFLICTING" for r in resultados):
        return "conflicting_evidence"
    if any(r["status"] == "FAILED" for r in resultados):
        return "validation_failure"
    # Deliberadamente NÃO devolve `insufficient_evidence` para os estados
    # INSUFFICIENT/UNAVAILABLE/STALE. Um verificador em falta NÃO é prova de
    # que a operação falhou, e tratá-lo como falha marcaria FAILED tasks que
    # correram bem e dispararia reparações a repetir trabalho correcto — o
    # erro simétrico do falso sucesso, e igualmente falso. Um critério por
    # provar já é visível onde deve estar: completion_state UNCERTAIN e
    # `unverified_criteria` no quality gate.
    return None


def criteria_summary(task) -> dict:
    """M10: os `success_criteria` com o estado com que foram verificados.

    Um critério nunca verificado aparece como INSUFFICIENT, e não desaparece
    do resumo — é precisamente o que se quer ver."""
    st = state_if_any(task)
    criterios = list((task.context.get("executive") or {}).get("success_criteria", [])) \
        if isinstance(getattr(task, "context", None), dict) else []
    if not st:
        return {"criteria_verified": [], "unverified_criteria": criterios,
                "verification_ran": False}
    por_criterio, nao_verificados = [], []
    for c in criterios:
        try:
            chave = criterion_key(sanitise_criterion(c))
        except VerificationError:
            nao_verificados.append(c)
            continue
        r = st["results"].get(chave)
        estado = r["status"] if r else "INSUFFICIENT"
        por_criterio.append({"criterion": c, "status": estado,
                             "level": r["level"] if r else "EXECUTED",
                             "independent": bool(r and r["independent"])})
        if estado != "VERIFIED":
            nao_verificados.append(c)
    return {"criteria_verified": por_criterio, "unverified_criteria": nao_verificados,
            "verification_ran": True,
            "verification_independent": any(p["independent"] for p in por_criterio)}


def node_is_verified(task, node: dict, evidence: list, *,
                     now: Optional[float] = None) -> dict:
    """M28: um nó da hierarquia só fecha com os SEUS critérios verificados.

    FILHOS COMPLETOS != PAI COMPLETO continua a valer; isto acrescenta a outra
    metade: o critério próprio do pai passa a ser verificado contra evidência,
    em vez de avaliado por heurística."""
    criterios = [c for c in (node.get("success_criteria") or []) if str(c).strip()]
    if not criterios:
        return {"verified": False, "status": "INSUFFICIENT",
                "reason": "nó sem critério declarado"}
    r = verify_goal(task, criterios, evidence, now=now)
    return {"verified": r["status"] == "VERIFIED", "status": r["status"],
            "reason": r["reason"], "level": r.get("level", "EXECUTED"),
            "independent": r["independent"], "unverified": r["unverified"]}


def outcome_fields(task) -> dict:
    """Campos para `outcome_learning.build_outcome_record()` (M20).

    Permite aprender QUE estratégias de verificação melhoram correcção — sem
    criar um segundo mecanismo de aprendizagem."""
    st = state_if_any(task)
    if not st:
        return {"verification_used": False}
    resultados = list(st["results"].values())
    if not resultados:
        return {"verification_used": False}
    niveis = [r["level"] for r in resultados]
    # M30.1 — um critério SEM caminho de prova conhecido (`direct_evidence()`
    # vazio) não é "evidência que faltou recolher": está fora do que a
    # verificação sabe dizer. Separar as duas coisas é o que permite a M30
    # medir cobertura sem tratar uma limitação do mapa como uma falha da
    # task. A distinção usa o MESMO mapa de M29, não um segundo critério.
    improvaveis = [r for r in resultados if not direct_evidence(r["criterion"])]
    return {
        "verification_used": True,
        "verification_criteria": len(resultados),
        "verification_unprovable": len(improvaveis),
        "verification_provable": len(resultados) - len(improvaveis),
        "verification_verified": sum(1 for r in resultados if r["status"] == "VERIFIED"),
        "verification_failed": sum(1 for r in resultados if r["status"] == "FAILED"),
        "verification_conflicting": sum(1 for r in resultados if r["status"] == "CONFLICTING"),
        "verification_insufficient": sum(1 for r in resultados
                                         if r["status"] in ("INSUFFICIENT", "UNAVAILABLE")),
        "verification_partial": sum(1 for r in resultados if r["status"] == "PARTIAL"),
        # dos que TINHAM caminho de prova, quantos ficaram por provar: é este
        # que significa "não se foi buscar a evidência", e é o que bloqueia
        # aprendizagem em M30.
        #
        # M31 — PARTIAL conta aqui, e é um bug apanhado em runtime real, não
        # uma hipótese. PARTIAL significa "há evidência positiva mas não
        # chega à profundidade exigida" (sem caminho independente, ou abaixo
        # do nível mínimo): é um critério com caminho de prova que ficou SEM
        # veredicto. Não estando em nenhum contador, um procedimento que
        # fizesse a verificação ficar sistematicamente aquém produzia
        # registos onde `unproven` era 0 — ou seja, o sistema declarava
        # "nada ficou por provar" exactamente quando tinha ficado. A
        # elegibilidade já os recusava (por `verificados + falhados <
        # provaveis`), mas a MEDIDA mentia, e é a medida que M30.1 e M31 lêem
        # para decidir reversões.
        "verification_unproven": sum(1 for r in resultados
                                     if r["status"] in ("INSUFFICIENT", "UNAVAILABLE",
                                                        "PARTIAL")
                                     and direct_evidence(r["criterion"])),
        "verification_independent": sum(1 for r in resultados if r["independent"]),
        "verification_min_level": min(niveis, key=lambda l: _LEVEL_RANK[l]),
        "verification_max_level": max(niveis, key=lambda l: _LEVEL_RANK[l]),
        "verification_methods": sorted({e["method"] for r in resultados
                                        for e in r.get("evidence", [])}),
    }


def supports_learning(task) -> tuple[bool, str]:
    """M14/M15: só desfechos APOIADOS POR VERIFICAÇÃO reforçam conhecimento
    durável.

    Uma skill não é reforçada porque um modelo achou que o resultado parecia
    correcto. Sem verificação, o comportamento é o de sempre (M20 continua a
    decidir pelo seu `trust`); com verificação a falhar ou em conflito, o
    reforço é recusado."""
    st = state_if_any(task)
    if not st:
        return True, "sem verificação: decisão fica com o critério de sempre (M20)"
    resultados = list(st["results"].values())
    if any(r["status"] in ("FAILED", "CONFLICTING") for r in resultados):
        return False, "verificação falhada ou em conflito não reforça conhecimento"
    if any(r["status"] == "STALE" for r in resultados):
        return False, "verificação obsoleta não reforça conhecimento"
    if not any(r["status"] == "VERIFIED" for r in resultados):
        return False, "nenhum critério verificado"
    return True, "critérios verificados"


def explain(task, criterion: str) -> dict:
    """Porque é que a LUNA considera isto verificado (ou não). Estruturado, a
    partir da evidência real — nunca prosa gerada por um modelo."""
    st = state_if_any(task)
    r = (st.get("results") or {}).get(criterion_key(criterion)) if st else None
    if r is None:
        return {"criterion": criterion, "known": False,
                "expected": expected_evidence(criterion)}
    obsoleto, porque = is_stale(r, task=task)
    return {
        "criterion": r["criterion"], "known": True, "status": r["status"],
        "level": r["level"], "independent": r["independent"],
        "independent_paths": r["independent_paths"], "reason": r["reason"],
        "stale": obsoleto, "stale_reason": porque,
        "expected": expected_evidence(r["criterion"]),
        "evidence": [{"method": e["method"], "origin": e["origin"],
                      "independence": e["independence"], "ok": e["ok"],
                      "verifier": e["verifier"], "detail": e["detail"][:120]}
                     for e in r["evidence"]],
        "conflicts": list(r["conflicts"]),
        "plan_version": r["plan_version"],
    }


def gather_world_evidence(task, *, world, now: Optional[float] = None) -> list[dict]:
    """M34.1: observação do ESTADO REAL das entidades que a task declarou
    tocar, como evidência de verificação.

    Porque é que isto não existia: `evidence_from_world()` estava escrito,
    testado e documentado, e `gather_evidence()` recebia `world` só para lhe
    fazer `del`. Consequência medida — um critério do tipo "o serviço fica
    activo" mapeia para evidência `world:` (ver `_CRITERION_HINTS`) e NENHUM
    produtor a gerava: o critério ficava INSUFFICIENT para sempre, e a
    escalada que `should_escalate()` pede (`next="WORLD_STATE"`) não tinha
    para onde ir.

    As expectativas vêm das dependências REQUIRES_STATE que o próprio plano
    declarou (`detail` é o valor esperado), nunca de adivinhação. Sem valor
    esperado declarado, a evidência sai com `ok=None` — observou-se, não se
    julgou."""
    if world is None:
        return []
    from . import entities as wm
    from . import hierarchy as hier
    # Fase 5I: a verificação read-only «observado == reportado» de um pedido
    # de estado de serviço vem do PEDIDO, não de uma entidade que o plano
    # declarou — por isso é independente de `st` (o histórico de ops_service
    # não declarava entidade nenhuma e a evidência saía vazia).
    extra = service_state_evidence(task, world=world, now=now)
    st = hier.state_if_any(task)
    if not st:
        return extra
    agora = _now(now)
    # duas passagens: uma expectativa DECLARADA ganha sempre a uma entidade
    # apenas referida. Numa só passagem, um nó com `entity_ref` visto antes do
    # nó que declara `REQUIRES_STATE ... RUNNING` apagava a expectativa e a
    # evidência saía sempre `ok=None`.
    esperados: dict = {}
    for no in st.get("nodes", {}).values():
        for d in (no.get("depends_on") or []):
            if d.get("kind") == "REQUIRES_STATE" and d.get("ref") and d.get("detail"):
                esperados.setdefault(d["ref"], d["detail"])
    for no in st.get("nodes", {}).values():
        for d in (no.get("depends_on") or []):
            if d.get("kind") == "REQUIRES_STATE" and d.get("ref"):
                esperados.setdefault(d["ref"], "")
        if no.get("entity_ref"):
            esperados.setdefault(no["entity_ref"], "")
    out = []
    for ref, esperado in esperados.items():
        entidade = wm.find_by_ref_or_name(world, ref)
        if entidade is None:
            out.append(Evidence(method="WORLD_STATE", origin=f"world:{ref}",
                                independence=independence_class("WORLD_STATE",
                                                                origin=f"world:{ref}"),
                                ok=None, detail=f"{ref} não está no modelo do mundo",
                                observed_at=agora, verifier="world_model").to_dict())
            continue
        # mesmo atributo que M28 lê em `_dep_state`: `state`, e `availability`
        # quando a entidade só tem esse. Duas leituras diferentes do mesmo
        # estado davam veredictos diferentes para a mesma entidade.
        attrs = world.current_attributes(entidade["entity_id"])
        atributo = "state" if attrs.get("state") else "availability"
        if not esperado:
            corrente = (attrs.get(atributo) or {}).get("value", "")
            out.append(Evidence(method="WORLD_STATE",
                                origin=f"world:{entidade['entity_id']}",
                                independence=independence_class(
                                    "WORLD_STATE", origin=f"world:{entidade['entity_id']}"),
                                ok=None,
                                detail=f"{ref} {atributo}={corrente or '?'}"
                                       " sem valor esperado declarado",
                                observed_at=agora, verifier="world_model").to_dict())
            continue
        out.append(evidence_from_world(entidade, atributo, esperado,
                                       world=world, now=agora))
    return out + extra


def _reported_answer(task) -> str:
    """O que o agente REPORTOU: a sua resposta final em linguagem natural
    (`task.result`, fixada em `runtime._execute` quando a acção é `done`).
    Nunca o returncode nem o output de um comando (isso seria confiar no
    resultado de execução — um `curl` com rc 0 e o serviço parado é falha);
    só a afirmação que o agente deu como resposta.

    `task.result` é a fonte primária porque na rota OPS não há claim de
    resposta (`register_answer_claim` só cria claim em capabilities factuais
    ou quando há critério de resposta). O claim é o recurso de reserva para
    as rotas onde ele existe."""
    res = getattr(task, "result", None)
    if res:
        return str(res)
    ctx = getattr(task, "context", None)
    if not isinstance(ctx, dict):
        return ""
    try:
        claims = epistemic.state(task)["claims"]
    except Exception:
        return ""
    cid = ctx.get("answer_claim_id")
    if cid and cid in claims:
        return str(claims[cid].get("value") or "")
    pedido = getattr(task, "request", None)
    for c in claims.values():
        if c.get("subject") == pedido:
            return str(c.get("value") or "")
    return ""


def service_state_evidence(task, *, world, now: Optional[float] = None) -> list[dict]:
    """Fase 5I: verificação READ-ONLY «observado == reportado» para um pedido
    de estado de serviço.

    Distinta de `REQUIRES_STATE` (pré-requisito de planeamento): não impõe um
    estado esperado, compara o estado REAL observado (modelo do mundo, via
    doctor) com o que o agente REPORTOU. `True` confirma (activo/activo ou
    inactivo/inactivo), `False` refuta (divergência), `None` não julga (serviço
    não resolúvel, estado desconhecido/obsoleto, ou resposta ambígua).

    A resolução pedido->serviço é determinística e não concede escrita; a
    dimensão observada (saúde do endpoint) é nomeada no detalhe, para não a
    confundir com systemctl nem com disponibilidade de modelo."""
    if world is None:
        return []
    from . import service_state_qa as ssq
    from . import entities as wm
    q = ssq.service_query(getattr(task, "request", "") or "")
    if not q:
        return []
    agora = _now(now)

    def ev(origin, ok, detail):
        return Evidence(method="WORLD_STATE", origin=origin,
                        independence=independence_class("WORLD_STATE", origin=origin),
                        ok=ok, detail=detail, observed_at=agora,
                        verifier="service_state").to_dict()

    canonico = ssq.resolve_service(q["service"])
    if canonico is None:
        return [ev(f"world:service-query:{q['service']}", None,
                   f"serviço '{q['service']}' não resolve para um serviço conhecido do mundo")]
    entidade = wm.find_by_ref_or_name(world, canonico)
    if entidade is None:
        return [ev(f"world:service:{canonico}", None,
                   f"{canonico} não está no modelo do mundo")]
    origem = f"world:{entidade['entity_id']}"
    attrs = world.current_attributes(entidade["entity_id"], now=now)
    atributo = "state" if attrs.get("state") else "availability"
    corrente = attrs.get(atributo)
    if not corrente or corrente.get("temporal") == "UNKNOWN":
        return [ev(origem, None, f"estado de {canonico} desconhecido ou obsoleto")]
    observado = ssq.observed_axis(corrente.get("value"))
    reportado = ssq.reported_state(_reported_answer(task))
    dim = f"saúde do endpoint ({canonico} state={corrente.get('value')})"
    if observado is None:
        return [ev(origem, None, f"estado observado não é claramente activo/inactivo ({dim})")]
    if reportado is None:
        return [ev(origem, None,
                   f"observado {observado} ({dim}); a resposta do agente não afirma activo nem inactivo")]
    ok = observado == reportado
    verbo = "confere" if ok else "DIVERGE"
    return [ev(origem, ok,
               f"observado {observado} ({dim}); reportado {reportado} -> {verbo}")]


def gather_evidence(task, *, world=None, artifact_store=None,
                    now: Optional[float] = None) -> list[dict]:
    """Recolhe a evidência que a task JÁ produziu, na forma de verificação.

    Não corre verificadores novos nem chama modelos: lê `task.validation`
    (agent/validation.py), os artefactos registados e os claims epistémicos.
    É o ponto de partida barato, antes de decidir se vale a pena escalar."""
    agora = _now(now)
    out = []
    validation = getattr(task, "validation", None)
    validation = validation if isinstance(validation, dict) else {}
    checks = validation.get("checks")
    checks = checks if isinstance(checks, list) else []
    for check in checks:
        if not isinstance(check, dict):
            continue
        ev = evidence_from_check(check)
        if _response_bound_origin(ev["origin"]):
            if ev.get("ok") is not False and not _validation_matches_response(task):
                continue
            ev["validation_revision"] = _validation_revision(task)
        if not _behavior_origin(ev) or _current_behavior_evidence(task, ev):
            out.append(ev)
    if artifact_store is not None:
        for aid in (getattr(task, "artifact_ids", None) or []):
            art = artifact_store.get(aid)
            if art is not None:
                out.append(evidence_from_artifact(art, now=agora))
    if isinstance(getattr(task, "context", None), dict):
        # D1/D2: o claim da resposta final leva uma origem PRÓPRIA
        # (`claim:answer:<id>`), para que o critério de resposta se ligue só a
        # ele e não a todo e qualquer claim de origem `claim:` (mundo,
        # failure_intelligence, validação). Mesmo assim continua a casar os
        # critérios que pedem a família `claim:` ampla (RESEARCH: fonte/citação),
        # porque `claim:answer:<id>` também começa por `claim:`.
        answer_id = task.context.get("answer_claim_id")
        claims = epistemic.state(task)["claims"]
        for cid in list(claims):
            # H1/P1: o claim da resposta (subject = pedido) sem apoio decidível
            # não é o `answer_claim_id` e não é evidência: só MODEL_INFERENCE
            # dava ok=False e REFUTAVA os critérios de fonte/proveniência —
            # falta de prova lida como FAILED.
            if cid != answer_id and claims[cid].get("subject") == getattr(task, "request", None):
                continue
            origem = f"claim:answer:{cid}" if cid == answer_id else ""
            ev = evidence_from_claim(task, cid, origin=origem, now=agora)
            if ev is None:
                continue
            origin = str(ev.get("origin", ""))
            if origin.startswith(_REWRAP_VALIDACAO):
                name = origin[len(_REWRAP_VALIDACAO):]
                matches = [c for c in checks if isinstance(c, dict) and c.get("check") == name
                           and (c.get("ok") is True or c.get("ok") is False)]
                if ev.get("ok") is not False:
                    if len(matches) != 1 or matches[0].get("ok") is not True:
                        continue
                    if not _validation_matches_response(task):
                        continue
                    # Re-wrap da observação ACTUAL, não da autoridade/qualidade
                    # antiga do claim (PASS->PASS é idempotente no Epistemic).
                    ev = evidence_from_check(matches[0])
                    ev["origin"] = origin
                    if _behavior_origin(ev) and not _current_behavior_evidence(task, ev):
                        continue
                elif (len(matches) == 1 and matches[0].get("ok") is True
                      and _validation_matches_response(task)):
                    continue  # Mesmo check reavaliado substituiu a refutação.
                ev["validation_revision"] = _validation_revision(task)
            out.append(ev)
    if world is not None:
        out.extend(gather_world_evidence(task, world=world, now=agora))
    if artifact_store is not None:
        # Segundo caminho do STRICT: a cópia registada no ArtifactStore, lida
        # e verificada por validation, com origem própria. Só é acrescentada
        # quando o SHA da cópia coincide com o ref do check de workspace.
        from .validation import artifact_content_evidence
        out.extend(artifact_content_evidence(task, artifact_store))
    return out
