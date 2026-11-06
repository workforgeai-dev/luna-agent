"""Typed embedding contract and local Ollama provider.

The contract is deliberately separate from the text-generation ModelGateway:
the existing gateway has no embedding dispatch. A provider proves the observed
model identity from provider metadata; callers never supply a trusted digest.

Live generation is not exercised by this module's tests unless an operator
explicitly authorizes loading the model. Metadata probing via `/api/tags` and
`/api/show` does not load the model.
"""
from __future__ import annotations

import hashlib
import json
import math
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from enum import Enum
from typing import Callable, Optional, Protocol, Sequence

EXPECTED_DIM = 1024
CONTRACT_VERSION = "embedding-v1"
MAX_BATCH = 32
MAX_INPUT_BYTES = 24_000
MAX_RESPONSE = 8 * 1024 * 1024
MAX_TOTAL_BYTES = MAX_BATCH * MAX_INPUT_BYTES


class EmbeddingError(RuntimeError):
    code = "EMBEDDING_ERROR"

    def __init__(self, message: str, **context):
        super().__init__(message)
        self.context = context

    def __str__(self) -> str:
        return f"{self.code}: {super().__str__()}"


class EmbeddingUnavailable(EmbeddingError):
    code = "EMBEDDING_UNAVAILABLE"


class EmbeddingTimeout(EmbeddingError):
    code = "EMBEDDING_TIMEOUT"


class EmbeddingCancelled(EmbeddingError):
    code = "EMBEDDING_CANCELLED"


class EmbeddingModelUnknown(EmbeddingError):
    code = "EMBEDDING_MODEL_UNKNOWN"


class EmbeddingModelIncompatible(EmbeddingError):
    code = "EMBEDDING_MODEL_INCOMPATIBLE"


class EmbeddingResponseInvalid(EmbeddingError):
    code = "EMBEDDING_RESPONSE_INVALID"


class EmbeddingIdentityChanged(EmbeddingError):
    code = "EMBEDDING_IDENTITY_CHANGED"


class IdentityStatus(str, Enum):
    VERIFIED = "VERIFIED"
    PROVIDER_REPORTED = "PROVIDER_REPORTED"
    DECLARED = "DECLARED"
    UNKNOWN = "UNKNOWN"
    INCOMPATIBLE = "INCOMPATIBLE"


def _is_hash(value: str) -> bool:
    return (isinstance(value, str) and len(value) == 64
            and all(c in "0123456789abcdef" for c in value.lower()))


@dataclass(frozen=True)
class EmbeddingModelIdentity:
    model_id: str
    model_digest: str
    dim: int = EXPECTED_DIM
    provider: str = "unknown"
    contract_version: str = CONTRACT_VERSION
    pooling: str = "provider_default"
    normalization: str = "provider_default"
    tokenizer: str = "provider_default"
    max_tokens: int = 8192
    max_input_bytes: int = MAX_INPUT_BYTES
    status: IdentityStatus = IdentityStatus.DECLARED
    observed_model: str = ""
    source: str = ""
    checked_at: float = 0.0

    def validate(self) -> None:
        if not isinstance(self.model_id, str) or not self.model_id:
            raise EmbeddingModelIncompatible("model_id vazio")
        if len(self.model_id) > 120 or "\0" in self.model_id:
            raise EmbeddingModelIncompatible("model_id inválido")
        if not _is_hash(self.model_digest):
            raise EmbeddingModelUnknown("model_digest tem de ser SHA-256")
        if not isinstance(self.dim, int) or isinstance(self.dim, bool) or self.dim != EXPECTED_DIM:
            raise EmbeddingModelIncompatible("dimensão de embedding incompatível")
        if self.contract_version != CONTRACT_VERSION:
            raise EmbeddingModelIncompatible("versão de contrato incompatível")
        if self.status not in (IdentityStatus.VERIFIED, IdentityStatus.PROVIDER_REPORTED):
            raise EmbeddingModelUnknown(
                f"identidade de modelo não verificável: {self.status.value}")
        if not isinstance(self.max_tokens, int) or self.max_tokens < 1:
            raise EmbeddingModelIncompatible("max_tokens inválido")
        if not isinstance(self.max_input_bytes, int) or self.max_input_bytes < 1:
            raise EmbeddingModelIncompatible("max_input_bytes inválido")

    def fingerprint(self) -> str:
        return hashlib.sha256(json.dumps({
            "model_id": self.model_id,
            "model_digest": self.model_digest,
            "dim": self.dim,
            "provider": self.provider,
            "contract_version": self.contract_version,
            "pooling": self.pooling,
            "normalization": self.normalization,
            "tokenizer": self.tokenizer,
            "max_tokens": self.max_tokens,
        }, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


@dataclass(frozen=True)
class EmbeddingRequest:
    texts: tuple[str, ...]
    task_id: str = ""
    timeout_s: float = 8.0
    deadline: Optional[float] = None  # time.monotonic() deadline
    cancel_check: Optional[Callable[[], bool]] = None
    max_batch: int = MAX_BATCH

    def validate(self) -> None:
        if not isinstance(self.texts, tuple) or not self.texts:
            raise EmbeddingError("batch de embedding vazio")
        if len(self.texts) > self.max_batch or self.max_batch < 1:
            raise EmbeddingError("batch de embedding acima do limite")
        if self.timeout_s <= 0:
            raise EmbeddingError("timeout de embedding inválido")
        for text in self.texts:
            if not isinstance(text, str) or not text:
                raise EmbeddingError("texto de embedding vazio/inválido")
            if "\0" in text:
                raise EmbeddingError("texto de embedding contém NUL")


@dataclass(frozen=True)
class EmbeddingBatch:
    vectors: tuple[tuple[float, ...], ...]
    identity: EmbeddingModelIdentity
    input_hashes: tuple[str, ...]
    latency_ms: int
    batch_size: int


class EmbeddingProvider(Protocol):
    def identity(self) -> EmbeddingModelIdentity:
        ...

    def embed(self, request: EmbeddingRequest) -> EmbeddingBatch:
        ...


def validate_vector(vector: Sequence[float], *, dim: int = EXPECTED_DIM) -> tuple[float, ...]:
    if not isinstance(vector, (list, tuple)) or len(vector) != dim:
        raise EmbeddingResponseInvalid(f"vetor tem de ter {dim} dimensões")
    out = []
    for v in vector:
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise EmbeddingResponseInvalid("componente de embedding não numérico")
        f = float(v)
        if not math.isfinite(f):
            raise EmbeddingResponseInvalid("componente de embedding não finito")
        out.append(f)
    if math.sqrt(sum(x * x for x in out)) <= 0.0:
        raise EmbeddingResponseInvalid("vetor de embedding com norma zero")
    return tuple(out)


def validate_batch(batch: EmbeddingBatch, *, identity: EmbeddingModelIdentity,
                   expected_count: int) -> EmbeddingBatch:
    batch.identity.validate()
    if batch.identity.fingerprint() != identity.fingerprint():
        raise EmbeddingIdentityChanged("identidade do provider mudou durante o batch")
    if not isinstance(batch.vectors, tuple):
        raise EmbeddingResponseInvalid("batch de vetores malformado")
    if len(batch.vectors) != expected_count or batch.batch_size != expected_count:
        raise EmbeddingResponseInvalid("batch de embedding incompleto/truncado")
    if len(batch.input_hashes) != expected_count:
        raise EmbeddingResponseInvalid("hashes de input incompletos")
    for vector in batch.vectors:
        validate_vector(vector, dim=identity.dim)
    return batch


class EmbeddingTransport(Protocol):
    def get_json(self, url: str, timeout: float) -> dict:
        ...

    def post_json(self, url: str, body: dict, timeout: float) -> dict:
        ...


class UrllibEmbeddingTransport:
    def _read(self, response) -> dict:
        raw = response.read(MAX_RESPONSE + 1)
        if len(raw) > MAX_RESPONSE:
            raise EmbeddingResponseInvalid("resposta do provider acima do tecto")
        try:
            data = json.loads(raw.decode() or "{}")
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            raise EmbeddingResponseInvalid(f"JSON do provider inválido: {e}") from e
        if not isinstance(data, dict):
            raise EmbeddingResponseInvalid("resposta do provider não é objeto")
        return data

    def get_json(self, url: str, timeout: float) -> dict:
        try:
            with urllib.request.urlopen(url, timeout=timeout) as r:
                return self._read(r)
        except (TimeoutError, urllib.error.URLError, OSError) as e:
            if isinstance(e, TimeoutError) or "timed out" in str(e).lower():
                raise EmbeddingTimeout(f"GET {url}: timeout") from e
            raise EmbeddingUnavailable(f"GET {url}: {e}") from e

    def post_json(self, url: str, body: dict, timeout: float) -> dict:
        req = urllib.request.Request(
            url, data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return self._read(r)
        except urllib.error.HTTPError as e:
            raise EmbeddingUnavailable(f"HTTP {e.code} em {url}") from e
        except (TimeoutError, urllib.error.URLError, OSError) as e:
            if isinstance(e, TimeoutError) or "timed out" in str(e).lower():
                raise EmbeddingTimeout(f"POST {url}: timeout") from e
            raise EmbeddingUnavailable(f"POST {url}: {e}") from e


def _norm_model(name: str) -> str:
    return name[:-7] if name.endswith(":latest") else name


class OllamaEmbeddingProvider:
    """Local bge-m3 provider, with metadata-derived identity.

    `identity()` only reads `/api/tags` and `/api/show`. `embed()` is the only
    operation that loads the model; it is not used by static/unit tests.
    """

    def __init__(self, *, endpoint: str, model: str,
                 timeout: float = 8.0, max_batch: int = MAX_BATCH,
                 max_input_bytes: int = MAX_INPUT_BYTES,
                 transport: Optional[EmbeddingTransport] = None,
                 emit: Optional[Callable[[dict], None]] = None,
                 expected_dim: int = EXPECTED_DIM):
        endpoint = str(endpoint or "").rstrip("/")
        if not endpoint or "/api/embed" not in endpoint:
            raise EmbeddingUnavailable("endpoint de embeddings inválido")
        self.endpoint = endpoint
        self.base = endpoint.split("/api/embed", 1)[0].rstrip("/")
        self.model = str(model or "")
        if not self.model or "\0" in self.model:
            raise EmbeddingModelUnknown("modelo de embedding inválido")
        self.timeout = float(timeout)
        if self.timeout <= 0 or max_batch < 1 or max_batch > MAX_BATCH:
            raise EmbeddingError("parâmetros do provider inválidos")
        self.max_batch = int(max_batch)
        self.max_input_bytes = int(max_input_bytes)
        self.expected_dim = int(expected_dim)
        self.transport = transport or UrllibEmbeddingTransport()
        self.emit = emit

    def _emit(self, record: dict) -> None:
        if self.emit is not None:
            self.emit(dict(record))

    def identity(self) -> EmbeddingModelIdentity:
        tags = self.transport.get_json(f"{self.base}/api/tags", self.timeout)
        if not isinstance(tags, dict):
            raise EmbeddingResponseInvalid("resposta /api/tags não é objeto")
        models = tags.get("models")
        if not isinstance(models, list):
            raise EmbeddingResponseInvalid("resposta /api/tags sem models")
        found = None
        wanted = _norm_model(self.model)
        for m in models:
            if not isinstance(m, dict):
                continue
            names = (str(m.get("name") or ""), str(m.get("model") or ""))
            if any(_norm_model(n) == wanted for n in names if n):
                found = m
                break
        if found is None:
            raise EmbeddingModelUnknown(f"modelo observado ausente: {self.model}")
        observed = str(found.get("model") or found.get("name") or "")
        digest = str(found.get("digest") or "")
        if not _is_hash(digest):
            raise EmbeddingModelUnknown("digest observado inválido/ausente")
        show = self.transport.post_json(
            f"{self.base}/api/show", {"model": self.model}, self.timeout)
        if not isinstance(show, dict):
            raise EmbeddingResponseInvalid("resposta /api/show não é objeto")
        caps = show.get("capabilities")
        if not isinstance(caps, list) or "embedding" not in {
                str(c).lower() for c in caps}:
            raise EmbeddingModelIncompatible("modelo não declara capability embedding")
        info = show.get("model_info")
        if not isinstance(info, dict):
            raise EmbeddingResponseInvalid("/api/show sem model_info")
        dim = info.get("bert.embedding_length")
        if isinstance(dim, bool) or not isinstance(dim, int):
            raise EmbeddingModelIncompatible("embedding_length ausente")
        if dim != self.expected_dim:
            raise EmbeddingModelIncompatible(
                f"dimensão observada {dim} != {self.expected_dim}")
        context = info.get("bert.context_length")
        if isinstance(context, bool) or not isinstance(context, int) or context < 1:
            context = 8192
        tokenizer = info.get("tokenizer.ggml.model")
        if not isinstance(tokenizer, str) or not tokenizer:
            tokenizer = "provider_default"
        pooling = info.get("bert.pooling_type")
        pooling_s = f"provider_reported:{pooling}" if pooling is not None else "provider_default"
        identity = EmbeddingModelIdentity(
            model_id=self.model,
            model_digest=digest.lower(),
            dim=dim,
            provider="ollama",
            contract_version=CONTRACT_VERSION,
            pooling=pooling_s,
            normalization="provider_default",
            tokenizer=tokenizer,
            max_tokens=context,
            max_input_bytes=self.max_input_bytes,
            status=IdentityStatus.PROVIDER_REPORTED,
            observed_model=observed or self.model,
            source="ollama /api/tags+/api/show",
            checked_at=time.time(),
        )
        identity.validate()
        return identity

    def embed(self, request: EmbeddingRequest) -> EmbeddingBatch:
        request.validate()
        if len(request.texts) > self.max_batch:
            raise EmbeddingError("batch acima do limite do provider")
        total_bytes = 0
        for text in request.texts:
            size = len(text.encode("utf-8"))
            if size > self.max_input_bytes:
                raise EmbeddingError("input de embedding acima do limite de bytes")
            total_bytes += size
        if total_bytes > MAX_TOTAL_BYTES:
            raise EmbeddingError("batch de embedding acima do limite total de bytes")
        if request.cancel_check is not None and request.cancel_check():
            raise EmbeddingCancelled("embedding cancelado antes do pedido")
        now = time.monotonic()
        if request.deadline is not None and now >= request.deadline:
            raise EmbeddingTimeout("deadline de embedding já expirado")
        before = self.identity()
        if request.cancel_check is not None and request.cancel_check():
            raise EmbeddingCancelled("embedding cancelado antes do pedido")
        now = time.monotonic()
        if request.deadline is not None and now >= request.deadline:
            raise EmbeddingTimeout("deadline de embedding já expirado")
        timeout = request.timeout_s
        if request.deadline is not None:
            timeout = min(timeout, max(0.001, request.deadline - now))
        started = time.monotonic()
        response = self.transport.post_json(
            self.endpoint,
            {"model": self.model, "input": list(request.texts), "truncate": False},
            timeout)
        if not isinstance(response, dict):
            raise EmbeddingResponseInvalid("resposta de embedding não é objeto")
        if request.cancel_check is not None and request.cancel_check():
            raise EmbeddingCancelled("embedding cancelado depois do pedido")
        if request.deadline is not None and time.monotonic() >= request.deadline:
            raise EmbeddingTimeout("deadline de embedding excedido")
        embeddings = response.get("embeddings")
        if not isinstance(embeddings, list) or len(embeddings) != len(request.texts):
            raise EmbeddingResponseInvalid("resposta sem embeddings completos")
        vectors = tuple(validate_vector(v, dim=before.dim) for v in embeddings)
        after = self.identity()
        if after.fingerprint() != before.fingerprint():
            raise EmbeddingIdentityChanged(
                "modelo/digest/dimensão mudou durante a geração de embeddings")
        hashes = tuple(hashlib.sha256(t.encode("utf-8")).hexdigest()
                       for t in request.texts)
        latency = int((time.monotonic() - started) * 1000)
        batch = EmbeddingBatch(
            vectors=vectors, identity=after, input_hashes=hashes,
            latency_ms=latency, batch_size=len(vectors))
        self._emit({
            "event": "embedding.batch",
            "model_id": before.model_id,
            "model_digest": before.model_digest,
            "dim": before.dim,
            "batch_size": len(vectors),
            "input_bytes": total_bytes,
            "latency_ms": latency,
            "status": "OK",
        })
        return batch


def build_ollama_embedding_provider(config) -> OllamaEmbeddingProvider:
    """Factory for the production adapter. It only constructs the adapter;
    no model load or network call occurs until identity()/embed()."""
    return OllamaEmbeddingProvider(
        endpoint=str(getattr(config, "embed_endpoint", "")),
        model=str(getattr(config, "embed_model", "")),
        timeout=float(getattr(config, "rag_timeout", 8.0)),
    )
