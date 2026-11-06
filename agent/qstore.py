"""Escrita/gestão de colecções Qdrant (upsert/delete/scroll/count), reutilizando o
MESMO Qdrant + o MESMO embed (bge-m3 local) da camada RAG. NÃO é uma 2ª vector DB
nem uma 2ª stack de embeddings — é o lado de escrita da infra já existente.

Usado por Memory e Documents. stdlib-only.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
import uuid
from typing import Optional

from .embeddings import EmbeddingError, EmbeddingProvider, EmbeddingRequest, validate_batch
from .knowledge import KnowledgeUnavailable, _get, _post

_NS = uuid.UUID("a1c3e5f7-0000-4000-8000-000000000000")   # namespace estável p/ ids determinísticos


def stable_id(*parts: str) -> str:
    return str(uuid.uuid5(_NS, "::".join(parts)))


class QdrantWriter:
    def __init__(self, *, qdrant_url: str, embed_endpoint: str, embed_model: str,
                 timeout: float = 8.0, dim: int = 1024,
                 embedding_provider: Optional[EmbeddingProvider] = None):
        self.qdrant_url = qdrant_url.rstrip("/")
        self.embed_endpoint = embed_endpoint
        self.embed_model = embed_model
        self.timeout = timeout
        self.dim = dim
        self.embedding_provider = embedding_provider

    def embed(self, text: str) -> list[float]:
        if self.embedding_provider is None:
            d = _post(self.embed_endpoint,
                      {"model": self.embed_model, "input": text}, self.timeout)
            return d["embeddings"][0]
        try:
            batch = self.embedding_provider.embed(EmbeddingRequest(
                texts=(text,), timeout_s=self.timeout))
            batch = validate_batch(batch, identity=batch.identity,
                                   expected_count=1)
            return list(batch.vectors[0])
        except EmbeddingError as e:
            raise KnowledgeUnavailable(f"embedding provider: {e}") from e

    def _req(self, method: str, path: str, body=None):
        url = f"{self.qdrant_url}{path}"
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(url, data=data,
                                     headers={"Content-Type": "application/json"}, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read().decode() or "{}")
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise KnowledgeUnavailable(f"{method} {path}: {e}")

    def exists(self, collection: str) -> bool:
        try:
            _get(f"{self.qdrant_url}/collections/{collection}", self.timeout)
            return True
        except KnowledgeUnavailable:
            return False

    def ensure_collection(self, collection: str) -> None:
        if self.exists(collection):
            return
        self._req("PUT", f"/collections/{collection}",
                  {"vectors": {"size": self.dim, "distance": "Cosine"}})
        # índices de payload para filtrar por projeto/scope de forma eficiente
        for field in ("project_id", "scope", "document_id", "type", "status"):
            try:
                self._req("PUT", f"/collections/{collection}/index?wait=true",
                          {"field_name": field, "field_schema": "keyword"})
            except KnowledgeUnavailable:
                pass

    def upsert(self, collection: str, points: list[dict]) -> None:
        if points:
            self._req("PUT", f"/collections/{collection}/points?wait=true", {"points": points})

    def delete_by_filter(self, collection: str, flt: dict) -> None:
        self._req("POST", f"/collections/{collection}/points/delete?wait=true", {"filter": flt})

    def scroll(self, collection: str, flt: dict | None = None, limit: int = 256,
               with_vector: bool = False) -> list[dict]:
        body = {"limit": limit, "with_payload": True, "with_vector": with_vector}
        if flt:
            body["filter"] = flt
        try:
            res = self._req("POST", f"/collections/{collection}/points/scroll", body)
        except KnowledgeUnavailable:
            # M34: colecção que nunca foi escrita responde 404, e isso NÃO é
            # indisponibilidade — é o arranque a frio de um projecto novo, onde
            # a resposta certa é "não há nada". Medido numa corrida real: cinco
            # tasks seguidas a registar "infraestrutura em baixo" com o Qdrant
            # perfeitamente de pé. Confundir vazio com inalcançável é o mesmo
            # erro que M33 combate do lado da evidência; só se devolve vazio
            # depois de CONFIRMAR que o servidor responde e a colecção não
            # existe. Qualquer outra falha continua a propagar.
            if not self.exists(collection) and self.alive():
                return []
            raise
        return res.get("result", {}).get("points", [])

    def alive(self) -> bool:
        """O servidor responde? Distingue 'colecção não existe' de 'Qdrant em
        baixo', que é a diferença entre não ter dados e não saber."""
        try:
            _get(f"{self.qdrant_url}/collections", self.timeout)
            return True
        except KnowledgeUnavailable:
            return False

    def count(self, collection: str, flt: dict | None = None) -> int:
        """Exact count. Unavailability is an error, never an empty result.

        Callers that need a best-effort/empty-on-error count must handle the
        KnowledgeUnavailable exception explicitly; silently returning zero made
        infrastructure failure indistinguishable from a verified empty set.
        """
        body = {"exact": True}
        if flt:
            body["filter"] = flt
        res = self._req("POST", f"/collections/{collection}/points/count", body)
        result = res.get("result")
        if not isinstance(result, dict) or not isinstance(result.get("count"), int):
            raise KnowledgeUnavailable("resposta de count inválida")
        return result["count"]
