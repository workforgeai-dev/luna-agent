"""Memória persistente por projeto. SEPARADA de Documents e de RAG.

Reutiliza o Qdrant central (colecção `ai_memory`, scoped) + bge-m3 + reranker.
Cada memória é tipada, tem confiança e estado, e o passado nunca é apagado em
silêncio (supersede/invalidate com histórico). Segredos são REJEITADOS na escrita.

MEMORY != DOCUMENTS != RAG: um documento NÃO vira memória automaticamente.
stdlib-only.
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Optional

from .knowledge import Chunk, QdrantKnowledge, Scope, looks_secret
from .qstore import QdrantWriter

# categorias (tipo de memória)
TYPES = ("FACT", "DECISION", "PREFERENCE", "CONSTRAINT", "PROJECT_STATE", "TODO", "REFERENCE")
# confiança — nunca converter MODEL_INFERRED em CONFIRMED automaticamente
CONFIDENCE = ("CONFIRMED", "USER_STATED", "INFERRED", "MODEL_INFERRED")
# estado — o passado mantém-se com histórico
ACTIVE, SUPERSEDED, INVALIDATED = "ACTIVE", "SUPERSEDED", "INVALIDATED"


class MemoryError_(RuntimeError):
    pass


class SecretRejected(MemoryError_):
    pass


@dataclass
class MemoryItem:
    content: str
    project_id: str
    type: str = "FACT"
    source: str = "user"
    confidence: str = "USER_STATED"
    scope: str = Scope.PROJECT
    status: str = ACTIVE
    tags: list = field(default_factory=list)
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    supersedes: str = ""
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    expires_at: Optional[float] = None

    def payload(self) -> dict:
        return {"text": self.content, "content": self.content, "project_id": self.project_id,
                "type": self.type, "source": self.source, "confidence": self.confidence,
                "scope": self.scope, "status": self.status, "tags": self.tags,
                "mem_id": self.id, "supersedes": self.supersedes, "trust": "MEMORY",
                "content_type": self.type, "created_at": self.created_at,
                "updated_at": self.updated_at, "expires_at": self.expires_at}


def classify_type(content: str) -> str:
    c = content.lower()
    if any(w in c for w in ("decidimos", "decisão", "vamos usar", "escolhemos", "adotámos", "adotamos")):
        return "DECISION"
    if any(w in c for w in ("não queremos", "nunca", "não usar", "proibido", "tem de", "obrigatório", "sempre que")):
        return "CONSTRAINT"
    if any(w in c for w in ("prefiro", "preferimos", "usa sempre", "pt-pt", "estilo", "convenção")):
        return "PREFERENCE"
    if any(w in c for w in ("todo", "falta", "por fazer", "pendente")):
        return "TODO"
    if any(w in c for w in ("estado atual", "neste momento", "fase", "em curso")):
        return "PROJECT_STATE"
    return "FACT"


class MemoryStore:
    """Escrita via QdrantWriter; leitura semântica via QdrantKnowledge (scoped)."""

    def __init__(self, *, qdrant_url: str, embed_endpoint: str, embed_model: str,
                 collection: str = "ai_memory", sparse_url: str = "", rerank_url: str = "",
                 top_k: int = 6, timeout: float = 8.0):
        self.collection = collection
        self.writer = QdrantWriter(qdrant_url=qdrant_url, embed_endpoint=embed_endpoint,
                                   embed_model=embed_model, timeout=timeout)
        self.reader = QdrantKnowledge(
            qdrant_url=qdrant_url, collection=collection, embed_endpoint=embed_endpoint,
            embed_model=embed_model, rerank_url=rerank_url, vector_mode="single",
            scoped=True, top_k=top_k, timeout=timeout)
        self.top_k = top_k

    # -- escrita -----------------------------------------------------------
    def add(self, content: str, *, project_id: str, type: Optional[str] = None,
            source: str = "user", confidence: str = "USER_STATED",
            scope: str = Scope.PROJECT, tags: Optional[list] = None,
            supersedes: str = "") -> MemoryItem:
        content = content.strip()
        if not content:
            raise MemoryError_("memória vazia")
        if looks_secret(content):
            raise SecretRejected("conteúdo parece conter um segredo; recusado (usa um cofre, não a memória)")
        for t in (tags or []):
            if looks_secret(str(t)):
                raise SecretRejected(f"tag parece conter um segredo; recusado: {str(t)[:20]}…")
        item = MemoryItem(content=content, project_id=project_id,
                          type=(type or classify_type(content)), source=source,
                          confidence=confidence, scope=scope, tags=tags or [],
                          supersedes=supersedes)
        self.writer.ensure_collection(self.collection)
        vec = self.writer.embed(content)
        self.writer.upsert(self.collection, [{"id": _uuid(item.project_id, item.id), "vector": vec,
                                              "payload": item.payload()}])
        return item

    def supersede(self, old_id: str, new_content: str, *, project_id: str,
                  type: Optional[str] = None, confidence: str = "USER_STATED") -> MemoryItem:
        """Nova informação contraditória: marca a antiga SUPERSEDED (histórico) e cria
        a nova a apontar para ela. NÃO apaga o passado."""
        old = self.inspect(old_id, project_id=project_id)
        if old is None:
            raise MemoryError_(f"memória {old_id} não encontrada neste projeto")
        self._set_status(old_id, project_id, SUPERSEDED)
        return self.add(new_content, project_id=project_id, type=type,
                        confidence=confidence, supersedes=old_id)

    def forget(self, mem_id: str, *, project_id: str) -> bool:
        if self.inspect(mem_id, project_id=project_id) is None:
            return False
        self.writer.delete_by_filter(self.collection, {"must": [
            {"key": "mem_id", "match": {"value": mem_id}},
            {"key": "project_id", "match": {"value": project_id}}]})
        return True

    def invalidate(self, mem_id: str, *, project_id: str) -> bool:
        if self.inspect(mem_id, project_id=project_id) is None:
            return False
        self._set_status(mem_id, project_id, INVALIDATED)
        return True

    def purge(self, project_id: str) -> int:
        n = self.writer.count(self.collection, self._proj_filter(project_id))
        self.writer.delete_by_filter(self.collection, self._proj_filter(project_id))
        return n

    def _set_status(self, mem_id: str, project_id: str, status: str) -> None:
        pts = self.writer.scroll(self.collection, {"must": [
            {"key": "mem_id", "match": {"value": mem_id}},
            {"key": "project_id", "match": {"value": project_id}}]}, limit=4, with_vector=True)
        for p in pts:
            pl = dict(p.get("payload", {}))
            pl["status"] = status
            pl["updated_at"] = time.time()
            self.writer.upsert(self.collection, [{"id": p["id"], "vector": p.get("vector"), "payload": pl}])

    # -- leitura -----------------------------------------------------------
    def list(self, project_id: str, *, type: Optional[str] = None,
             status: str = ACTIVE, limit: int = 200) -> list[dict]:
        must = [{"key": "project_id", "match": {"value": project_id}}]
        if status:
            must.append({"key": "status", "match": {"value": status}})
        if type:
            must.append({"key": "type", "match": {"value": type}})
        pts = self.writer.scroll(self.collection, {"must": must}, limit=limit)
        return sorted((p.get("payload", {}) for p in pts),
                      key=lambda pl: pl.get("created_at", 0), reverse=True)

    def inspect(self, mem_id: str, *, project_id: str) -> Optional[dict]:
        pts = self.writer.scroll(self.collection, {"must": [
            {"key": "mem_id", "match": {"value": mem_id}},
            {"key": "project_id", "match": {"value": project_id}}]}, limit=1)
        return pts[0].get("payload") if pts else None

    def search(self, query: str, *, project_id: str, top_k: Optional[int] = None,
               types: Optional[list] = None) -> list[Chunk]:
        extra = [{"key": "status", "match": {"value": ACTIVE}}]
        if types:
            extra.append({"key": "type", "match": {"any": list(types)}})
        return self.reader.search(query, project_id=project_id,
                                  scopes=(Scope.GLOBAL, Scope.PROJECT, Scope.PRIVATE),
                                  top_k=top_k or self.top_k, extra_must=extra)

    def recall(self, query: str, *, project_id: str, top_k: Optional[int] = None) -> list[Chunk]:
        return self.search(query, project_id=project_id, top_k=top_k)

    def health(self) -> dict:
        return self.reader.health()

    def _proj_filter(self, project_id: str) -> dict:
        return {"must": [{"key": "project_id", "match": {"value": project_id}}]}


def _uuid(project_id: str, short: str) -> str:
    # inclui project_id no namespace: defesa em profundidade contra colisão de ids curtos
    return str(uuid.uuid5(uuid.NAMESPACE_OID, f"mem::{project_id}::{short}"))


def build_memory_store(config) -> Optional["MemoryStore"]:
    if not getattr(config, "memory_enabled", True):
        return None
    return MemoryStore(
        qdrant_url=config.qdrant_url, embed_endpoint=config.embed_endpoint,
        embed_model=config.embed_model, collection=config.memory_collection,
        rerank_url=config.rerank_url, top_k=config.memory_top_k, timeout=config.rag_timeout)
