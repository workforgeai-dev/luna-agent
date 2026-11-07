"""Phase 5D — validade, revalidação, tombstone e conflitos persistentes.

Testes determinísticos, sem Qdrant/rede: usam writers/readers em memória com a
mesma superfície pública de MemoryStore. A integração real com Qdrant/bge-m3
está em tests/test_phase5d_memory_e2e.py.
"""
from __future__ import annotations

import hashlib
import time
import unittest

from agent.knowledge import Chunk, Scope
from agent.memory import (
    ACTIVE, EXPIRED, INVALIDATED, SUPERSEDED, TOMBSTONED, MemoryError_,
    MemoryItem, MemoryStore, freshness, is_expired,
)
from agent.memory_governance import (
    MemoryCandidate, consolidate, evaluate_candidate, promote,
)


class FakeWriter:
    dim = 4

    def __init__(self):
        self.points: dict[str, dict] = {}
        self.created = []
        self.fail_delete = False

    def ensure_collection(self, collection):
        self.created.append(collection)

    def embed(self, text):
        return [0.1] * self.dim

    def upsert(self, collection, points):
        for p in points:
            self.points[str(p["id"])] = {
                "id": str(p["id"]), "vector": p.get("vector"),
                "payload": dict(p.get("payload") or {}),
            }

    @staticmethod
    def _matches(pl, flt):
        for cond in (flt or {}).get("must", []):
            key = cond["key"]
            mv = (cond.get("match") or {}).get("value")
            if pl.get(key) != mv:
                return False
        return True

    def delete_by_filter(self, collection, flt):
        if self.fail_delete:
            raise RuntimeError("delete injected")
        for pid, p in list(self.points.items()):
            if self._matches(p["payload"], flt):
                self.points.pop(pid, None)

    def scroll(self, collection, flt=None, limit=256, with_vector=False):
        rows = [dict(p) for p in self.points.values() if self._matches(p["payload"], flt)]
        return rows[:limit]

    def count(self, collection, flt=None):
        return sum(1 for p in self.points.values() if self._matches(p["payload"], flt))


class FakeReader:
    def __init__(self, chunks):
        self.chunks = list(chunks)
        self.last = {}

    def search(self, query, *, project_id="", scopes=None, top_k=None, rerank_k=None,
               extra_must=None):
        self.last = {"top_k": top_k, "rerank_k": rerank_k}
        return list(self.chunks)


class FakeGovStore:
    def __init__(self):
        self._items = {}
        self.conflict_records = []

    def add(self, content, *, project_id, type=None, source="user",
            confidence="USER_STATED", scope=Scope.PROJECT, tags=None,
            supersedes="", subject="", expires_at=None, meta=None,
            valid_from=None, valid_until=None, **_):
        item = MemoryItem(
            content=content, project_id=project_id, type=type or "FACT",
            source=source, confidence=confidence, scope=scope, tags=tags or [],
            supersedes=supersedes, subject=subject, expires_at=expires_at,
            valid_from=valid_from, valid_until=valid_until, meta=meta or {})
        self._items[item.id] = item.payload()
        return item

    def supersede(self, old_id, new_content, *, project_id, type=None,
                  confidence="USER_STATED", subject="", scope=Scope.PROJECT,
                  tags=None, expires_at=None, meta=None, valid_from=None,
                  valid_until=None, **_):
        old = self._items.get(old_id)
        if old is None:
            raise MemoryError_("não encontrada")
        old["status"] = SUPERSEDED
        return self.add(new_content, project_id=project_id, type=type,
                        confidence=confidence, scope=scope, tags=tags,
                        supersedes=old_id, subject=subject,
                        expires_at=expires_at, meta=meta,
                        valid_from=valid_from, valid_until=valid_until)

    def invalidate(self, mem_id, *, project_id):
        pl = self._items.get(mem_id)
        if pl is None:
            return False
        pl["status"] = INVALIDATED
        return True

    def list(self, project_id, *, type=None, status=ACTIVE, limit=200):
        rows = [pl for pl in self._items.values() if pl["project_id"] == project_id]
        if status:
            rows = [pl for pl in rows if pl["status"] == status]
        if type:
            rows = [pl for pl in rows if pl["type"] == type]
        return sorted(rows, key=lambda p: p.get("created_at", 0), reverse=True)[:limit]

    def inspect(self, mem_id, *, project_id):
        pl = self._items.get(mem_id)
        return pl if pl and pl["project_id"] == project_id else None

    def sweep_expired(self, project_id):
        n = 0
        for pl in self.list(project_id, status=ACTIVE):
            if is_expired(pl):
                pl["status"] = EXPIRED
                n += 1
        return n

    def count_expired(self, project_id):
        return sum(1 for pl in self.list(project_id, status=ACTIVE) if is_expired(pl))

    def record_conflict(self, *, project_id, a_id, b_id, reason,
                        resolved=False, winner=""):
        rec = {"project_id": project_id, "a": a_id, "b": b_id,
               "reason": reason, "resolved": resolved, "winner": winner}
        self.conflict_records.append(rec)
        for mid in (a_id, b_id):
            pl = self._items.get(mid)
            if pl is not None:
                meta = dict(pl.get("meta") or {})
                meta.setdefault("conflicts", []).append(rec)
                pl["meta"] = meta
        return True


def _store():
    st = MemoryStore(qdrant_url="http://127.0.0.1:9", embed_endpoint="http://127.0.0.1:9",
                     embed_model="bge-m3", collection="mem5d", timeout=0.1)
    st.writer = FakeWriter()
    return st


class TestValidity(unittest.TestCase):
    def test_valid_until_is_an_expiry_boundary(self):
        now = time.time()
        self.assertTrue(is_expired({"valid_until": now - 1}, now=now))
        self.assertFalse(is_expired({"valid_until": now + 1}, now=now))
        self.assertEqual(freshness({"status": ACTIVE, "valid_until": now + 1,
                                    "created_at": now - 100}, now=now), "AGING")

    def test_future_valid_from_is_never_current(self):
        now = time.time()
        self.assertEqual(freshness({"status": ACTIVE, "valid_from": now + 60,
                                    "created_at": now}, now=now), "STALE")

    def test_tombstoned_is_always_stale(self):
        self.assertEqual(freshness({"status": TOMBSTONED}), "STALE")

    def test_add_rejects_inverted_validity(self):
        st = _store()
        with self.assertRaises(MemoryError_):
            st.add("x", project_id="p", valid_from=10, valid_until=5)


class TestTombstone(unittest.TestCase):
    def test_forget_removes_content_and_keeps_a_hash_only_receipt(self):
        st = _store()
        item = st.add("segredo operacional que deve desaparecer", project_id="p")
        expected_hash = hashlib.sha256(item.content.encode()).hexdigest()
        self.assertTrue(st.forget(item.id, project_id="p"))
        self.assertIsNone(st.inspect(item.id, project_id="p"))
        tomb = st.get_tombstone(item.id, project_id="p")
        self.assertIsNotNone(tomb)
        self.assertEqual(tomb["status"], TOMBSTONED)
        self.assertEqual(tomb["tombstone_for"], item.id)
        self.assertEqual(tomb["content"], "")
        self.assertEqual(tomb["text"], "")
        self.assertEqual(tomb["content_hash"], expected_hash)
        self.assertTrue(tomb["tombstone"])
        # o original desapareceu fisicamente; só o recibo neutro ficou
        self.assertFalse(any(p["payload"].get("mem_id") == item.id
                             for p in st.writer.points.values()))

    def test_forget_is_idempotent_and_does_not_touch_other_project(self):
        st = _store()
        a = st.add("alpha", project_id="a")
        b = st.add("beta", project_id="b")
        self.assertTrue(st.forget(a.id, project_id="a"))
        self.assertTrue(st.forget(a.id, project_id="a"))
        self.assertIsNotNone(st.inspect(b.id, project_id="b"))
        self.assertIsNone(st.get_tombstone(a.id, project_id="b"))

    def test_forget_missing_returns_false(self):
        self.assertFalse(_store().forget("missing", project_id="p"))

    def test_delete_failure_leaves_pending_receipt_not_completed(self):
        st = _store()
        item = st.add("conteúdo que falha a apagar", project_id="p")
        st.writer.fail_delete = True
        with self.assertRaises(RuntimeError):
            st.forget(item.id, project_id="p")
        self.assertIsNotNone(st.inspect(item.id, project_id="p"))
        self.assertIsNone(st.get_tombstone(item.id, project_id="p"))
        pending = [p for p in st.writer.points.values()
                   if p["payload"].get("status") == "TOMBSTONE_PENDING"]
        self.assertEqual(len(pending), 1)
        st.writer.fail_delete = False
        self.assertTrue(st.forget(item.id, project_id="p"))
        self.assertIsNone(st.inspect(item.id, project_id="p"))
        self.assertIsNotNone(st.get_tombstone(item.id, project_id="p"))


class TestRevalidation(unittest.TestCase):
    def test_requires_source_observed_at_and_matching_hash(self):
        st = _store()
        item = st.add("versão 2.0", project_id="p")
        with self.assertRaises(MemoryError_):
            st.revalidate(item.id, project_id="p", evidence={})
        with self.assertRaises(MemoryError_):
            st.revalidate(item.id, project_id="p",
                          evidence={"source": "check", "observed_at": time.time(),
                                    "content_hash": "wrong"})
        out = st.revalidate(item.id, project_id="p", evidence={
            "source": "check:test", "observed_at": time.time(),
            "content_hash": item.content_hash, "verifier": "audit"})
        self.assertIsNotNone(out["last_verified_at"])
        self.assertEqual(out["verification"]["source"], "check:test")
        self.assertEqual(out["verification"]["content_hash"], item.content_hash)

    def test_expired_item_cannot_be_revalidated_into_current(self):
        st = _store()
        item = st.add("obsoleto", project_id="p", expires_at=time.time() - 1)
        with self.assertRaises(MemoryError_):
            st.revalidate(item.id, project_id="p",
                          evidence={"source": "check", "observed_at": time.time()})
        self.assertIsNone(st.inspect(item.id, project_id="p")["last_verified_at"])


class TestSearchValidity(unittest.TestCase):
    def test_search_does_not_return_stale_or_future_items(self):
        st = _store()
        now = time.time()
        st.reader = FakeReader([
            Chunk(text="stale", project_id="p", scope=Scope.PROJECT,
                  mem_status=ACTIVE, expires_at=now - 1),
            Chunk(text="future", project_id="p", scope=Scope.PROJECT,
                  mem_status=ACTIVE, valid_from=now + 60),
            Chunk(text="current", project_id="p", scope=Scope.PROJECT,
                  mem_status=ACTIVE, expires_at=now + 60),
        ])
        out = st.search("q", project_id="p", top_k=10)
        self.assertEqual([c.text for c in out], ["current"])
        # a janela pedida ao reader tem de propagar rerank_k, não ficar no
        # default 24 de QdrantKnowledge (regressão possível silenciosa).
        self.assertGreaterEqual(st.reader.last["rerank_k"], 40)
        self.assertEqual(st.reader.last["top_k"], 40)


class TestPromotionConfidence(unittest.TestCase):
    def test_weaker_automatic_candidate_never_supersedes_stronger(self):
        st = FakeGovStore()
        st.add("A usa Podman", project_id="p", confidence="CONFIRMED",
               subject="runtime")
        c = MemoryCandidate(content="A usa Docker", project_id="p",
                            subject="runtime", type="FACT",
                            confidence="MODEL_INFERRED",
                            epistemic_status="FACT")
        decision = evaluate_candidate(c, st)
        self.assertEqual(decision.action, "SKIP")
        active = st.list("p")
        self.assertEqual([x["content"] for x in active], ["A usa Podman"])

    def test_promotion_carries_explicit_validity(self):
        st = FakeGovStore()
        until = time.time() + 120
        c = MemoryCandidate(content="válido até amanhã", project_id="p",
                            type="FACT", confidence="CONFIRMED",
                            epistemic_status="FACT", valid_until=until)
        item = promote(evaluate_candidate(c, st), st)
        self.assertIsNotNone(item)
        self.assertEqual(st.inspect(item.id, project_id="p")["valid_until"], until)

    def test_explicit_user_upgrade_is_not_silent_downgrade(self):
        st = FakeGovStore()
        st.add("A usa Podman", project_id="p", confidence="MODEL_INFERRED",
               subject="runtime")
        c = MemoryCandidate(content="A usa Docker", project_id="p",
                            subject="runtime", type="FACT",
                            confidence="USER_STATED", epistemic_status="FACT")
        decision = evaluate_candidate(c, st, directive="EXPLICIT_STORE")
        self.assertEqual(decision.action, "SUPERSEDE")


class TestPersistentConflicts(unittest.TestCase):
    def test_unresolved_tie_is_persisted_without_deleting_either(self):
        st = FakeGovStore()
        st.add("A usa Docker", project_id="p", subject="runtime",
               confidence="USER_STATED")
        st.add("A usa Podman", project_id="p", subject="runtime",
               confidence="USER_STATED")
        summary = consolidate(st, "p")
        self.assertEqual(summary["conflicts_unresolved"], 1)
        self.assertEqual(len(st.conflict_records), 1)
        self.assertFalse(st.conflict_records[0]["resolved"])
        self.assertEqual(len(st.list("p")), 2)

    def test_resolved_conflict_is_persisted_and_records_winner(self):
        st = FakeGovStore()
        st.add("A usa Docker", project_id="p", subject="runtime",
               confidence="MODEL_INFERRED")
        winner = st.add("A usa Podman", project_id="p", subject="runtime",
                        confidence="CONFIRMED")
        summary = consolidate(st, "p")
        self.assertEqual(summary["conflicts_resolved"], 1)
        self.assertEqual(len(st.conflict_records), 1)
        rec = st.conflict_records[0]
        self.assertTrue(rec["resolved"])
        self.assertEqual(rec["winner"], winner.id)
        self.assertEqual(len(st.list("p")), 1)

    def test_dry_run_does_not_persist_conflicts(self):
        st = FakeGovStore()
        st.add("A usa Docker", project_id="p", subject="runtime",
               confidence="USER_STATED")
        st.add("A usa Podman", project_id="p", subject="runtime",
               confidence="USER_STATED")
        consolidate(st, "p", dry_run=True)
        self.assertEqual(st.conflict_records, [])


if __name__ == "__main__":
    unittest.main()
