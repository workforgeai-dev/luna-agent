"""M27 — Personal World Model: entidades, relações e atributos com
proveniência, validade temporal e scope.

Um World Model NÃO é memória com mais texto. É
ENTIDADE + RELAÇÃO + ATRIBUTO + PROVENIÊNCIA + TEMPO + SCOPE + ESTADO EPISTÉMICO.
Este módulo é a única coisa no repositório que representa relações de forma
explícita: até aqui existiam apenas chaves estrangeiras implícitas
(`artifact.derived_from`, `task.artifact_ids`, `memory.supersedes`,
`source.derived_from`), sem predicado, sem índice inverso, sem validade
temporal e sem evidência na aresta.

DECISÃO ARQUITECTURAL — SEM BASE DE DADOS DE GRAFOS.
As consultas reais são de 1 a 2 saltos (vizinhos de uma entidade, relações por
predicado, corrente vs histórico) sobre escala pessoal. Um dicionário com dois
índices invertidos responde em O(grau da entidade), nunca O(todas as
entidades). Um Neo4j/Kùzu acrescentaria um daemon, uma dependência e — o que
custa mesmo — uma segunda fonte de verdade para proveniência. Persistência:
JSON atómico em `config.world_model_path`, o mesmo padrão de M24/M25.

O QUE ESTE MÓDULO NÃO FAZ, POR CONSTRUÇÃO:
  - não duplica a linhagem do ArtifactStore (lê-a por referência, `lineage_of`)
  - não cria uma segunda taxonomia de confiança (usa `epistemic`)
  - não deixa um modelo criar, fundir, mudar scope ou apagar (ver `AUTHORITY`)
  - não perfila pessoas automaticamente (ver `USER_ONLY_TYPES`)
  - não apaga história: DEPRECATED/FORGOTTEN com proveniência preservada

stdlib-only.
"""
from __future__ import annotations

import difflib
import fcntl
import hashlib
import json
import os
import re
import time
from contextlib import contextmanager
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Optional, Any

from . import epistemic
from .knowledge import Scope, redact_secrets

# ---------------------------------------------------------------------------
# Vocabulário — pequeno de propósito. Tipo novo só com produtor E consumidor
# reais. Uma ontologia grande é o modo clássico de falhar isto.
# ---------------------------------------------------------------------------
ENTITY_TYPE = ("PROJECT", "MACHINE", "SERVICE", "TOOL", "SKILL",
               "ARTIFACT", "DOCUMENT", "SOURCE", "PERSON")

# PERSON existe porque o utilizador pode declarar "o João é o responsável do
# projeto X" e isso é legítimo. NÃO existe nenhum produtor automático: nem
# documentos, nem web, nem media, nem transcrições criam pessoas. M27 não é um
# subsistema de perfilagem.
USER_ONLY_TYPES = frozenset({"PERSON"})

# Atributos que este módulo recusa guardar em qualquer entidade, venham de onde
# vierem. Não há caso de uso e o custo de um erro é permanente.
FORBIDDEN_ATTRIBUTES = frozenset({
    "health", "saude", "saúde", "religion", "religiao", "religião",
    "politics", "politica", "política", "ethnicity", "etnia",
    "sexual_orientation", "orientacao_sexual", "orientação_sexual",
    "biometric", "biometria", "voiceprint", "faceprint", "face_embedding",
    "password", "token", "secret", "api_key",
})

# Predicados com consumidor real e domínio/contradomínio fechados. Sem
# MENTIONS, sem RELATED_TO: são os predicados que enchem grafos sem responder
# a pergunta nenhuma.
PREDICATE = ("RUNS_ON", "DEPENDS_ON", "USES")
_PREDICATE_DOMAIN = {
    # produtor: agent/world.py (_MACHINE_SERVICES) | consumidor: planeamento e
    # colocação remota ("onde é que este serviço corre?")
    "RUNS_ON": (frozenset({"SERVICE"}), frozenset({"MACHINE"})),
    # produtor: declaração do utilizador ou leitura determinística de config |
    # consumidor: preflight do plano ("isto está disponível?")
    "DEPENDS_ON": (frozenset({"PROJECT"}), frozenset({"SERVICE", "TOOL", "SKILL"})),
    # produtor: outcome learning (M20), sobre execuções reais |
    # consumidor: selecção de ferramenta/skill pelo planeador
    "USES": (frozenset({"PROJECT"}), frozenset({"TOOL", "SKILL"})),
}

STATUS = ("ACTIVE", "DEPRECATED", "FORGOTTEN", "MERGED")
MATCH = ("SAME_ENTITY", "POSSIBLE_MATCH", "DISTINCT", "CONFLICT")
TEMPORAL = ("CURRENT", "ENDED", "UNKNOWN")

# Quem pode escrever. Um modelo nunca escreve: propõe (ver Proposal).
AUTHORITY = ("DETERMINISTIC", "USER", "MODEL")
_WRITE_AUTHORITY = frozenset({"DETERMINISTIC", "USER"})

# Acima disto dois nomes são *candidatos*, nunca a mesma entidade. Baixo de
# propósito: POSSIBLE_MATCH não funde nada, por isso o custo de sinalizar a
# mais é zero e o de sinalizar a menos é um duplicado silencioso.
_NAME_SIMILARITY = 0.82

# Tipos cuja saúde é observável. Um TOOL sem atributo `state` é normal; um
# SERVICE sem `state` é uma lacuna de conhecimento que o planeador precisa de
# ver.
_HEALTH_TYPES = frozenset({"SERVICE", "MACHINE"})

_SCOPE_RANK = {Scope.PRIVATE: 0, Scope.PROJECT: 1, Scope.GLOBAL: 2}
_QUALITY_RANK = {q: i for i, q in enumerate(epistemic.SOURCE_QUALITY)}
_STATUS_RANK = {"ACTIVE": 0, "DEPRECATED": 1, "MERGED": 2, "FORGOTTEN": 3}


class AuthorityError(PermissionError):
    """Tentativa de escrita sem autoridade suficiente (tipicamente MODEL)."""


class ScopeError(PermissionError):
    """Tentativa de escalar scope sem autoridade explícita."""


class RelationError(ValueError):
    """Relação inválida: predicado desconhecido, tipos errados, sem evidência."""


# ---------------------------------------------------------------------------
# Scope e normalização
# ---------------------------------------------------------------------------
def make_scope(level: str = Scope.PROJECT, project_id: str = "") -> dict:
    if level not in Scope.ALL:
        raise ValueError(f"scope inválido: {level}")
    if level != Scope.GLOBAL and not project_id:
        raise ValueError(f"scope {level} exige project_id")
    return {"level": level, "project_id": "" if level == Scope.GLOBAL else project_id}


def scope_key(scope: dict) -> str:
    return f"{scope.get('level', Scope.PROJECT)}:{scope.get('project_id', '')}"


def _norm(name: str) -> str:
    return re.sub(r"[\s_\-]+", " ", (name or "").strip().lower())


def _now(now: Optional[float] = None) -> float:
    return time.time() if now is None else now


# ---------------------------------------------------------------------------
# Proveniência — a MESMA forma de um registo de evidência do epistemic, para
# que epistemic.freshness_of() e epistemic.status_from_evidence_list() operem
# sobre ela sem conversão nenhuma. É isto que garante uma só taxonomia.
# ---------------------------------------------------------------------------
def provenance(*, type: str, source: str, reference: str = "",
               source_quality: str = "UNKNOWN", authority: str = "DETERMINISTIC",
               observed_at: Optional[float] = None, task_id: str = "",
               detail: Optional[dict] = None) -> dict:
    """Um registo de proveniência. `observed_at` é QUANDO SE SOUBE, não quando
    passou a ser verdade no mundo (isso é valid_from, e pode ser desconhecido).
    """
    if type not in epistemic.EVIDENCE_TYPE:
        raise ValueError(f"tipo de evidência desconhecido: {type}")
    if source_quality not in epistemic.SOURCE_QUALITY:
        raise ValueError(f"source_quality desconhecido: {source_quality}")
    if authority not in AUTHORITY:
        raise ValueError(f"autoridade desconhecida: {authority}")
    return {"type": type, "source": redact_secrets(source),
            "reference": redact_secrets(reference), "source_quality": source_quality,
            "authority": authority, "observed_at": _now(observed_at),
            "task_id": task_id, "detail": detail or {}}


def _prov_key(p: dict) -> tuple:
    """Identidade de um registo de proveniência, para não inflar corroboração
    ao reobservar exactamente a mesma coisa da mesma origem."""
    return (p["type"], p["source"], p["reference"], p["source_quality"])


def _merge_provenance(existing: list, novos: list) -> list:
    """Acrescenta proveniência nova; se a origem já lá estava, actualiza
    `observed_at` em vez de criar um segundo apoio. Reobservar a mesma fonte
    não é uma segunda fonte."""
    idx = {_prov_key(p): p for p in existing}
    for p in novos:
        anterior = idx.get(_prov_key(p))
        if anterior is None:
            existing.append(p)
            idx[_prov_key(p)] = p
        elif p["observed_at"] > anterior["observed_at"]:
            anterior["observed_at"] = p["observed_at"]
            if p.get("detail"):
                anterior["detail"] = p["detail"]
    return existing


# ---------------------------------------------------------------------------
# Modelo
# ---------------------------------------------------------------------------
def entity_id_for(type: str, scope: dict, *, external_ref: str = "",
                  canonical_name: str = "") -> str:
    """Determinístico: o mesmo produtor a correr duas vezes produz o mesmo id,
    logo um upsert é idempotente. O scope entra na chave porque `backend` do
    projeto A e `backend` do projeto B não são a mesma coisa."""
    chave = external_ref or _norm(canonical_name)
    if not chave:
        raise ValueError("entidade precisa de external_ref ou canonical_name")
    raw = f"{type}|{scope_key(scope)}|{chave}"
    return "en_" + hashlib.sha256(raw.encode()).hexdigest()[:12]


def relation_id_for(subject: str, predicate: str, object: str) -> str:
    raw = f"{subject}|{predicate}|{object}"
    return "rl_" + hashlib.sha256(raw.encode()).hexdigest()[:12]


@dataclass
class Attribute:
    """Um valor de atributo com a SUA proveniência e a SUA validade. Nunca se
    sobrescreve: um valor novo fecha o anterior (`valid_until`) e fica ao lado
    dele. A história é o registo, não um log à parte."""
    name: str
    value: str
    provenance: list = field(default_factory=list)
    valid_from: Optional[float] = None      # None = desconhecido, nunca "agora"
    valid_until: Optional[float] = None      # None = ainda em vigor
    basis: str = "OBSERVED"
    recorded_at: float = 0.0

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Entity:
    entity_id: str
    type: str
    canonical_name: str
    scope: dict
    aliases: list = field(default_factory=list)
    status: str = "ACTIVE"
    external_ref: str = ""                   # id que já existe noutro subsistema
    attributes: list = field(default_factory=list)   # list[Attribute.to_dict()]
    provenance: list = field(default_factory=list)
    basis: str = "OBSERVED"
    first_seen: float = 0.0                  # quando a LUNA soube
    last_seen: float = 0.0
    valid_from: Optional[float] = None       # quando passou a existir no mundo
    valid_until: Optional[float] = None
    merged_into: str = ""
    merge_history: list = field(default_factory=list)
    scope_history: list = field(default_factory=list)
    tombstone: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Entity":
        known = set(cls.__dataclass_fields__)
        return cls(**{k: v for k, v in d.items() if k in known})


@dataclass
class Relation:
    relation_id: str
    subject: str
    predicate: str
    object: str
    scope: dict
    provenance: list = field(default_factory=list)
    basis: str = "OBSERVED"
    status: str = "ACTIVE"
    valid_from: Optional[float] = None
    valid_until: Optional[float] = None
    first_seen: float = 0.0
    last_seen: float = 0.0
    tombstone: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Relation":
        known = set(cls.__dataclass_fields__)
        return cls(**{k: v for k, v in d.items() if k in known})


@dataclass
class Proposal:
    """O que um modelo produz. NUNCA é persistido directamente: fica aqui até
    alguém com autoridade o aceitar. É este tipo que impede
    MODELO -> entidade autoritativa e MODELO -> fusão."""
    kind: str                    # ENTITY | RELATION | ATTRIBUTE | MERGE
    payload: dict
    provenance: dict
    reason: str = ""
    needs: str = "USER_CONFIRMATION"     # ou DETERMINISTIC_CHECK

    def to_dict(self) -> dict:
        return asdict(self)


# ---------------------------------------------------------------------------
# Estado epistémico e temporal — delegados, nunca reimplementados
# ---------------------------------------------------------------------------
def epistemic_status(record: dict, *, now: Optional[float] = None) -> dict:
    """Estado epistémico de uma entidade/relação/atributo a partir da sua
    proveniência, pelas regras de agent/epistemic.py. Um registo apoiado só em
    MODEL_INFERENCE nunca chega a FACT, aqui como lá."""
    return epistemic.status_from_evidence_list(
        list(record.get("provenance") or []),
        basis=record.get("basis", "OBSERVED"), now=now)


def temporal_state(record: dict, *, now: Optional[float] = None) -> str:
    """CURRENT / ENDED / UNKNOWN.

    O caso que interessa é o terceiro: uma relação observada uma vez e cuja
    evidência já está STALE não é "corrente" — é desconhecida. Sem isto, um
    serviço visto disponível há três dias continuaria a aparecer disponível,
    que é exactamente o falso estado corrente que M27 tem de tornar
    impossível."""
    agora = _now(now)
    if record.get("status") in ("FORGOTTEN", "MERGED"):
        return "UNKNOWN"
    fim = record.get("valid_until")
    if fim is not None and fim <= agora:
        return "ENDED"
    st = epistemic_status(record, now=agora)
    if st["freshness"] in ("STALE", "UNKNOWN"):
        return "UNKNOWN"
    return "CURRENT"


def is_current(record: dict, *, now: Optional[float] = None) -> bool:
    return temporal_state(record, now=now) == "CURRENT"


# ---------------------------------------------------------------------------
# Identidade — regras determinísticas. Nenhum modelo decide isto.
# ---------------------------------------------------------------------------
def match(a: dict, b: dict) -> str:
    """SAME_ENTITY / POSSIBLE_MATCH / DISTINCT / CONFLICT.

    Nome parecido NUNCA devolve SAME_ENTITY. O máximo que um nome parecido
    consegue é POSSIBLE_MATCH, e POSSIBLE_MATCH não funde nada."""
    ref_a, ref_b = a.get("external_ref", ""), b.get("external_ref", "")
    if a["type"] != b["type"]:
        # a mesma referência externa com dois tipos é incoerência de dados,
        # não duas entidades parecidas
        return "CONFLICT" if (ref_a and ref_a == ref_b) else "DISTINCT"
    if ref_a and ref_b:
        return "SAME_ENTITY" if ref_a == ref_b else "DISTINCT"
    if scope_key(a["scope"]) != scope_key(b["scope"]):
        # o mesmo nome noutro projeto não é a mesma entidade, e ver o nome
        # "lá fora" não promove nada a GLOBAL
        return "DISTINCT"
    na, nb = _norm(a["canonical_name"]), _norm(b["canonical_name"])
    if na and na == nb:
        return "SAME_ENTITY"
    alias_a = {_norm(x) for x in a.get("aliases") or []}
    alias_b = {_norm(x) for x in b.get("aliases") or []}
    if (na and na in alias_b) or (nb and nb in alias_a) or (alias_a & alias_b):
        return "POSSIBLE_MATCH"
    if na and nb and difflib.SequenceMatcher(None, na, nb).ratio() >= _NAME_SIMILARITY:
        return "POSSIBLE_MATCH"
    return "DISTINCT"


# ---------------------------------------------------------------------------
# Conflito — por qualidade de fonte, determinismo e recência. Nunca por
# votação: dez cópias da mesma má fonte não passam a verdade.
# ---------------------------------------------------------------------------
def _authority_rank(record: dict) -> int:
    provs = record.get("provenance") or []
    if any(p["type"] == "DETERMINISTIC_CHECK"
           and p["source_quality"] in ("DIRECT_OBSERVATION", "PRIMARY_SOURCE")
           for p in provs):
        return 0
    if any(p["type"] == "USER_STATEMENT" for p in provs):
        return 1
    if provs and all(p["type"] == "MODEL_INFERENCE" for p in provs):
        return 3
    return 2


def _best_quality_rank(record: dict) -> int:
    provs = record.get("provenance") or []
    return min((_QUALITY_RANK.get(p["source_quality"], 99) for p in provs), default=99)


def _latest(record: dict) -> float:
    return max((p["observed_at"] for p in record.get("provenance") or []), default=0.0)


def resolve_conflict(records: list, *, now: Optional[float] = None) -> dict:
    """Escolhe entre versões incompatíveis do mesmo facto. Se o topo empatar em
    autoridade, qualidade e recência, devolve CONFLICTING e pede input — o que
    é a resposta honesta, em vez de partir o empate ao acaso."""
    vivos = [r for r in records if r.get("status", "ACTIVE") == "ACTIVE"]
    if not vivos:
        return {"winner": None, "status": "UNKNOWN", "needs": "", "candidates": []}
    if len(vivos) == 1:
        return {"winner": vivos[0], "status": epistemic_status(vivos[0], now=now)["status"],
                "needs": "", "candidates": vivos}

    def chave(r):
        return (_authority_rank(r), _best_quality_rank(r), -_latest(r))

    ordenados = sorted(vivos, key=chave)
    if chave(ordenados[0]) == chave(ordenados[1]):
        return {"winner": None, "status": "CONFLICTING", "needs": "USER_INPUT",
                "candidates": ordenados}
    return {"winner": ordenados[0], "status": epistemic_status(ordenados[0], now=now)["status"],
            "needs": "", "candidates": ordenados}


# ---------------------------------------------------------------------------
# Store
# ---------------------------------------------------------------------------
class WorldModelStore:
    """Entidades + relações num JSON atómico, com índices invertidos em
    memória. Cada mutação relê do disco sob flock e reescreve: dois processos
    (CLI e um watch de M24) podem escrever sem se perderem."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock_path = self.path.with_suffix(".lock")
        self.entities: dict[str, dict] = {}
        self.relations: dict[str, dict] = {}
        self._load()

    # -- persistência -----------------------------------------------------
    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text())
        except (OSError, json.JSONDecodeError):
            data = {}
        self.entities = dict(data.get("entities") or {})
        self.relations = dict(data.get("relations") or {})
        self._reindex()

    def _save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"version": 1, "entities": self.entities,
                                   "relations": self.relations}, ensure_ascii=False))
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

    # -- índices ----------------------------------------------------------
    def _reindex(self) -> None:
        self._by_type: dict[str, set] = {}
        self._by_scope: dict[str, set] = {}
        self._by_ident: dict[tuple, str] = {}
        self._by_ref: dict[str, str] = {}
        self._out: dict[str, set] = {}
        self._in: dict[str, set] = {}
        for eid, e in self.entities.items():
            self._by_type.setdefault(e["type"], set()).add(eid)
            self._by_scope.setdefault(scope_key(e["scope"]), set()).add(eid)
            if e["status"] != "MERGED":
                self._by_ident[(e["type"], scope_key(e["scope"]),
                                _norm(e["canonical_name"]))] = eid
            if e.get("external_ref"):
                self._by_ref[f"{e['type']}|{e['external_ref']}"] = eid
        for rid, r in self.relations.items():
            self._out.setdefault(r["subject"], set()).add(rid)
            self._in.setdefault(r["object"], set()).add(rid)

    # -- leitura ----------------------------------------------------------
    def resolve(self, entity_id: str) -> str:
        """Segue a cadeia de fusões. As relações antigas continuam a apontar
        para o id original (não se reescreve história); é aqui que a consulta
        as reencaminha."""
        visto = set()
        atual = entity_id
        while atual in self.entities and self.entities[atual].get("merged_into"):
            if atual in visto:
                break
            visto.add(atual)
            atual = self.entities[atual]["merged_into"]
        return atual

    def get(self, entity_id: str, *, follow: bool = True) -> Optional[dict]:
        eid = self.resolve(entity_id) if follow else entity_id
        return self.entities.get(eid)

    def get_relation(self, relation_id: str) -> Optional[dict]:
        return self.relations.get(relation_id)

    def find(self, *, type: str = "", name: str = "", scope: Optional[dict] = None,
             external_ref: str = "", status: str = "ACTIVE") -> list[dict]:
        """Sempre por índice: nunca varre todas as entidades quando há um
        critério que estreita."""
        def _um(eid: Optional[str]) -> list[dict]:
            e = self.entities.get(eid or "")
            return [e] if e and (not status or e["status"] == status) else []

        if external_ref and type:
            return _um(self._by_ref.get(f"{type}|{external_ref}"))
        if type and scope is not None and name:
            return _um(self._by_ident.get((type, scope_key(scope), _norm(name))))
        ids: Optional[set] = None
        if type:
            ids = set(self._by_type.get(type, ()))
        if scope is not None:
            sc = set(self._by_scope.get(scope_key(scope), ()))
            ids = sc if ids is None else (ids & sc)
        candidatos = (self.entities[i] for i in (ids if ids is not None else self.entities))
        alvo = _norm(name)
        out = []
        for e in candidatos:
            if status and e["status"] != status:
                continue
            if alvo and _norm(e["canonical_name"]) != alvo and \
                    alvo not in {_norm(a) for a in e.get("aliases") or []}:
                continue
            out.append(e)
        return sorted(out, key=lambda e: (-e["last_seen"], e["entity_id"]))

    def candidates(self, probe: dict) -> list[tuple[dict, str]]:
        """Entidades do mesmo tipo com veredicto de identidade. Só percorre o
        índice do tipo, nunca o modelo inteiro."""
        out = []
        for eid in self._by_type.get(probe["type"], ()):
            e = self.entities[eid]
            if e["status"] in ("MERGED", "FORGOTTEN"):
                continue
            v = match(probe, e)
            if v != "DISTINCT":
                out.append((e, v))
        ordem = {"SAME_ENTITY": 0, "CONFLICT": 1, "POSSIBLE_MATCH": 2}
        return sorted(out, key=lambda t: (ordem[t[1]], -t[0]["last_seen"]))

    def neighbours(self, entity_id: str, *, predicate: str = "",
                   direction: str = "out", only_current: bool = True,
                   now: Optional[float] = None) -> list[dict]:
        eid = self.resolve(entity_id)
        ids: set = set()
        if direction in ("out", "both"):
            ids |= self._out.get(eid, set())
        if direction in ("in", "both"):
            ids |= self._in.get(eid, set())
        # relações registadas antes de uma fusão apontam para o id antigo
        for velho, e in self.entities.items():
            if e.get("merged_into") and self.resolve(velho) == eid:
                if direction in ("out", "both"):
                    ids |= self._out.get(velho, set())
                if direction in ("in", "both"):
                    ids |= self._in.get(velho, set())
        out = []
        for rid in ids:
            r = self.relations[rid]
            if predicate and r["predicate"] != predicate:
                continue
            if r["status"] == "FORGOTTEN":
                continue
            if only_current and temporal_state(r, now=now) != "CURRENT":
                continue
            out.append(r)
        return sorted(out, key=lambda r: (r["predicate"], -r["last_seen"]))

    def history(self, entity_id: str, *, now: Optional[float] = None) -> dict:
        """Tudo o que alguma vez se soube, incluindo o que já não é verdade."""
        eid = self.resolve(entity_id)
        e = self.entities.get(eid)
        if not e:
            return {}
        return {
            "entity_id": eid,
            "attributes": [{**a, "temporal": temporal_state({**a, "status": e["status"]}, now=now)}
                           for a in e["attributes"]],
            "relations": [{**r, "temporal": temporal_state(r, now=now)}
                          for r in self.neighbours(eid, direction="both",
                                                   only_current=False, now=now)],
            "merge_history": list(e["merge_history"]),
            "scope_history": list(e["scope_history"]),
        }

    def current_attributes(self, entity_id: str, *, now: Optional[float] = None) -> dict:
        e = self.get(entity_id)
        if not e:
            return {}
        por_nome: dict[str, list] = {}
        for a in e["attributes"]:
            if a.get("valid_until") is None:
                por_nome.setdefault(a["name"], []).append(a)
        out = {}
        for nome, regs in por_nome.items():
            decisao = resolve_conflict([{**r, "status": "ACTIVE"} for r in regs], now=now)
            vencedor = decisao["winner"]
            out[nome] = {
                "value": vencedor["value"] if vencedor else "",
                "status": decisao["status"],
                "temporal": temporal_state(vencedor, now=now) if vencedor else "UNKNOWN",
                "needs": decisao["needs"],
            }
        return out

    # -- escrita ----------------------------------------------------------
    def upsert_entity(self, *, type: str, canonical_name: str, scope: dict,
                      provenance: list, authority: str = "DETERMINISTIC",
                      external_ref: str = "", aliases: Optional[list] = None,
                      basis: str = "OBSERVED", valid_from: Optional[float] = None,
                      valid_until: Optional[float] = None,
                      now: Optional[float] = None) -> dict:
        """Cria ou reforça. Idempotente: o mesmo produtor duas vezes não cria
        duas entidades nem infla corroboração."""
        if authority not in _WRITE_AUTHORITY:
            raise AuthorityError(
                f"autoridade {authority!r} não pode criar entidades; usa propose_entity()")
        if type not in ENTITY_TYPE:
            raise ValueError(f"tipo de entidade desconhecido: {type}")
        if type in USER_ONLY_TYPES and authority != "USER":
            raise AuthorityError(
                f"entidades {type} só podem ser criadas por declaração explícita do utilizador")
        if not provenance:
            raise ValueError("entidade sem proveniência não é persistida")
        if not canonical_name.strip():
            raise ValueError("entidade precisa de canonical_name")
        agora = _now(now)
        nome = redact_secrets(canonical_name.strip())
        eid = entity_id_for(type, scope, external_ref=external_ref, canonical_name=nome)
        with self._transaction():
            existente = self.entities.get(eid)
            if existente is None and external_ref:
                alt = self._by_ref.get(f"{type}|{external_ref}")
                existente = self.entities.get(alt) if alt else None
                if existente:
                    eid = existente["entity_id"]
            if existente is None:
                e = Entity(entity_id=eid, type=type, canonical_name=nome, scope=dict(scope),
                           aliases=[redact_secrets(a) for a in (aliases or [])],
                           external_ref=external_ref, basis=basis,
                           first_seen=agora, last_seen=agora,
                           valid_from=valid_from, valid_until=valid_until).to_dict()
                e["provenance"] = _merge_provenance([], list(provenance))
                self.entities[eid] = e
            else:
                e = existente
                if e["status"] == "FORGOTTEN":
                    raise AuthorityError(
                        "entidade esquecida não é recriada silenciosamente pelo mesmo produtor")
                _merge_provenance(e["provenance"], list(provenance))
                for a in aliases or []:
                    ra = redact_secrets(a)
                    if _norm(ra) != _norm(e["canonical_name"]) and ra not in e["aliases"]:
                        e["aliases"].append(ra)
                e["last_seen"] = agora
                if valid_from is not None and e["valid_from"] is None:
                    e["valid_from"] = valid_from
                if valid_until is not None:
                    e["valid_until"] = valid_until
            self._reindex()
        return self.entities[eid]

    def set_attribute(self, entity_id: str, name: str, value: str, *,
                      provenance: list, authority: str = "DETERMINISTIC",
                      basis: str = "OBSERVED", valid_from: Optional[float] = None,
                      now: Optional[float] = None) -> dict:
        """Valor novo fecha o anterior; valor igual apenas acrescenta
        proveniência. Nunca sobrescreve: `valid_until` é o registo da mudança."""
        if authority not in _WRITE_AUTHORITY:
            raise AuthorityError(f"autoridade {authority!r} não pode escrever atributos")
        if _norm(name).replace(" ", "_") in FORBIDDEN_ATTRIBUTES or name in FORBIDDEN_ATTRIBUTES:
            raise ValueError(f"atributo recusado por política: {name}")
        if not provenance:
            raise ValueError("atributo sem proveniência não é persistido")
        agora = _now(now)
        valor = redact_secrets(str(value))
        with self._transaction():
            eid = self.resolve(entity_id)
            e = self.entities.get(eid)
            if e is None:
                raise KeyError(entity_id)
            if e["status"] == "FORGOTTEN":
                raise AuthorityError("entidade esquecida não aceita atributos novos")
            atual = [a for a in e["attributes"]
                     if a["name"] == name and a["valid_until"] is None]
            for a in atual:
                if a["value"] == valor:
                    _merge_provenance(a["provenance"], list(provenance))
                    e["last_seen"] = agora
                    self._reindex()
                    return a
            for a in atual:
                a["valid_until"] = agora
            novo = Attribute(name=name, value=valor, basis=basis, valid_from=valid_from,
                             recorded_at=agora).to_dict()
            novo["provenance"] = _merge_provenance([], list(provenance))
            e["attributes"].append(novo)
            e["last_seen"] = agora
            self._reindex()
        return novo

    def upsert_relation(self, *, subject: str, predicate: str, object: str,
                        provenance: list, authority: str = "DETERMINISTIC",
                        basis: str = "OBSERVED", valid_from: Optional[float] = None,
                        valid_until: Optional[float] = None,
                        now: Optional[float] = None) -> dict:
        if authority not in _WRITE_AUTHORITY:
            raise AuthorityError(
                f"autoridade {authority!r} não pode criar relações; usa propose_relation()")
        if predicate not in PREDICATE:
            raise RelationError(f"predicado desconhecido: {predicate}")
        if not provenance:
            raise RelationError("relação sem proveniência não é persistida")
        agora = _now(now)
        with self._transaction():
            s_id, o_id = self.resolve(subject), self.resolve(object)
            s, o = self.entities.get(s_id), self.entities.get(o_id)
            if s is None or o is None:
                raise RelationError("relação exige duas entidades existentes")
            dominio, contra = _PREDICATE_DOMAIN[predicate]
            if s["type"] not in dominio or o["type"] not in contra:
                raise RelationError(
                    f"{predicate} liga {sorted(dominio)} a {sorted(contra)}, "
                    f"não {s['type']} a {o['type']}")
            if _SCOPE_RANK[o["scope"]["level"]] < _SCOPE_RANK[s["scope"]["level"]]:
                raise ScopeError(
                    "uma relação não pode apontar para um scope mais restrito que o sujeito")
            rid = relation_id_for(s_id, predicate, o_id)
            r = self.relations.get(rid)
            if r is None:
                r = Relation(relation_id=rid, subject=s_id, predicate=predicate, object=o_id,
                             scope=dict(s["scope"]), basis=basis, first_seen=agora,
                             last_seen=agora, valid_from=valid_from,
                             valid_until=valid_until).to_dict()
                r["provenance"] = _merge_provenance([], list(provenance))
                self.relations[rid] = r
            else:
                if r["status"] == "FORGOTTEN":
                    raise AuthorityError("relação esquecida não é recriada silenciosamente")
                _merge_provenance(r["provenance"], list(provenance))
                r["last_seen"] = agora
                r["status"] = "ACTIVE"
                if valid_from is not None and r["valid_from"] is None:
                    r["valid_from"] = valid_from
                if valid_until is not None:
                    r["valid_until"] = valid_until
            self._reindex()
        return self.relations[rid]

    def close_relation(self, relation_id: str, *, authority: str,
                       reason: str = "", at: Optional[float] = None) -> dict:
        """Deixou de ser verdade. Não apaga: marca o fim da validade."""
        if authority not in _WRITE_AUTHORITY:
            raise AuthorityError(f"autoridade {authority!r} não pode fechar relações")
        with self._transaction():
            r = self.relations.get(relation_id)
            if r is None:
                raise KeyError(relation_id)
            r["valid_until"] = _now(at)
            r["tombstone"] = {"closed_at": _now(at), "authority": authority,
                              "reason": redact_secrets(reason)}
        return r

    def merge(self, winner_id: str, loser_id: str, *, authority: str,
              reason: str = "", now: Optional[float] = None) -> dict:
        """Fusão explícita. Um modelo nunca chega aqui; POSSIBLE_MATCH sozinho
        também não. A entidade absorvida fica com status MERGED e
        `merged_into` — nada é destruído, e as relações antigas continuam a
        apontar para o id antigo, resolvido em consulta."""
        if authority not in _WRITE_AUTHORITY:
            raise AuthorityError(f"autoridade {authority!r} não pode fundir entidades")
        agora = _now(now)
        with self._transaction():
            w_id, l_id = self.resolve(winner_id), self.resolve(loser_id)
            if w_id == l_id:
                return self.entities[w_id]
            w, l = self.entities.get(w_id), self.entities.get(l_id)
            if w is None or l is None:
                raise KeyError(winner_id if w is None else loser_id)
            veredicto = match(l, w)
            if w["type"] != l["type"]:
                raise ValueError("não se fundem entidades de tipos diferentes")
            if veredicto == "CONFLICT":
                raise ValueError("veredicto CONFLICT: incoerência de dados, não fusão")
            if veredicto == "DISTINCT" and authority != "USER":
                raise AuthorityError(
                    "entidades DISTINCT só podem ser fundidas por decisão explícita do utilizador")
            for nome in [l["canonical_name"], *l["aliases"]]:
                if _norm(nome) != _norm(w["canonical_name"]) and nome not in w["aliases"]:
                    w["aliases"].append(nome)
            _merge_provenance(w["provenance"], list(l["provenance"]))
            w["attributes"].extend(l["attributes"])
            w["first_seen"] = min(w["first_seen"], l["first_seen"])
            w["last_seen"] = max(w["last_seen"], agora)
            w["merge_history"].append({"absorbed": l_id, "at": agora, "authority": authority,
                                       "verdict": veredicto, "reason": redact_secrets(reason),
                                       "canonical_name": l["canonical_name"]})
            l["status"] = "MERGED"
            l["merged_into"] = w_id
            self._reindex()
        return self.entities[w_id]

    def set_scope(self, entity_id: str, scope: dict, *, authority: str,
                  reason: str = "", now: Optional[float] = None) -> dict:
        """Escalar scope (PRIVATE -> PROJECT -> GLOBAL) exige o utilizador. Um
        produtor determinístico pode restringir, nunca alargar."""
        if authority not in _WRITE_AUTHORITY:
            raise AuthorityError(f"autoridade {authority!r} não pode mudar scope")
        with self._transaction():
            eid = self.resolve(entity_id)
            e = self.entities.get(eid)
            if e is None:
                raise KeyError(entity_id)
            antes = dict(e["scope"])
            sobe = _SCOPE_RANK[scope["level"]] > _SCOPE_RANK[antes["level"]]
            if sobe and authority != "USER":
                raise ScopeError(
                    f"escalar {antes['level']} -> {scope['level']} exige autoridade USER")
            e["scope"] = dict(scope)
            e["scope_history"].append({"from": antes, "to": dict(scope), "at": _now(now),
                                       "authority": authority, "reason": redact_secrets(reason)})
            self._reindex()
        return e

    def deprecate(self, entity_id: str, *, authority: str, reason: str = "",
                  now: Optional[float] = None) -> dict:
        """Já não é relevante, mas continua a explicar o passado."""
        if authority not in _WRITE_AUTHORITY:
            raise AuthorityError(f"autoridade {authority!r} não pode depreciar entidades")
        with self._transaction():
            eid = self.resolve(entity_id)
            e = self.entities.get(eid)
            if e is None:
                raise KeyError(entity_id)
            e["status"] = "DEPRECATED"
            e["valid_until"] = _now(now)
            e["tombstone"] = {"deprecated_at": _now(now), "authority": authority,
                              "reason": redact_secrets(reason)}
            self._reindex()
        return e

    def forget(self, entity_id: str, *, authority: str, reason: str = "",
               now: Optional[float] = None) -> dict:
        """Esquecimento governado: o conteúdo desaparece, o rasto de auditoria
        fica. Continua a ser possível responder "isto existiu e foi apagado a
        pedido", que é precisamente o que um apagamento silencioso destrói."""
        if authority not in _WRITE_AUTHORITY:
            raise AuthorityError(f"autoridade {authority!r} não pode esquecer entidades")
        agora = _now(now)
        with self._transaction():
            eid = self.resolve(entity_id)
            e = self.entities.get(eid)
            if e is None:
                raise KeyError(entity_id)
            esqueleto = [{"type": p["type"], "source_quality": p["source_quality"],
                          "authority": p["authority"], "observed_at": p["observed_at"],
                          "source": "[FORGOTTEN]", "reference": "", "task_id": p.get("task_id", ""),
                          "detail": {}} for p in e["provenance"]]
            e["tombstone"] = {"forgotten_at": agora, "authority": authority,
                              "reason": redact_secrets(reason),
                              "attributes_removed": len(e["attributes"]),
                              "provenance_kept": len(esqueleto)}
            e["canonical_name"] = "[FORGOTTEN]"
            e["aliases"] = []
            e["attributes"] = []
            e["external_ref"] = ""
            e["provenance"] = esqueleto
            e["status"] = "FORGOTTEN"
            e["valid_until"] = agora
            for rid in list(self._out.get(eid, set()) | self._in.get(eid, set())):
                r = self.relations[rid]
                r["status"] = "FORGOTTEN"
                r["valid_until"] = agora
                r["tombstone"] = {"forgotten_at": agora, "authority": authority}
            self._reindex()
        return e

    # -- explicação -------------------------------------------------------
    def explain(self, entity_id: str, *, now: Optional[float] = None) -> dict:
        """Porque é que a LUNA acredita nisto — estruturado, a partir da
        proveniência real. Nunca prosa gerada por um modelo."""
        eid = self.resolve(entity_id)
        e = self.entities.get(eid)
        if e is None:
            return {"entity_id": entity_id, "known": False}
        st = epistemic_status(e, now=now)
        return {
            "entity_id": eid, "known": True, "type": e["type"],
            "canonical_name": e["canonical_name"], "aliases": list(e["aliases"]),
            "scope": dict(e["scope"]), "status": e["status"],
            "external_ref": e["external_ref"],
            "epistemic_status": st["status"], "confidence": st["confidence"],
            "freshness": st["freshness"], "verified": st["verified"],
            "supporting": st["supporting"],
            "temporal": temporal_state(e, now=now),
            "first_seen": e["first_seen"], "last_seen": e["last_seen"],
            "valid_from": e["valid_from"], "valid_until": e["valid_until"],
            "provenance": [{"type": p["type"], "source": p["source"],
                            "reference": p["reference"], "source_quality": p["source_quality"],
                            "authority": p["authority"], "observed_at": p["observed_at"],
                            "freshness": epistemic.freshness_of(p, now=now)}
                           for p in e["provenance"]],
            "attributes": self.current_attributes(eid, now=now),
            "relations": [{"predicate": r["predicate"], "object": r["object"],
                           "temporal": temporal_state(r, now=now),
                           "epistemic_status": epistemic_status(r, now=now)["status"]}
                          for r in self.neighbours(eid, direction="both",
                                                   only_current=False, now=now)],
            "merge_history": list(e["merge_history"]),
            "scope_history": list(e["scope_history"]),
            "tombstone": dict(e["tombstone"]),
        }

    def explain_relation(self, relation_id: str, *, now: Optional[float] = None) -> dict:
        r = self.relations.get(relation_id)
        if r is None:
            return {"relation_id": relation_id, "known": False}
        st = epistemic_status(r, now=now)
        s, o = self.get(r["subject"]), self.get(r["object"])
        return {
            "relation_id": relation_id, "known": True, "predicate": r["predicate"],
            "subject": r["subject"], "subject_name": s["canonical_name"] if s else "",
            "object": r["object"], "object_name": o["canonical_name"] if o else "",
            "scope": dict(r["scope"]), "status": r["status"],
            "epistemic_status": st["status"], "confidence": st["confidence"],
            "freshness": st["freshness"], "temporal": temporal_state(r, now=now),
            "valid_from": r["valid_from"], "valid_until": r["valid_until"],
            "provenance": [{"type": p["type"], "source": p["source"],
                            "source_quality": p["source_quality"],
                            "authority": p["authority"], "observed_at": p["observed_at"]}
                           for p in r["provenance"]],
            "tombstone": dict(r["tombstone"]),
        }


def store_for(config) -> WorldModelStore:
    return WorldModelStore(config.world_model_path)


# ---------------------------------------------------------------------------
# Propostas — a única porta por onde passa output de modelo
# ---------------------------------------------------------------------------
def propose_entity(*, type: str, canonical_name: str, scope: dict, source: str,
                   reason: str = "", task_id: str = "",
                   observed_at: Optional[float] = None) -> Proposal:
    """Um modelo mencionou uma entidade. Isto é uma proposta, não uma
    entidade: "o modelo falou nisto" não é razão para passar a existir."""
    return Proposal(kind="ENTITY", reason=reason,
                    payload={"type": type, "canonical_name": canonical_name,
                             "scope": dict(scope)},
                    provenance=provenance(type="MODEL_INFERENCE", source=source,
                                          source_quality="UNVERIFIED", authority="MODEL",
                                          task_id=task_id, observed_at=observed_at))


def propose_relation(*, subject: str, predicate: str, object: str, source: str,
                     reason: str = "", task_id: str = "",
                     observed_at: Optional[float] = None) -> Proposal:
    """"O serviço Y existe" e "o projeto X menciona Y" não fazem X depender de
    Y. Coocorrência e ordem cronológica não são relações: são hipóteses."""
    return Proposal(kind="RELATION", reason=reason,
                    payload={"subject": subject, "predicate": predicate, "object": object},
                    provenance=provenance(type="MODEL_INFERENCE", source=source,
                                          source_quality="UNVERIFIED", authority="MODEL",
                                          task_id=task_id, observed_at=observed_at))


def propose_merge(store: WorldModelStore, a_id: str, b_id: str, *, reason: str = "",
                  source: str = "model") -> Proposal:
    a, b = store.get(a_id), store.get(b_id)
    veredicto = match(a, b) if (a and b) else "DISTINCT"
    return Proposal(kind="MERGE", reason=reason or f"veredicto {veredicto}",
                    payload={"a": a_id, "b": b_id, "verdict": veredicto},
                    provenance=provenance(type="MODEL_INFERENCE", source=source,
                                          source_quality="UNVERIFIED", authority="MODEL"))


def accept(store: WorldModelStore, proposal: Proposal, *, authority: str,
           source_quality: str = "UNVERIFIED", reason: str = "") -> Any:
    """Aceitar uma proposta. `authority` é de quem aceita, e MODEL nunca pode
    aceitar a sua própria proposta — é esse o ponto todo.

    A proveniência guardada continua a dizer MODEL_INFERENCE quando foi um
    modelo a propor: quem confirmou foi o utilizador, mas o que o modelo viu
    não passou a ser observação directa por ter sido confirmado."""
    if authority not in _WRITE_AUTHORITY:
        raise AuthorityError("uma proposta de modelo não se aceita a si própria")
    p = dict(proposal.provenance)
    if authority == "USER":
        p = {**p, "authority": "USER", "source_quality": source_quality}
    if proposal.kind == "ENTITY":
        return store.upsert_entity(**proposal.payload, provenance=[p], authority=authority,
                                   basis="INFERRED")
    if proposal.kind == "RELATION":
        return store.upsert_relation(**proposal.payload, provenance=[p], authority=authority,
                                     basis="INFERRED")
    if proposal.kind == "MERGE":
        return store.merge(proposal.payload["a"], proposal.payload["b"],
                           authority=authority, reason=reason or proposal.reason)
    raise ValueError(f"proposta desconhecida: {proposal.kind}")


# ---------------------------------------------------------------------------
# Produtores — cada um ancorado num subsistema que já existe
# ---------------------------------------------------------------------------
def entity_from_project(store: WorldModelStore, identity, *,
                        now: Optional[float] = None) -> dict:
    """agent/project.py — o project_id já é determinístico e único por
    caminho."""
    sc = make_scope(Scope.PROJECT, identity.project_id)
    return store.upsert_entity(
        type="PROJECT", canonical_name=identity.project_id, scope=sc,
        external_ref=identity.project_id,
        provenance=[provenance(type="DETERMINISTIC_CHECK", source="project:resolve",
                               reference=identity.root, source_quality="DIRECT_OBSERVATION",
                               observed_at=now)], now=now)


def entities_from_world(store: WorldModelStore, snapshot, *,
                        now: Optional[float] = None) -> dict:
    """agent/world.py (M11) — máquinas, serviços e RUNS_ON.

    O snapshot é derivado e tem TTL; o que se persiste aqui é a ESTRUTURA
    (este serviço corre nesta máquina), que é estável, e a disponibilidade
    como ATRIBUTO com proveniência WORLD_OBSERVATION. O TTL de 30s do
    epistemic é que faz `temporal_state` devolver UNKNOWN em vez de fingir que
    um serviço visto ontem continua de pé."""
    agora = _now(now)
    sc = make_scope(Scope.GLOBAL)
    out = {"machines": [], "services": [], "relations": []}
    for mid, m in (snapshot.machines or {}).items():
        e = store.upsert_entity(
            type="MACHINE", canonical_name=mid, scope=sc, external_ref=f"machine:{mid}",
            provenance=[provenance(type="WORLD_OBSERVATION", source=f"world:machine:{mid}",
                                   reference=m.source, source_quality="DIRECT_OBSERVATION",
                                   observed_at=m.observed_at or agora)], now=agora)
        store.set_attribute(e["entity_id"], "availability", m.availability,
                            provenance=[provenance(type="WORLD_OBSERVATION",
                                                   source=f"world:machine:{mid}",
                                                   reference=m.source,
                                                   source_quality="DIRECT_OBSERVATION",
                                                   observed_at=m.observed_at or agora)],
                            now=agora)
        out["machines"].append(e)
    for sid, s in (snapshot.services or {}).items():
        e = store.upsert_entity(
            type="SERVICE", canonical_name=sid, scope=sc, external_ref=f"service:{sid}",
            provenance=[provenance(type="WORLD_OBSERVATION", source=f"world:service:{sid}",
                                   reference=s.source, source_quality="DIRECT_OBSERVATION",
                                   observed_at=s.observed_at or agora)], now=agora)
        store.set_attribute(e["entity_id"], "state", s.state,
                            provenance=[provenance(type="WORLD_OBSERVATION",
                                                   source=f"world:service:{sid}",
                                                   reference=s.source,
                                                   source_quality="DIRECT_OBSERVATION",
                                                   observed_at=s.observed_at or agora)],
                            now=agora)
        out["services"].append(e)
        for mid, m in (snapshot.machines or {}).items():
            if sid in _machine_services(mid):
                maquina = store.find(type="MACHINE", external_ref=f"machine:{mid}")
                if maquina:
                    out["relations"].append(store.upsert_relation(
                        subject=e["entity_id"], predicate="RUNS_ON",
                        object=maquina[0]["entity_id"],
                        provenance=[provenance(type="DETERMINISTIC_CHECK",
                                               source="world:_MACHINE_SERVICES",
                                               reference=f"{mid}:{sid}",
                                               source_quality="DIRECT_OBSERVATION",
                                               observed_at=agora)], now=agora))
    return out


def _machine_services(machine_id: str) -> tuple:
    from .world import _MACHINE_SERVICES
    return _MACHINE_SERVICES.get(machine_id, ())


def entity_from_artifact(store: WorldModelStore, artifact, *,
                         now: Optional[float] = None) -> dict:
    """agent/artifacts.py — a entidade REFERENCIA o artefacto. A linhagem
    (frame<-vídeo, áudio<-vídeo) fica onde já estava e lê-se com
    `lineage_of()`: duplicá-la aqui criaria uma segunda verdade sobre
    independência de fontes, que é exactamente o que M26 fechou."""
    d = artifact if isinstance(artifact, dict) else artifact.to_dict()
    sc = make_scope(Scope.PROJECT, d["project_id"]) if d.get("project_id") else make_scope(Scope.GLOBAL)
    return store.upsert_entity(
        type="ARTIFACT", canonical_name=d["name"], scope=sc, external_ref=d["id"],
        provenance=[provenance(type="DETERMINISTIC_CHECK", source="artifacts:register",
                               reference=d["rel_path"], source_quality="DIRECT_OBSERVATION",
                               task_id=d.get("task_id", ""),
                               observed_at=d.get("created_at"),
                               detail={"sha256": d.get("sha256", ""), "type": d.get("type", "")})],
        now=now)


def lineage_of(store: WorldModelStore, entity_id: str, artifact_store) -> list[dict]:
    """Linhagem lida do ArtifactStore, não do World Model. Uma só fonte de
    verdade para "isto derivou daquilo"."""
    e = store.get(entity_id)
    if not e or e["type"] != "ARTIFACT" or not e["external_ref"]:
        return []
    out, visto = [], set()
    atual = artifact_store.get(e["external_ref"])
    while atual is not None and atual.id not in visto:
        visto.add(atual.id)
        out.append({"artifact_id": atual.id, "name": atual.name,
                    "derivation": atual.derivation, "derived_from": atual.derived_from})
        atual = artifact_store.get(atual.derived_from) if atual.derived_from else None
    return out


def entity_from_document(store: WorldModelStore, *, document_id: str, path: str,
                         project_id: str, scope_level: str = Scope.PROJECT,
                         now: Optional[float] = None) -> dict:
    """agent/documents.py — o documento é uma entidade; o seu CONTEÚDO não
    entra aqui (fica nos chunks). Um documento é uma fonte, nunca uma
    autoridade: o que ele afirma passa por proposta."""
    sc = make_scope(scope_level, project_id) if scope_level != Scope.GLOBAL else make_scope(Scope.GLOBAL)
    return store.upsert_entity(
        type="DOCUMENT", canonical_name=Path(path).name, scope=sc, external_ref=document_id,
        provenance=[provenance(type="DOCUMENT", source="documents:ingest", reference=path,
                               source_quality="SECONDARY", observed_at=now)], now=now)


_PRIMACY_QUALITY = {"PRIMARY": "PRIMARY_SOURCE", "SECONDARY": "SECONDARY",
                    "AGGREGATOR": "UNVERIFIED", "UNKNOWN": "UNKNOWN"}


def entity_from_source(store: WorldModelStore, source, *,
                       now: Optional[float] = None) -> dict:
    """agent/research.py (M25) — uma fonte web/externa. A qualidade vem do
    `primacy` que M25 já determinou, e `observed_at` é a data de PUBLICAÇÃO
    quando conhecida, para que a frescura não minta."""
    d = source if isinstance(source, dict) else source.to_dict()
    return store.upsert_entity(
        type="SOURCE", canonical_name=d.get("title") or d["canonical"],
        scope=make_scope(Scope.GLOBAL), external_ref=d["source_id"],
        aliases=[d["canonical"]],
        provenance=[provenance(type="WEB_SOURCE", source=d["canonical"],
                               reference=d.get("publisher", ""),
                               source_quality=_PRIMACY_QUALITY.get(d.get("primacy", "UNKNOWN"),
                                                                   "UNKNOWN"),
                               observed_at=d.get("published_at") or d.get("retrieved_at") or now)],
        now=now)


def entity_from_skill(store: WorldModelStore, skill, *, now: Optional[float] = None) -> dict:
    """agent/skills.py — uma skill ACTIVE é uma capacidade real do sistema."""
    d = skill if isinstance(skill, dict) else skill.payload()
    sid = d.get("skill_id") or d.get("id", "")
    pid = d.get("project_id", "")
    nivel = d.get("scope", Scope.PROJECT)
    sc = make_scope(Scope.GLOBAL) if nivel == Scope.GLOBAL else make_scope(nivel, pid)
    return store.upsert_entity(
        type="SKILL", canonical_name=d["name"], scope=sc, external_ref=sid,
        provenance=[provenance(type="DETERMINISTIC_CHECK", source="skills:registry",
                               reference=sid, source_quality="DIRECT_OBSERVATION",
                               observed_at=now, detail={"status": d.get("status", "")})],
        now=now)


def entity_from_tool(store: WorldModelStore, name: str, info: dict, *,
                     now: Optional[float] = None) -> dict:
    """agent/world.py tool_availability() — ferramentas realmente registadas."""
    return store.upsert_entity(
        type="TOOL", canonical_name=name, scope=make_scope(Scope.GLOBAL),
        external_ref=f"tool:{name}",
        provenance=[provenance(type="DETERMINISTIC_CHECK", source="world:tool_availability",
                               reference=info.get("source", ""),
                               source_quality="DIRECT_OBSERVATION", observed_at=now,
                               detail={"risk": info.get("risk", "")})], now=now)


def person_from_user(store: WorldModelStore, name: str, *, project_id: str,
                     task_id: str = "", now: Optional[float] = None) -> dict:
    """A ÚNICA forma de uma pessoa entrar no World Model: o utilizador dizê-lo
    explicitamente. Nenhum documento, página, transcrição ou imagem cria
    pessoas."""
    return store.upsert_entity(
        type="PERSON", canonical_name=name, scope=make_scope(Scope.PROJECT, project_id),
        authority="USER",
        provenance=[provenance(type="USER_STATEMENT", source="user:statement",
                               source_quality="RELIABLE_SECONDARY", authority="USER",
                               task_id=task_id, observed_at=now)], now=now)


def relation_from_user(store: WorldModelStore, *, subject: str, predicate: str,
                       object: str, task_id: str = "", now: Optional[float] = None) -> dict:
    """Declaração do utilizador. USER_STATEMENT, nunca FACT: o utilizador pode
    estar desactualizado, e uma afirmação ambígua não vira facto permanente por
    ter sido dita."""
    return store.upsert_relation(
        subject=subject, predicate=predicate, object=object, authority="USER",
        provenance=[provenance(type="USER_STATEMENT", source="user:statement",
                               source_quality="RELIABLE_SECONDARY", authority="USER",
                               task_id=task_id, observed_at=now)], now=now)


# Só desfechos que M20 já considera fiáveis produzem estrutura. Uma execução
# UNVERIFIED não prova que o projeto usa a ferramenta: prova que a chamou.
_OUTCOME_TRUST_OK = frozenset({"VERIFIED_SUCCESS", "VERIFIED_PARTIAL"})


def relations_from_outcome(store: WorldModelStore, record: dict, *, project_id: str,
                           tools: list, now: Optional[float] = None) -> list[dict]:
    """agent/outcome_learning.py (M20) — USES a partir de execuções que
    aconteceram mesmo. Não é um sistema de aprendizagem novo: lê o registo que
    M20 já produz (`trust`/`task_status`) e a lista real de tools da Task, e
    transforma isso em estrutura."""
    if record.get("trust") not in _OUTCOME_TRUST_OK:
        return []
    if record.get("task_status") != "COMPLETED":
        return []
    projeto = store.find(type="PROJECT", external_ref=project_id)
    if not projeto:
        return []
    agora = _now(now)
    out = []
    for nome in dict.fromkeys(tools or []):
        alvo = store.find(type="TOOL", external_ref=f"tool:{nome}")
        if not alvo:
            continue
        out.append(store.upsert_relation(
            subject=projeto[0]["entity_id"], predicate="USES", object=alvo[0]["entity_id"],
            provenance=[provenance(type="TOOL_RESULT", source="outcome_learning:record",
                                   reference=record.get("task_id", ""),
                                   source_quality="DIRECT_OBSERVATION", observed_at=agora)],
            now=agora))
    return out


def find_by_ref_or_name(store: WorldModelStore, ref: str) -> Optional[dict]:
    """Resolve uma referência solta (entity_id, `service:QDRANT`, ou só um
    nome) para uma entidade. M28 recebe referências de dependência vindas de
    propostas de decomposição, onde o formato exacto não está garantido.

    Devolve None quando não encontra — e None significa DESCONHECIDO, que em
    M28 nunca vira READY. Nunca cria entidade nenhuma: consultar não é
    produzir."""
    if not ref:
        return None
    directa = store.get(ref)
    if directa is not None:
        return directa
    for tipo in ENTITY_TYPE:
        achado = store.find(type=tipo, external_ref=ref)
        if achado:
            return achado[0]
    for tipo in ENTITY_TYPE:
        achado = store.find(type=tipo, external_ref=f"{tipo.lower()}:{ref}")
        if achado:
            return achado[0]
    alvo = _norm(ref)
    candidatos = [e for e in store.entities.values()
                  if e["status"] == "ACTIVE" and _norm(e["canonical_name"]) == alvo]
    return sorted(candidatos, key=lambda e: -e["last_seen"])[0] if candidatos else None


def attribute_from_failure(store: WorldModelStore, *, service_id: str, failure_class: str,
                           task_id: str = "", now: Optional[float] = None) -> Optional[dict]:
    """agent/failure_intelligence.py (M19) — uma falha de infraestrutura sobre
    um serviço é observação directa de que ele não está bem, e o planeador
    precisa disso antes de contar com ele."""
    alvo = store.find(type="SERVICE", external_ref=f"service:{service_id}")
    if not alvo:
        return None
    return store.set_attribute(
        alvo[0]["entity_id"], "state", "DOWN",
        provenance=[provenance(type="TOOL_RESULT", source="failure_intelligence:observed",
                               reference=failure_class, source_quality="DIRECT_OBSERVATION",
                               task_id=task_id, observed_at=now)], now=now)


# ---------------------------------------------------------------------------
# Consumidores — sempre delimitados e sempre dentro do scope
# ---------------------------------------------------------------------------
_CONTEXT_LIMIT = 12


def context_entries(store: WorldModelStore, *, project_id: str,
                    limit: int = _CONTEXT_LIMIT, now: Optional[float] = None) -> list[dict]:
    """O que vai para o prompt: entidades do projeto (e GLOBAL) com estado
    corrente, em linhas curtas. Nunca o modelo inteiro, nunca entidades de
    outros projetos, nunca conteúdo de documentos."""
    ids = set(store._by_scope.get(scope_key(make_scope(Scope.PROJECT, project_id)), ()))
    ids |= set(store._by_scope.get(scope_key(make_scope(Scope.GLOBAL)), ()))
    vivos = [store.entities[i] for i in ids if store.entities[i]["status"] == "ACTIVE"]
    vivos.sort(key=lambda e: (_STATUS_RANK[e["status"]], -e["last_seen"]))
    out = []
    for e in vivos:
        if len(out) >= limit:
            break
        st = epistemic_status(e, now=now)
        rels = store.neighbours(e["entity_id"], direction="out", only_current=True, now=now)
        attrs = store.current_attributes(e["entity_id"], now=now)
        # Uma entidade que só diz "existo" não informa nada que o prompt já não
        # tenha, e ocupa orçamento. Só entra quem traz relação, atributo ou um
        # estado que valha a pena avisar (parado, desconhecido, em conflito).
        notavel = temporal_state(e, now=now) != "CURRENT" or st["status"] == "CONFLICTING"
        if not rels and not attrs and not notavel:
            continue
        out.append({
            "text": f"{e['type']} {e['canonical_name']}: {st['status']}, {st['freshness']}",
            "entity_id": e["entity_id"], "type": e["type"], "name": e["canonical_name"],
            "scope": e["scope"]["level"], "epistemic_status": st["status"],
            "freshness": st["freshness"], "temporal": temporal_state(e, now=now),
            "relations": [f"{r['predicate']} {store.get(r['object'])['canonical_name']}"
                          for r in rels if store.get(r["object"])],
            "attributes": {k: v["value"] for k, v in attrs.items()},
            "source": "world_model",
        })
    return out


def context_blocks(store: WorldModelStore, *, project_id: str,
                   limit: int = _CONTEXT_LIMIT, now: Optional[float] = None) -> list[dict]:
    """A mesma informação na forma que o Context Compiler já consome (tier +
    label + text + sources). Um único bloco WARM: cai inteiro quando o
    orçamento aperta, em vez de ficar meio mundo pela frente.

    WARM e não HOT porque o World Model é contexto, não objectivo: o que nunca
    pode ser cortado é o goal do Executive."""
    entradas = context_entries(store, project_id=project_id, limit=limit, now=now)
    if not entradas:
        return []
    linhas = []
    for e in entradas:
        rel = f" ({'; '.join(e['relations'])})" if e["relations"] else ""
        at = f" [{', '.join(f'{k}={v}' for k, v in e['attributes'].items())}]" \
            if e["attributes"] else ""
        linhas.append(f"- {e['text']}{at}{rel}")
    return [{"tier": "WARM", "label": "WORLD_MODEL",
             "text": "### MODELO DO MUNDO\n" + "\n".join(linhas),
             "sources": [{"source": "world_model", "chunk_id": e["entity_id"]}
                         for e in entradas]}]


def planning_facts(store: WorldModelStore, *, project_id: str,
                   now: Optional[float] = None) -> dict:
    """O que o planeador (M16) precisa: de que é que este projeto depende, o
    que é que está a funcionar, e o que é que é simplesmente desconhecido.

    UNKNOWN não é o mesmo que disponível, e é por isso que aparece numa lista
    separada em vez de ser optimisticamente contado como bom."""
    projeto = store.find(type="PROJECT", external_ref=project_id)
    if not projeto:
        return {"project_id": project_id, "known": False, "dependencies": [],
                "blocked": [], "unknown": []}
    eid = projeto[0]["entity_id"]
    deps, bloqueados, desconhecidos = [], [], []
    for r in store.neighbours(eid, direction="out", only_current=False, now=now):
        if r["predicate"] not in ("DEPENDS_ON", "USES"):
            continue
        alvo = store.get(r["object"])
        if not alvo or alvo["status"] == "FORGOTTEN":
            continue
        estado = temporal_state(r, now=now)
        attrs = store.current_attributes(alvo["entity_id"], now=now)
        saude = attrs.get("state") or attrs.get("availability") or {}
        info = {"entity_id": alvo["entity_id"], "name": alvo["canonical_name"],
                "type": alvo["type"], "predicate": r["predicate"],
                "relation_temporal": estado,
                "relation_status": epistemic_status(r, now=now)["status"],
                "state": saude.get("value", ""), "state_temporal": saude.get("temporal", "UNKNOWN")}
        if estado == "ENDED":
            continue
        deps.append(info)
        if info["state"] in ("DOWN", "UNAVAILABLE"):
            bloqueados.append(info)
        elif estado == "UNKNOWN" or (alvo["type"] in _HEALTH_TYPES
                                     and (info["state_temporal"] == "UNKNOWN"
                                          or not info["state"])):
            desconhecidos.append(info)
    return {"project_id": project_id, "known": True, "dependencies": deps,
            "blocked": bloqueados, "unknown": desconhecidos}


def duplicate_of_world_model(store: WorldModelStore, *, subject: str, project_id: str,
                             type: str = "FACT") -> Optional[dict]:
    """Separação de posse com a memória (M14): estrutura é do World Model,
    texto é da memória. Se um candidato a memória é apenas "existe uma
    entidade com este nome", já está representado aqui e guardá-lo outra vez
    cria duas verdades que divergem."""
    if type not in ("FACT", "PROJECT_STATE"):
        return None
    for nivel in (Scope.PROJECT, Scope.GLOBAL):
        sc = make_scope(nivel, project_id) if nivel != Scope.GLOBAL else make_scope(Scope.GLOBAL)
        for tipo in ENTITY_TYPE:
            achado = store.find(type=tipo, name=subject, scope=sc)
            if achado:
                return achado[0]
    return None
