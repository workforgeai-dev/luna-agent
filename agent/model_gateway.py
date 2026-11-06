"""Fase 4: Model Gateway — fronteira de inferência explícita e auditável.

O gateway NÃO é uma autoridade. Valida pedidos, resolve identidade/capabilities,
seleciona um modelo autorizado, aplica orçamentos/concorrência, despacha para um
provider local, valida a forma do resultado e regista metadados. Nunca executa
tools, nunca altera policy/scope/mission/workspace e nunca promove um resultado a
evidência de conclusão.

Compatibilidade: `LLM.complete()` passa por aqui com um `model_hint` explícito
(o modelo configurado pelo operador). Nesse caminho a capability é registada como
UNKNOWN/DECLARED, mas o modelo não é rejeitado por não estar no catálogo — a
identidade foi escolhida pelo operador, não inferida pelo gateway.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import threading
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Callable, Iterable, Optional

from .catalog import ModelCatalog


class Capability(str, Enum):
    TEXT = "TEXT"
    JSON = "JSON"
    TOOLS = "TOOLS"
    VISION = "VISION"
    EMBEDDINGS = "EMBEDDINGS"
    STREAMING = "STREAMING"
    LONG_CONTEXT = "LONG_CONTEXT"
    DETERMINISTIC = "DETERMINISTIC"
    MULTILINGUAL = "MULTILINGUAL"


class Evidence(str, Enum):
    VERIFIED = "VERIFIED"
    PROVIDER_REPORTED = "PROVIDER_REPORTED"
    DECLARED = "DECLARED"
    UNKNOWN = "UNKNOWN"
    STALE = "STALE"
    UNSUPPORTED = "UNSUPPORTED"


class Status(str, Enum):
    CREATED = "CREATED"
    VALIDATING = "VALIDATING"
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    TIMED_OUT = "TIMED_OUT"
    CANCELLED = "CANCELLED"
    REJECTED = "REJECTED"
    BUDGET_EXCEEDED = "BUDGET_EXCEEDED"


_EVIDENCE_RANK = {
    Evidence.UNSUPPORTED: 0,
    Evidence.UNKNOWN: 0,
    Evidence.STALE: 0,
    Evidence.DECLARED: 1,
    Evidence.PROVIDER_REPORTED: 2,
    Evidence.VERIFIED: 3,
}

# Contrato mínimo por capability: o que é, como se valida e qual a evidência
# mínima para selecção automática. Capabilities de alto risco exigem prova
# experimental; texto/embedding podem usar declaração do catálogo.
CAPABILITY_CONTRACT: dict[Capability, dict] = {
    Capability.TEXT: {
        "description": "geração de texto não vazia",
        "min_evidence": Evidence.DECLARED,
        "security": "output é input não confiável; não concede autoridade",
    },
    Capability.JSON: {
        "description": "saída JSON válida contra schema",
        "min_evidence": Evidence.VERIFIED,
        "security": "validação de forma não torna o conteúdo verdadeiro",
    },
    Capability.TOOLS: {
        "description": "propostas de tool/function calling",
        "min_evidence": Evidence.VERIFIED,
        "security": "proposta nunca autoriza execução; pipeline existente decide",
    },
    Capability.VISION: {
        "description": "entrada de imagem",
        "min_evidence": Evidence.DECLARED,
        "security": "conteúdo visual é input não confiável",
    },
    Capability.EMBEDDINGS: {
        "description": "vetores de embedding",
        "min_evidence": Evidence.DECLARED,
        "security": "não é inferência de chat nem autoridade",
    },
    Capability.STREAMING: {
        "description": "streaming incremental",
        "min_evidence": Evidence.VERIFIED,
        "security": "parcial nunca é resultado completo",
    },
    Capability.LONG_CONTEXT: {
        "description": "contexto acima do default, verificado",
        "min_evidence": Evidence.VERIFIED,
        "security": "contexto desconhecido falha fechado",
    },
    Capability.DETERMINISTIC: {
        "description": "controlos de decodificação reproduzíveis",
        "min_evidence": Evidence.VERIFIED,
        "security": "determinismo não é correção",
    },
    Capability.MULTILINGUAL: {
        "description": "entrada/saída multilingue",
        "min_evidence": Evidence.DECLARED,
        "security": "não altera policy",
    },
}

_CATALOG_CAP = {
    "GENERAL": Capability.TEXT, "PLANNING": Capability.TEXT,
    "CODING": Capability.TEXT, "SECURITY": Capability.TEXT,
    "RESEARCH": Capability.TEXT, "DATA": Capability.TEXT,
    "DOCS": Capability.TEXT, "OPS": Capability.TEXT,
    "VISION": Capability.VISION,
    "RAG": Capability.EMBEDDINGS, "MEMORY": Capability.EMBEDDINGS,
    "DOCUMENTS-INDEX": Capability.EMBEDDINGS,
}

_STATUS_RANK = {"PRIMARY": 0, "SECONDARY": 1, "SPECIALIST": 2, "EXPERIMENTAL": 3}
_RECOVERABLE_KINDS = {"missing", "server", "timeout", "resource_unavailable"}


class GatewayError(RuntimeError):
    def __init__(self, msg: str, *, status: Status = Status.REJECTED,
                 category: str = "gateway", kind: str = "rejected"):
        super().__init__(msg)
        self.status = status
        self.category = category
        self.kind = kind


class BudgetError(GatewayError):
    def __init__(self, msg: str, *, kind: str = "budget_exhausted"):
        super().__init__(msg, status=Status.BUDGET_EXCEEDED,
                         category="budget", kind=kind)


@dataclass(frozen=True)
class CapabilityRecord:
    status: Evidence
    source: str = ""
    checked_at: float = 0.0
    digest: str = ""
    details: str = ""

    def at_least(self, minimum: Evidence) -> bool:
        return _EVIDENCE_RANK.get(self.status, 0) >= _EVIDENCE_RANK[minimum]


@dataclass(frozen=True)
class ModelSpec:
    id: str
    provider: str
    local: bool
    status: str
    version: str
    digest: str
    quantization: str
    context_window: Optional[int]
    max_output: Optional[int]
    memory_gb: Optional[float]
    capabilities: dict[Capability, CapabilityRecord]
    source: str = ""
    updated: str = ""
    raw: dict = field(default_factory=dict, compare=False)

    def record(self, cap: Capability) -> CapabilityRecord:
        return self.capabilities.get(
            cap, CapabilityRecord(Evidence.UNKNOWN, source="não declarada")
        )

    def supports(self, cap: Capability, minimum: Evidence) -> bool:
        return self.record(cap).at_least(minimum)


@dataclass(frozen=True)
class Selection:
    selected: str
    candidates: tuple[str, ...]
    rejected: tuple[dict, ...]
    required: tuple[str, ...]
    reason: str
    evidence: dict[str, str]
    fingerprint: str


@dataclass
class InferenceRequest:
    messages: Iterable[dict]
    task_id: str = ""
    required_capabilities: tuple[Capability | str, ...] = ()
    model_hint: str = ""
    max_input_tokens: Optional[int] = None
    max_output_tokens: Optional[int] = None
    timeout_s: Optional[float] = None
    temperature: Optional[float] = 0.2
    no_think: bool = True
    json_schema: Optional[dict] = None
    tools: Optional[list[dict]] = None
    privacy: str = "local_only"          # local_only | external_allowed
    allow_fallback: bool = False
    max_fallbacks: int = 1
    cancel_check: Optional[Callable[[], bool]] = None
    request_id: str = ""

    def caps(self) -> tuple[Capability, ...]:
        """Capabilities autoritativas do pedido.

        `json_schema` e `tools` não são apenas payload: exigem JSON/TOOLS. A
        derivação é feita AQUI, num único ponto, para que nenhum caller possa
        omitir a capability e saltar a evidência do modelo.
        """
        out = []
        for c in self.required_capabilities:
            out.append(c if isinstance(c, Capability) else Capability(str(c).upper()))
        if self.json_schema is not None:
            out.append(Capability.JSON)
        if self.tools is not None:
            out.append(Capability.TOOLS)
        return tuple(dict.fromkeys(out))


@dataclass
class ProviderResponse:
    text: str
    usage: Optional[dict] = None
    finish_reason: str = ""
    tool_calls: tuple[dict, ...] = ()


@dataclass
class InferenceResult:
    request_id: str
    task_id: str
    status: Status
    model: str = ""
    provider: str = ""
    text: str = ""
    tool_calls: tuple[dict, ...] = ()
    usage: dict = field(default_factory=dict)
    selection: Optional[Selection] = None
    latency_ms: int = 0
    attempts: int = 0
    fallbacks: int = 0
    truncated: bool = False
    error: str = ""
    error_category: str = ""
    provider_status: Optional[int] = None
    budget_remaining: Optional[int] = None
    structured: object = None
    trusted: bool = False

    @property
    def ok(self) -> bool:
        return self.status == Status.COMPLETED

    @property
    def llm_kind(self) -> str:
        cat = self.error_category
        return {
            "provider_missing": "missing",
            "provider_server": "server",
            "provider_timeout": "timeout",
            "provider_unreachable": "unreachable",
            "provider_rejected": "rejected",
            "resource_unavailable": "resource_unavailable",
            "invalid_output": "invalid",
            "budget": "budget_exhausted",
            "cancelled": "cancelled",
            "concurrency": "resource_unavailable",
            "selection": "no_fallback_available",
            "validation": "rejected",
            "external_disabled": "rejected",
        }.get(cat, "invalid")


@dataclass(frozen=True)
class GatewayLimits:
    max_input_tokens: int = 65536
    max_output_tokens: int = 8192
    max_total_tokens_per_task: int = 500_000
    max_calls_per_task: int = 200
    deadline_s: float = 300.0
    max_concurrency: int = 8
    max_per_model: int = 4
    max_fallbacks: int = 1

    @classmethod
    def from_config(cls, config) -> "GatewayLimits":
        return cls(
            max_input_tokens=int(getattr(config, "gateway_max_input_tokens", 65536)),
            max_output_tokens=int(getattr(config, "gateway_max_output_tokens", 8192)),
            max_total_tokens_per_task=int(
                getattr(config, "gateway_max_total_tokens", 500_000)
            ),
            max_calls_per_task=int(getattr(config, "gateway_max_calls", 200)),
            deadline_s=float(getattr(config, "gateway_deadline_s", 300.0)),
            max_concurrency=int(getattr(config, "gateway_max_concurrency", 8)),
            max_per_model=int(getattr(config, "gateway_max_per_model", 4)),
            max_fallbacks=int(getattr(config, "gateway_max_fallbacks", 1)),
        )


def estimate_tokens(messages: Iterable[dict]) -> int:
    """Estimativa explícita (chars/4 + overhead), nunca contagem exacta."""
    total = 0
    for m in messages:
        role = str(m.get("role", ""))
        content = m.get("content", "")
        if isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and part.get("type") == "image_url":
                    total += 1024
                else:
                    total += len(str(part))
        else:
            total += len(str(content))
        total += len(role) + 8
    return max(1, (total + 3) // 4)


def _sha(obj) -> str:
    raw = json.dumps(obj, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()


def _local_provider(node: str, provider: str) -> bool:
    if provider:
        return provider.lower() in ("ollama", "local")
    n = (node or "").upper()
    return not any(x in n for x in ("CLOUD", "EXTERNAL", "REMOTE-API", "API-REMOTE"))


def _load_evidence(path: Optional[Path]) -> dict:
    if not path:
        return {}
    try:
        data = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _spec_from_raw(m: dict, evidence: dict) -> Optional[ModelSpec]:
    mid = str(m.get("id") or "").strip()
    if not mid:
        return None
    provider = str(m.get("provider") or ("ollama" if _local_provider(
        str(m.get("node", "")), "" ) else "external"))
    local = _local_provider(str(m.get("node", "")), provider)
    version = str(m.get("version", ""))
    digest = str(m.get("digest") or version)
    caps_raw = m.get("capabilities") or []
    caps: dict[Capability, CapabilityRecord] = {}
    source = str(m.get("source", ""))
    updated = str(m.get("updated", ""))
    for raw in caps_raw:
        cap = _CATALOG_CAP.get(str(raw).upper())
        if cap is not None:
            caps.setdefault(
                cap,
                CapabilityRecord(Evidence.DECLARED, source=source, digest=digest),
            )
    # Overlay de evidência: só conta se o digest/version bater com o catálogo.
    ov = (evidence.get("models") or {}).get(mid)
    if isinstance(ov, dict):
        ov_digest = str(ov.get("digest") or "")
        stale = bool(ov_digest and digest and ov_digest != digest)
        for cap_name, rec in (ov.get("capabilities") or {}).items():
            try:
                cap = Capability(str(cap_name).upper())
            except ValueError:
                continue
            if not isinstance(rec, dict):
                continue
            try:
                st = Evidence(str(rec.get("status", "UNKNOWN")).upper())
            except ValueError:
                st = Evidence.UNKNOWN
            if stale and st in (Evidence.VERIFIED, Evidence.PROVIDER_REPORTED):
                st = Evidence.STALE
            caps[cap] = CapabilityRecord(
                st,
                source=str(rec.get("source", "evidence")),
                checked_at=float(rec.get("checked_at") or 0.0),
                digest=ov_digest or digest,
                details=str(rec.get("details", ""))[:200],
            )
    ctx = m.get("context_tokens", m.get("context_window"))
    try:
        ctx_i = int(ctx) if ctx is not None else None
    except (TypeError, ValueError):
        ctx_i = None
    max_out = m.get("max_output")
    try:
        max_out_i = int(max_out) if max_out is not None else None
    except (TypeError, ValueError):
        max_out_i = None
    try:
        mem = float(m.get("memory_gb")) if m.get("memory_gb") is not None else None
    except (TypeError, ValueError):
        mem = None
    return ModelSpec(
        id=mid, provider=provider, local=local,
        status=str(m.get("status", "EXPERIMENTAL")),
        version=version, digest=digest,
        quantization=str(m.get("quantization", "")),
        context_window=ctx_i, max_output=max_out_i, memory_gb=mem,
        capabilities=caps, source=source, updated=updated, raw=m,
    )


def load_specs(catalog: Optional[ModelCatalog] = None,
               evidence_path: Optional[Path] = None) -> list[ModelSpec]:
    cat = catalog or ModelCatalog()
    ev = _load_evidence(evidence_path)
    out = []
    for m in cat.models:
        spec = _spec_from_raw(m, ev)
        if spec is not None:
            out.append(spec)
    return out


def _schema_type_ok(value, typ: str) -> bool:
    if typ == "object":
        return isinstance(value, dict)
    if typ == "array":
        return isinstance(value, list)
    if typ == "string":
        return isinstance(value, str)
    if typ == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if typ == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if typ == "boolean":
        return isinstance(value, bool)
    if typ == "null":
        return value is None
    return True


def validate_json_schema(value, schema: dict, path: str = "$") -> list[str]:
    """Validador mínimo (type/required/properties/items/additionalProperties).

    Não substitui uma biblioteca JSON Schema; cobre o contrato usado pela LUNA.
    """
    errors: list[str] = []
    if not isinstance(schema, dict):
        return [f"{path}: schema inválido"]
    typ = schema.get("type")
    if typ and not _schema_type_ok(value, str(typ)):
        return [f"{path}: tipo esperado {typ}"]
    if typ == "object" and isinstance(value, dict):
        for req in schema.get("required") or []:
            if req not in value:
                errors.append(f"{path}.{req}: obrigatório")
        props = schema.get("properties") or {}
        for k, sub in props.items():
            if k in value and isinstance(sub, dict):
                errors.extend(validate_json_schema(value[k], sub, f"{path}.{k}"))
        if schema.get("additionalProperties") is False:
            for k in value:
                if k not in props:
                    errors.append(f"{path}.{k}: propriedade não permitida")
    if typ == "array" and isinstance(value, list) and isinstance(schema.get("items"), dict):
        for i, item in enumerate(value):
            errors.extend(validate_json_schema(item, schema["items"], f"{path}[{i}]"))
    return errors


class _Budget:
    def __init__(self, limits: GatewayLimits):
        self.limits = limits
        self._lock = threading.Lock()
        self._state: dict[str, dict] = {}
        self._overrides: dict[str, dict] = {}

    def set_limits(self, task_id: str, *, max_total_tokens=None,
                   max_calls=None) -> None:
        with self._lock:
            self._overrides[task_id] = {
                "tokens": max_total_tokens, "calls": max_calls}

    def begin(self, task_id: str, input_est: int, output_max: int,
              timeout_s: Optional[float]) -> dict:
        now = time.monotonic()
        with self._lock:
            st = self._state.setdefault(task_id, {
                "tokens": 0, "calls": 0,
                "deadline": now + min(
                    timeout_s or self.limits.deadline_s, self.limits.deadline_s),
            })
            if now > st["deadline"]:
                raise BudgetError("deadline da task esgotado", kind="timeout")
            ov = self._overrides.get(task_id, {})
            max_calls = ov.get("calls")
            if max_calls is None:
                max_calls = self.limits.max_calls_per_task
            if st["calls"] >= max_calls:
                raise BudgetError("máximo de chamadas de inferência da task atingido")
            reserved = input_est + output_max
            max_tokens = ov.get("tokens")
            if max_tokens is None:
                max_tokens = self.limits.max_total_tokens_per_task
            if st["tokens"] + reserved > max_tokens:
                raise BudgetError("orçamento total de tokens da task esgotado")
            st["calls"] += 1
            st["tokens"] += reserved
            return {"task_id": task_id, "reserved": reserved, "input": input_est,
                    "deadline": st["deadline"]}

    def settle(self, res: dict, actual_total: Optional[int]) -> int:
        with self._lock:
            st = self._state[res["task_id"]]
            actual = res["input"] if actual_total is None else max(0, int(actual_total))
            st["tokens"] = max(0, st["tokens"] - res["reserved"] + actual)
            lim = self._overrides.get(res["task_id"], {}).get("tokens")
            if lim is None:
                lim = self.limits.max_total_tokens_per_task
            return max(0, lim - st["tokens"])

    def remaining(self, task_id: str) -> int:
        with self._lock:
            st = self._state.get(task_id)
            lim = self._overrides.get(task_id, {}).get("tokens")
            if lim is None:
                lim = self.limits.max_total_tokens_per_task
            if not st:
                return lim
            return max(0, lim - st["tokens"])

    def reset(self, task_id: str) -> None:
        with self._lock:
            self._state.pop(task_id, None)


class ModelGateway:
    def __init__(
        self,
        *,
        config=None,
        catalog: Optional[ModelCatalog] = None,
        models: Optional[list[ModelSpec]] = None,
        dispatch: Optional[Callable[..., ProviderResponse]] = None,
        emit: Optional[Callable[[dict], None]] = None,
        limits: Optional[GatewayLimits] = None,
        evidence_path: Optional[Path] = None,
        allow_external: Optional[bool] = None,
    ):
        self.config = config
        self.catalog = catalog
        self._models = models
        self.dispatch = dispatch
        self.dispatch_external = None
        self._bound_task_id = ""
        self.emit = emit
        self.limits = limits or (GatewayLimits.from_config(config) if config else GatewayLimits())
        if allow_external is None:
            allow_external = bool(getattr(config, "llm_allow_external", False)) and \
                os.environ.get("AI_LLM_ALLOW_EXTERNAL", "0") == "1"
        self.allow_external = bool(allow_external)
        if evidence_path is None and config is not None:
            evidence_path = getattr(config, "gateway_evidence_path", None)
            if evidence_path is None:
                evidence_path = Path(config.state_root) / "model-capabilities.json"
        self.evidence_path = Path(evidence_path) if evidence_path else None
        self._budget = _Budget(self.limits)
        self._global_sem = threading.BoundedSemaphore(max(1, self.limits.max_concurrency))
        self._model_sems: dict[str, threading.BoundedSemaphore] = {}
        self._sem_lock = threading.Lock()
        self._records: list[dict] = []
        self._records_lock = threading.Lock()

    # -- catálogo / selecção ------------------------------------------------
    def specs(self) -> list[ModelSpec]:
        if self._models is None:
            self._models = load_specs(self.catalog, self.evidence_path)
        return self._models

    def reload(self) -> None:
        self._models = None

    def bind_task(self, task_id: str) -> None:
        """Liga o gateway a uma task. Pedidos com outro task_id são recusados."""
        self._bound_task_id = str(task_id or "")
        self._budget.reset(self._bound_task_id or "adhoc")

    def _sem_for(self, model: str) -> threading.BoundedSemaphore:
        with self._sem_lock:
            return self._model_sems.setdefault(
                model, threading.BoundedSemaphore(max(1, self.limits.max_per_model))
            )

    def select(self, req: InferenceRequest, *, installed: Optional[list[str]] = None,
               allow_experimental: bool = False) -> Selection:
        required = req.caps()
        specs = self.specs()
        by_id = {s.id: s for s in specs}
        rejects: list[dict] = []
        if req.model_hint:
            spec = by_id.get(req.model_hint)
            if spec is None:
                for c in required:
                    minimum = CAPABILITY_CONTRACT[c]["min_evidence"]
                    if _EVIDENCE_RANK[minimum] >= _EVIDENCE_RANK[Evidence.VERIFIED]:
                        raise GatewayError(
                            f"modelo explícito fora do catálogo não prova {c.value} "
                            f"({minimum.value})",
                            category="selection",
                        )
                ev = {c.value: Evidence.UNKNOWN.value for c in required}
                return Selection(
                    selected=req.model_hint, candidates=(req.model_hint,),
                    rejected=(), required=tuple(c.value for c in required),
                    reason="modelo explícito fora do catálogo; capability não afirmada",
                    evidence=ev,
                    fingerprint=_sha({"model": req.model_hint, "version": "",
                                      "digest": "", "caps": ev}),
                )
            return self._select_explicit(spec, req, required)
        if not required:
            raise GatewayError(
                "pedido sem capability e sem model_hint: selecção recusada",
                category="selection",
            )
        cands = self._candidates(req, required, specs, installed, allow_experimental,
                                 rejects)
        if not cands:
            raise GatewayError(
                "nenhum modelo satisfaz capabilities/política: "
                + "; ".join(f"{r['model']}: {r['reason']}" for r in rejects[:6]),
                category="selection",
            )
        chosen = cands[0]
        ev = {c.value: chosen.record(c).status.value for c in required}
        return Selection(
            selected=chosen.id, candidates=tuple(s.id for s in cands),
            rejected=tuple(rejects), required=tuple(c.value for c in required),
            reason=("selecção determinística por status/capability/contexto; "
                    "não por tamanho"),
            evidence=ev,
            fingerprint=_sha({"model": chosen.id, "version": chosen.version,
                              "digest": chosen.digest, "caps": ev,
                              "roots": [str(s.id) for s in cands]}),
        )

    def _select_explicit(self, spec: ModelSpec, req: InferenceRequest,
                         required: tuple[Capability, ...]) -> Selection:
        rejects = []
        if not spec.local and (not self.allow_external
                               or req.privacy != "external_allowed"):
            raise GatewayError(
                f"provider externo desativado para {spec.id}",
                category="external_disabled",
            )
        for cap in required:
            minimum = CAPABILITY_CONTRACT[cap]["min_evidence"]
            if not spec.supports(cap, minimum):
                rejects.append({
                    "model": spec.id,
                    "reason": f"{cap.value}: evidência "
                              f"{spec.record(cap).status.value} < {minimum.value}",
                })
        if rejects:
            raise GatewayError(
                f"modelo explícito não satisfaz capabilities: {rejects[0]['reason']}",
                category="selection",
            )
        ev = {c.value: spec.record(c).status.value for c in required}
        return Selection(
            selected=spec.id, candidates=(spec.id,), rejected=tuple(rejects),
            required=tuple(c.value for c in required),
            reason="model_hint explícito validado contra o catálogo",
            evidence=ev,
            fingerprint=_sha({"model": spec.id, "version": spec.version,
                              "digest": spec.digest, "caps": ev}),
        )

    def _candidates(self, req: InferenceRequest, required: tuple[Capability, ...],
                    specs: list[ModelSpec], installed: Optional[list[str]],
                    allow_experimental: bool, rejects: list[dict]) -> list[ModelSpec]:
        have = {n[:-7] if n.endswith(":latest") else n for n in (installed or [])}
        out = []
        for index, spec in enumerate(specs):
            if spec.status == "RETIRED":
                rejects.append({"model": spec.id, "reason": "RETIRED"})
                continue
            if spec.status == "EXPERIMENTAL" and not allow_experimental:
                rejects.append({"model": spec.id, "reason": "EXPERIMENTAL sem opt-in"})
                continue
            if not spec.local and not self.allow_external:
                rejects.append({"model": spec.id, "reason": "provider externo desativado"})
                continue
            if not spec.local and req.privacy != "external_allowed":
                rejects.append({"model": spec.id, "reason": "privacy local_only"})
                continue
            if installed and have:
                name = spec.id[:-7] if spec.id.endswith(":latest") else spec.id
                if name not in have:
                    rejects.append({"model": spec.id, "reason": "não instalado"})
                    continue
            bad = None
            for cap in required:
                minimum = CAPABILITY_CONTRACT[cap]["min_evidence"]
                rec = spec.record(cap)
                if not rec.at_least(minimum):
                    bad = f"{cap.value}: evidência {rec.status.value} < {minimum.value}"
                    break
            if bad:
                rejects.append({"model": spec.id, "reason": bad})
                continue
            ctx_need = req.max_input_tokens
            if ctx_need is None and Capability.LONG_CONTEXT in required:
                ctx_need = estimate_tokens(req.messages)
            out_max = min(req.max_output_tokens or self.limits.max_output_tokens,
                          self.limits.max_output_tokens)
            if ctx_need:
                if spec.context_window is None:
                    rejects.append({"model": spec.id, "reason": "context window desconhecido"})
                    continue
                if spec.context_window < ctx_need + out_max:
                    rejects.append({"model": spec.id,
                                    "reason": f"contexto {spec.context_window} insuficiente"})
                    continue
            if spec.max_output is not None and spec.max_output < out_max:
                rejects.append({"model": spec.id,
                                "reason": f"max_output {spec.max_output} insuficiente"})
                continue
            out.append((_STATUS_RANK.get(spec.status, 9), index, spec))
        out.sort(key=lambda x: (x[0], x[1], x[2].id))
        return [spec for _rank, _idx, spec in out]

    # -- execução -----------------------------------------------------------
    def complete(self, req: InferenceRequest, *, installed: Optional[list[str]] = None,
                 allow_experimental: bool = False) -> InferenceResult:
        rid = req.request_id or uuid.uuid4().hex
        task = req.task_id or self._bound_task_id or "adhoc"
        result = InferenceResult(request_id=rid, task_id=task, status=Status.CREATED)
        try:
            self._validate(req)
        except (ValueError, GatewayError) as e:
            result.status = getattr(e, "status", Status.REJECTED)
            result.error = str(e)[:300]
            result.error_category = getattr(e, "category", "validation")
            self._emit(result, req)
            return result
        result.status = Status.VALIDATING
        try:
            selection = self.select(req, installed=installed,
                                    allow_experimental=allow_experimental)
        except GatewayError as e:
            result.status = e.status
            result.error = str(e)[:300]
            result.error_category = e.category
            self._emit(result, req)
            return result
        result.selection = selection
        result.model = selection.selected
        result.provider = self._provider_for(selection.selected)
        external = any(s.id == result.model and not s.local for s in self.specs())
        if external and self.dispatch_external is None:
            result.status = Status.REJECTED
            result.error = "provider externo sem adapter autorizado"
            result.error_category = "external_disabled"
            self._emit(result, req)
            return result
        candidates = list(selection.candidates)
        tried: set[str] = set()
        fees = 0
        while True:
            model = result.model
            if model in tried:
                result.status = Status.REJECTED
                result.error = "fallback repetiria o mesmo modelo"
                result.error_category = "selection"
                break
            tried.add(model)
            input_est = req.max_input_tokens or estimate_tokens(req.messages)
            out_max = min(req.max_output_tokens or self.limits.max_output_tokens,
                          self.limits.max_output_tokens)
            try:
                reservation = self._budget.begin(task, input_est, out_max,
                                                 req.timeout_s)
            except BudgetError as e:
                result.status = Status.BUDGET_EXCEEDED
                result.error = str(e)
                result.error_category = "budget"
                result.budget_remaining = self._budget.remaining(task)
                break
            acquired = False
            try:
                if req.cancel_check and req.cancel_check():
                    result.status = Status.CANCELLED
                    result.error = "cancelado antes da execução"
                    result.error_category = "cancelled"
                    self._budget.settle(reservation, None)
                    break
                timeout = min(float(req.timeout_s or self.limits.deadline_s),
                              self.limits.deadline_s)
                acquired = self._acquire(model, timeout)
                if not acquired:
                    result.status = Status.REJECTED
                    result.error = "limite de concorrência esgotado"
                    result.error_category = "concurrency"
                    self._budget.settle(reservation, None)
                    break
                if req.cancel_check and req.cancel_check():
                    result.status = Status.CANCELLED
                    result.error = "cancelado antes do dispatch"
                    result.error_category = "cancelled"
                    self._budget.settle(reservation, None)
                    break
                result.status = Status.QUEUED
                result.status = Status.RUNNING
                t0 = time.monotonic()
                result.attempts += 1
                try:
                    pr = self._dispatch(model, req, timeout, out_max)
                except Exception as e:  # provider errors are classified below
                    kind = str(getattr(e, "kind", "") or "")
                    cat = (e.category if isinstance(e, GatewayError) else {
                        "missing": "provider_missing", "server": "provider_server",
                        "timeout": "provider_timeout", "unreachable": "provider_unreachable",
                        "rejected": "provider_rejected", "invalid": "invalid_output",
                        "resource_unavailable": "resource_unavailable",
                        "cancelled": "cancelled",
                    }.get(kind, "internal"))
                    result.latency_ms = int((time.monotonic() - t0) * 1000)
                    result.error = str(e)[:300]
                    result.error_category = cat
                    st = getattr(e, "status", None)
                    result.provider_status = st if isinstance(st, int) else None
                    result.status = (
                        e.status if isinstance(e, GatewayError) else
                        Status.TIMED_OUT if kind == "timeout" else
                        Status.CANCELLED if kind == "cancelled" else
                        Status.FAILED
                    )
                    self._budget.settle(reservation, None)
                    if (req.allow_fallback and fees < min(req.max_fallbacks,
                                                          self.limits.max_fallbacks)
                            and kind in _RECOVERABLE_KINDS):
                        nxt = self._next_candidate(candidates, tried, req)
                        if nxt:
                            fees += 1
                            result.fallbacks = fees
                            result.model = nxt
                            result.provider = self._provider_for(nxt)
                            continue
                    break
                result.latency_ms = int((time.monotonic() - t0) * 1000)
                if result.latency_ms > timeout * 1000:
                    result.status = Status.TIMED_OUT
                    result.error = "resposta depois do deadline"
                    result.error_category = "provider_timeout"
                    self._budget.settle(reservation, None)
                    break
                if req.cancel_check and req.cancel_check():
                    result.status = Status.CANCELLED
                    result.error = "cancelado após o dispatch"
                    result.error_category = "cancelled"
                    self._budget.settle(reservation, None)
                    break
                usage = pr.usage if isinstance(pr.usage, dict) else {}
                total = usage.get("total_tokens")
                result.budget_remaining = self._budget.settle(
                    reservation, total if isinstance(total, int) else None
                )
                result.usage = usage
                finish = str(pr.finish_reason or "").strip().lower()
                if finish:
                    # Um finish_reason explícito é autoritativo; não se infere
                    # truncagem só pela contagem de tokens.
                    result.truncated = finish == "length"
                else:
                    result.truncated = (
                        isinstance(usage.get("completion_tokens"), int)
                        and usage.get("completion_tokens", 0) >= out_max
                    )
                text = pr.text if isinstance(pr.text, str) else ""
                if not text and not pr.tool_calls:
                    result.status = Status.FAILED
                    result.error = "resposta sem conteúdo utilizável"
                    result.error_category = "invalid_output"
                    break
                if req.tools is not None and pr.tool_calls:
                    if not self._valid_tool_calls(pr.tool_calls):
                        result.status = Status.FAILED
                        result.error = "tool_calls malformados"
                        result.error_category = "invalid_output"
                        break
                    result.tool_calls = tuple(pr.tool_calls)
                if req.json_schema is not None:
                    try:
                        data = json.loads(text)
                    except (ValueError, TypeError):
                        result.status = Status.FAILED
                        result.error = "saída não é JSON válido"
                        result.error_category = "invalid_output"
                        break
                    errs = validate_json_schema(data, req.json_schema)
                    if errs:
                        result.status = Status.FAILED
                        result.error = "JSON fora do schema: " + "; ".join(errs[:4])
                        result.error_category = "invalid_output"
                        break
                    result.structured = data
                result.text = text
                result.status = Status.COMPLETED
                break
            finally:
                if acquired:
                    self._release(model)
        self._emit(result, req)
        return result

    def _validate(self, req: InferenceRequest) -> None:
        if not isinstance(req.messages, (list, tuple)) or not req.messages:
            raise ValueError("messages vazio ou inválido")
        for m in req.messages:
            if not isinstance(m, dict) or "role" not in m:
                raise ValueError("cada mensagem precisa de role")
        if req.temperature is not None:
            if isinstance(req.temperature, bool) or not isinstance(
                    req.temperature, (int, float)):
                raise ValueError("temperature tem de ser numérica ou None")
            t = float(req.temperature)
            if not math.isfinite(t) or not (0.0 <= t <= 2.0):
                raise ValueError("temperature fora de [0,2] ou não finita")
        if req.max_input_tokens is not None and req.max_input_tokens <= 0:
            raise ValueError("max_input_tokens inválido")
        if req.max_output_tokens is not None and req.max_output_tokens <= 0:
            raise ValueError("max_output_tokens inválido")
        if (req.max_input_tokens is not None
                and req.max_input_tokens > self.limits.max_input_tokens):
            raise GatewayError("max_input_tokens acima do limite duro",
                               status=Status.BUDGET_EXCEEDED, category="budget")
        if (req.max_output_tokens is not None
                and req.max_output_tokens > self.limits.max_output_tokens):
            raise GatewayError("max_output_tokens acima do limite duro",
                               status=Status.BUDGET_EXCEEDED, category="budget")
        if req.max_fallbacks < 0 or req.max_fallbacks > 3:
            raise ValueError("max_fallbacks fora de [0,3]")
        if self._bound_task_id and req.task_id not in ("", self._bound_task_id):
            raise GatewayError("task_id não pertence ao gateway autorizado",
                               category="validation")
        if req.privacy not in ("local_only", "external_allowed"):
            raise ValueError("privacy inválida")
        if req.timeout_s is not None and req.timeout_s <= 0:
            raise ValueError("timeout inválido")
        if req.json_schema is not None and not isinstance(req.json_schema, dict):
            raise ValueError("json_schema tem de ser um objecto")
        if req.tools is not None and not isinstance(req.tools, list):
            raise ValueError("tools tem de ser uma lista")
        try:
            req.caps()
        except ValueError as e:
            raise ValueError(f"capability desconhecida: {e}") from e
        est = estimate_tokens(req.messages)
        max_in = req.max_input_tokens or self.limits.max_input_tokens
        if est > max_in:
            raise GatewayError(
                f"input estimado {est} > limite {max_in}",
                status=Status.BUDGET_EXCEEDED, category="budget",
            )

    def _provider_for(self, model: str) -> str:
        for s in self.specs():
            if s.id == model:
                return s.provider
        return "ollama"

    def _dispatch(self, model: str, req: InferenceRequest, timeout: float,
                  max_tokens: Optional[int] = None) -> ProviderResponse:
        if self.dispatch is None:
            raise GatewayError("gateway sem provider configurado", category="internal")
        spec = next((s for s in self.specs() if s.id == model), None)
        fn = self.dispatch if (spec is None or spec.local) else self.dispatch_external
        if fn is None:
            raise GatewayError("provider externo sem adapter", category="external_disabled")
        out = fn(
            model=model, messages=list(req.messages),
            temperature=req.temperature,
            max_tokens=max_tokens if max_tokens is not None else req.max_output_tokens,
            no_think=req.no_think, timeout=timeout,
        )
        if isinstance(out, ProviderResponse):
            return out
        if isinstance(out, (tuple, list)) and len(out) in (2, 3):
            text, usage = out[0], out[1]
            finish = out[2] if len(out) == 3 else ""
            if not isinstance(text, str):
                raise GatewayError("provider devolveu texto não-string",
                                   status=Status.FAILED, category="invalid_output")
            if usage is not None and not isinstance(usage, dict):
                raise GatewayError("provider devolveu usage inválido",
                                   status=Status.FAILED, category="invalid_output")
            if finish is None:
                finish = ""
            if not isinstance(finish, str):
                raise GatewayError("provider devolveu finish_reason inválido",
                                   status=Status.FAILED, category="invalid_output")
            return ProviderResponse(text=text, usage=usage,
                                    finish_reason=finish)
        raise GatewayError(
            "formato de resposta do provider não suportado",
            status=Status.FAILED, category="invalid_output",
        )

    def _acquire(self, model: str, timeout: float) -> bool:
        deadline = time.monotonic() + max(0.0, timeout)
        if not self._global_sem.acquire(timeout=max(0.0, deadline - time.monotonic())):
            return False
        left = deadline - time.monotonic()
        if left <= 0 or not self._sem_for(model).acquire(timeout=left):
            self._global_sem.release()
            return False
        return True

    def _release(self, model: str, *, acquired=None) -> None:
        # liberta sempre os dois semáforos; BoundedSemaphore tolera over-release?
        # não tolera, por isso o acquire parcial é desfeito em _acquire.
        try:
            self._sem_for(model).release()
        except ValueError:
            pass
        try:
            self._global_sem.release()
        except ValueError:
            pass

    def _next_candidate(self, candidates: list[str], tried: set[str],
                        req: InferenceRequest) -> str:
        for c in candidates:
            if c in tried:
                continue
            if not req.model_hint and req.privacy == "local_only":
                spec = next((s for s in self.specs() if s.id == c), None)
                if spec is not None and not spec.local:
                    continue
            return c
        return ""

    @staticmethod
    def _valid_tool_calls(calls) -> bool:
        if not isinstance(calls, (list, tuple)) or not calls:
            return False
        for c in calls:
            if not isinstance(c, dict):
                return False
            name = c.get("name") or (c.get("function") or {}).get("name")
            args = c.get("arguments")
            if args is None and isinstance(c.get("function"), dict):
                args = c["function"].get("arguments")
            if not isinstance(name, str) or not name:
                return False
            if args is not None and not isinstance(args, (dict, str)):
                return False
        return True

    def _emit(self, result: InferenceResult, req: InferenceRequest) -> None:
        usage = result.usage if isinstance(result.usage, dict) else {}
        sel = result.selection
        rec = {
            "event": "model_gateway.inference",
            "request_id": result.request_id,
            "task_id": result.task_id,
            "provider": result.provider,
            "model": result.model,
            "status": result.status.value,
            "capabilities_required": list(sel.required) if sel else [],
            "capabilities_evidence": dict(sel.evidence) if sel else {},
            "selection_reason": sel.reason if sel else "",
            "candidates": list(sel.candidates) if sel else [],
            "rejected_count": len(sel.rejected) if sel else 0,
            "latency_ms": result.latency_ms,
            "prompt_tokens": usage.get("prompt_tokens", 0),
            "completion_tokens": usage.get("completion_tokens", 0),
            "total_tokens": usage.get("total_tokens", 0),
            "estimated_input_tokens": estimate_tokens(req.messages),
            "attempts": result.attempts,
            "fallbacks": result.fallbacks,
            "truncated": result.truncated,
            "error_category": result.error_category,
            "budget_remaining": result.budget_remaining,
            "trusted": False,
        }
        with self._records_lock:
            self._records.append(rec)
            if len(self._records) > 2000:
                self._records = self._records[-2000:]
        if self.emit is not None:
            try:
                self.emit(rec)
            except Exception:  # observabilidade nunca derruba inferência
                pass

    def records(self, task_id: Optional[str] = None) -> list[dict]:
        with self._records_lock:
            recs = list(self._records)
        if task_id:
            recs = [r for r in recs if r.get("task_id") == task_id]
        return recs

    def summary(self, task_id: Optional[str] = None) -> dict:
        recs = self.records(task_id)
        by_status: dict[str, int] = {}
        by_model: dict[str, int] = {}
        for r in recs:
            by_status[r["status"]] = by_status.get(r["status"], 0) + 1
            by_model[r["model"]] = by_model.get(r["model"], 0) + 1
        return {
            "calls": len(recs),
            "errors": sum(1 for r in recs if r["status"] != "COMPLETED"),
            "by_status": by_status,
            "by_model": by_model,
            "fallbacks": sum(int(r.get("fallbacks", 0)) for r in recs),
            "latency_ms": sum(int(r.get("latency_ms", 0)) for r in recs),
        }

    def reset_task(self, task_id: str) -> None:
        self._budget.reset(task_id or "adhoc")

    def set_task_limits(self, task_id: str, *, max_total_tokens=None,
                        max_calls=None) -> None:
        """Limites duros vindos do TaskBudget assinado (nunca do modelo)."""
        self._budget.set_limits(task_id or "adhoc", max_total_tokens=max_total_tokens,
                                max_calls=max_calls)


# ---------------------------------------------------------------------------
# Probe local (Ollama): metadados e capabilities REPORTADAS pelo provider.
# Não carrega o modelo para inferência; /api/show é metadado. NUNCA escreve
# evidência no catálogo: imprime o overlay para revisão do operador.
# ---------------------------------------------------------------------------


def _base_url(config) -> str:
    return str(getattr(config, "llm_endpoint", "")).split("/v1/")[0].rstrip("/")


def probe_ollama(config, model: str, timeout: float = 5.0) -> dict:
    import urllib.error
    import urllib.request

    base = _base_url(config)
    if not base:
        raise GatewayError("endpoint Ollama ausente", category="provider_unreachable")
    try:
        with urllib.request.urlopen(f"{base}/api/tags", timeout=timeout) as r:
            tags = json.loads(r.read().decode())
    except (OSError, ValueError, urllib.error.URLError) as e:
        raise GatewayError(f"Ollama /api/tags indisponível: {e}",
                           category="provider_unreachable") from e
    digest = ""
    for m in tags.get("models") or []:
        if m.get("name") == model or m.get("model") == model:
            digest = str(m.get("digest", ""))
            break
    req = urllib.request.Request(
        f"{base}/api/show",
        data=json.dumps({"model": model}).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            show = json.loads(r.read().decode())
    except (OSError, ValueError, urllib.error.URLError) as e:
        raise GatewayError(f"Ollama /api/show indisponível: {e}",
                           category="provider_unreachable") from e
    caps = {Capability.TEXT.value: {
        "status": Evidence.PROVIDER_REPORTED.value,
        "source": "ollama /api/show",
        "checked_at": time.time(),
        "details": "completion",
    }}
    reported = show.get("capabilities") or []
    if isinstance(reported, list):
        low = {str(c).lower() for c in reported}
        if "vision" in low:
            caps[Capability.VISION.value] = {
                "status": Evidence.PROVIDER_REPORTED.value,
                "source": "ollama /api/show", "checked_at": time.time(),
                "details": "provider-reported vision"}
        if "tools" in low:
            caps[Capability.TOOLS.value] = {
                "status": Evidence.PROVIDER_REPORTED.value,
                "source": "ollama /api/show", "checked_at": time.time(),
                "details": "provider-reported tools; requer prova experimental"}
        if "embedding" in low:
            caps[Capability.EMBEDDINGS.value] = {
                "status": Evidence.PROVIDER_REPORTED.value,
                "source": "ollama /api/show", "checked_at": time.time(),
                "details": "provider-reported embedding"}
    model_info = show.get("model_info") or {}
    ctx = None
    for k, v in model_info.items():
        if str(k).endswith(".context_length") and isinstance(v, int):
            ctx = v
            break
    return {
        "model": model,
        "provider": "ollama",
        "digest": digest,
        "context_window": ctx,
        "details": show.get("details") or {},
        "capabilities": caps,
        "evidence": {"models": {model: {
            "digest": digest,
            "capabilities": caps,
        }}},
    }


def main(argv: Optional[list[str]] = None) -> int:
    import argparse

    from .config import AgentConfig
    from .catalog import ModelCatalog

    ap = argparse.ArgumentParser(prog="python -m agent.model_gateway")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("catalog", help="lista modelos/capabilities do catálogo")
    psel = sub.add_parser("select", help="seleciona modelo para uma capability")
    psel.add_argument("capability")
    psel.add_argument("--task", default="")
    psel.add_argument("--max-input", type=int, default=None)
    psel.add_argument("--max-output", type=int, default=None)
    pprobe = sub.add_parser("probe", help="lê metadados de um modelo no Ollama")
    pprobe.add_argument("model")
    args = ap.parse_args(argv)
    cfg = AgentConfig()
    gw = ModelGateway(config=cfg)
    if args.cmd == "catalog":
        out = []
        for s in gw.specs():
            out.append({
                "id": s.id, "status": s.status, "local": s.local,
                "version": s.version, "digest": s.digest,
                "context_window": s.context_window,
                "capabilities": {k.value: v.status.value for k, v in s.capabilities.items()},
            })
        print(json.dumps(out, indent=2, ensure_ascii=False))
        return 0
    if args.cmd == "select":
        try:
            cap = Capability(args.capability.upper())
        except ValueError:
            print(json.dumps({"error": f"capability desconhecida: {args.capability}"}))
            return 2
        try:
            sel = gw.select(InferenceRequest(
                messages=[{"role": "user", "content": "x"}],
                required_capabilities=(cap,), max_input_tokens=args.max_input,
                max_output_tokens=args.max_output,
            ))
        except GatewayError as e:
            print(json.dumps({"error": str(e), "category": e.category}))
            return 1
        print(json.dumps(sel.__dict__, indent=2, ensure_ascii=False, default=str))
        return 0
    if args.cmd == "probe":
        try:
            print(json.dumps(probe_ollama(cfg, args.model), indent=2,
                             ensure_ascii=False))
        except GatewayError as e:
            print(json.dumps({"error": str(e), "category": e.category}))
            return 1
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
