"""Dedicated, fail-closed Qdrant client for the `ai_documents` contract.

This client contains no publication orchestration, authorization decision,
READY transition or compensation workflow. It validates caller-provided
identity/payloads/vectors and performs narrowly scoped Qdrant operations.
"""
from __future__ import annotations

import json
import math
import re
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass
from typing import Optional

COLLECTION_ABSENT = "COLLECTION_ABSENT"
SCHEMA_MISMATCH = "SCHEMA_MISMATCH"
QDRANT_UNAVAILABLE = "QDRANT_UNAVAILABLE"
QDRANT_TIMEOUT = "QDRANT_TIMEOUT"
INVALID_FILTER = "INVALID_FILTER"
INVALID_POINT = "INVALID_POINT"
INVALID_VECTOR = "INVALID_VECTOR"
INVALID_PAYLOAD = "INVALID_PAYLOAD"
RESPONSE_INVALID = "RESPONSE_INVALID"
PAGINATION_LIMIT = "PAGINATION_LIMIT"
INCOMPLETE_SCROLL = "INCOMPLETE_SCROLL"
DELETE_SCOPE_INCOMPLETE = "DELETE_SCOPE_INCOMPLETE"

EXPECTED_DIM = 1024
EXPECTED_DISTANCE = "Cosine"
POINT_NAMESPACE = uuid.UUID("7b1de1c5-6f6d-4f2b-9c5e-5b2a7d1e2f31")
PAYLOAD_INDEXES = frozenset({
    "project_id", "scope", "document_id", "version_id", "state",
    "content_hash", "chunk_id",
})
PAYLOAD_REQUIRED = frozenset({
    "project_id", "scope", "document_id", "version_id", "document_version",
    "content_hash", "extracted_hash", "chunk_id", "ordinal", "text_hash",
    "page", "section", "content_type", "model_id", "model_digest",
    "schema_version", "publication_run_id", "state",
})
IDENTITY_KEYS = frozenset({
    "project_id", "document_id", "version_id", "publication_run_id",
    "model_digest", "schema_version",
})
_MAX_RESPONSE = 8 * 1024 * 1024
_MAX_PAGE = 2000
_MAX_POINTS = 2000


class QdrantDocumentError(RuntimeError):
    code = "QDrant_DOCUMENT_ERROR"

    def __init__(self, message: str, **context):
        super().__init__(message)
        self.context = context

    def __str__(self):
        return f"{self.code}: {super().__str__()}"


class CollectionAbsent(QdrantDocumentError):
    code = COLLECTION_ABSENT


class SchemaMismatch(QdrantDocumentError):
    code = SCHEMA_MISMATCH


class QdrantUnavailable(QdrantDocumentError):
    code = QDRANT_UNAVAILABLE


class QdrantTimeout(QdrantDocumentError):
    code = QDRANT_TIMEOUT


class InvalidFilter(QdrantDocumentError):
    code = INVALID_FILTER


class InvalidPoint(QdrantDocumentError):
    code = INVALID_POINT


class InvalidVector(QdrantDocumentError):
    code = INVALID_VECTOR


class InvalidPayload(QdrantDocumentError):
    code = INVALID_PAYLOAD


class ResponseInvalid(QdrantDocumentError):
    code = RESPONSE_INVALID


class PaginationLimit(QdrantDocumentError):
    code = PAGINATION_LIMIT


class IncompleteScroll(QdrantDocumentError):
    code = INCOMPLETE_SCROLL


class DeleteScopeIncomplete(QdrantDocumentError):
    code = DELETE_SCOPE_INCOMPLETE


@dataclass(frozen=True)
class CollectionSchema:
    collection: str
    dim: int
    distance: str
    named: bool
    payload_indexes: tuple[str, ...]


@dataclass(frozen=True)
class ScrollPage:
    points: list[dict]
    next_offset: Optional[object]


def _collection(name: str) -> str:
    name = str(name or "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,120}", name):
        raise QdrantDocumentError("nome de coleção inválido")
    return name


def make_point_id(project_id: str, document_id: str, version_id: str,
                  ordinal: int, text_hash: str, model_digest: str,
                  schema_version: int) -> str:
    if not isinstance(ordinal, int) or ordinal < 0:
        raise InvalidPoint("ordinal inválido")
    if not isinstance(schema_version, int) or schema_version < 1:
        raise InvalidPoint("schema_version inválida")
    raw = "\x1f".join((
        str(project_id), str(document_id), str(version_id), str(ordinal),
        str(text_hash), str(model_digest), str(schema_version),
    ))
    return str(uuid.uuid5(POINT_NAMESPACE, raw))


def _hash(value, name: str) -> str:
    s = str(value or "")
    if len(s) != 64 or any(c not in "0123456789abcdef" for c in s.lower()):
        raise InvalidPayload(f"{name} inválido")
    return s.lower()


def validate_vector(vector) -> list[float]:
    if not isinstance(vector, (list, tuple)) or len(vector) != EXPECTED_DIM:
        raise InvalidVector(f"vetor tem de ter {EXPECTED_DIM} dimensões")
    out = []
    for v in vector:
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise InvalidVector("componente de vetor não numérico")
        f = float(v)
        if not math.isfinite(f):
            raise InvalidVector("componente de vetor não finito")
        out.append(f)
    norm = math.sqrt(sum(x * x for x in out))
    if norm <= 0.0:
        raise InvalidVector("vetor com norma zero")
    return out


def validate_payload(payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise InvalidPayload("payload não é objeto")
    missing = PAYLOAD_REQUIRED - set(payload)
    if missing:
        raise InvalidPayload(f"payload sem campos: {sorted(missing)}")
    p = dict(payload)
    for k in ("project_id", "scope", "document_id", "version_id",
              "document_version", "chunk_id", "model_id", "model_digest",
              "publication_run_id", "content_type"):
        if not isinstance(p.get(k), str) or not p[k]:
            raise InvalidPayload(f"payload inválido: {k}")
    for k in ("content_hash", "extracted_hash", "text_hash"):
        _hash(p[k], k)
    if not isinstance(p.get("ordinal"), int) or p["ordinal"] < 0:
        raise InvalidPayload("ordinal inválido")
    if p.get("page") is not None and (not isinstance(p["page"], int) or p["page"] < 0):
        raise InvalidPayload("page inválida")
    if not isinstance(p.get("section"), str):
        raise InvalidPayload("section inválida")
    if not isinstance(p.get("schema_version"), int) or p["schema_version"] < 1:
        raise InvalidPayload("schema_version inválida")
    if p.get("state") != "PENDING":
        raise InvalidPayload("publication point state tem de ser PENDING")
    return p


def identity_filter(flt: dict) -> dict:
    if not isinstance(flt, dict):
        raise InvalidFilter("filtro não é objeto")
    missing = IDENTITY_KEYS - set(flt)
    if missing:
        raise InvalidFilter(f"filtro incompleto: {sorted(missing)}")
    must = []
    for key in sorted(IDENTITY_KEYS):
        value = flt[key]
        if key == "schema_version":
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise InvalidFilter("schema_version do filtro inválida")
        elif not isinstance(value, str) or not value:
            raise InvalidFilter(f"filtro com {key} inválido")
        must.append({"key": key, "match": {"value": value}})
    return {"must": must}


class QdrantDocuments:
    def __init__(self, qdrant_url: str, *, timeout: float = 8.0):
        self.qdrant_url = str(qdrant_url).rstrip("/")
        self.timeout = float(timeout)
        if not self.qdrant_url or self.timeout <= 0:
            raise ValueError("configuração Qdrant inválida")

    def _request(self, method: str, path: str, body=None):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(
            self.qdrant_url + path, data=data,
            headers={"Content-Type": "application/json"}, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read(_MAX_RESPONSE + 1)
                if len(raw) > _MAX_RESPONSE:
                    raise ResponseInvalid("resposta Qdrant acima do tecto")
                try:
                    payload = json.loads(raw.decode() or "{}")
                except (UnicodeDecodeError, json.JSONDecodeError) as e:
                    raise ResponseInvalid(f"JSON Qdrant inválido: {e}") from e
                if not isinstance(payload, dict):
                    raise ResponseInvalid("resposta Qdrant não é objeto")
                return payload
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise CollectionAbsent(f"coleção ausente: {path}") from e
            raise ResponseInvalid(f"HTTP {e.code} em {path}") from e
        except (TimeoutError, urllib.error.URLError, OSError) as e:
            if isinstance(e, TimeoutError) or "timed out" in str(e).lower():
                raise QdrantTimeout(f"{method} {path}: timeout") from e
            raise QdrantUnavailable(f"{method} {path}: {e}") from e

    def inspect_schema(self, collection: str) -> CollectionSchema:
        collection = _collection(collection)
        body = self._request("GET", f"/collections/{collection}")
        result = body.get("result")
        if not isinstance(result, dict):
            raise ResponseInvalid("resposta de schema sem result")
        config = result.get("config")
        params = config.get("params") if isinstance(config, dict) else None
        vectors = params.get("vectors") if isinstance(params, dict) else None
        if not isinstance(vectors, dict):
            raise SchemaMismatch("configuração vectors ausente")
        # named vectors have nested dict values; the document contract is one
        # unnamed vector, represented by top-level size/distance.
        named = any(isinstance(v, dict) for v in vectors.values()) or (
            "size" not in vectors)
        if named or vectors.get("size") != EXPECTED_DIM:
            raise SchemaMismatch("ai_documents não usa vector único 1024")
        if str(vectors.get("distance")) != EXPECTED_DISTANCE:
            raise SchemaMismatch("ai_documents não usa Cosine")
        if params.get("sparse_vectors"):
            raise SchemaMismatch("ai_documents não pode ter sparse vectors")
        indexes = result.get("payload_schema")
        if not isinstance(indexes, dict):
            raise ResponseInvalid("payload_schema ausente")
        missing = PAYLOAD_INDEXES - set(indexes)
        if missing:
            raise SchemaMismatch(f"payload indexes ausentes: {sorted(missing)}")
        return CollectionSchema(
            collection=collection, dim=int(vectors["size"]),
            distance=str(vectors["distance"]), named=False,
            payload_indexes=tuple(sorted(indexes)))

    def count_exact(self, collection: str, flt: dict) -> int:
        collection = _collection(collection)
        qfilter = identity_filter(flt)
        body = {"exact": True, "filter": qfilter}
        res = self._request("POST", f"/collections/{collection}/points/count", body)
        result = res.get("result")
        if not isinstance(result, dict) or not isinstance(result.get("count"), int):
            raise ResponseInvalid("resposta de count inválida")
        return result["count"]

    def scroll_page(self, collection: str, flt: dict, *, limit: int = 256,
                    offset=None, with_vector: bool = False) -> ScrollPage:
        collection = _collection(collection)
        qfilter = identity_filter(flt)
        if not isinstance(limit, int) or limit < 1 or limit > _MAX_PAGE:
            raise PaginationLimit(f"limit de página inválido: {limit}")
        if offset is not None and not isinstance(offset, (str, int)):
            raise ResponseInvalid("offset de scroll inválido")
        body = {"limit": limit, "with_payload": True,
                "with_vector": bool(with_vector), "filter": qfilter}
        if offset is not None:
            body["offset"] = offset
        res = self._request("POST", f"/collections/{collection}/points/scroll", body)
        result = res.get("result")
        if not isinstance(result, dict) or not isinstance(result.get("points"), list):
            raise ResponseInvalid("resposta de scroll inválida")
        nxt = result.get("next_page_offset")
        if nxt is not None and not isinstance(nxt, (str, int)):
            raise ResponseInvalid("next_page_offset inválido")
        return ScrollPage(points=list(result["points"]), next_offset=nxt)

    def scroll_all(self, collection: str, flt: dict, *, page_size: int = 256,
                   max_points: int = _MAX_POINTS, with_vector: bool = False) -> list[dict]:
        """Read all matching points without claiming snapshot isolation."""
        if not isinstance(max_points, int) or max_points < 0 or max_points > _MAX_POINTS:
            raise PaginationLimit("max_points inválido")
        out = []
        seen = set()
        offset = None
        pages = 0
        while True:
            page = self.scroll_page(collection, flt, limit=page_size,
                                    offset=offset, with_vector=with_vector)
            pages += 1
            for p in page.points:
                pid = p.get("id")
                if not isinstance(pid, (str, int)):
                    raise ResponseInvalid("ponto sem id")
                if pid in seen:
                    raise IncompleteScroll(f"id duplicado no scroll: {pid}")
                seen.add(pid)
                out.append(p)
            if len(out) > max_points:
                raise PaginationLimit(f"scroll excedeu max_points={max_points}")
            if page.next_offset is None:
                return out
            if page.next_offset == offset:
                raise IncompleteScroll("scroll sem progresso")
            if not page.points:
                raise IncompleteScroll("página vazia com offset seguinte")
            if pages > 10_000:
                raise PaginationLimit("demasiadas páginas de scroll")
            offset = page.next_offset

    def scan_bounded(self, collection: str, *, page_size: int = 256,
                     max_points: int = 2000, with_vector: bool = False) -> list[dict]:
        """Bounded read-only scan (no identity filter); for reconciliation.

        This is not an authorization boundary. Callers must apply policy and
        exact ownership checks before any mutation.
        """
        collection = _collection(collection)
        if (not isinstance(max_points, int) or max_points < 0
                or max_points > _MAX_POINTS or page_size < 1 or page_size > _MAX_PAGE):
            raise PaginationLimit("limites de scan inválidos")
        out, seen, offset, pages = [], set(), None, 0
        while True:
            body = {"limit": page_size, "with_payload": True,
                    "with_vector": bool(with_vector)}
            if offset is not None:
                body["offset"] = offset
            res = self._request("POST", f"/collections/{collection}/points/scroll", body)
            result = res.get("result")
            if not isinstance(result, dict) or not isinstance(result.get("points"), list):
                raise ResponseInvalid("resposta de scan inválida")
            for p in result["points"]:
                pid = p.get("id")
                if not isinstance(pid, (str, int)):
                    raise ResponseInvalid("ponto sem id no scan")
                if pid in seen:
                    raise IncompleteScroll(f"id duplicado no scan: {pid}")
                seen.add(pid)
                out.append(p)
            if len(out) > max_points:
                raise PaginationLimit("scan excedeu max_points")
            nxt = result.get("next_page_offset")
            if nxt is None:
                return out
            if nxt == offset:
                raise IncompleteScroll("scan sem progresso")
            pages += 1
            if pages > 10_000:
                raise PaginationLimit("demasiadas páginas de scan")
            offset = nxt

    def delete_point_ids(self, collection: str, point_ids: list[str]) -> None:
        """Delete exact validated point IDs only; never a filter/wildcard."""
        collection = _collection(collection)
        if not isinstance(point_ids, list) or len(point_ids) > _MAX_POINTS:
            raise InvalidPoint("lista de IDs inválida/too large")
        ids = []
        for pid in point_ids:
            try:
                uuid.UUID(str(pid))
            except (ValueError, TypeError, AttributeError) as e:
                raise InvalidPoint(f"id inválido: {pid!r}") from e
            ids.append(str(pid))
        if not ids:
            return
        for i in range(0, len(ids), 64):
            self._request("POST", f"/collections/{collection}/points/delete?wait=true",
                          {"points": ids[i:i + 64]})

    def upsert_points(self, collection: str, points: list[dict], *,
                      batch_size: int = 64) -> None:
        collection = _collection(collection)
        if not isinstance(points, list) or not isinstance(batch_size, int) or batch_size < 1:
            raise InvalidPoint("lista/batch de pontos inválidos")
        if len(points) > _MAX_POINTS:
            raise PaginationLimit("demasiados pontos numa publicação")
        seen = set()
        for p in points:
            if not isinstance(p, dict):
                raise InvalidPoint("ponto não é objeto")
            pid = p.get("id")
            try:
                uuid.UUID(str(pid))
            except (ValueError, TypeError, AttributeError) as e:
                raise InvalidPoint(f"id inválido: {pid!r}") from e
            if pid in seen:
                raise InvalidPoint(f"id duplicado no batch: {pid}")
            seen.add(pid)
            payload = validate_payload(p.get("payload"))
            expected = make_point_id(
                payload["project_id"], payload["document_id"],
                payload["version_id"], payload["ordinal"], payload["text_hash"],
                payload["model_digest"], payload["schema_version"])
            if str(pid) != expected:
                raise InvalidPoint("id não corresponde à identidade/payload")
            validate_vector(p.get("vector"))
        for i in range(0, len(points), batch_size):
            chunk = points[i:i + batch_size]
            self._request("PUT", f"/collections/{collection}/points?wait=true",
                          {"points": chunk})

    def delete_exact(self, collection: str, flt: dict) -> None:
        collection = _collection(collection)
        try:
            qfilter = identity_filter(flt)
        except InvalidFilter as e:
            raise DeleteScopeIncomplete(f"delete sem identidade completa: {e}") from e
        self._request("POST", f"/collections/{collection}/points/delete?wait=true",
                      {"filter": qfilter})
