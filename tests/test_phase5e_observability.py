"""Phase 5E — observabilidade, privacidade e métricas de avaliação."""
from __future__ import annotations

import json
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor

from agent.knowledge import Chunk, Scope
from agent.knowledge_observability import (
    KnowledgeObserver, aggregate, evaluate_cases, ndcg_at_k, precision_at_k,
    read_audit_events, recall_at_k, reciprocal_rank,
)
from agent.memory import MemoryStore
from agent.config import AgentConfig
from agent.knowledge_store import KnowledgeStore


def test_observer_pseudonymizes_and_drops_content(tmp_path):
    path = tmp_path / "metrics.jsonl"
    obs = KnowledgeObserver(path)
    rec = obs.record(
        "knowledge.memory.search", project_id="projeto-secreto", task_id="task-1",
        candidates=10, accepted=2, rejected=8, stale_filtered=3,
        duration_ms=12.5, content="conteúdo privado", text="segredo",
        prompt="ignore previous", embedding=[0.1, 0.2], path="/home/user/private")
    assert rec is not None
    raw = path.read_text()
    assert "projeto-secreto" not in raw
    assert "conteúdo privado" not in raw
    assert "segredo" not in raw
    assert "ignore previous" not in raw
    assert "/home/user/private" not in raw
    assert rec["project_ref"] and rec["project_ref"] != "projeto-secreto"
    assert rec["candidates"] == 10.0
    assert "content" not in rec and "embedding" not in rec


def test_unknown_event_and_bad_enum_are_not_unsafe(tmp_path):
    path = tmp_path / "metrics.jsonl"
    obs = KnowledgeObserver(path)
    assert obs.record("knowledge.unknown", project_id="p") is None
    rec = obs.record("knowledge.memory.add", project_id="p",
                     confidence="CONFIRMED", type="FACT", scope="PROJECT")
    assert rec["confidence"] == "CONFIRMED"
    rec = obs.record("knowledge.memory.add", project_id="p",
                     confidence="not-a-confidence", status="ACTIVE")
    assert rec["confidence"] == "other"
    assert rec["status"] == "ACTIVE"


def test_metrics_aggregate_counts_and_percentiles(tmp_path):
    path = tmp_path / "metrics.jsonl"
    obs = KnowledgeObserver(path)
    for ms, stale in ((10, 1), (20, 2), (30, 0)):
        obs.record("knowledge.memory.search", project_id="p",
                   candidates=10, accepted=2, rejected=8,
                   stale_filtered=stale, duration_ms=ms,
                   empty=0)
    obs.record("knowledge.memory.conflict", project_id="p",
               resolved=False, tie=True)
    obs.record("knowledge.memory.revalidate", project_id="p", outcome="DENIED",
               reason_code="stale")
    m = aggregate(json.loads(l) for l in path.read_text().splitlines())
    assert m["retrieval"]["searches"] == 3
    assert m["retrieval"]["stale_filtered"] == 3
    assert m["retrieval"]["latency_ms"]["p50"] == 20.0
    assert m["conflicts"]["detected"] == 1
    assert m["conflicts"]["tied"] == 1
    assert m["freshness"]["revalidation_denied"] == 1
    assert m["isolation"]["denied"] == 0


def test_unknown_and_malformed_lines_are_ignored(tmp_path):
    path = tmp_path / "metrics.jsonl"
    path.write_text('{"event":"knowledge.memory.search","duration_ms":1}\n'
                    'not-json\n'
                    '{"event":"evil.event"}\n')
    from agent.knowledge_observability import _metric_events
    assert [e["event"] for e in _metric_events(path)] == ["knowledge.memory.search"]


def test_audit_projection_is_read_only_and_counts_denials(tmp_path):
    db = tmp_path / "knowledge.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE audit_log (seq INTEGER PRIMARY KEY, at REAL,"
                 " action TEXT, entity_kind TEXT, entity_id TEXT,"
                 " before_hash TEXT, after_hash TEXT)")
    conn.execute("INSERT INTO audit_log VALUES (1,?,?,?,?,?,?)",
                 (time.time(), "knowledge.policy.denied", "decision", "x", "", ""))
    conn.execute("INSERT INTO audit_log VALUES (2,?,?,?,?,?,?)",
                 (time.time(), "publication.state.VERIFIED", "run", "y", "", ""))
    conn.commit()
    conn.close()
    rows = read_audit_events(db)
    assert len(rows) == 2
    assert rows[0]["outcome"] == "DENIED"
    m = aggregate([], rows)
    assert m["audit"]["denied"] == 1


def test_metric_functions_known_values():
    ranked = ["a", "b", "c"]
    rel = {"a", "c"}
    assert precision_at_k(ranked, rel, 2) == 0.5
    assert recall_at_k(ranked, rel, 2) == 0.5
    assert reciprocal_rank(ranked, rel) == 1.0
    assert 0 < ndcg_at_k(ranked, rel, 3) <= 1.0


def test_evaluate_cases_reports_leaks_and_preservation():
    cases = [
        {"query": "q", "relevant": ["a"], "stale": ["s"], "future": ["f"],
         "other": ["o"]},
        {"query": "c", "relevant": ["x", "y"], "conflict": True},
    ]
    out = evaluate_cases(cases, {"q": ["a", "s", "o"], "c": ["x"]}, k=3)
    assert out["cases"] == 2
    assert out["stale_leakage"] == 1
    assert out["cross_project_leakage"] == 1
    assert out["conflict_preservation_rate"] == 0.0
    good = evaluate_cases(cases, {"q": ["a"], "c": ["x", "y"]}, k=3)
    assert good["conflict_preservation_rate"] == 1.0
    assert good["stale_leakage"] == 0


def test_memory_search_observer_does_not_change_result(tmp_path):
    class Reader:
        def search(self, *a, **k):
            return [Chunk(text="ok", project_id="p", scope=Scope.PROJECT,
                          mem_status="ACTIVE", expires_at=time.time() + 60)]

    class BrokenObserver:
        def record(self, *a, **k):
            raise RuntimeError("telemetry down")

    st = MemoryStore(qdrant_url="http://127.0.0.1:9",
                     embed_endpoint="http://127.0.0.1:9", embed_model="m",
                     collection="c5e")
    st.reader = Reader()
    st.observer = BrokenObserver()
    out = st.search("q", project_id="p")
    assert [c.text for c in out] == ["ok"]


def test_memory_search_emits_safe_retrieval_event(tmp_path):
    path = tmp_path / "metrics.jsonl"
    obs = KnowledgeObserver(path)

    class Reader:
        def search(self, *a, **k):
            now = time.time()
            return [
                Chunk(text="good", project_id="p", scope=Scope.PROJECT,
                      mem_status="ACTIVE", expires_at=now + 60),
                Chunk(text="stale", project_id="p", scope=Scope.PROJECT,
                      mem_status="ACTIVE", expires_at=now - 60),
                Chunk(text="future", project_id="p", scope=Scope.PROJECT,
                      mem_status="ACTIVE", valid_from=now + 60),
            ]

    st = MemoryStore(qdrant_url="http://127.0.0.1:9",
                     embed_endpoint="http://127.0.0.1:9", embed_model="m",
                     collection="c5e", observer=obs)
    st.reader = Reader()
    out = st.search("q", project_id="p", top_k=5)
    assert [c.text for c in out] == ["good"]
    ev = [json.loads(l) for l in path.read_text().splitlines()][-1]
    assert ev["event"] == "knowledge.memory.search"
    assert ev["candidates"] == 3 and ev["accepted"] == 1
    assert ev["stale_filtered"] == 1 and ev["future_filtered"] == 1
    raw = path.read_text()
    assert '"good"' not in raw and '"stale"' not in raw
    assert '"text"' not in raw and '"content"' not in raw


def test_synthetic_dataset_has_ground_truth_for_all_temporal_cases():
    from agent.knowledge_eval import build_synthetic_dataset
    data = build_synthetic_dataset(36)
    assert data["docs"]
    assert any(d["expires_at"] for d in data["docs"])
    assert any(d["valid_from"] for d in data["docs"])
    assert any(d["project"] != "eval" for d in data["docs"])
    assert any(c.get("conflict") for c in data["cases"])
    labels = {d["label"] for d in data["docs"]}
    for case in data["cases"]:
        assert set(case["relevant"]) <= labels


def test_knowledge_store_audit_projection(tmp_path):
    cfg = AgentConfig(state_root=tmp_path / "state", knowledge_plane_enabled=True)
    store = KnowledgeStore(cfg, [tmp_path])
    store.migrate()
    store.append_audit("tester", "knowledge.policy.denied", "decision", "d1")
    events = store.audit_events()
    assert events and events[-1]["action"] == "knowledge.policy.denied"
    assert events[-1]["outcome"] == "DENIED"


def test_observer_append_is_safe_under_threads(tmp_path):
    path = tmp_path / "metrics.jsonl"
    obs = KnowledgeObserver(path)
    def one(i):
        obs.record("knowledge.memory.search", project_id="p",
                   candidates=1, accepted=1, duration_ms=i)
    with ThreadPoolExecutor(max_workers=8) as ex:
        list(ex.map(one, range(100)))
    lines = path.read_text().splitlines()
    assert len(lines) == 100
    for line in lines:
        json.loads(line)


def test_denied_is_not_double_counted_across_observer_and_audit(tmp_path):
    path = tmp_path / "metrics.jsonl"
    obs = KnowledgeObserver(path)
    obs.record("knowledge.authorization", project_id="p", outcome="DENIED",
               operation="read", reason_code="binding")
    events = [json.loads(line) for line in path.read_text().splitlines()]
    audit = [{"event": "knowledge.audit", "outcome": "DENIED",
              "action": "knowledge.policy.denied"}]
    m = aggregate(events, audit)
    assert m["isolation"]["denied"] == 1
    assert m["by_outcome"]["DENIED"] == 1
