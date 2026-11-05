"""Mission layer — camada de COMPOSIÇÃO, não um sistema novo.

A auditoria (2026-10-07) provou que os mecanismos que uma "Mission" precisa já
existem, assinados por HMAC: `AuthorizationScope` (authorization.py) delimita
alvos de rede/domínios/paths/risco/capacidades/expiry e tem linhagem monotónica
(`derive`); `TaskBudget` (budget.py) limita tempo/passos/tokens/llm/replans. A
`Autonomy` (contracts.py) e a `PolicyEngine` (policy.py) decidem a natureza de
cada acção. Reescrever isso tudo num módulo paralelo seria duplicação pura.

Esta camada acrescenta SÓ o que não existia e amarra o resto:

  1. identidade e objectivo — um `mission_id` persistente e auditável que DECLARA
     um objectivo e uma linhagem (`parent_mission`), coisa que scope/budget (por
     task) não fazem;
  2. allow-list de tools POR NOME — o scope restringe por *capability*, não por
     nome de tool; `allowed_tools` fecha essa dimensão (§11, §16);
  3. `data_scope` — rótulo explícito e auditado da classe de dados autorizada;
  4. lifecycle `begin/end/verify` e o kill-switch `AI_MISSIONS=0`.

INV-3 (a Mission LIMITA autonomia): o gate só ESTREITA. Nunca converte DENY em
ALLOW, nunca anula `human_only`, nunca alarga a decisão da PolicyEngine nem do
scope. `CONFIRM->ALLOW` é exclusivamente trabalho do `AuthorizationScope` (que
tem autoria humana via `--authorize`); a Mission não reduz fricção, só a aumenta
quando o objectivo assim o exige. Composição, não segunda policy.

Integridade: a mesma chave por instalação do scope (`authorization.scope_key`),
fora do JSON da task. Um registo de missão editado à mão (ou proposto por um
modelo/skill/memória) não tem assinatura válida -> rejeitado, fail-closed.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import time
import uuid
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Optional

from .authorization import scope_key, _parse_ttl

# TTL de missão: mesmos limites do scope (nada eterno).
DEFAULT_TTL_SECONDS = 3600
MAX_TTL_SECONDS = 30 * 24 * 3600

# veredictos do gate (espelham IN_SCOPE/OUT_OF_SCOPE da authorization)
IN_MISSION = "IN_MISSION"
OUT_OF_MISSION = "OUT_OF_MISSION"

# kill-switch: AI_MISSIONS=0 desliga toda a verificação baseada em Mission.
# Qualquer outro valor (ou ausência) mantém o comportamento normal.
_KILL_VALUES = frozenset({"0", "false", "no", "off", "nao", "não"})


def missions_enabled() -> bool:
    """False quando AI_MISSIONS está explicitamente desligado. O gate respeita
    isto e passa a decisão da policy inalterada (desligar um runtime autónomo de
    missão sem recompilar nada)."""
    return os.environ.get("AI_MISSIONS", "").strip().lower() not in _KILL_VALUES


class MissionError(ValueError):
    """Spec de missão inválida (origem humana) ou derivação que alarga o pai."""


# ---------------------------------------------------------------------------
# MissionSpec — registo imutável e assinado
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class MissionSpec:
    mission_id: str
    objective: str                              # o QUÊ, em texto humano (auditado)
    allowed_tools: frozenset = field(default_factory=frozenset)  # vazio = sem restrição por nome
    data_scope: str = ""                        # rótulo da classe de dados (auditado)
    parent_mission: str = ""                    # linhagem; "" = raiz
    created_at: float = 0.0
    expires_at: float = 0.0
    # referências (não cópias) às autoridades que a Mission compõe. A verificação
    # cruzada vive no runtime/CLI (que têm a chave e a task); aqui só se guarda a
    # amarração para auditoria e para o `verify`.
    scope_id: str = ""
    budget_id: str = ""
    audit_context: dict = field(default_factory=dict)
    fingerprint: str = ""
    signature: str = ""

    # -- integridade ----------------------------------------------------
    def _content(self) -> bytes:
        return json.dumps({
            "v": 1,
            "mission_id": self.mission_id,
            "objective": self.objective,
            "allowed_tools": sorted(self.allowed_tools),
            "data_scope": self.data_scope,
            "parent_mission": self.parent_mission,
            "created_at": self.created_at,
            "expires_at": self.expires_at,
            "scope_id": self.scope_id,
            "budget_id": self.budget_id,
            "audit_context": _canon(self.audit_context),
        }, sort_keys=True, separators=(",", ":")).encode()

    def _signed(self, key: bytes) -> "MissionSpec":
        canon = self._content()
        return replace(self,
                       fingerprint=hashlib.sha256(canon).hexdigest()[:32],
                       signature=hmac.new(key, canon, hashlib.sha256).hexdigest())

    def verify(self, key: bytes) -> tuple:
        """(ok, motivo). Qualquer mutação do conteúdo ou chave errada falha —
        fail-closed. NÃO verifica expiry (isso é `is_expired`, decidido no gate
        por operação, tal como no scope)."""
        canon = self._content()
        if hashlib.sha256(canon).hexdigest()[:32] != self.fingerprint:
            return False, "fingerprint não corresponde ao conteúdo"
        expected = hmac.new(key, canon, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, self.signature or ""):
            return False, "assinatura inválida (conteúdo adulterado ou chave errada)"
        return True, ""

    def is_expired(self, now: Optional[float] = None) -> bool:
        return (now if now is not None else time.time()) >= self.expires_at

    def allows_tool(self, tool_name: str) -> bool:
        """allow-list vazia = sem restrição por nome; caso contrário só os nomes
        declarados correm."""
        return not self.allowed_tools or tool_name in self.allowed_tools

    # -- serialização ---------------------------------------------------
    def to_dict(self) -> dict:
        return {
            "mission_id": self.mission_id, "objective": self.objective,
            "allowed_tools": sorted(self.allowed_tools), "data_scope": self.data_scope,
            "parent_mission": self.parent_mission,
            "created_at": self.created_at, "expires_at": self.expires_at,
            "scope_id": self.scope_id, "budget_id": self.budget_id,
            "audit_context": dict(self.audit_context),
            "fingerprint": self.fingerprint, "signature": self.signature,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "MissionSpec":
        return cls(
            mission_id=str(d["mission_id"]), objective=str(d.get("objective", "")),
            allowed_tools=frozenset(str(t) for t in d.get("allowed_tools", ())),
            data_scope=str(d.get("data_scope", "")),
            parent_mission=str(d.get("parent_mission", "")),
            created_at=float(d["created_at"]), expires_at=float(d["expires_at"]),
            scope_id=str(d.get("scope_id", "")), budget_id=str(d.get("budget_id", "")),
            audit_context=dict(d.get("audit_context", {})),
            fingerprint=str(d.get("fingerprint", "")), signature=str(d.get("signature", "")))

    def audit_fields(self) -> dict:
        """Campos para o event log. Nunca a assinatura completa (só a fingerprint)."""
        return {
            "mission_id": self.mission_id, "objective": self.objective[:200],
            "allowed_tools": sorted(self.allowed_tools), "data_scope": self.data_scope,
            "parent_mission": self.parent_mission, "fingerprint": self.fingerprint,
            "expires_at": self.expires_at,
        }

    # -- derivação monotónica (sub-missão) ------------------------------
    def derive(self, *, key: bytes, mission_id: Optional[str] = None,
               objective: Optional[str] = None, allowed_tools=None,
               data_scope: Optional[str] = None, ttl: Optional[float] = None,
               now: Optional[float] = None) -> "MissionSpec":
        """Sub-missão IGUAL ou MAIS ESTREITA, ligada a este pai. Alargar a
        allow-list de tools ou a expiry levanta MissionError (monotonicidade
        provada, não assumida — §16: child mission exceeding parent)."""
        now = now if now is not None else time.time()
        c_tools = (frozenset(str(t) for t in allowed_tools)
                   if allowed_tools is not None else self.allowed_tools)
        c_expires = round(now, 3) + float(ttl) if ttl is not None else self.expires_at
        # tools: pai vazio = universal (filho pode restringir); pai restrito exige
        # filho subconjunto e não-vazio (vazio = universal = alargar).
        if self.allowed_tools:
            if not c_tools or not c_tools <= self.allowed_tools:
                raise MissionError("allow-list de tools da sub-missão alarga a do pai")
        if c_expires > self.expires_at:
            raise MissionError("expiry da sub-missão é posterior à do pai")
        child = MissionSpec(
            mission_id=mission_id or f"{self.mission_id}~{uuid.uuid4().hex[:6]}",
            objective=objective if objective is not None else self.objective,
            allowed_tools=frozenset(c_tools),
            data_scope=data_scope if data_scope is not None else self.data_scope,
            parent_mission=self.mission_id,
            created_at=round(now, 3), expires_at=c_expires,
            scope_id=self.scope_id, budget_id=self.budget_id,
            audit_context=dict(self.audit_context),
            fingerprint="", signature="")
        return child._signed(key)


def _canon(d) -> dict:
    """Canónico estável do audit_context (só escalares; nunca objectos)."""
    if not isinstance(d, dict):
        return {}
    out = {}
    for k in sorted(str(x) for x in d):
        v = d[k]
        out[str(k)] = v if isinstance(v, (str, int, float, bool)) or v is None else str(v)
    return out


# ---------------------------------------------------------------------------
# Gate por operação — PURO, a seguir ao scope_gate
# ---------------------------------------------------------------------------
@dataclass
class MissionGate:
    status: str                 # IN_MISSION | OUT_OF_MISSION
    decision: object            # PolicyResult a aplicar quando IN_MISSION
    reason: str = ""
    detail: dict = field(default_factory=dict)


def mission_gate(mission: Optional[MissionSpec], policy_result, spec, args: dict,
                 *, now: Optional[float] = None) -> MissionGate:
    """Autoridade de Mission, PURA, a seguir ao AuthorizationScope. Só ESTREITA:

      - kill-switch OFF ou sem missão -> decisão inalterada;
      - DENY -> inalterado (soberano);
      - tool fora da allow-list -> OUT_OF_MISSION (pára, exige humano);
      - missão expirada -> OUT_OF_MISSION;
      - caso contrário -> decisão inalterada (NUNCA converte CONFIRM->ALLOW).
    """
    from .contracts import Decision
    if mission is None or not missions_enabled():
        return MissionGate(IN_MISSION, policy_result)
    if policy_result.decision == Decision.DENY:
        return MissionGate(IN_MISSION, policy_result)   # DENY soberano
    tool = getattr(spec, "name", "")
    if mission.is_expired(now):
        return MissionGate(OUT_OF_MISSION, policy_result,
                           f"MISSION_EXPIRED: expirou em {mission.expires_at}",
                           {"tool": tool, "mission_id": mission.mission_id,
                            "fingerprint": mission.fingerprint, "code": "MISSION_EXPIRED"})
    if not mission.allows_tool(tool):
        return MissionGate(OUT_OF_MISSION, policy_result,
                           f"tool {tool!r} fora da allow-list da missão {sorted(mission.allowed_tools)}",
                           {"tool": tool, "mission_id": mission.mission_id,
                            "fingerprint": mission.fingerprint, "code": "TOOL_NOT_ALLOWED"})
    # dentro da missão: a decisão da policy/scope mantém-se EXACTAMENTE. A Mission
    # nunca reduz fricção (INV-3): não há ramo CONFIRM->ALLOW aqui.
    return MissionGate(IN_MISSION, policy_result)


# ---------------------------------------------------------------------------
# Construção a partir da CLI — origem humana (gramática do scope)
# ---------------------------------------------------------------------------
def parse_spec(spec_str: str) -> dict:
    """`chave=val;chave=val`. Chaves: objective, tools, data, ttl, id, parent.
    Determinística, sem LLM (mesma gramática do `authorization.parse_spec`)."""
    out = {"objective": "", "tools": set(), "data": "", "ttl": None,
           "id": "", "parent": ""}
    known = set(out)
    for part in spec_str.split(";"):
        part = part.strip()
        if not part:
            continue
        if "=" not in part:
            raise MissionError(f"segmento sem '=': {part!r}")
        k, _, v = part.partition("=")
        k, v = k.strip().lower(), v.strip()
        if k not in known:
            raise MissionError(f"chave desconhecida: {k!r} (válidas: {sorted(known)})")
        if k == "tools":
            out["tools"] |= {x.strip() for x in v.split(",") if x.strip()}
        elif k == "ttl":
            out["ttl"] = _parse_ttl(v)
        else:
            out[k] = v
    if not out["objective"]:
        raise MissionError("missão sem objectivo: declara objective=...")
    return out


def build_from_cli(spec_str: str, *, config, scope_id: str = "", budget_id: str = "",
                   parent: Optional["MissionSpec"] = None,
                   audit_context: Optional[dict] = None,
                   now: Optional[float] = None) -> MissionSpec:
    """Constrói e assina uma missão a partir de `ai session begin --mission SPEC`.
    Se `parent` for dado, deriva monotonicamente (a sub-missão não alarga o pai)."""
    p = parse_spec(spec_str)
    now = now if now is not None else time.time()
    ttl = p["ttl"] if p["ttl"] is not None else DEFAULT_TTL_SECONDS
    key = scope_key(config)
    if parent is not None:
        return parent.derive(key=key, mission_id=p["id"] or None,
                             objective=p["objective"],
                             allowed_tools=(p["tools"] or None),
                             data_scope=(p["data"] or None), ttl=ttl, now=now)
    mission = MissionSpec(
        mission_id=p["id"] or f"mission-{uuid.uuid4().hex[:8]}",
        objective=p["objective"],
        allowed_tools=frozenset(p["tools"]),
        data_scope=p["data"], parent_mission="",
        created_at=round(now, 3), expires_at=round(now + ttl, 3),
        scope_id=scope_id, budget_id=budget_id,
        audit_context=_canon(audit_context or {}),
        fingerprint="", signature="")
    return mission._signed(key)


# ---------------------------------------------------------------------------
# Ligação da missão à task (snapshot imutável no checkpoint)
# ---------------------------------------------------------------------------
def bind_task(task, config) -> Optional["MissionSpec"]:
    """Liga a missão activa à task no momento da criação.

    O checkpoint da task guarda a MissionSpec assinada; trocar a missão activa
    noutra sessão não muda a autoridade de uma task já criada. Tasks antigas
    sem `mission_bound` mantêm o fallback de sessão (compatibilidade).
    """
    mission = load_active(config)
    if not isinstance(task.context, dict):
        task.context = {}
    task.context["mission_bound"] = True
    task.context["mission"] = mission.to_dict() if mission is not None else None
    return mission


def _invalid_binding_mission() -> MissionSpec:
    # Missão impossível: expirada e sem tools. Faz o gate parar a task em vez
    # de voltar silenciosamente à policy mais ampla.
    return MissionSpec(
        mission_id="INVALID-BINDING", objective="invalid mission binding",
        allowed_tools=frozenset(), data_scope="", parent_mission="",
        created_at=0.0, expires_at=0.0, fingerprint="", signature="")


def resolve_for_task(task, config) -> Optional[MissionSpec]:
    """Missão efectiva de uma execução.

    - task criada pelo TaskManager: snapshot assinado (ou ausência explícita);
    - task legada/directa: missão activa da sessão, como antes.

    Um snapshot presente mas inválido/adulterado devolve uma missão expirada
    artificial: falha fechado, nunca promove para a policy de baseline.
    """
    ctx = task.context if isinstance(task.context, dict) else {}
    if not ctx.get("mission_bound"):
        return load_active(config)
    raw = ctx.get("mission")
    if not raw:
        return None
    try:
        mission = MissionSpec.from_dict(dict(raw))
        ok, _ = mission.verify(scope_key(config))
    except (KeyError, TypeError, ValueError):
        return _invalid_binding_mission()
    return mission if ok else _invalid_binding_mission()


# ---------------------------------------------------------------------------
# Persistência durável + sessão activa (ai session begin/end/verify)
# ---------------------------------------------------------------------------
_ID_OK = re.compile(r"^[A-Za-z0-9._~-]{1,128}$")


def _missions_dir(config) -> Path:
    d = Path(config.state_root) / "missions"
    if d.is_symlink():
        raise MissionError("diretório de missões é um symlink: recusado")
    d.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(d, 0o700)
    except OSError:
        pass
    return d


def save(mission: MissionSpec, config) -> Path:
    """Grava o registo assinado em state_root/missions/<id>.json (escrita atómica)."""
    if not _ID_OK.match(mission.mission_id):
        raise MissionError(f"mission_id inválido: {mission.mission_id!r}")
    d = _missions_dir(config)
    path = d / f"{mission.mission_id}.json"
    tmp = d / f".{mission.mission_id}.{uuid.uuid4().hex[:8]}.tmp"
    data = json.dumps(mission.to_dict(), ensure_ascii=False, sort_keys=True).encode()
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(str(tmp), str(path))
    return path


def load(mission_id: str, config) -> Optional[MissionSpec]:
    if not _ID_OK.match(mission_id):
        raise MissionError(f"mission_id inválido: {mission_id!r}")
    path = _missions_dir(config) / f"{mission_id}.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    return MissionSpec.from_dict(raw)


def set_active(mission_id: str, config) -> None:
    if not _ID_OK.match(mission_id):
        raise MissionError(f"mission_id inválido: {mission_id!r}")
    d = _missions_dir(config)
    tmp = d / f".active.{uuid.uuid4().hex[:8]}.tmp"
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(json.dumps({"mission_id": mission_id}).encode())
        f.flush()
        os.fsync(f.fileno())
    os.replace(str(tmp), str(d / "active.json"))


def clear_active(config) -> None:
    try:
        (_missions_dir(config) / "active.json").unlink()
    except FileNotFoundError:
        pass


def active_id(config) -> str:
    try:
        raw = json.loads((_missions_dir(config) / "active.json").read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return ""
    return str(raw.get("mission_id", ""))


def load_active(config) -> Optional[MissionSpec]:
    """A missão activa VERIFICADA (assinatura). Kill-switch OFF -> None (como se
    não houvesse missão). Assinatura inválida -> None + não engana (fail-closed:
    o runtime trata None como ausência, o `verify` da CLI reporta o motivo)."""
    if not missions_enabled():
        return None
    mid = active_id(config)
    if not mid:
        return None
    mission = load(mid, config)
    if mission is None:
        return None
    ok, _ = mission.verify(scope_key(config))
    return mission if ok else None
