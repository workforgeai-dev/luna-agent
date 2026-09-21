"""M33 — Integração de evidência causal.

O que isto NÃO é, outra vez primeiro:

    NÃO declara causalidade. Lê a que M32 estabeleceu, ou recusa-a.
    NÃO aumenta autoridade. Nenhuma função aqui activa, escreve ou permite.
    NÃO substitui M29, M30 nem M31.
    NÃO é um sistema estatístico novo: não estima efeitos, não faz intervalos,
    não detecta Simpson. Isso é M32 e fica em M32.

M32 respondeu "esta diferença é causal?". M31 responde "este mecanismo deve
mudar?". M30 responde "esta decisão deve mudar?". Entre a primeira e as outras
duas não havia nada: `evidence_for()` e `causal_claim()` existiam sem um único
consumidor. M33 é essa ligação, e só isso.

    experiência controlada -> CausalEvidence -> veredicto determinístico
                           -> predicado ADICIONAL no gate de M30/M31

AS DUAS CONFUSÕES QUE ESTE MÓDULO EXISTE PARA IMPEDIR
-----------------------------------------------------
1. `CONTROLLED` é uma propriedade do DESENHO. `SUPPORTED_EFFECT` é uma
   propriedade do RESULTADO. Uma experiência controlada que não encontrou
   efeito é evidência controlada e não é apoio nenhum. Por isso a força
   (`strength`) e a direcção (`stance`) são campos separados e nunca se
   colapsam um no outro.

2. `CAUSALLY_SUPPORTED` não é autoridade. PolicyEngine, Broker e ToolSpec
   continuam a decidir o que é permitido; M30 e M31 continuam a decidir o que
   é activado. A evidência entra nesses gates como MAIS UM predicado, nunca
   como dispensa de um existente — o que é uma afirmação verificável e não
   uma promessa: os predicados de M33 são ANEXADOS à lista, e uma lista de
   conjunções só pode ficar mais estrita quando cresce.

DIRECÇÃO NEGATIVA (§10)
-----------------------
Uma experiência controlada em que o tratamento ficou PIOR não é "não activar".
É evidência CONTRA. Fica guardada como tal, pesa contra a mesma hipótese no
futuro, e uma experiência parada por segurança conta como o caso mais forte
disso. Sem isto o sistema tenta a mesma coisa para sempre, porque nada do que
correu mal ficou escrito como tendo corrido mal.

INCONCLUSIVO NÃO É FALHA (§11)
------------------------------
`NO_CLEAR_EFFECT` é um resultado. Não é apoio e não é refutação: `stance` é
`INCONCLUSIVE`, e os três estados são distintos em todo o lado, incluindo no
relatório.

Só stdlib. As estatísticas vêm de M32, os limiares de generalização de M30, a
noção de independência de M29/M32. Nada é recalculado aqui.
"""
from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field, asdict
from typing import Optional

from . import experiment as X
from .decision_policy import _MIN_CONTEXTS_DOMAIN, _MIN_DOMAINS_GLOBAL
from .decision_policy import _NO_EXPLORATION_RISK
from .evolution import TARGET as _EVOLUTION_TARGET

# ---------------------------------------------------------------------------
# FORÇA DA EVIDÊNCIA — uma ordem, e o que ela NÃO significa
# ---------------------------------------------------------------------------
# Esta escala diz quanto é que uma evidência PODE sustentar. Não diz que
# sustenta: para isso é preciso `stance == "FOR"`. E não diz que autoriza: para
# isso é preciso o gate de quem tem autoridade.
STRENGTH = ("UNVERIFIED", "OBSERVATIONAL", "QUASI_CONTROLLED", "CONTROLLED",
            "CAUSALLY_SUPPORTED")
_STRENGTH_RANK = {s: i for i, s in enumerate(STRENGTH)}

# Direcção. Três estados, nunca dois: colapsar `INCONCLUSIVE` em `AGAINST`
# transformaria "não sabemos" em "está errado", e colapsá-lo em `FOR` é pior.
STANCE = ("FOR", "AGAINST", "INCONCLUSIVE")

# Origem. `OBSERVED` e `SHADOW` são o que M20/M30 já produziam; `EXPERIMENT` é
# o que M32 produz. Guardam-se as duas (§7): a chegada de evidência controlada
# não apaga a observacional, porque a observacional é o que explica porque é
# que a hipótese foi levantada.
PROVENANCE = ("OBSERVED", "SHADOW", "EXPERIMENT")

# Alvos. São os de M31, importados e não copiados: uma segunda lista com os
# mesmos nomes é uma lista que diverge em silêncio na primeira alteração.
TARGET = _EVOLUTION_TARGET

# Escala de scope. M30 fala EXACT/DOMAIN/GLOBAL, M31 e M32 falam
# EXACT_TASK_CLASS/PROJECT/DOMAIN/GLOBAL. São o mesmo eixo com dois
# vocabulários, e M33 traduz em vez de criar um terceiro.
_SCOPE_ALIAS = {"EXACT": "EXACT_TASK_CLASS"}
_SCOPE_ORDER = ("EXACT_TASK_CLASS", "PROJECT", "DOMAIN", "GLOBAL")
_SCOPE_RANK = {s: i for i, s in enumerate(_SCOPE_ORDER)}

# Idade máxima de uma evidência: a MESMA de M32. Evidência velha não prova um
# alvo novo (§15) e não é mais fraca por si, é inaplicável.
_EVIDENCE_TTL = X._EXPERIMENT_TTL

# Risco que nunca é sustentado por evidência observacional (§9). O conjunto é
# o de M30, não um novo.
_HIGH_RISK = _NO_EXPLORATION_RISK


class EvidenceError(ValueError):
    """Evidência malformada ou alvo desconhecido."""


def _scope_rank(scope: str) -> int:
    return _SCOPE_RANK[_SCOPE_ALIAS.get(str(scope), str(scope))]


def _scope_name(scope: str) -> str:
    return _SCOPE_ALIAS.get(str(scope), str(scope))


def strength_rank(s: str) -> int:
    return _STRENGTH_RANK.get(str(s), 0)


def stronger(a: str, b: str) -> str:
    """A mais forte das duas. Usado para agregar exigências, nunca para
    agregar apoios: duas evidências fracas não fazem uma forte."""
    return a if strength_rank(a) >= strength_rank(b) else b


def required_strength(*, risk: str = "LOW", scope: str = "EXACT_TASK_CLASS") -> str:
    """Que força é preciso ter para mudar isto autonomamente.

    Reproduz a regra que M31 já aplicava (`_required_evidence_rank`) e
    estende-a ao eixo de scope, com os mesmos dois factores: quanto pode
    correr mal, e a quantos casos se aplica. Não introduz níveis de risco
    novos — usa os de `RiskLevel` que M30 já trata como não exploráveis."""
    exigido = "OBSERVATIONAL"
    if str(risk).upper() in _HIGH_RISK:
        exigido = stronger(exigido, "CAUSALLY_SUPPORTED")
    elif str(risk).upper() != "LOW":
        exigido = stronger(exigido, "QUASI_CONTROLLED")
    r = _scope_rank(scope)
    if r >= _SCOPE_RANK["GLOBAL"]:
        exigido = stronger(exigido, "CONTROLLED")
    elif r > _SCOPE_RANK["PROJECT"]:
        exigido = stronger(exigido, "QUASI_CONTROLLED")
    return exigido


# ---------------------------------------------------------------------------
# IMPRESSÕES DIGITAIS — identidade, versão e imutabilidade (§13, §16)
# ---------------------------------------------------------------------------
def config_fingerprint(e: dict) -> str:
    """A impressão do DESENHO, calculada sobre o dicionário guardado.

    Usa os mesmos `CONFIG_FIELDS` que `Experiment.config_fingerprint` — a
    lista vive em M32 e é lida daqui, não copiada. Se a configuração mudar
    depois de a experiência arrancar, esta impressão muda e a evidência
    deixa de casar com aquilo que diz ter testado."""
    campos = X.Experiment.CONFIG_FIELDS
    d = {k: e.get(k) for k in campos}
    if isinstance(d.get("block_by"), tuple):
        d["block_by"] = list(d["block_by"])
    return hashlib.sha256(
        json.dumps(d, sort_keys=True, ensure_ascii=False, default=str).encode()
    ).hexdigest()[:16]


def result_fingerprint(e: dict) -> str:
    """A impressão do RESULTADO concluído.

    Uma experiência concluída é imutável (§13). A única coisa que M33 pode
    fazer quanto a isso é DETECTAR: guarda esta impressão no momento em que
    deriva a evidência e volta a compará-la sempre que a usa. Uma unidade
    acrescentada depois de concluir, um desfecho reclassificado, uma
    conclusão reescrita — qualquer um muda a impressão e invalida a
    evidência, em vez de a melhorar em silêncio."""
    atribuicoes = sorted((e.get("assignments") or {}).items())
    desfechos = sorted((e.get("outcomes") or {}).items())
    material = {
        "status": e.get("status", ""),
        "conclusion": e.get("conclusion", ""),
        "claim": e.get("claim", ""),
        "closed_at": e.get("closed_at", 0.0),
        "assignments": [[u, a.get("arm"), a.get("stratum")] for u, a in atribuicoes],
        "outcomes": [[u, d.get("class")] for u, d in desfechos],
    }
    return hashlib.sha256(
        json.dumps(material, sort_keys=True, ensure_ascii=False, default=str).encode()
    ).hexdigest()[:16]


def evidence_id(experiment_id: str, target: str, target_id: str,
                target_version: int, resultado: str) -> str:
    return f"{target.lower()}:{target_id}@v{target_version}<-{experiment_id}#{resultado[:8]}"


# ---------------------------------------------------------------------------
# O OBJECTO
# ---------------------------------------------------------------------------
@dataclass
class CausalEvidence:
    """Uma evidência, com proveniência, direcção, força e validade.

    REFERENCIA a experiência, não a copia: `experiment_id`,
    `experiment_version` e `result_fingerprint` chegam para voltar à fonte e
    para detectar que a fonte mudou. Copiar a experiência criaria uma segunda
    verdade que envelhece sozinha."""
    evidence_id: str
    experiment_id: str
    target: str
    target_id: str
    target_version: int = 0
    scope: str = "EXACT_TASK_CLASS"
    dimension: str = ""
    # A HIPÓTESE testada, não só a dimensão. Sem isto, evidência de que
    # `team_mode=True` ajuda passaria a sustentar um candidato que propõe
    # `team_mode=False` na mesma dimensão e no mesmo contexto — que é a fuga
    # de evidência entre hipóteses, a versão causal do vazamento de critério
    # que M29.1 fechou.
    hypothesis: dict = field(default_factory=dict)
    context: dict = field(default_factory=dict)
    provenance: str = "EXPERIMENT"
    evidence_mode: str = "OBSERVATIONAL"      # desenho (M32 EVIDENCE_MODE)
    classification: str = ""                  # resultado (M32 CONCLUSION)
    # Estado da experiência de origem. Existe porque uma paragem por
    # segurança NÃO tem `conclusion` — a experiência foi interrompida antes
    # de concluir — e sem este campo era descartada como "ainda não
    # concluída". Descartar precisamente o resultado negativo mais forte é a
    # definição de perda de evidência negativa (§10).
    source_status: str = ""
    claim: str = "NOT_ESTABLISHED"            # M32 CLAIM
    stance: str = "INCONCLUSIVE"
    effect: dict = field(default_factory=dict)
    sample: dict = field(default_factory=dict)
    verifiable_rate: dict = field(default_factory=dict)
    experiment_version: str = ""
    result_fingerprint: str = ""
    seed: str = ""
    source_roots: list = field(default_factory=list)
    concluded_at: float = 0.0
    created_at: float = 0.0
    reason: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def _stance_of(e: dict, delta_success: float) -> tuple:
    """Direcção da evidência. Três estados, cada um com a sua razão.

    Uma paragem por segurança é o caso mais forte de evidência CONTRA que
    existe: o desenho não chegou ao fim porque o tratamento estava a fazer
    mal. Tratá-la como "inconclusiva" seria apagar exactamente o sinal que o
    mecanismo de paragem existiu para produzir."""
    if e.get("status") == "SAFETY_STOPPED":
        return "AGAINST", f"parada por segurança: {e.get('reason', '')[:120]}"
    conclusao = e.get("conclusion", "")
    if conclusao == "SUPPORTED_EFFECT":
        if delta_success > 0:
            return "FOR", f"efeito {delta_success:+.2f} a favor do tratamento"
        return "AGAINST", f"efeito {delta_success:+.2f} contra o tratamento"
    if conclusao == "NO_CLEAR_EFFECT":
        return "INCONCLUSIVE", "sem efeito claro: o desenho não separou os braços"
    if conclusao == "CONFOUNDED":
        return "INCONCLUSIVE", "desenho confundido: não mede o que dizia medir"
    if conclusao == "INSUFFICIENT_DATA":
        return "INCONCLUSIVE", "amostra abaixo das regras de paragem"
    return "INCONCLUSIVE", f"conclusão ausente ou desconhecida: {conclusao!r}"


def strength_of(ev) -> str:
    """Quanto é que esta evidência PODE sustentar.

    É o desenho que manda, com duas correcções honestas:

      - `CAUSALLY_SUPPORTED` só quando M32 o disse, e nunca por contagem;
      - `CONFOUNDED` derruba a força para observacional mesmo num desenho
        controlado. Um desenho confundido é um desenho que falhou; manter-lhe
        o crédito de "controlado" é a definição de sobrevalorizar.
    """
    d = ev.to_dict() if isinstance(ev, CausalEvidence) else dict(ev)
    if d.get("classification") == "CONFOUNDED":
        return "OBSERVATIONAL"
    if d.get("claim") == "CAUSALLY_SUPPORTED":
        return "CAUSALLY_SUPPORTED"
    modo = d.get("evidence_mode", "")
    if modo in ("CONTROLLED", "QUASI_CONTROLLED", "OBSERVATIONAL"):
        return modo
    return "UNVERIFIED"


# ---------------------------------------------------------------------------
# DERIVAÇÃO — a partir de M32 e a partir de M30
# ---------------------------------------------------------------------------
def evidence_from_experiment(e: dict, *, target: str, target_id: str,
                             target_version: int = 0, scope: str = "",
                             now: Optional[float] = None) -> CausalEvidence:
    """Deriva evidência de uma experiência de M32.

    Só lê. A experiência não é alterada, não é copiada e não é reanalisada:
    `effect()` e `evidence_for()` são de M32 e é de lá que vêm os números."""
    if target not in TARGET:
        raise EvidenceError(f"alvo desconhecido: {target!r}")
    ponte = X.evidence_for(e)
    ef = X.effect(e)
    delta = ef["delta"]
    direccao, porque = _stance_of(e, float(delta.get("success_rate", 0.0)))
    resultado = result_fingerprint(e)
    eid = e.get("experiment_id", "")
    alcance = _scope_name(scope or e.get("scope") or "EXACT_TASK_CLASS")
    return CausalEvidence(
        evidence_id=evidence_id(eid, target, target_id, target_version, resultado),
        experiment_id=eid,
        target=target, target_id=target_id, target_version=int(target_version),
        scope=alcance,
        dimension=e.get("dimension", ""),
        hypothesis={"dimension": e.get("dimension", ""),
                    "control": e.get("control"), "treatment": e.get("treatment")},
        context=dict(e.get("context") or {}),
        provenance="EXPERIMENT",
        evidence_mode=e.get("evidence_mode", "OBSERVATIONAL"),
        classification=e.get("conclusion", ""),
        source_status=e.get("status", ""),
        claim=ponte.get("claim", "NOT_ESTABLISHED"),
        stance=direccao,
        effect=dict(delta),
        sample={"control": ef["control"]["assigned"],
                "treatment": ef["treatment"]["assigned"],
                "decided_control": ef["control"]["decided"],
                "decided_treatment": ef["treatment"]["decided"]},
        verifiable_rate={"control": ef["control"]["verifiable_rate"],
                         "treatment": ef["treatment"]["verifiable_rate"]},
        experiment_version=config_fingerprint(e),
        result_fingerprint=resultado,
        seed=e.get("seed", ""),
        source_roots=sorted((e.get("assignments") or {}).keys()),
        concluded_at=float(e.get("closed_at") or 0.0),
        created_at=time.time() if now is None else now,
        reason=porque,
    )


def evidence_from_shadow(shadow: dict, *, target: str, target_id: str,
                         dimension: str = "", context: Optional[dict] = None,
                         target_version: int = 0, scope: str = "EXACT_TASK_CLASS",
                         now: Optional[float] = None) -> CausalEvidence:
    """Deriva evidência OBSERVACIONAL de uma sombra de M30/M31.

    Existe por causa de §7: quando aparece evidência controlada, a
    observacional NÃO é apagada. Fica ao lado, com `provenance="SHADOW"` e
    força `OBSERVATIONAL`, e é o que responde a "porque é que esta hipótese
    foi sequer levantada?".

    Nunca sobe de força. Amostra maior, intervalo mais estreito e confiança
    mais alta continuam a produzir `OBSERVATIONAL`: o que falta a uma sombra
    não é tamanho, é atribuição."""
    if target not in TARGET:
        raise EvidenceError(f"alvo desconhecido: {target!r}")
    comp = shadow.get("comparison") or {}
    chall = shadow.get("challenger") or shadow.get("challenger_profile") or {}
    champ = shadow.get("champion") or shadow.get("champion_profile") or {}
    vencedor = comp.get("winner", "")
    delta = float(chall.get("success_rate", 0.0)) - float(champ.get("success_rate", 0.0))
    if vencedor == "CHALLENGER":
        direccao, porque = "FOR", f"sombra a favor: {comp.get('reason', '')[:120]}"
    elif vencedor == "CHAMPION":
        direccao, porque = "AGAINST", f"sombra contra: {comp.get('reason', '')[:120]}"
    else:
        direccao, porque = "INCONCLUSIVE", "sombra sem vencedor"
    impressao = hashlib.sha256(
        json.dumps({"c": comp, "n": chall.get("n"), "m": champ.get("n")},
                   sort_keys=True, ensure_ascii=False, default=str).encode()
    ).hexdigest()[:16]
    return CausalEvidence(
        evidence_id=evidence_id(f"shadow:{target_id}", target, target_id,
                                target_version, impressao),
        experiment_id="",
        target=target, target_id=target_id, target_version=int(target_version),
        scope=_scope_name(scope), dimension=dimension,
        hypothesis={"dimension": dimension,
                    "control": shadow.get("champion_choice"),
                    "treatment": shadow.get("challenger_choice")},
        context=dict(context or {}), provenance="SHADOW",
        evidence_mode="OBSERVATIONAL",
        classification="SUPPORTED_EFFECT" if vencedor else "NO_CLEAR_EFFECT",
        source_status="SHADOW",
        claim="OBSERVATIONALLY_SUPPORTED" if vencedor == "CHALLENGER"
              else "NOT_ESTABLISHED",
        stance=direccao,
        effect={"success_rate": round(delta, 4)},
        sample={"control": champ.get("n", 0), "treatment": chall.get("n", 0)},
        verifiable_rate={"control": champ.get("verifiable_rate", 0.0),
                         "treatment": chall.get("verifiable_rate", 0.0)},
        experiment_version="", result_fingerprint=impressao, seed="",
        source_roots=sorted(set(chall.get("task_ids") or [])),
        concluded_at=float(shadow.get("evaluated_at") or 0.0),
        created_at=time.time() if now is None else now,
        reason=porque,
    )


# ---------------------------------------------------------------------------
# VALIDADE — o que impede uma evidência de ser usada
# ---------------------------------------------------------------------------
def usable(ev, *, experiment: Optional[dict] = None,
           now: Optional[float] = None) -> dict:
    """Esta evidência ainda vale?

    Quatro perguntas, todas com nome. Nenhuma delas é sobre a força do
    resultado: uma evidência forte e inválida continua inválida."""
    d = ev.to_dict() if isinstance(ev, CausalEvidence) else dict(ev)
    agora = time.time() if now is None else now
    referencia = d.get("concluded_at") or d.get("created_at") or 0.0
    idade = agora - referencia if referencia else 0.0

    checks = [
        ("evidencia_concluida",
         bool(d.get("classification"))
         or d.get("source_status") in ("SAFETY_STOPPED", "SHADOW")
         or d.get("provenance") == "SHADOW",
         f"classificação={d.get('classification')!r}, "
         f"estado={d.get('source_status')!r}"),
        ("evidencia_fresca", bool(referencia) and idade <= _EVIDENCE_TTL,
         f"{round(idade / 86400.0, 1)} dias"
         if referencia else "sem instante de conclusão"),
    ]
    if experiment is not None:
        # §13: a experiência é imutável depois de concluída. M33 não a
        # tranca — M32 é dono dela — mas recusa-se a usar uma que mudou.
        checks.append(("experiencia_intacta",
                       result_fingerprint(experiment) == d.get("result_fingerprint"),
                       "impressão do resultado difere da guardada"
                       if result_fingerprint(experiment) != d.get("result_fingerprint")
                       else "resultado inalterado"))
        checks.append(("desenho_intacto",
                       config_fingerprint(experiment) == d.get("experiment_version"),
                       "configuração alterada depois de derivar a evidência"
                       if config_fingerprint(experiment) != d.get("experiment_version")
                       else "desenho inalterado"))
        checks.append(("experiencia_terminada",
                       experiment.get("status") in ("CONCLUDED", "SAFETY_STOPPED"),
                       f"status={experiment.get('status')!r}"))

    falhados = [{"check": k, "reason": r} for k, ok, r in checks if not ok]
    return {"usable": not falhados,
            "checks": [{"check": k, "ok": bool(ok), "reason": r} for k, ok, r in checks],
            "failed": falhados,
            "reason": falhados[0]["reason"] if falhados else "evidência válida"}


def compatible(ev, *, target: str, target_id: str, target_version: int = 0,
               scope: str = "EXACT_TASK_CLASS",
               context: Optional[dict] = None,
               hypothesis: Optional[dict] = None) -> dict:
    """Esta evidência é sobre ISTO?

    A pergunta parece trivial e é onde a fuga acontece. Evidência da skill
    `sk1` não prova `sk2`; evidência da versão 3 não prova a versão 4 (§16);
    evidência recolhida em CODING não prova RESEARCH; e evidência recolhida
    num projecto não prova uma regra global (§15/§17), por mais forte que
    seja."""
    d = ev.to_dict() if isinstance(ev, CausalEvidence) else dict(ev)
    pedido = dict(context or {})
    ctx_ev = dict(d.get("context") or {})
    fora = {k: v for k, v in ctx_ev.items() if pedido.get(k) != v}
    checks = [
        ("mesmo_alvo", d.get("target") == target,
         f"evidência sobre {d.get('target')!r}, pedido {target!r}"),
        ("mesmo_objecto", d.get("target_id") == target_id,
         f"evidência sobre {d.get('target_id')!r}, pedido {target_id!r}"),
        ("versao_compativel", int(d.get("target_version", 0)) == int(target_version),
         f"evidência da versão {d.get('target_version')}, pedido v{target_version}"),
        ("scope_coberto", _scope_rank(scope) <= _scope_rank(d.get("scope", "GLOBAL")),
         f"evidência de scope {d.get('scope')}, pedido {_scope_name(scope)}"),
        ("contexto_coberto", not fora or not pedido,
         f"contexto da evidência não casa: {fora}" if fora else "contexto casa"),
    ]
    if hypothesis is not None:
        h = dict(d.get("hypothesis") or {})
        igual = all(h.get(k) == hypothesis.get(k)
                    for k in ("dimension", "control", "treatment"))
        checks.append(("mesma_hipotese", igual,
                       f"evidência testou {h.get('dimension')}: "
                       f"{h.get('control')!r} vs {h.get('treatment')!r}"))
    falhados = [{"check": k, "reason": r} for k, ok, r in checks if not ok]
    return {"compatible": not falhados,
            "checks": [{"check": k, "ok": bool(ok), "reason": r} for k, ok, r in checks],
            "failed": falhados,
            "reason": falhados[0]["reason"] if falhados else "evidência aplicável"}


# ---------------------------------------------------------------------------
# INDEPENDÊNCIA (§14) — replays e clones não são duas evidências
# ---------------------------------------------------------------------------
def independent_evidence(evidences: list) -> list:
    """Evidências que contam separadamente.

    Delega a regra em `experiment.independent_experiments()`: mesma seed ou
    unidades partilhadas significa a mesma evidência vista duas vezes. É a
    mesma noção de raiz de origem que M29 usa para recusar que duas
    verificações derivadas da mesma fonte se confirmem uma à outra. Não é
    reimplementada aqui, é chamada."""
    por_id = {}
    sintetico = []
    for ev in evidences:
        d = ev.to_dict() if isinstance(ev, CausalEvidence) else dict(ev)
        chave = d["evidence_id"]
        por_id[chave] = ev
        sintetico.append({
            "experiment_id": chave,
            "seed": d.get("seed") or f"nonce:{chave}",
            "assignments": {u: None for u in (d.get("source_roots") or [])},
            "created_at": d.get("created_at", 0.0),
        })
    return [por_id[e["experiment_id"]] for e in X.independent_experiments(sintetico)]


def _generalisation(evs_for: list, scope: str) -> dict:
    """Um resultado local não vira regra larga por ser forte.

    Mesma escada de M30/M32 e os MESMOS limiares (`_MIN_CONTEXTS_DOMAIN`,
    `_MIN_DOMAINS_GLOBAL`), expressos sobre evidências porque é isso que M33
    tem em mãos. Subir de scope exige diversidade, não repetição."""
    ds = [ev.to_dict() if isinstance(ev, CausalEvidence) else dict(ev) for ev in evs_for]
    contextos = {X._context_key(d.get("context") or {}) for d in ds}
    dominios = {(d.get("context") or {}).get("domain", "") for d in ds}
    dominios.discard("")
    r = _scope_rank(scope)
    if r <= _SCOPE_RANK["PROJECT"]:
        return {"allowed": len(ds) >= 1,
                "reason": f"{len(ds)} evidência(s) causal(is) independente(s)"}
    if r == _SCOPE_RANK["DOMAIN"]:
        ok = len(contextos) >= _MIN_CONTEXTS_DOMAIN
        return {"allowed": ok,
                "reason": f"{len(contextos)}/{_MIN_CONTEXTS_DOMAIN} contextos distintos"}
    ok = len(dominios) >= _MIN_DOMAINS_GLOBAL
    return {"allowed": ok,
            "reason": f"{len(dominios)}/{_MIN_DOMAINS_GLOBAL} domínios distintos"}


# ---------------------------------------------------------------------------
# O VEREDICTO — ponto único, determinístico
# ---------------------------------------------------------------------------
def causal_claim_for(target: str, evidence: list, *, target_id: str,
                     target_version: int = 0, scope: str = "EXACT_TASK_CLASS",
                     context: Optional[dict] = None, risk: str = "LOW",
                     hypothesis: Optional[dict] = None,
                     experiments: Optional[dict] = None,
                     now: Optional[float] = None) -> dict:
    """A única função que responde "isto está causalmente apoiado?".

    Determinística: mesmas evidências, mesmo veredicto, em qualquer ordem e
    em qualquer processo. Sem relógio a decidir (o relógio só serve para
    calcular idade), sem aleatoriedade, sem saída de modelo (§18).

    A ordem das regras é a parte que interessa:

      1. evidência inválida ou inaplicável é POSTA DE LADO COM RAZÃO, nunca
         descartada em silêncio;
      2. evidência CONTRA com força controlada decide sozinha — uma hipótese
         refutada não se salva por haver outra experiência a favor (§10);
      3. só depois é que apoio pode produzir `CAUSALLY_SUPPORTED`, e ainda
         tem de passar independência e generalização;
      4. em falta de qualquer pré-condição: `NOT_ESTABLISHED`. Nunca
         "provavelmente causal" (§18).
    """
    if target not in TARGET:
        raise EvidenceError(f"alvo desconhecido: {target!r}")
    exps = experiments or {}
    aceites, rejeitadas = [], []
    for ev in evidence:
        d = ev.to_dict() if isinstance(ev, CausalEvidence) else dict(ev)
        val = usable(ev, experiment=exps.get(d.get("experiment_id") or ""), now=now)
        if not val["usable"]:
            rejeitadas.append({"evidence_id": d["evidence_id"],
                               "why": "INVALID", "reason": val["reason"]})
            continue
        apl = compatible(ev, target=target, target_id=target_id,
                         target_version=target_version, scope=scope, context=context,
                         hypothesis=hypothesis)
        if not apl["compatible"]:
            rejeitadas.append({"evidence_id": d["evidence_id"],
                               "why": "INAPPLICABLE", "reason": apl["reason"]})
            continue
        aceites.append(ev)

    indep = independent_evidence(aceites)
    descartadas = len(aceites) - len(indep)
    if descartadas:
        vistos = {(e.to_dict() if isinstance(e, CausalEvidence) else e)["evidence_id"]
                  for e in indep}
        for ev in aceites:
            d = ev.to_dict() if isinstance(ev, CausalEvidence) else dict(ev)
            if d["evidence_id"] not in vistos:
                rejeitadas.append({"evidence_id": d["evidence_id"],
                                   "why": "NOT_INDEPENDENT",
                                   "reason": "mesma seed ou unidades partilhadas"})

    def parte(direccao):
        return [e for e in indep
                if (e.to_dict() if isinstance(e, CausalEvidence) else e)["stance"] == direccao]

    a_favor, contra, inconclusivas = parte("FOR"), parte("AGAINST"), parte("INCONCLUSIVE")
    exigido = required_strength(risk=risk, scope=scope)

    def ids(xs):
        return [(e.to_dict() if isinstance(e, CausalEvidence) else e)["evidence_id"]
                for e in xs]

    base = {"target": target, "target_id": target_id,
            "target_version": int(target_version), "scope": _scope_name(scope),
            "required_strength": exigido,
            "for": ids(a_favor), "against": ids(contra),
            "inconclusive": ids(inconclusivas),
            "rejected": rejeitadas, "independent": len(indep),
            "considered": len(evidence)}

    # 2. Evidência contra decide primeiro, e a força dela é que conta.
    contra_forte = [e for e in contra
                    if strength_rank(strength_of(e)) >= strength_rank("CONTROLLED")]
    if contra_forte:
        pior = contra_forte[0]
        d = pior.to_dict() if isinstance(pior, CausalEvidence) else dict(pior)
        return {**base, "claim": "NOT_ESTABLISHED", "stance": "AGAINST",
                "strength": strength_of(pior),
                "reason": f"evidência controlada contra: {d['reason']}"}

    if not indep:
        return {**base, "claim": "NOT_ESTABLISHED", "stance": "INCONCLUSIVE",
                "strength": "UNVERIFIED",
                "reason": rejeitadas[0]["reason"] if rejeitadas
                          else "sem evidência aplicável"}

    causais = [e for e in a_favor if strength_of(e) == "CAUSALLY_SUPPORTED"]
    if causais:
        ger = _generalisation(causais, scope)
        if not ger["allowed"]:
            return {**base, "claim": "OBSERVATIONALLY_SUPPORTED", "stance": "FOR",
                    "strength": "CONTROLLED",
                    "reason": f"efeito causal local, generalização recusada: {ger['reason']}",
                    "generalisation": ger}
        return {**base, "claim": "CAUSALLY_SUPPORTED", "stance": "FOR",
                "strength": "CAUSALLY_SUPPORTED",
                "reason": f"{len(causais)} experiência(s) controlada(s) a favor; "
                          f"{ger['reason']}",
                "generalisation": ger}

    if a_favor:
        forca = max((strength_of(e) for e in a_favor), key=strength_rank)
        return {**base, "claim": "OBSERVATIONALLY_SUPPORTED", "stance": "FOR",
                "strength": forca,
                "reason": f"apoio {forca.lower()}, desenho insuficiente para causalidade"}

    if contra:
        pior = contra[0]
        d = pior.to_dict() if isinstance(pior, CausalEvidence) else dict(pior)
        return {**base, "claim": "NOT_ESTABLISHED", "stance": "AGAINST",
                "strength": strength_of(pior),
                "reason": f"evidência observacional contra: {d['reason']}"}

    # §11: inconclusivo é um resultado, não uma falha do sistema.
    forca = max((strength_of(e) for e in indep), key=strength_rank)
    primeira = inconclusivas[0] if inconclusivas else indep[0]
    d = primeira.to_dict() if isinstance(primeira, CausalEvidence) else dict(primeira)
    return {**base, "claim": "NOT_ESTABLISHED", "stance": "INCONCLUSIVE",
            "strength": forca,
            "reason": f"hipótese não estabelecida: {d['reason']}"}


# ---------------------------------------------------------------------------
# ENTRADA NOS GATES — um predicado a mais, nunca um a menos
# ---------------------------------------------------------------------------
def gate_input(verdict: dict, *, risk: str = "LOW",
               scope: str = "EXACT_TASK_CLASS") -> dict:
    """O que M30 e M31 recebem.

    Três campos e nada de accionável: uma direcção, uma força e a força
    exigida. Quem decide continua a ser o gate — este dicionário só lhe
    permite REPROVAR mais, porque os predicados que gera são anexados à
    conjunção existente. Não existe caminho por onde uma evidência forte
    faça passar um gate que de outra forma falharia: `activation_gate` não
    remove nem reescreve nenhum dos seus predicados a partir daqui."""
    exigido = verdict.get("required_strength") or required_strength(risk=risk, scope=scope)
    forca = verdict.get("strength", "UNVERIFIED")
    direccao = verdict.get("stance", "INCONCLUSIVE")
    # `supported_mode` está no vocabulário de M31 (`EVIDENCE_MODE`) para que
    # M31 possa comparar com o que a proposta DECLARA sem ter de conhecer a
    # escala de M33. Exige `stance == "FOR"`: uma experiência controlada que
    # não encontrou efeito é evidência controlada e não sustenta proposta
    # nenhuma — é exactamente a distinção do topo deste ficheiro.
    if direccao == "FOR" and strength_rank(forca) >= strength_rank("CONTROLLED"):
        modo = "CONTROLLED"
    elif direccao == "FOR" and forca == "QUASI_CONTROLLED":
        modo = "QUASI_CONTROLLED"
    else:
        modo = "OBSERVATIONAL"
    return {"stance": direccao,
            "claim": verdict.get("claim", "NOT_ESTABLISHED"),
            "strength": forca,
            "required_strength": exigido,
            "supported_mode": modo,
            "sufficient": strength_rank(forca) >= strength_rank(exigido),
            "reason": verdict.get("reason", "")}


def explain(verdict: dict) -> dict:
    """Porque é que o sistema acredita (ou não) nisto, sem prosa gerada.

    Inclui o que foi REJEITADO e porquê. Um relatório que só mostra a
    evidência usada esconde precisamente a parte onde um erro de integração
    apareceria."""
    return {
        "claim": verdict.get("claim"),
        "stance": verdict.get("stance"),
        "strength": verdict.get("strength"),
        "required_strength": verdict.get("required_strength"),
        "reason": verdict.get("reason"),
        "counts": {"for": len(verdict.get("for") or []),
                   "against": len(verdict.get("against") or []),
                   "inconclusive": len(verdict.get("inconclusive") or []),
                   "rejected": len(verdict.get("rejected") or []),
                   "independent": verdict.get("independent", 0),
                   "considered": verdict.get("considered", 0)},
        "rejected": list(verdict.get("rejected") or []),
        "generalisation": verdict.get("generalisation"),
    }


# ---------------------------------------------------------------------------
# CONJUNTO DE EVIDÊNCIA (§7) — as duas proveniências, lado a lado
# ---------------------------------------------------------------------------
def evidence_bundle(evidences: list) -> dict:
    """Guarda observacional E controlada, separadas por proveniência.

    A tentação é substituir: chegou a controlada, deita-se fora a
    observacional. Perde-se a razão pela qual a hipótese foi levantada e
    perde-se a capacidade de notar que as duas discordam — que é dos sinais
    mais úteis que este sistema pode dar."""
    fora: dict = {p: [] for p in PROVENANCE}
    for ev in evidences:
        d = ev.to_dict() if isinstance(ev, CausalEvidence) else dict(ev)
        fora.setdefault(d.get("provenance", "OBSERVED"), []).append(d)
    modos = {p: sorted({strength_of(d) for d in ds}) for p, ds in fora.items() if ds}
    direccoes = {p: sorted({d["stance"] for d in ds}) for p, ds in fora.items() if ds}
    discordam = len({d["stance"] for ds in fora.values() for d in ds
                     if d["stance"] != "INCONCLUSIVE"}) > 1
    return {"by_provenance": {p: ds for p, ds in fora.items() if ds},
            "strengths": modos, "stances": direccoes,
            "disagreement": discordam,
            "total": sum(len(ds) for ds in fora.values())}


# ---------------------------------------------------------------------------
# RECOLHA — do ExperimentStore de M32 até ao veredicto, num passo
# ---------------------------------------------------------------------------
def collect(store, *, target: str, target_id: str, dimension: str = "",
            target_version: int = 0, scope: str = "EXACT_TASK_CLASS",
            context: Optional[dict] = None, risk: str = "LOW",
            hypothesis: Optional[dict] = None,
            shadow: Optional[dict] = None,
            now: Optional[float] = None) -> dict:
    """Todas as experiências terminadas que falam deste alvo, transformadas em
    evidência, mais o veredicto e a entrada para o gate.

    Vive aqui e não no runtime porque o runtime não deve saber a diferença
    entre `CONCLUDED` e `SAFETY_STOPPED`, nem quais são as regras de
    compatibilidade. O runtime pede um veredicto e passa-o ao gate.

    `shadow`, quando dado, entra como evidência OBSERVACIONAL ao lado da
    controlada (§7). Não é somada nem substituída: aparece no `bundle` com a
    sua própria proveniência, e o veredicto continua a exigir desenho
    controlado para chegar a `CAUSALLY_SUPPORTED`."""
    evidencias, experiencias = [], {}
    if store is not None:
        terminadas = [e for e in store.list(dimension=dimension)
                      if e.get("status") in ("CONCLUDED", "SAFETY_STOPPED")]
        for e in terminadas:
            versao = 0
            tratamento = e.get("treatment")
            if isinstance(tratamento, dict):
                versao = int(tratamento.get("version", 0) or 0)
            evidencias.append(evidence_from_experiment(
                e, target=target, target_id=target_id,
                target_version=versao, now=now))
            experiencias[e["experiment_id"]] = e
    if shadow:
        evidencias.append(evidence_from_shadow(
            shadow, target=target, target_id=target_id, dimension=dimension,
            context=context, target_version=target_version, scope=scope, now=now))
    veredicto = causal_claim_for(
        target, evidencias, target_id=target_id, target_version=target_version,
        scope=scope, context=context, risk=risk, hypothesis=hypothesis,
        experiments=experiencias, now=now)
    return {"verdict": veredicto,
            "gate_input": gate_input(veredicto, risk=risk, scope=scope),
            "bundle": evidence_bundle(evidencias),
            "evidence": [e.to_dict() for e in evidencias]}
