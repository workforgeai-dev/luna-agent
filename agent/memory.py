"""Memória persistente por projeto. SEPARADA de Documents e de RAG.

Reutiliza o Qdrant central (colecção `ai_memory`, scoped) + bge-m3 + reranker.
Cada memória é tipada, tem confiança e estado, e o passado nunca é apagado em
silêncio (supersede/invalidate com histórico). Segredos são REJEITADOS na escrita.

MEMORY != DOCUMENTS != RAG: um documento NÃO vira memória automaticamente.
5D: validade explícita (`valid_from`/`valid_until`), revalidação com evidência,
tombstone sem conteúdo no forget e conflitos persistidos no `meta`.
stdlib-only.
"""
from __future__ import annotations

import hashlib
import time
import uuid
from dataclasses import dataclass, field
from typing import Optional

from .knowledge import Chunk, QdrantKnowledge, Scope, looks_secret
from .qstore import QdrantWriter

# categorias (tipo de memória). EPISODIC/LESSON: missão M14 — acontecimentos
# relevantes de tasks (Fase 16) e preparação para aprendizagem procedural
# futura (Fase 17, NÃO um Skill System ainda). OUTCOME: missão M20 — um
# desfecho de task estruturado e agregável (agent/outcome_learning.py),
# distinto de EPISODIC (que é um resumo em prosa de UMA falha memorável)
# porque OUTCOME é sempre lido de volta em lote para estatística por
# contexto, nunca por semelhança semântica individual.
TYPES = ("FACT", "DECISION", "PREFERENCE", "CONSTRAINT", "PROJECT_STATE", "TODO", "REFERENCE",
        "EPISODIC", "LESSON", "OUTCOME")
# confiança — nunca converter MODEL_INFERRED em CONFIRMED automaticamente
CONFIDENCE = ("CONFIRMED", "USER_STATED", "INFERRED", "MODEL_INFERRED")
# estado — o passado mantém-se com histórico. EXPIRED (M14 Fase 12): TTL
# venceu (agent/memory_governance.py::consolidate()), distinto de INVALIDATED
# (alguém decidiu que estava errado) e de SUPERSEDED (substituído por algo
# novo) — a RAZÃO da saída de circulação fica sempre explícita.
ACTIVE, SUPERSEDED, INVALIDATED, EXPIRED, TOMBSTONED = (
    "ACTIVE", "SUPERSEDED", "INVALIDATED", "EXPIRED", "TOMBSTONED")
TOMBSTONE_PENDING = "TOMBSTONE_PENDING"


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
    # M14: chave curta opcional para dedup/conflito por ASSUNTO em vez de só
    # por semelhança textual (agent/memory_governance.py) — "" para memórias
    # manuais (`ai memory add`) continua válido, dedup cai para texto.
    subject: str = ""
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    expires_at: Optional[float] = None
    # 5D: validade explícita, separada do TTL de retenção. `valid_until` e
    # `expires_at` são ambos aplicados; o menor vence. `last_verified_at` só
    # pode ser escrito por revalidate() com evidência explícita.
    valid_from: Optional[float] = None
    valid_until: Optional[float] = None
    last_verified_at: Optional[float] = None
    verification: dict = field(default_factory=dict)
    content_hash: str = ""

    def __post_init__(self):
        if not self.content_hash:
            self.content_hash = hashlib.sha256(self.content.encode()).hexdigest()
    # M20: metadados estruturados, aditivos e OPCIONAIS — só usados por
    # type="OUTCOME" (agent/outcome_learning.py) para guardar as dimensões
    # contextuais agregáveis (estratégia/domínio/skill/trust/...) sem
    # inventar uma segunda tabela: são só mais campos no MESMO payload do
    # Qdrant `ai_memory`, lidos de volta por scroll+filtro Python (ver
    # agent/outcome_learning.py::aggregate()). Vazio ({}) para todos os
    # outros tipos — nunca um campo obrigatório novo.
    meta: dict = field(default_factory=dict)

    def payload(self) -> dict:
        return {"text": self.content, "content": self.content, "project_id": self.project_id,
                "type": self.type, "source": self.source, "confidence": self.confidence,
                "scope": self.scope, "status": self.status, "tags": self.tags,
                "mem_id": self.id, "supersedes": self.supersedes, "subject": self.subject,
                "trust": "MEMORY", "content_type": self.type, "created_at": self.created_at,
                "updated_at": self.updated_at, "expires_at": self.expires_at,
                "valid_from": self.valid_from, "valid_until": self.valid_until,
                "last_verified_at": self.last_verified_at,
                "verification": self.verification, "content_hash": self.content_hash,
                "meta": self.meta}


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
                 top_k: int = 6, timeout: float = 8.0,
                 embedding_provider=None, observer=None):
        self.collection = collection
        self.writer = QdrantWriter(qdrant_url=qdrant_url, embed_endpoint=embed_endpoint,
                                   embed_model=embed_model, timeout=timeout,
                                   embedding_provider=embedding_provider)
        self.reader = QdrantKnowledge(
            qdrant_url=qdrant_url, collection=collection, embed_endpoint=embed_endpoint,
            embed_model=embed_model, rerank_url=rerank_url, vector_mode="single",
            scoped=True, top_k=top_k, timeout=timeout,
            embedding_provider=embedding_provider)
        self.embedding_provider = embedding_provider
        self.top_k = top_k
        self.observer = observer

    def _observe(self, event: str, *, project_id: str = "", outcome: str = "OK",
                 **fields) -> None:
        """Telemetria best-effort: nunca altera o resultado da operação."""
        obs = self.observer
        if obs is None:
            return
        try:
            obs.record(event, project_id=project_id, outcome=outcome, **fields)
        except Exception:
            pass

    # -- escrita -----------------------------------------------------------
    def add(self, content: str, *, project_id: str, type: Optional[str] = None,
            source: str = "user", confidence: str = "USER_STATED",
            scope: str = Scope.PROJECT, tags: Optional[list] = None,
            supersedes: str = "", subject: str = "",
            expires_at: Optional[float] = None, meta: Optional[dict] = None,
            valid_from: Optional[float] = None,
            valid_until: Optional[float] = None,
            verification: Optional[dict] = None) -> MemoryItem:
        content = content.strip()
        if not content:
            raise MemoryError_("memória vazia")
        if looks_secret(content):
            raise SecretRejected("conteúdo parece conter um segredo; recusado (usa um cofre, não a memória)")
        for t in (tags or []):
            if looks_secret(str(t)):
                raise SecretRejected(f"tag parece conter um segredo; recusado: {str(t)[:20]}…")
        _validate_validity(valid_from, valid_until)
        verification = _validate_verification(verification)
        item = MemoryItem(content=content, project_id=project_id,
                          type=(type or classify_type(content)), source=source,
                          confidence=confidence, scope=scope, tags=tags or [],
                          supersedes=supersedes, subject=subject, expires_at=expires_at,
                          valid_from=valid_from, valid_until=valid_until,
                          verification=dict(verification or {}), meta=meta or {})
        self.writer.ensure_collection(self.collection)
        vec = self.writer.embed(content)
        self.writer.upsert(self.collection, [{"id": _uuid(item.project_id, item.id), "vector": vec,
                                              "payload": item.payload()}])
        self._observe("knowledge.memory.add", project_id=project_id,
                      status=item.status, type=item.type, confidence=item.confidence,
                      scope=item.scope)
        return item

    def supersede(self, old_id: str, new_content: str, *, project_id: str,
                  type: Optional[str] = None, confidence: str = "USER_STATED",
                  subject: str = "", scope: str = Scope.PROJECT,
                  tags: Optional[list] = None, expires_at: Optional[float] = None,
                  meta: Optional[dict] = None, valid_from: Optional[float] = None,
                  valid_until: Optional[float] = None,
                  verification: Optional[dict] = None) -> MemoryItem:
        """Nova informação contraditória: marca a antiga SUPERSEDED (histórico) e cria
        a nova a apontar para ela. NÃO apaga o passado."""
        old = self.inspect(old_id, project_id=project_id)
        if old is None:
            raise MemoryError_(f"memória {old_id} não encontrada neste projeto")
        self._set_status(old_id, project_id, SUPERSEDED)
        item = self.add(new_content, project_id=project_id, type=type,
                        confidence=confidence, scope=scope, tags=tags,
                        supersedes=old_id, subject=subject, expires_at=expires_at,
                        meta=meta, valid_from=valid_from, valid_until=valid_until,
                        verification=verification)
        self._observe("knowledge.memory.supersede", project_id=project_id,
                      status=SUPERSEDED, type=item.type, confidence=item.confidence,
                      scope=item.scope)
        return item

    def forget(self, mem_id: str, *, project_id: str, reason: str = "user_forget") -> bool:
        """Elimina o conteúdo e deixa um recibo tombstone sem conteúdo.

        O tombstone é escrito ANTES da remoção física, mas tem `mem_id`
        diferente e payload sem `text`/`content`; assim o delete exacto do
        original nunca o apanha. Se a remoção falhar, a operação levanta e não
        declara sucesso. Um segundo forget é idempotente (True se o recibo já
        existe)."""
        pts = self.writer.scroll(self.collection, {"must": [
            {"key": "mem_id", "match": {"value": mem_id}},
            {"key": "project_id", "match": {"value": project_id}}]},
            limit=4, with_vector=True)
        live = [p for p in pts if (p.get("payload") or {}).get("status")
                not in (TOMBSTONED, TOMBSTONE_PENDING)]
        tomb_id = _uuid(project_id, f"tombstone::{mem_id}")
        now = time.time()
        if not live:
            pending = self._pending_tombstone(tomb_id, project_id)
            if pending is not None:
                # crash depois do delete e antes de finalizar: só falta o
                # estado final do recibo; nunca apagamos conteúdo de terceiros.
                pending["status"] = TOMBSTONED
                pending["updated_at"] = now
                self.writer.upsert(self.collection, [{
                    "id": tomb_id, "vector": [0.0] * self.writer.dim,
                    "payload": pending}])
                self._observe("knowledge.memory.forget", project_id=project_id,
                              outcome="RECOVERED", status=TOMBSTONED)
                return True
            done = bool(self.get_tombstone(mem_id, project_id=project_id))
            self._observe("knowledge.memory.forget", project_id=project_id,
                          outcome="OK" if done else "SKIP", status=TOMBSTONED)
            return done
        payloads = []
        for p in live:
            pl = dict(p.get("payload") or {})
            payloads.append({
                "id": tomb_id,
                # vector neutro: o recibo não conserva o embedding do conteúdo
                "vector": [0.0] * self.writer.dim,
                "payload": {
                    "mem_id": tomb_id, "tombstone_for": mem_id,
                    "project_id": project_id, "status": TOMBSTONE_PENDING,
                    "tombstone": True, "content": "", "text": "",
                    "content_hash": pl.get("content_hash") or hashlib.sha256(
                        str(pl.get("content", "")).encode()).hexdigest(),
                    "original_type": pl.get("type", ""),
                    "original_scope": pl.get("scope", ""),
                    "original_confidence": pl.get("confidence", ""),
                    "reason": str(reason)[:80], "deleted_at": now,
                    "created_at": pl.get("created_at"), "updated_at": now,
                }})
        self.writer.upsert(self.collection, payloads)
        try:
            self.writer.delete_by_filter(self.collection, {"must": [
                {"key": "mem_id", "match": {"value": mem_id}},
                {"key": "project_id", "match": {"value": project_id}}]})
            remaining = self.writer.count(self.collection, {"must": [
                {"key": "mem_id", "match": {"value": mem_id}},
                {"key": "project_id", "match": {"value": project_id}}]})
            if remaining:
                raise MemoryError_("forget não conseguiu remover o conteúdo original")
            final = dict(payloads[-1]["payload"])
            final["status"] = TOMBSTONED
            final["updated_at"] = time.time()
            self.writer.upsert(self.collection, [{
                "id": tomb_id, "vector": [0.0] * self.writer.dim, "payload": final}])
        except Exception:
            self._observe("knowledge.memory.forget", project_id=project_id,
                          outcome="ERROR", reason_code="other", status=TOMBSTONE_PENDING)
            raise
        self._observe("knowledge.memory.forget", project_id=project_id,
                      outcome="OK", status=TOMBSTONED)
        return True

    def _pending_tombstone(self, tomb_id: str, project_id: str) -> Optional[dict]:
        pts = self.writer.scroll(self.collection, {"must": [
            {"key": "mem_id", "match": {"value": tomb_id}},
            {"key": "project_id", "match": {"value": project_id}},
            {"key": "status", "match": {"value": TOMBSTONE_PENDING}}]}, limit=1)
        return dict(pts[0].get("payload") or {}) if pts else None

    def get_tombstone(self, mem_id: str, *, project_id: str) -> Optional[dict]:
        """Recibo de eliminação, sem conteúdo. None se nunca foi eliminado."""
        pts = self.writer.scroll(self.collection, {"must": [
            {"key": "tombstone_for", "match": {"value": mem_id}},
            {"key": "project_id", "match": {"value": project_id}},
            {"key": "status", "match": {"value": TOMBSTONED}}]}, limit=1)
        return dict(pts[0].get("payload") or {}) if pts else None

    def invalidate(self, mem_id: str, *, project_id: str) -> bool:
        if self.inspect(mem_id, project_id=project_id) is None:
            self._observe("knowledge.memory.invalidate", project_id=project_id,
                          outcome="SKIP", status=INVALIDATED)
            return False
        self._set_status(mem_id, project_id, INVALIDATED)
        self._observe("knowledge.memory.invalidate", project_id=project_id,
                      outcome="OK", status=INVALIDATED)
        return True

    def purge(self, project_id: str) -> int:
        n = self.writer.count(self.collection, self._proj_filter(project_id))
        self.writer.delete_by_filter(self.collection, self._proj_filter(project_id))
        self._observe("knowledge.memory.forget", project_id=project_id,
                      outcome="OK", count=n, status=TOMBSTONED)
        return n

    def sweep_expired(self, project_id: str) -> int:
        """M14 Fase 12/14: transições ACTIVE -> EXPIRED para itens cujo TTL
        (definido na promoção automática, agent/memory_governance.py) já
        passou. Histórico preservado — nunca apaga, só marca (mesmo princípio
        de invalidate()). `search()`/`list()` (status=ACTIVE por omissão) já
        excluem EXPIRED sem precisar de filtro extra por tempo em cada leitura
        — a aplicação da TTL acontece aqui, explicitamente, não passivamente."""
        n = 0
        for pl in self.list(project_id, status=ACTIVE, limit=1000):
            if is_expired(pl):
                self._set_status(pl["mem_id"], project_id, EXPIRED)
                n += 1
        if n:
            self._observe("knowledge.memory.expire", project_id=project_id,
                          outcome="OK", expired=n, status=EXPIRED)
        return n

    def count_expired(self, project_id: str) -> int:
        """Fase 14 dry-run: quantos itens sweep_expired() marcaria, sem escrever."""
        return sum(1 for pl in self.list(project_id, status=ACTIVE, limit=1000) if is_expired(pl))

    def _set_status(self, mem_id: str, project_id: str, status: str) -> None:
        self._update_payload(mem_id, project_id, lambda pl: pl.update(status=status))

    def _update_payload(self, mem_id: str, project_id: str, mutate) -> Optional[dict]:
        pts = self.writer.scroll(self.collection, {"must": [
            {"key": "mem_id", "match": {"value": mem_id}},
            {"key": "project_id", "match": {"value": project_id}}]}, limit=4, with_vector=True)
        updated = None
        for p in pts:
            pl = dict(p.get("payload", {}))
            if pl.get("status") == TOMBSTONED:
                continue
            mutate(pl)
            pl["updated_at"] = time.time()
            self.writer.upsert(self.collection, [{"id": p["id"], "vector": p.get("vector"),
                                                  "payload": pl}])
            updated = pl
        return updated

    def revalidate(self, mem_id: str, *, project_id: str, evidence: dict,
                   now: Optional[float] = None) -> Optional[dict]:
        """Marca uma memória ACTIVE como revalidada com evidência explícita.

        Não ressuscita stale: um item expirado/fora de validade recusa a
        operação. `last_verified_at` nunca é escrito sem `source`, `observed_at`
        e confirmação do hash do conteúdo actual."""
        if not isinstance(evidence, dict):
            raise MemoryError_("revalidação exige evidência explícita")
        source = str(evidence.get("source", "") or "").strip()
        observed_at = evidence.get("observed_at")
        if not source or not isinstance(observed_at, (int, float)) or isinstance(observed_at, bool):
            raise MemoryError_("evidência de revalidação exige source e observed_at")
        pl = self.inspect(mem_id, project_id=project_id)
        if pl is None:
            self._observe("knowledge.memory.revalidate", project_id=project_id,
                          outcome="SKIP", reason_code="not_found")
            return None
        if pl.get("status") != ACTIVE:
            self._observe("knowledge.memory.revalidate", project_id=project_id,
                          outcome="DENIED", reason_code="state", status=pl.get("status"))
            raise MemoryError_(f"memória {mem_id} não está ACTIVE")
        if is_expired(pl, now=now):
            self._observe("knowledge.memory.revalidate", project_id=project_id,
                          outcome="DENIED", reason_code="stale")
            raise MemoryError_(f"memória {mem_id} está stale; revalidação não a torna actual")
        current_hash = hashlib.sha256(str(pl.get("content", "")).encode()).hexdigest()
        declared = evidence.get("content_hash")
        if declared is not None and declared != current_hash:
            self._observe("knowledge.memory.revalidate", project_id=project_id,
                          outcome="DENIED", reason_code="evidence")
            raise MemoryError_("content_hash da evidência não corresponde ao conteúdo actual")
        at = now if now is not None else time.time()
        verification = {
            "source": source, "observed_at": float(observed_at),
            "content_hash": current_hash, "verifier": str(evidence.get("verifier", "user")),
        }
        updated = self._update_payload(mem_id, project_id, lambda p: p.update(
            last_verified_at=at, verification=verification))
        self._observe("knowledge.memory.revalidate", project_id=project_id,
                      outcome="OK", status=ACTIVE)
        return updated

    def record_conflict(self, *, project_id: str, a_id: str, b_id: str,
                        reason: str, resolved: bool = False, winner: str = "") -> bool:
        """Persiste um conflito no `meta` dos dois itens, sem apagar nenhum.

        O `consolidate()` só reconcilia o que já passou pelos gates; este
        registo torna o conflito (resolvido ou empatado) auditável e estável
        entre execuções, em vez de viver apenas no resumo efémero do comando.
        """
        if not a_id or not b_id or a_id == b_id:
            return False
        record = {"a": a_id, "b": b_id, "reason": str(reason)[:160],
                  "resolved": bool(resolved), "winner": winner, "at": time.time()}
        touched = False
        for mid in (a_id, b_id):
            pl = self.inspect(mid, project_id=project_id)
            if pl is None:
                continue
            meta = dict(pl.get("meta") or {})
            conflicts = list(meta.get("conflicts") or [])
            same = next((c for c in conflicts
                         if c.get("a") == record["a"] and c.get("b") == record["b"]
                         and c.get("reason") == record["reason"]
                         and c.get("resolved") == record["resolved"]), None)
            if same is not None:
                same["at"] = record["at"]
                same["winner"] = record["winner"]
            else:
                conflicts.append(record)
            meta["conflicts"] = conflicts[-50:]     # limite determinístico
            self._update_payload(mid, project_id, lambda p, m=meta: p.update(meta=m))
            touched = True
        if touched:
            self._observe("knowledge.memory.conflict", project_id=project_id,
                          outcome="OK", resolved=bool(resolved),
                          tie=not bool(resolved), reason_code="conflict")
        return touched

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

    def list_global(self, *, type: Optional[str] = None, status: str = ACTIVE,
                    limit: int = 200) -> list[dict]:
        """Itens scope=GLOBAL de qualquer projeto (o mesmo alcance que search()
        já dá a GLOBAL). Leitura apenas."""
        must = [{"key": "scope", "match": {"value": Scope.GLOBAL}}]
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
            {"key": "project_id", "match": {"value": project_id}}]}, limit=4)
        for p in pts:
            pl = p.get("payload") or {}
            if pl.get("status") != TOMBSTONED:
                return pl
        return None

    def search(self, query: str, *, project_id: str, top_k: Optional[int] = None,
               types: Optional[list] = None) -> list[Chunk]:
        started = time.perf_counter()
        extra = [{"key": "status", "match": {"value": ACTIVE}}]
        if types:
            extra.append({"key": "type", "match": {"any": list(types)}})
        limit = top_k or self.top_k
        # Pedir mais candidatos porque a validade explícita é aplicada também
        # em Python (o filtro Qdrant não cobre `valid_from` futuro e campos
        # antigos sem validade). Nunca devolver STALE como actual.
        window = max(limit * 4, 20)
        chunks = self.reader.search(
            query, project_id=project_id,
            scopes=(Scope.GLOBAL, Scope.PROJECT, Scope.PRIVATE),
            top_k=window, rerank_k=window, extra_must=extra)
        now = time.time()
        current = [c for c in chunks if not is_expired(
            {"expires_at": c.expires_at, "valid_until": c.valid_until,
             "valid_from": c.valid_from}, now=now)
                   and (c.valid_from is None or c.valid_from <= now)]
        future = sum(1 for c in chunks
                     if c.valid_from is not None and c.valid_from > now)
        stale = sum(1 for c in chunks
                    if (c.valid_from is None or c.valid_from <= now)
                    and is_expired({
                        "expires_at": c.expires_at, "valid_until": c.valid_until},
                        now=now))
        out = current[:limit]
        self._observe("knowledge.memory.search", project_id=project_id,
                      outcome="EMPTY" if not out else "OK",
                      candidates=len(chunks), accepted=len(out),
                      rejected=max(0, len(chunks) - len(current)),
                      stale_filtered=stale, future_filtered=future,
                      empty=1 if not out else 0,
                      duration_ms=(time.perf_counter() - started) * 1000)
        return out

    def recall(self, query: str, *, project_id: str, top_k: Optional[int] = None) -> list[Chunk]:
        return self.search(query, project_id=project_id, top_k=top_k)

    def health(self) -> dict:
        return self.reader.health()

    def _proj_filter(self, project_id: str) -> dict:
        return {"must": [{"key": "project_id", "match": {"value": project_id}}]}


def _validate_verification(verification: Optional[dict]) -> dict:
    if verification is None:
        return {}
    if not isinstance(verification, dict):
        raise MemoryError_("verification inválido")
    if verification:
        source = str(verification.get("source", "") or "").strip()
        observed_at = verification.get("observed_at")
        if not source or not isinstance(observed_at, (int, float)) or isinstance(observed_at, bool):
            raise MemoryError_("verification exige source e observed_at")
    return dict(verification)


def _validate_validity(valid_from: Optional[float], valid_until: Optional[float]) -> None:
    for name, value in (("valid_from", valid_from), ("valid_until", valid_until)):
        if value is not None and (not isinstance(value, (int, float)) or isinstance(value, bool)):
            raise MemoryError_(f"{name} inválido")
    if (valid_from is not None and valid_until is not None
            and valid_until < valid_from):
        raise MemoryError_("valid_until anterior a valid_from")


def effective_expiry(payload: dict) -> Optional[float]:
    """Menor entre TTL (`expires_at`) e validade explícita (`valid_until`)."""
    vals = [v for v in (payload.get("expires_at"), payload.get("valid_until"))
            if isinstance(v, (int, float)) and not isinstance(v, bool)]
    return min(vals) if vals else None


def is_expired(payload: dict, *, now: Optional[float] = None) -> bool:
    """True quando a validade efectiva (TTL ou `valid_until`) passou. Itens
    sem qualquer limite (histórico pré-M14 e `ai memory add` sem validade)
    nunca expiram por tempo."""
    exp = effective_expiry(payload)
    if exp is None:
        return False
    return (now if now is not None else time.time()) >= exp


def freshness(payload: dict, *, now: Optional[float] = None) -> str:
    """M14 Fase 12/13 + 5D: FRESH/AGING/STALE — propriedade de LEITURA, não
    requer consolidação prévia. status!=ACTIVE (incluindo TOMBSTONED) é
    sempre STALE; validade futura também nunca é apresentada como actual."""
    if payload.get("status") != ACTIVE:
        return "STALE"
    now = now if now is not None else time.time()
    vf = payload.get("valid_from")
    if isinstance(vf, (int, float)) and not isinstance(vf, bool) and now < vf:
        return "STALE"
    exp = effective_expiry(payload)
    if exp is None:
        return "FRESH"
    if now >= exp:
        return "STALE"
    created = payload.get("created_at", now)
    total = exp - created
    remaining = exp - now
    if total > 0 and (remaining / total) < 0.25:
        return "AGING"
    return "FRESH"


def _uuid(project_id: str, short: str) -> str:
    # inclui project_id no namespace: defesa em profundidade contra colisão de ids curtos
    return str(uuid.uuid5(uuid.NAMESPACE_OID, f"mem::{project_id}::{short}"))


def build_memory_store(config, *, observer=None) -> Optional["MemoryStore"]:
    if not getattr(config, "memory_enabled", True):
        return None
    from .embeddings import build_ollama_embedding_provider
    return MemoryStore(
        qdrant_url=config.qdrant_url, embed_endpoint=config.embed_endpoint,
        embed_model=config.embed_model, collection=config.memory_collection,
        rerank_url=config.rerank_url, top_k=config.memory_top_k,
        timeout=config.rag_timeout,
        embedding_provider=build_ollama_embedding_provider(config),
        observer=observer)
