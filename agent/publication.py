"""Phase 5B.5 publication orchestrator.

The orchestrator is the only component that may drive a document to READY. It
never treats a Qdrant acknowledgement as proof: after every upsert it performs a
separate count/scroll/payload/vector verification, then finalizes in one SQLite
transaction under the Task-1 fence/generation checks.

The embedding provider is the authority for the observed model identity and
the vectors. Callers cannot supply a trusted model_digest. Live inference is
not assumed; tests use a deterministic test-only provider.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from .embeddings import (
    CONTRACT_VERSION,
    MAX_BATCH,
    EmbeddingError,
    EmbeddingModelIdentity,
    EmbeddingProvider,
    EmbeddingRequest,
    validate_batch,
)
from .knowledge_store import KnowledgeStore, PublicationStateError
from .qdrant_documents import (
    QdrantDocuments,
    make_point_id,
    validate_payload,
    validate_vector,
)


# Backwards-compatible name used by the Task 3 tests and callers.
ModelIdentity = EmbeddingModelIdentity


class OrchestrationError(RuntimeError):
    pass


@dataclass(frozen=True)
class PublicationResult:
    run_id: str
    document_id: str
    version_id: str
    state: str
    chunks: int
    skipped: bool = False


@dataclass(frozen=True)
class PublicationManifest:
    expected_ids: tuple[str, ...]
    points: tuple[dict, ...]
    expected_ids_hash: str
    expected_payload_hash: str


def _canon(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()


def _hash_obj(obj) -> str:
    return hashlib.sha256(_canon(obj)).hexdigest()


class PublicationOrchestrator:
    def __init__(self, store: KnowledgeStore, client: QdrantDocuments, *,
                 embedding_provider: EmbeddingProvider,
                 collection: str = "ai_documents", schema_version: int = 1,
                 page_size: int = 256, max_points: int = 2000,
                 embedding_timeout: float = 8.0):
        self.store = store
        self.client = client
        self.embedding_provider = embedding_provider
        self.model: EmbeddingModelIdentity | None = None
        self.embedding_timeout = float(embedding_timeout)
        if self.embedding_timeout <= 0:
            raise OrchestrationError("timeout de embedding inválido")
        self.collection = collection
        self.schema_version = int(schema_version)
        self.page_size = int(page_size)
        self.max_points = int(max_points)
        if (self.page_size < 1 or self.page_size > 2000
                or self.max_points < 1 or self.max_points > 2000):
            raise OrchestrationError("limites de publicação inválidos")

    def _identity(self) -> EmbeddingModelIdentity:
        try:
            identity = self.embedding_provider.identity()
            identity.validate()
        except EmbeddingError as e:
            raise OrchestrationError(f"identidade de embedding inválida: {e}") from e
        if identity.dim != 1024:
            raise OrchestrationError("dimensão de embedding incompatível com ai_documents")
        return identity

    def _embed_chunks(self, binding, chunk_rows):
        identity = self._identity()
        result = []
        # The provider batch limit is below the publication point limit. Split
        # deterministically and revalidate the identity for every batch; no
        # document is published from a single unbounded request.
        for start in range(0, len(chunk_rows), MAX_BATCH):
            part = chunk_rows[start:start + MAX_BATCH]
            texts = tuple(text for _row, text, _ct in part)
            try:
                batch = self.embedding_provider.embed(EmbeddingRequest(
                    texts=texts,
                    task_id=str(getattr(binding, "task_id", "")),
                    timeout_s=self.embedding_timeout, max_batch=MAX_BATCH))
                batch = validate_batch(batch, identity=identity,
                                       expected_count=len(texts))
            except EmbeddingError as e:
                raise OrchestrationError(f"embedding falhou fechado: {e}") from e
            expected_hashes = tuple(
                hashlib.sha256(text.encode("utf-8")).hexdigest()
                for _row, text, _ct in part)
            if batch.input_hashes != expected_hashes:
                raise OrchestrationError("provider devolveu hashes de input divergentes")
            result.extend((row, text, ct, vector)
                          for (row, text, ct), vector in zip(part, batch.vectors))
        self.model = identity
        return result

    def _chunk_rows(self, binding, version_id: str):
        rows = self.store.chunks_for_version(binding, version_id)
        return sorted(rows, key=lambda r: int(r["ordinal"]))

    def _validate_chunks(self, binding, doc, ver, chunks):
        if not isinstance(chunks, (list, tuple)) or not chunks:
            raise OrchestrationError("documento sem chunks publicáveis")
        rows = self._chunk_rows(binding, ver["version_id"])
        if len(rows) != len(chunks):
            raise OrchestrationError("chunks fornecidos não coincidem com SQLite")
        by_ord = {}
        for item in chunks:
            if not isinstance(item, dict):
                raise OrchestrationError("chunk não é objeto")
            ordinal = item.get("ordinal")
            text = item.get("text")
            if not isinstance(ordinal, int) or ordinal < 0 or not isinstance(text, str):
                raise OrchestrationError("chunk sem ordinal/text")
            if ordinal in by_ord:
                raise OrchestrationError("ordinal de chunk duplicado")
            by_ord[ordinal] = item
        out = []
        for row in rows:
            item = by_ord.get(int(row["ordinal"]))
            if item is None:
                raise OrchestrationError("chunk em falta")
            text = item["text"]
            if hashlib.sha256(text.encode()).hexdigest() != row["text_hash"]:
                raise OrchestrationError("text_hash do chunk diverge do SQLite")
            out.append((row, text, item.get("content_type", "text")))
        return out

    def _manifest(self, binding, doc, ver, chunks,
                  identity: EmbeddingModelIdentity) -> PublicationManifest:
        points = []
        for row, text, content_type, vector in chunks:
            payload = {
                "project_id": binding.project_id,
                "scope": doc["scope"],
                "document_id": doc["document_id"],
                "version_id": ver["version_id"],
                "document_version": ver["version"],
                "content_hash": ver["content_hash"],
                "extracted_hash": ver["extracted_hash"],
                "chunk_id": row["chunk_id"],
                "ordinal": int(row["ordinal"]),
                "text_hash": row["text_hash"],
                "page": row["page"],
                "section": str(row["section"] or ""),
                "content_type": str(content_type),
                "model_id": identity.model_id,
                "model_digest": identity.model_digest,
                "embedding_contract_version": identity.contract_version,
                "embedding_normalization": identity.normalization,
                "embedding_pooling": identity.pooling,
                "schema_version": self.schema_version,
                "publication_run_id": "pre-run",
                "state": "PENDING",
            }
            validate_payload(payload)
            validate_vector(vector)
            pid = make_point_id(
                payload["project_id"], payload["document_id"],
                payload["version_id"], payload["ordinal"], payload["text_hash"],
                payload["model_digest"], payload["schema_version"])
            points.append({"id": pid, "vector": vector, "payload": payload})
        ids = sorted(p["id"] for p in points)
        # run_id is assigned by SQLite after begin_publication; it is checked
        # separately and intentionally excluded from the pre-run hash.
        payloads = [{k: v for k, v in p["payload"].items()
                     if k != "publication_run_id"} for p in points]
        return PublicationManifest(
            expected_ids=tuple(ids), points=tuple(points),
            expected_ids_hash=_hash_obj(ids),
            expected_payload_hash=_hash_obj(payloads))

    def _verify(self, run: dict, manifest: PublicationManifest) -> None:
        flt = {
            "project_id": run["project_id"],
            "document_id": run["document_id"],
            "version_id": run["version_id"],
            "publication_run_id": run["run_id"],
            "model_digest": run["model_digest"],
            "schema_version": run["schema_version"],
        }
        count = self.client.count_exact(self.collection, flt)
        if count != len(manifest.expected_ids):
            raise OrchestrationError(
                f"verificação: esperados {len(manifest.expected_ids)} pontos, obtidos {count}")
        observed = self.client.scroll_all(
            self.collection, flt, page_size=self.page_size,
            max_points=self.max_points, with_vector=True)
        expected_by_id = {p["id"]: p for p in manifest.points}
        if {str(p.get("id")) for p in observed} != set(expected_by_id):
            raise OrchestrationError("verificação: IDs esperados/observados divergem")
        for point in observed:
            pid = str(point.get("id"))
            expected = expected_by_id[pid]
            got = point.get("payload") or {}
            if got.get("publication_run_id") != run["run_id"]:
                raise OrchestrationError("verificação: publication_run_id divergente")
            if got.get("state") != "PENDING":
                raise OrchestrationError("verificação: state não é PENDING")
            for key, value in expected["payload"].items():
                if key == "publication_run_id":
                    continue
                if got.get(key) != value:
                    raise OrchestrationError(f"verificação: payload divergente ({key})")
            vec = point.get("vector")
            validate_vector(vec)
        if hashlib.sha256(json.dumps(
                sorted(p["id"] for p in observed), separators=(",", ":")).encode()).hexdigest() != manifest.expected_ids_hash:
            raise OrchestrationError("verificação: hash de IDs divergente")

    def _set_failure(self, binding, run, chunks, error: str) -> None:
        current = run.get("state", "")
        # A stale run must not alter the document/version now owned by a newer
        # run. Abort it, remove only its exact points and leave the newer run
        # untouched. A verified stale run is even less entitled to mutate the
        # newer publication.
        try:
            latest = self.store.latest_publication_id(
                binding, run["document_id"])
        except Exception:
            latest = None
        if latest is not None and latest != run["run_id"]:
            if current in ("PREPARED", "UPSERTING", "UPSERTED", "VERIFYING"):
                try:
                    self.store.transition_publication(
                        binding, run["run_id"], current, "ABORTED_STALE",
                        error="stale publication run")
                except Exception:
                    pass
            if current in ("PREPARED", "UPSERTING", "UPSERTED", "VERIFYING",
                           "FAILED", "COMPENSATING"):
                try:
                    self.client.delete_exact(self.collection, {
                        "project_id": run["project_id"],
                        "document_id": run["document_id"],
                        "version_id": run["version_id"],
                        "publication_run_id": run["run_id"],
                        "model_digest": run["model_digest"],
                        "schema_version": run["schema_version"],
                    })
                except Exception:
                    pass
            return
        # A VERIFIED run already crossed the proof gate. Never delete it in a
        # generic failure path; it requires explicit recovery/reconciliation.
        if current == "VERIFIED":
            # A run that once passed the proof gate but can no longer be
            # independently re-verified must not keep a READY document.
            try:
                if self.store.get_document(
                        binding, run["document_id"]).get("state") == "READY":
                    self.store.update_document_state(
                        binding, run["document_id"], "INVALIDATED")
            except Exception:
                pass
            return
        if current in ("COMPENSATED", "ABORTED_STALE"):
            return
        try:
            if current in ("PREPARED", "UPSERTING", "UPSERTED", "VERIFYING"):
                self.store.transition_publication(
                    binding, run["run_id"], current, "FAILED", error=str(error)[:300])
                current = "FAILED"
            try:
                self.client.delete_exact(self.collection, {
                    "project_id": run["project_id"],
                    "document_id": run["document_id"],
                    "version_id": run["version_id"],
                    "publication_run_id": run["run_id"],
                    "model_digest": run["model_digest"],
                    "schema_version": run["schema_version"],
                })
                if current == "FAILED":
                    self.store.transition_publication(
                        binding, run["run_id"], "FAILED", "COMPENSATING",
                        error="compensation")
                    current = "COMPENSATING"
                if current == "COMPENSATING":
                    self.store.transition_publication(
                        binding, run["run_id"], "COMPENSATING", "COMPENSATED",
                        error="compensated")
            except Exception as e:
                if current == "FAILED":
                    try:
                        self.store.transition_publication(
                            binding, run["run_id"], "FAILED", "COMPENSATING",
                            error=f"compensation_pending:{e}"[:300])
                    except Exception:
                        pass
        except Exception:
            pass
        # Document/version must never remain READY or partial. Failures here are
        # deliberately swallowed so the original fail-closed error survives;
        # the run remains un-compensated for reconciliation.
        try:
            self.store.update_document_state(
                binding, run["document_id"], "FAILED")
        except Exception:
            pass
        try:
            self.store.update_version_state(
                binding, run["version_id"], "FAILED")
        except Exception:
            pass

    def publish(self, binding, document_id: str, version_id: str, chunks,
                *, allow_retry: bool = False) -> PublicationResult:
        doc = self.store.get_document(binding, document_id)
        ver = self.store.get_version(binding, version_id)
        if doc["state"] not in ("CLASSIFIED", "READY") or ver["state"] not in (
                "CLASSIFIED", "VERIFIED"):
            raise OrchestrationError(
                f"documento/versão não publicáveis: {doc['state']}/{ver['state']}")
        chunk_rows = self._validate_chunks(binding, doc, ver, chunks)
        # Schema is checked before any durable publication intent. No
        # automatic collection creation or silent repair.
        self.client.inspect_schema(self.collection)
        embedded_chunks = self._embed_chunks(binding, chunk_rows)
        manifest = self._manifest(binding, doc, ver, embedded_chunks, self.model)
        # Idempotent replay of an already verified run still requires a fresh
        # independent Qdrant proof; it never returns READY from SQLite alone.
        existing = None
        if doc["state"] == "READY" and ver["state"] == "VERIFIED" \
                and doc.get("current_version_id") == version_id:
            pub_key = self.store._publication_key(
                binding.project_id, document_id, version_id, self.collection,
                self.schema_version, self.model.model_digest)
            try:
                existing = self.store.get_publication_by_key(binding, pub_key)
            except Exception:
                existing = None
            if existing is not None and existing["state"] == "VERIFIED":
                if (existing["expected_points"] != len(manifest.points)
                        or existing["expected_ids_hash"] != manifest.expected_ids_hash
                        or existing["expected_payload_hash"] != manifest.expected_payload_hash):
                    raise OrchestrationError(
                        "manifesto diverge do run verificado persistido")
                try:
                    self._verify(existing, manifest)
                except Exception as e:
                    self._set_failure(binding, existing, chunk_rows, str(e))
                    raise OrchestrationError(
                        f"replay verificado falhou fechado: {e}") from e
                return PublicationResult(existing["run_id"], document_id,
                                         version_id, "READY", len(manifest.points),
                                         skipped=True)
        if doc["state"] != "CLASSIFIED" or ver["state"] != "CLASSIFIED":
            raise OrchestrationError(
                f"documento/versão não classificados: {doc['state']}/{ver['state']}")
        run = self.store.begin_publication(
            binding, document_id=document_id, version_id=version_id,
            collection=self.collection, schema_version=self.schema_version,
            model_id=self.model.model_id, model_digest=self.model.model_digest,
            dim=self.model.dim, expected_points=len(manifest.points),
            expected_ids_hash=manifest.expected_ids_hash,
            expected_payload_hash=manifest.expected_payload_hash,
            allow_retry=allow_retry)
        if (run.get("expected_points") != len(manifest.points)
                or run.get("expected_ids_hash") != manifest.expected_ids_hash
                or run.get("expected_payload_hash") != manifest.expected_payload_hash
                or run.get("collection") != self.collection
                or run.get("schema_version") != self.schema_version
                or run.get("model_id") != self.model.model_id
                or run.get("model_digest") != self.model.model_digest
                or run.get("dim") != self.model.dim):
            raise OrchestrationError("manifesto diverge do publication run persistido")
        if run.get("state") == "VERIFIED":
            raise OrchestrationError(
                "run VERIFIED sem replay independente; recovery explícito necessário")
        finalizing = False
        try:
            if doc["state"] == "CLASSIFIED":
                self.store.update_document_state(binding, document_id, "INDEXING")
            if ver["state"] == "CLASSIFIED":
                self.store.update_version_state(binding, version_id, "INDEXING")
            current = run["state"]
            if current == "PREPARED":
                run = self.store.transition_publication(
                    binding, run["run_id"], "PREPARED", "UPSERTING")
            # Attach the run identity to every point after begin.
            points = []
            for p in manifest.points:
                q = {"id": p["id"], "vector": p["vector"],
                     "payload": dict(p["payload"])}
                q["payload"]["publication_run_id"] = run["run_id"]
                points.append(q)
            self.client.upsert_points(self.collection, points)
            if run["state"] == "UPSERTING":
                run = self.store.transition_publication(
                    binding, run["run_id"], "UPSERTING", "UPSERTED")
            if run["state"] == "UPSERTED":
                run = self.store.transition_publication(
                    binding, run["run_id"], "UPSERTED", "VERIFYING")
            self._verify(run, manifest)
            finalizing = True
            run = self.store._finalize_publication(
                binding, run["run_id"], expected_version_id=version_id)
            return PublicationResult(run["run_id"], document_id, version_id,
                                     "READY", len(points))
        except Exception as e:
            current = self.store.get_publication(binding, run["run_id"])
            # A state-transition race belongs to another worker. This worker
            # must not compensate a run it did not fail and must not advance it.
            if (not finalizing and isinstance(e, PublicationStateError)
                    and current.get("state") in (
                        "PREPARED", "UPSERTING", "UPSERTED", "VERIFYING")):
                raise OrchestrationError(
                    f"publicação concorrente; estado atual {current['state']}") from e
            self._set_failure(binding, current, chunk_rows, str(e))
            raise OrchestrationError(f"publicação falhou (fail-closed): {e}") from e

    def repair_missing(self, binding, document_id: str, version_id: str,
                       chunks) -> PublicationResult:
        """Recreate missing Qdrant points for an already READY document.

        Does not change SQLite lifecycle or publication runs. Reuses the
        existing run identity, manifest, embedding contract and verifier.
        """
        doc = self.store.get_document(binding, document_id)
        ver = self.store.get_version(binding, version_id)
        if doc["state"] != "READY" or doc.get("current_version_id") != version_id:
            raise OrchestrationError("repair apenas para a versão READY corrente")
        run_id = self.store.latest_publication_id(binding, document_id)
        run = self.store.get_publication(binding, run_id)
        if run["state"] != "VERIFIED" or run["version_id"] != version_id:
            raise OrchestrationError("run de reparação não VERIFIED/atual")
        identity = self._identity()
        if (identity.model_digest != run["model_digest"]
                or identity.model_id != run["model_id"]
                or identity.dim != run["dim"]
                or identity.contract_version != CONTRACT_VERSION):
            raise OrchestrationError("identidade de embedding incompatível com o run")
        rows = self._validate_chunks(binding, doc, ver, chunks)
        embedded = self._embed_chunks(binding, rows)
        manifest = self._manifest(binding, doc, ver, embedded, identity)
        if (len(manifest.points) != run["expected_points"]
                or manifest.expected_ids_hash != run["expected_ids_hash"]
                or manifest.expected_payload_hash != run["expected_payload_hash"]):
            raise OrchestrationError("manifesto de reparação diverge do run")
        points = []
        for p in manifest.points:
            q = {"id": p["id"], "vector": p["vector"], "payload": dict(p["payload"])}
            q["payload"]["publication_run_id"] = run_id
            points.append(q)
        self.client.upsert_points(self.collection, points)
        self._verify(run, manifest)
        return PublicationResult(run_id, document_id, version_id, "READY",
                                 len(points), skipped=False)

    def recover(self, binding, run_id: str, chunks) -> PublicationResult:
        run = self.store.get_publication(binding, run_id)
        if run["state"] == "COMPENSATED":
            # Idempotent cleanup catches a late write after the original
            # compensation; it can never promote the run.
            try:
                self.client.delete_exact(self.collection, {
                    "project_id": run["project_id"],
                    "document_id": run["document_id"],
                    "version_id": run["version_id"],
                    "publication_run_id": run["run_id"],
                    "model_digest": run["model_digest"],
                    "schema_version": run["schema_version"],
                })
            except Exception as e:
                raise OrchestrationError(
                    f"compensação idempotente pendente: {e}") from e
            return PublicationResult(run_id, run["document_id"],
                                     run["version_id"], "COMPENSATED", 0)
        if run["state"] == "ABORTED_STALE":
            raise OrchestrationError("run stale; nunca READY")
        self.client.inspect_schema(self.collection)
        doc = self.store.get_document(binding, run["document_id"])
        ver = self.store.get_version(binding, run["version_id"])
        rows = self._validate_chunks(binding, doc, ver, chunks)
        embedded_rows = self._embed_chunks(binding, rows)
        manifest = self._manifest(binding, doc, ver, embedded_rows, self.model)
        if (run.get("expected_points") != len(manifest.points)
                or run.get("expected_ids_hash") != manifest.expected_ids_hash
                or run.get("expected_payload_hash") != manifest.expected_payload_hash
                or run.get("collection") != self.collection
                or run.get("schema_version") != self.schema_version
                or run.get("model_id") != self.model.model_id
                or run.get("model_digest") != self.model.model_digest
                or run.get("dim") != self.model.dim):
            raise OrchestrationError("manifesto diverge do run de recuperação")
        if run["state"] in ("PREPARED", "UPSERTING", "UPSERTED", "VERIFYING", "VERIFIED"):
            try:
                if doc["state"] == "CLASSIFIED":
                    self.store.update_document_state(binding, run["document_id"], "INDEXING")
                if ver["state"] == "CLASSIFIED":
                    self.store.update_version_state(binding, run["version_id"], "INDEXING")
                self._verify(run, manifest)
                # Recovery must not skip the durable run state machine: a
                # successful independent proof still advances UPSERTED ->
                # VERIFYING before the transactional READY finalization.
                if run["state"] == "UPSERTING":
                    run = self.store.transition_publication(
                        binding, run_id, "UPSERTING", "UPSERTED")
                if run["state"] == "UPSERTED":
                    run = self.store.transition_publication(
                        binding, run_id, "UPSERTED", "VERIFYING")
                run = self.store._finalize_publication(
                    binding, run_id, expected_version_id=run["version_id"])
                return PublicationResult(run_id, run["document_id"],
                                         run["version_id"], "READY", len(rows))
            except Exception as e:
                self._set_failure(binding, run, rows, f"recovery:{e}")
                raise OrchestrationError(f"recovery falhou fechado: {e}") from e
        if run["state"] in ("FAILED", "COMPENSATING"):
            self._set_failure(binding, run, rows, "recovery compensation")
            current = self.store.get_publication(binding, run_id)
            if current["state"] != "COMPENSATED":
                raise OrchestrationError(
                    f"compensação não concluída: {current['state']}")
            return PublicationResult(run_id, run["document_id"],
                                     run["version_id"], "COMPENSATED", 0)
        raise OrchestrationError(f"run em estado não recuperável: {run['state']}")
