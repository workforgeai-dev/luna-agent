"""LUNA EXECUTION BUDGET (L4.1): orçamento CUMULATIVO por task + telemetria
determinística de execução.

Fronteira de autoridade (brief L4.1, secção 2) — três autoridades SEPARADAS,
nenhuma substitui outra:

    AuthorizationScope  -> autoriza a OPERAÇÃO (alvo/raiz/risco/capacidade).
    PolicyEngine        -> decide se uma AÇÃO concreta é permitida.
    Budget (este módulo)-> decide se ainda EXISTEM RECURSOS para continuar.

`AuthorizationScope ALLOW != budget infinito`; `budget disponível != Policy
ALLOW`. O budget nunca aumenta autoridade: não autoriza nada, só SUBTRAI. O
modelo NUNCA é autoridade sobre o budget — não existe API in-process para
alargar um limite; alargar é um novo ato humano explícito e auditável
(`--budget` na CLI), com a MESMA integridade do L3 (assinatura HMAC pela
chave por instalação, reusada de `authorization.scope_key`).

Propriedades (brief, secção 2): cumulativo por task, persistente, determinístico,
auditável, monotónico, independente do modelo e do interaction mode, incapaz de
aumentar autoridade. Consumo vem só de EXECUÇÃO REAL — nunca de texto do modelo,
planos hipotéticos, simulação/rehearsal, ou tool calls que não chegaram a correr
(secção 6)."""
from __future__ import annotations

import re
import time
import uuid
from dataclasses import dataclass, replace
from typing import Optional

from . import authorization

# None = dimensão sem limite declarado (não se aplica). Reservado para clareza.
UNLIMITED = None
DIMENSIONS = ("elapsed_seconds", "steps", "llm_calls", "tokens",
              "replans", "tool_executions", "writes", "network_requests")
# §23: eixos aplicados POR ACÇÃO (effect_refused), não no topo do loop: com o eixo
# no limite as leituras continuam; a primeira acção desse tipo é recusada e pára a task.
EFFECT_DIMENSIONS = ("writes", "network_requests")
# estado explícito de uma dimensão que NÃO se consegue medir com confiança
# (ex.: tokens quando o backend LLM não devolve `usage`). Nunca se inventa um
# número — uma dimensão UNAVAILABLE não esgota nem bloqueia (brief, secção 3).
UNAVAILABLE = "UNAVAILABLE"


class BudgetError(ValueError):
    """Spec de budget inválido vindo da CLI (origem humana)."""


@dataclass(frozen=True)
class TaskBudget:
    """Orçamento assinado ligado a UMA task. Os LIMITES são imutáveis (só um
    novo ato humano os muda); o consumo persistido (elapsed/llm/tokens) é
    dobrado pelo `BudgetTracker` a cada checkpoint e re-assinado — as restantes
    dimensões (steps/replans/tool_executions) derivam de `task.steps`, que já é
    estado autoritativo e cumulativo, por isso NÃO são persistidas aqui (evita
    um segundo sistema de contadores, brief secção 1)."""
    budget_id: str
    task_id: str
    origin: str = "human_cli"
    # limites (None = sem limite nessa dimensão)
    max_elapsed_seconds: Optional[float] = None
    max_steps: Optional[int] = None
    max_llm_calls: Optional[int] = None
    max_tokens: Optional[int] = None
    max_replans: Optional[int] = None
    max_tool_executions: Optional[int] = None
    max_writes: Optional[int] = None
    max_network_requests: Optional[int] = None
    # consumo cumulativo PERSISTIDO das dimensões não deriváveis de task.steps
    consumed_elapsed_seconds: float = 0.0
    consumed_llm_calls: int = 0
    consumed_tokens: int = 0
    tokens_measured: bool = False
    created_at: float = 0.0
    fingerprint: str = ""
    signature: str = ""

    # -- integridade (mesmo padrão do AuthorizationScope) ---------------
    def _content(self) -> bytes:
        import hashlib  # noqa: F401 - documenta dependência local
        import json
        # §23: os eixos novos só entram no conteúdo assinado quando declarados,
        # para as assinaturas de budgets anteriores continuarem válidas
        extra = {k: v for k, v in (("max_writes", self.max_writes),
                                   ("max_network_requests", self.max_network_requests))
                 if v is not None}
        return json.dumps({
            **extra,
            "v": 1,
            "budget_id": self.budget_id,
            "origin": self.origin,
            "task_id": self.task_id,
            "max_elapsed_seconds": self.max_elapsed_seconds,
            "max_steps": self.max_steps,
            "max_llm_calls": self.max_llm_calls,
            "max_tokens": self.max_tokens,
            "max_replans": self.max_replans,
            "max_tool_executions": self.max_tool_executions,
            "consumed_elapsed_seconds": round(float(self.consumed_elapsed_seconds), 3),
            "consumed_llm_calls": int(self.consumed_llm_calls),
            "consumed_tokens": int(self.consumed_tokens),
            "tokens_measured": bool(self.tokens_measured),
            "created_at": self.created_at,
        }, sort_keys=True, separators=(",", ":")).encode()

    def _signed(self, key: bytes) -> "TaskBudget":
        import hashlib
        import hmac
        canon = self._content()
        return replace(self,
                       fingerprint=hashlib.sha256(canon).hexdigest()[:32],
                       signature=hmac.new(key, canon, hashlib.sha256).hexdigest())

    def verify(self, key: bytes, *, task_id: Optional[str] = None) -> tuple:
        """(ok, motivo). Fail-closed: origem não humana, conteúdo adulterado
        (inclui baixar `consumed_*` ou subir um limite à mão), chave errada ou
        religação a outra task falham. NÃO há expiry — um budget não caduca,
        esgota-se por consumo."""
        import hashlib
        import hmac
        if self.origin != "human_cli":
            return False, f"origem não humana: {self.origin!r}"
        canon = self._content()
        if hashlib.sha256(canon).hexdigest()[:32] != self.fingerprint:
            return False, "fingerprint não corresponde ao conteúdo"
        expected = hmac.new(key, canon, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, self.signature or ""):
            return False, "assinatura inválida (conteúdo adulterado ou chave errada)"
        if task_id is not None and self.task_id != task_id:
            return False, f"budget ligado a outra task ({self.task_id!r})"
        return True, ""

    def folded(self, key: bytes, *, consumed_elapsed: float,
               consumed_llm_calls: int, consumed_tokens: int,
               tokens_measured: bool) -> "TaskBudget":
        """Novo budget com o consumo dobrado e re-assinado. MONOTÓNICO: o
        consumo nunca regride (max contra o valor atual), mesmo perante clock
        skew ou um run que reportou menos — um worker perdido não faz o budget
        voltar a zero (brief secção 7)."""
        return replace(
            self,
            consumed_elapsed_seconds=round(max(self.consumed_elapsed_seconds,
                                               float(consumed_elapsed)), 3),
            consumed_llm_calls=max(self.consumed_llm_calls, int(consumed_llm_calls)),
            consumed_tokens=max(self.consumed_tokens, int(consumed_tokens)),
            tokens_measured=bool(self.tokens_measured or tokens_measured),
            fingerprint="", signature="")._signed(key)

    def limits(self) -> dict:
        return {
            "elapsed_seconds": self.max_elapsed_seconds,
            "steps": self.max_steps,
            "llm_calls": self.max_llm_calls,
            "tokens": self.max_tokens,
            "replans": self.max_replans,
            "tool_executions": self.max_tool_executions,
            "writes": self.max_writes,
            "network_requests": self.max_network_requests,
        }

    # -- serialização ---------------------------------------------------
    def to_dict(self) -> dict:
        return {
            "budget_id": self.budget_id, "task_id": self.task_id, "origin": self.origin,
            "max_elapsed_seconds": self.max_elapsed_seconds, "max_steps": self.max_steps,
            "max_llm_calls": self.max_llm_calls, "max_tokens": self.max_tokens,
            "max_replans": self.max_replans, "max_tool_executions": self.max_tool_executions,
            "max_writes": self.max_writes, "max_network_requests": self.max_network_requests,
            "consumed_elapsed_seconds": round(float(self.consumed_elapsed_seconds), 3),
            "consumed_llm_calls": int(self.consumed_llm_calls),
            "consumed_tokens": int(self.consumed_tokens),
            "tokens_measured": bool(self.tokens_measured),
            "created_at": self.created_at,
            "fingerprint": self.fingerprint, "signature": self.signature,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "TaskBudget":
        def _opt(v):
            return None if v is None else (float(v) if isinstance(v, float) else int(v))
        return cls(
            budget_id=str(d["budget_id"]), task_id=str(d.get("task_id", "")),
            origin=str(d.get("origin", "")),
            max_elapsed_seconds=(None if d.get("max_elapsed_seconds") is None
                                 else float(d["max_elapsed_seconds"])),
            max_steps=_opt(d.get("max_steps")),
            max_llm_calls=_opt(d.get("max_llm_calls")),
            max_tokens=_opt(d.get("max_tokens")),
            max_replans=_opt(d.get("max_replans")),
            max_tool_executions=_opt(d.get("max_tool_executions")),
            max_writes=_opt(d.get("max_writes")),
            max_network_requests=_opt(d.get("max_network_requests")),
            consumed_elapsed_seconds=float(d.get("consumed_elapsed_seconds", 0.0)),
            consumed_llm_calls=int(d.get("consumed_llm_calls", 0)),
            consumed_tokens=int(d.get("consumed_tokens", 0)),
            tokens_measured=bool(d.get("tokens_measured", False)),
            created_at=float(d.get("created_at", 0.0)),
            fingerprint=str(d.get("fingerprint", "")), signature=str(d.get("signature", "")))

    def audit_fields(self) -> dict:
        """Campos para o event log. NUNCA a assinatura completa nem a chave."""
        lim = {k: v for k, v in self.limits().items() if v is not None}
        return {
            "budget_id": self.budget_id, "origin": self.origin, "task_id": self.task_id,
            "fingerprint": self.fingerprint, "limits": lim,
        }


# ---------------------------------------------------------------------------
# Construção a partir da CLI — a ÚNICA via de criação (origem humana)
# ---------------------------------------------------------------------------
def _parse_duration(s: str) -> float:
    s = s.strip().lower()
    m = re.fullmatch(r"(\d+)\s*([smhd]?)", s)
    if not m:
        raise BudgetError(f"duração inválida: {s!r} (usa 300, 5m, 2h, 1d)")
    secs = int(m.group(1)) * {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}[m.group(2)]
    if secs <= 0:
        raise BudgetError("duração tem de ser positiva")
    return float(secs)


def _parse_int(v: str, key: str) -> int:
    try:
        n = int(v)
    except ValueError:
        raise BudgetError(f"{key} tem de ser inteiro: {v!r}")
    if n <= 0:
        raise BudgetError(f"{key} tem de ser positivo: {n}")
    return n


def parse_budget_spec(spec_str: str) -> dict:
    """Gramática explícita e auditável: `chave=val;chave=val`. Chaves:
    elapsed (300/5m/2h), steps, llm_calls, tokens, replans, tools, writes,
    net, id.
    Determinística, sem LLM. Pelo menos um limite tem de ser declarado."""
    out: dict = {"elapsed": None, "steps": None, "llm_calls": None,
                 "tokens": None, "replans": None, "tools": None,
                 "writes": None, "net": None, "id": ""}
    known = set(out)
    for part in spec_str.split(";"):
        part = part.strip()
        if not part:
            continue
        if "=" not in part:
            raise BudgetError(f"segmento sem '=': {part!r}")
        k, _, v = part.partition("=")
        k, v = k.strip().lower(), v.strip()
        if k not in known:
            raise BudgetError(f"chave desconhecida: {k!r} (válidas: {sorted(known)})")
        if k == "elapsed":
            out["elapsed"] = _parse_duration(v)
        elif k == "id":
            out["id"] = v
        else:
            out[k] = _parse_int(v, k)
    if not any(out[k] is not None for k in out if k != "id"):
        raise BudgetError("budget vazio: declara pelo menos um limite "
                          "(elapsed/steps/llm_calls/tokens/replans/tools/writes/net)")
    # net conta só acções que a policy classifica EXTERNAL; rede por `run` que
    # ela não reconhece (git clone, python3 -c urllib, dig) conta como writes
    if out["net"] is not None and out["writes"] is None:
        raise BudgetError("net exige writes: rede via run que a policy não classifica "
                          "EXTERNAL (git clone, python3 -c, dig...) conta como writes")
    return out


def build_from_cli(spec_str: str, *, task_id: str, config,
                   now: Optional[float] = None,
                   carry: Optional["TaskBudget"] = None) -> TaskBudget:
    """Constrói e assina um budget a partir da flag humana `--budget`. ÚNICA via
    de criação: origem fixada a `human_cli`, assinatura pela chave por instalação.

    `carry` (resume a alargar o limite): o consumo já gasto é PRESERVADO — um
    novo ato humano pode subir o tecto, nunca repor o que foi consumido a zero
    (brief secção 8). Não existe via automática de 'budget extension'."""
    p = parse_budget_spec(spec_str)
    now = now if now is not None else time.time()
    b = TaskBudget(
        budget_id=p["id"] or f"budget-{uuid.uuid4().hex[:8]}",
        task_id=task_id, origin="human_cli",
        max_elapsed_seconds=p["elapsed"], max_steps=p["steps"],
        max_llm_calls=p["llm_calls"], max_tokens=p["tokens"],
        max_replans=p["replans"], max_tool_executions=p["tools"],
        max_writes=p["writes"], max_network_requests=p["net"],
        consumed_elapsed_seconds=(carry.consumed_elapsed_seconds if carry else 0.0),
        consumed_llm_calls=(carry.consumed_llm_calls if carry else 0),
        consumed_tokens=(carry.consumed_tokens if carry else 0),
        tokens_measured=(carry.tokens_measured if carry else False),
        created_at=round(now, 3))
    return b._signed(authorization.scope_key(config))


# ---------------------------------------------------------------------------
# Pré-flight (uma vez por run)
# ---------------------------------------------------------------------------
@dataclass
class LoadResult:
    budget: Optional[TaskBudget]
    code: str = ""          # "" | "BUDGET_INVALID"
    reason: str = ""


def load_for_run(task, config) -> LoadResult:
    """Lê e VALIDA o budget da task (assinatura + ligação à task) uma vez à
    entrada de run()/resume. Sem budget -> LoadResult(None) (comportamento
    atual intacto, utilizador normal não configura budgets). Adulterado ->
    código para a run() parar e pedir novo ato humano. Resume NÃO repõe o
    consumo: ele vem do ledger assinado, não de zero."""
    ctx = task.context if isinstance(task.context, dict) else {}
    raw = ctx.get("budget")
    if not raw:
        return LoadResult(None)
    try:
        b = TaskBudget.from_dict(raw)
    except Exception as e:  # noqa: BLE001 - estrutura corrompida é BUDGET_INVALID
        return LoadResult(None, "BUDGET_INVALID", f"estrutura inválida: {type(e).__name__}: {e}")
    ok, why = b.verify(authorization.scope_key(config), task_id=task.id)
    if not ok:
        return LoadResult(None, "BUDGET_INVALID", why)
    return LoadResult(b)


# ---------------------------------------------------------------------------
# Consumo em tempo de execução (per-run, em memória)
# ---------------------------------------------------------------------------
def _derived_replans(task) -> int:
    """Replans MATERIAIS — mesma fonte que execution_controller (M36.3c), nunca
    rondas de revisão/deliberação. Sem duplicar o contador."""
    try:
        from .adaptive_planner import material_replans
        planning = task.context.get("planning") if isinstance(task.context, dict) else None
        return len(material_replans(planning))
    except Exception:  # noqa: BLE001 - ausência de planning = 0 replans
        return 0


def _tool_executions(task) -> int:
    """Tool executions REAIS: um Step só tem `finished_at` depois de `spec.run()`
    ter corrido (runtime linha ~1299). Passos bloqueados por policy/scope,
    simulação que falhou antes de executar, ou tool desconhecida NUNCA o têm —
    por isso simulação/rehearsal e DENY não contam (brief secção 6)."""
    return sum(1 for s in (getattr(task, "steps", []) or [])
               if getattr(s, "finished_at", None))


_WRITE_RISKS = ("SAFE_WRITE", "PRIVILEGED", "DESTRUCTIVE")


def effect_dimensions(risk, tool: str) -> tuple:
    """§23: eixos de efeito de uma acção pelo risco que a POLICY lhe deu (nunca
    o que o LLM declara). EXTERNAL é rede; qualquer outra mutação é escrita. Um
    `run` EXTERNAL conta nos dois: `curl -o f`, `> f`, `pip install` escrevem
    localmente e o risco escalar da policy só guarda o maior."""
    r = getattr(risk, "value", risk)
    if r == "EXTERNAL":
        return ("network_requests", "writes") if tool == "run" else ("network_requests",)
    if r in _WRITE_RISKS:
        return ("writes",)
    return ()


def _effects(task, dim: str) -> int:
    """Acções desse eixo já INICIADAS (`started_at` é gravado na reserva
    write-ahead, antes de `spec.run()`): as em voo de papéis paralelos contam,
    e um efeito interrompido por crash também. DENY/scope/missão/simulação
    recusada nunca chegam à reserva, por isso não contam."""
    return sum(1 for s in (getattr(task, "steps", []) or [])
               if getattr(s, "started_at", None)
               and dim in effect_dimensions(getattr(s, "risk", None), getattr(s, "tool", "")))


class BudgetTracker:
    """Estado em memória, per-run. O consumo real deste run é lido de sinais
    autoritativos (`task.steps`, telemetria do LLM) e DOBRADO no ledger
    assinado de forma IDEMPOTENTE: persistido = base_de_runs_anteriores +
    sinal_deste_run. Chamar `fold` N vezes dá o mesmo resultado, por isso é
    seguro sob concorrência (team) e sobrevive a resume/crash sem reset."""

    def __init__(self, budget: TaskBudget, config, *, run_start: Optional[float] = None):
        self.budget = budget
        self._key = authorization.scope_key(config)
        self._run_start = run_start if run_start is not None else time.time()
        # base = consumo de runs ANTERIORES, congelado para este run
        self._base_elapsed = float(budget.consumed_elapsed_seconds)
        self._base_llm_calls = int(budget.consumed_llm_calls)
        self._base_tokens = int(budget.consumed_tokens)
        self._base_tokens_measured = bool(budget.tokens_measured)

    def _live_elapsed(self, now: Optional[float]) -> float:
        now = now if now is not None else time.time()
        return self._base_elapsed + max(0.0, now - self._run_start)

    def _run_llm(self, llm) -> tuple:
        tel = llm.telemetry_summary() if llm is not None else {}
        # L4.5: uma chamada ADMITIDA (LLM.complete_resilient) já conta, mesmo
        # ainda em voo ou sem registo de telemetria
        calls = max(int(tel.get("calls", 0) or 0), int(getattr(llm, "_admitted", 0) or 0))
        return calls, int(tel.get("total_tokens", 0) or 0)

    def live(self, task, llm, now: Optional[float] = None) -> dict:
        """Consumo cumulativo atual em todas as dimensões. `tokens` é UNAVAILABLE se o
        backend nunca devolveu usage (não se inventa)."""
        rc, rt = self._run_llm(llm)
        measured = self._base_tokens_measured or rt > 0
        tokens = (self._base_tokens + rt) if measured else UNAVAILABLE
        return {
            "elapsed_seconds": round(self._live_elapsed(now), 3),
            "steps": len(getattr(task, "steps", []) or []),
            "llm_calls": self._base_llm_calls + rc,
            "tokens": tokens,
            "replans": _derived_replans(task),
            "tool_executions": _tool_executions(task),
            "writes": _effects(task, "writes"),
            "network_requests": _effects(task, "network_requests"),
        }

    def check(self, task, llm, now: Optional[float] = None) -> Optional[str]:
        """Nome da PRIMEIRA dimensão esgotada (consumido >= limite), ou None.
        Dimensões sem limite ou UNAVAILABLE nunca esgotam."""
        cur = self.live(task, llm, now)
        for dim, lim in self.budget.limits().items():
            # L4.3: `replans` conta replans JÁ feitos; com >= aqui, o último replan
            # permitido parava a task antes de o plano novo correr. É aplicado no
            # portão do replan (runtime._replan_refused): recusa o replan N+1.
            # §23: writes/network_requests idem, no portão da acção (effect_refused)
            if lim is None or dim == "replans" or dim in EFFECT_DIMENSIONS:
                continue
            val = cur[dim]
            if val == UNAVAILABLE:
                continue
            if val >= lim:
                return dim
        return None

    def fold(self, task, llm, now: Optional[float] = None, pending: int = 0) -> TaskBudget:
        """Dobra o consumo real no ledger assinado e persiste em
        task.context['budget']. A vista `consumed` (todas as dimensões,
        incl. derivadas) é informativa para observabilidade/telemetria — NÃO é
        assinada e é sempre re-derivada no load, nunca é fonte de autoridade.
        L4.5: `pending` = chamadas já admitidas e ainda não contadas pelo LLM."""
        rc, rt = self._run_llm(llm)
        measured = self._base_tokens_measured or rt > 0
        self.budget = self.budget.folded(
            self._key,
            consumed_elapsed=self._live_elapsed(now),
            consumed_llm_calls=self._base_llm_calls + rc + pending,
            consumed_tokens=self._base_tokens + rt,
            tokens_measured=measured)
        if isinstance(task.context, dict):
            d = self.budget.to_dict()
            d["consumed"] = self.live(task, llm, now)
            task.context["budget"] = d
        return self.budget

    def effect_refused(self, task, risk, tool: str) -> Optional[str]:
        """§23: eixo esgotado que recusa a PRÓXIMA acção com este risco, ou
        None. Chamado antes da reserva do passo; o agente não tem via para
        subir o limite (só um novo `--budget` humano)."""
        lims = self.budget.limits()
        for dim in effect_dimensions(risk, tool):
            if lims[dim] is not None and _effects(task, dim) >= lims[dim]:
                return dim
        return None

    def fold_and_check(self, task, llm, now: Optional[float] = None) -> Optional[str]:
        self.fold(task, llm, now)
        return self.check(task, llm, now)

    def exhaustion_detail(self, task, llm, dim: str, now: Optional[float] = None) -> dict:
        cur = self.live(task, llm, now)
        return {
            "dimension": dim,
            "consumed": cur[dim],
            "limit": self.budget.limits()[dim],
            "task_id": self.budget.task_id,
            "budget_id": self.budget.budget_id,
            "step": len(getattr(task, "steps", []) or []),
            "phase": "executed",
        }

    def observe(self, task, llm, now: Optional[float] = None) -> dict:
        """Linha para a CLI — só as dimensões COM limite declarado e medíveis.
        Nunca inventa números (brief secção 10)."""
        cur = self.live(task, llm, now)
        lim = self.budget.limits()
        out = {}
        for dim in DIMENSIONS:
            if lim[dim] is None:
                continue
            val = cur[dim]
            out[dim] = {"consumed": (None if val == UNAVAILABLE else val),
                        "limit": lim[dim],
                        "available": val != UNAVAILABLE}
        return out
