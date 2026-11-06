"""Phase 5B.5 Task 1: SQLite v1 -> v2 migration and publication-run repository.

No Qdrant, embeddings, publication orchestration or READY transition is tested
here. All databases are temporary; v1 databases are built from the frozen v1
schema fixture.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from pathlib import Path

import pytest

from agent.config import AgentConfig
from agent.knowledge_store import (
    IntegrityError,
    KnowledgeStore,
    PUBLICATION_RETRY_STATES,
    PUBLICATION_STATES,
    PUBLICATION_TRANSITIONS,
    SCHEMA_VERSION,
    V1_SCHEMA_SUM,
    V1_SCHEMA_VERSION,
    _SCHEMA_SUM,
)
from agent.project_binding import BindingError, ProjectBindingIssuer

V1_SQL = (Path(__file__).parent / "fixtures" / "knowledge_v1_schema.sql").read_text()


def cfg(tmp_path, enabled=True):
    return AgentConfig(state_root=tmp_path / "state", knowledge_plane_enabled=enabled)


def ws(tmp_path, name="workspace"):
    p = tmp_path / name
    p.mkdir(exist_ok=True)
    return p


def v1_db(tmp_path, *, populated=False):
    p = tmp_path / "state" / "knowledge" / "knowledge.db"
    p.parent.mkdir(parents=True)
    con = sqlite3.connect(p)
    try:
        con.executescript(V1_SQL)
        con.execute("INSERT INTO schema_meta(id,version,applied_at,checksum)"
                    " VALUES (1,?,?,?)", (V1_SCHEMA_VERSION, 1.0, V1_SCHEMA_SUM))
        con.execute(f"PRAGMA user_version={V1_SCHEMA_VERSION}")
        if populated:
            con.execute("INSERT INTO project_identities VALUES"
                        " ('proj-v1','/tmp/v1','alice',1.0,'identity-mac')")
            con.execute("INSERT INTO sources VALUES"
                        " ('src-v1','proj-v1','FILE','file:///v1',?, 'PROJECT',"
                        " 'INTERNAL','SECONDARY',1.0,'meta-mac','source-mac')",
                        ("a" * 64,))
            con.execute("INSERT INTO documents VALUES"
                        " ('doc-v1','src-v1','proj-v1','/tmp/v1/doc.md','PROJECT',"
                        " 'CLASSIFIED',NULL,1.0,1.0,'document-mac')")
            con.execute("INSERT INTO document_versions VALUES"
                        " ('ver-v1','doc-v1','proj-v1','v1',?,?,'text','utf8',"
                        " 'CLASSIFIED',NULL,NULL,NULL,1.0,'version-mac')",
                        ("b" * 64, "c" * 64))
            con.execute("INSERT INTO chunks VALUES"
                        " ('chk-v1','ver-v1','proj-v1',0,'d'*64,1,'sec',0,3,1,"
                        " 'v1','CANDIDATE',1.0,'chunk-mac')")
        con.commit()
    finally:
        con.close()
    return p


def store(tmp_path, task_id="t1", roots=None):
    s = KnowledgeStore(cfg(tmp_path), roots or [ws(tmp_path)], task_id=task_id)
    s.migrate()
    return s


def binding(tmp_path, *, task="t1", scopes=("PROJECT",)):
    return ProjectBindingIssuer(cfg(tmp_path), [ws(tmp_path)]).issue(
        ws(tmp_path), owner="alice", task_id=task, scopes=scopes)


def make_tree(tmp_path, s, b):
    p = ws(tmp_path) / "doc.md"
    p.write_text("conteudo")
    src = s.register_source(b, kind="FILE", canonical_uri=f"file://{p}",
                            content_hash="a" * 64)
    doc = s.register_document(b, source_id=src["source_id"],
                              canonical_path=str(p), state="CLASSIFIED")
    ver = s.register_version(b, document_id=doc["document_id"],
                             content_hash="b" * 64, extracted_hash="c" * 64,
                             extractor="text", extractor_version="utf8",
                             state="CLASSIFIED")
    return src, doc, ver


def begin(s, b, doc, ver, **kw):
    vals = dict(collection="ai_documents", schema_version=1,
                model_id="bge-m3", model_digest="d" * 64, dim=1024,
                expected_points=1, expected_ids_hash="e" * 64,
                expected_payload_hash="f" * 64)
    vals.update(kw)
    return s.begin_publication(b, document_id=doc["document_id"],
                               version_id=ver["version_id"], **vals)


# ---------------------------------------------------------------------------
# Migration
# ---------------------------------------------------------------------------


def test_fresh_v2_schema_and_publication_epoch(tmp_path):
    s = store(tmp_path)
    st = s.status()
    assert st["version"] == SCHEMA_VERSION == 2
    assert "publication_runs" in st["tables"]
    con = sqlite3.connect(s.db_path)
    try:
        cols = {r[1] for r in con.execute("PRAGMA table_info(documents)")}
        assert "publication_epoch" in cols
        meta = con.execute("SELECT version, checksum FROM schema_meta WHERE id=1").fetchone()
        assert meta == (2, _SCHEMA_SUM)
    finally:
        con.close()


def test_v1_empty_migrates_additively(tmp_path):
    v1_db(tmp_path)
    s = store(tmp_path)
    st = s.status()
    assert st["version"] == 2
    assert "publication_runs" in st["tables"]
    assert st["counts"].get("publication_runs", 0) == 0
    con = sqlite3.connect(s.db_path)
    try:
        assert con.execute("SELECT version, checksum FROM schema_meta WHERE id=1").fetchone() == (2, _SCHEMA_SUM)
        assert con.execute("PRAGMA user_version").fetchone()[0] == 2
    finally:
        con.close()


def test_v1_populated_preserves_rows_and_macs(tmp_path):
    v1_db(tmp_path, populated=True)
    s = store(tmp_path)
    con = sqlite3.connect(s.db_path)
    try:
        assert con.execute("SELECT mac FROM documents WHERE document_id='doc-v1'").fetchone()[0] == "document-mac"
        assert con.execute("SELECT mac FROM document_versions WHERE version_id='ver-v1'").fetchone()[0] == "version-mac"
        assert con.execute("SELECT mac FROM chunks WHERE chunk_id='chk-v1'").fetchone()[0] == "chunk-mac"
        assert con.execute("SELECT publication_epoch FROM documents WHERE document_id='doc-v1'").fetchone()[0] == 0
        assert con.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0] == 0
    finally:
        con.close()


def test_v1_wrong_checksum_fails_without_mutation(tmp_path):
    p = v1_db(tmp_path)
    con = sqlite3.connect(p)
    con.execute("UPDATE schema_meta SET checksum='x' WHERE id=1")
    con.commit()
    con.close()
    with pytest.raises(Exception):
        store(tmp_path)
    con = sqlite3.connect(p)
    try:
        assert "publication_epoch" not in {
            r[1] for r in con.execute("PRAGMA table_info(documents)")}
        assert "publication_runs" not in {r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        assert con.execute("PRAGMA user_version").fetchone()[0] == 1
    finally:
        con.close()


def test_future_or_corrupt_schema_rejected(tmp_path):
    p = v1_db(tmp_path)
    con = sqlite3.connect(p)
    con.execute("PRAGMA user_version=3")
    con.commit()
    con.close()
    with pytest.raises(Exception):
        store(tmp_path)

    p2 = v1_db(tmp_path / "other")
    con = sqlite3.connect(p2)
    con.execute("DROP TABLE chunks")
    con.commit()
    con.close()
    with pytest.raises(Exception):
        store(tmp_path / "other")


def test_interrupted_v1_migration_rolls_back(tmp_path):
    p = v1_db(tmp_path)
    con = sqlite3.connect(p)
    # Force the additive v2 step to hit an incompatible pre-existing table.
    con.execute("CREATE TABLE publication_runs (run_id TEXT PRIMARY KEY)")
    con.commit()
    con.close()
    with pytest.raises(Exception):
        store(tmp_path)
    con = sqlite3.connect(p)
    try:
        assert con.execute("PRAGMA user_version").fetchone()[0] == 1
        cols = {r[1] for r in con.execute("PRAGMA table_info(documents)")}
        assert "publication_epoch" not in cols
        assert con.execute("SELECT version FROM schema_meta WHERE id=1").fetchone()[0] == 1
    finally:
        con.close()


def test_repeated_migration_is_idempotent(tmp_path):
    v1_db(tmp_path)
    s = store(tmp_path)
    a = s.migrate()
    b = s.migrate()
    assert a["version"] == b["version"] == 2
    assert b["created"] is False
    assert s.status()["version"] == 2


# ---------------------------------------------------------------------------
# Publication-run repository
# ---------------------------------------------------------------------------


def test_create_and_retrieve_publication_run(tmp_path):
    s = store(tmp_path)
    b = binding(tmp_path)
    s.register_binding(b)
    _, doc, ver = make_tree(tmp_path, s, b)
    r = begin(s, b, doc, ver)
    assert r["state"] == "PREPARED"
    assert r["attempt"] == 1
    assert r["fence"] == 1
    assert r["publication_key"].startswith("pub-")
    got = s.get_publication(b, r["run_id"])
    assert got["run_id"] == r["run_id"]
    assert got["project_id"] == b.project_id
    assert s.verify_entity("publication_run", r["run_id"])["run_id"] == r["run_id"]


def test_duplicate_begin_is_idempotent_and_does_not_advance_epoch(tmp_path):
    s = store(tmp_path)
    b = binding(tmp_path)
    s.register_binding(b)
    _, doc, ver = make_tree(tmp_path, s, b)
    r1 = begin(s, b, doc, ver)
    r2 = begin(s, b, doc, ver)
    assert r1["run_id"] == r2["run_id"]
    assert r2["attempt"] == 1
    assert r2["fence"] == 1


def test_retry_requires_explicit_flag_and_increments_attempt(tmp_path):
    s = store(tmp_path)
    b = binding(tmp_path)
    s.register_binding(b)
    _, doc, ver = make_tree(tmp_path, s, b)
    r = begin(s, b, doc, ver)
    s.transition_publication(b, r["run_id"], "PREPARED", "UPSERTING")
    s.transition_publication(b, r["run_id"], "UPSERTING", "FAILED",
                             error="network")
    with pytest.raises(Exception):
        begin(s, b, doc, ver)
    r2 = s.begin_publication(
        b, document_id=doc["document_id"], version_id=ver["version_id"],
        collection="ai_documents", schema_version=1, model_id="bge-m3",
        model_digest="d" * 64, dim=1024, expected_points=1,
        expected_ids_hash="e" * 64, expected_payload_hash="f" * 64,
        allow_retry=True)
    assert r2["attempt"] == 2
    assert r2["fence"] == 2


def test_compensating_run_cannot_be_retried(tmp_path):
    s = store(tmp_path)
    b = binding(tmp_path)
    s.register_binding(b)
    _, doc, ver = make_tree(tmp_path, s, b)
    r = begin(s, b, doc, ver)
    s.transition_publication(b, r["run_id"], "PREPARED", "UPSERTING")
    s.transition_publication(b, r["run_id"], "UPSERTING", "FAILED")
    s.transition_publication(b, r["run_id"], "FAILED", "COMPENSATING")
    with pytest.raises(Exception):
        s.begin_publication(
            b, document_id=doc["document_id"], version_id=ver["version_id"],
            collection="ai_documents", schema_version=1, model_id="bge-m3",
            model_digest="d" * 64, dim=1024, expected_points=1,
            expected_ids_hash="e" * 64, expected_payload_hash="f" * 64,
            allow_retry=True)


def test_transition_rechecks_binding_generation(tmp_path):
    s = store(tmp_path)
    b1 = binding(tmp_path)
    s.register_binding(b1)
    _, doc, ver = make_tree(tmp_path, s, b1)
    r = begin(s, b1, doc, ver)
    b2 = ProjectBindingIssuer(cfg(tmp_path), [ws(tmp_path)]).issue(
        ws(tmp_path), owner="alice", task_id="t1")
    s.register_binding(b2)
    with pytest.raises(Exception):
        s.transition_publication(b1, r["run_id"], "PREPARED", "UPSERTING")


def test_invalid_transition_rejected(tmp_path):
    s = store(tmp_path)
    b = binding(tmp_path)
    s.register_binding(b)
    _, doc, ver = make_tree(tmp_path, s, b)
    r = begin(s, b, doc, ver)
    with pytest.raises(Exception):
        s.transition_publication(b, r["run_id"], "PREPARED", "VERIFIED")
    got = s.get_publication(b, r["run_id"])
    assert got["state"] == "PREPARED"


def test_cross_project_and_stale_binding_rejected(tmp_path):
    other = ws(tmp_path, "other")
    s = store(tmp_path, roots=[ws(tmp_path), other])
    b1 = binding(tmp_path)
    s.register_binding(b1)
    _, doc, ver = make_tree(tmp_path, s, b1)
    b2 = ProjectBindingIssuer(cfg(tmp_path), [ws(tmp_path), other]).issue(
        other, owner="bob", task_id="t1")
    s.register_binding(b2)
    with pytest.raises(Exception):
        s.begin_publication(b2, document_id=doc["document_id"],
                            version_id=ver["version_id"],
                            collection="ai_documents", schema_version=1,
                            model_id="bge-m3", model_digest="d" * 64, dim=1024,
                            expected_points=1, expected_ids_hash="e" * 64,
                            expected_payload_hash="f" * 64)
    with pytest.raises(Exception):
        s.get_publication(b1, "missing")


def test_epoch_is_advisory_and_document_mac_is_unchanged(tmp_path):
    s = store(tmp_path)
    b = binding(tmp_path)
    s.register_binding(b)
    _, doc, ver = make_tree(tmp_path, s, b)
    before = s.get_document(b, doc["document_id"])["mac"]
    r = begin(s, b, doc, ver)
    after = s.get_document(b, doc["document_id"])
    assert after["publication_epoch"] == 1
    assert after["mac"] == before
    assert r["fence"] == 1


def test_stale_binding_and_caller_fence_are_rejected(tmp_path):
    s = store(tmp_path)
    b1 = binding(tmp_path)
    s.register_binding(b1)
    _, doc, ver = make_tree(tmp_path, s, b1)
    b2 = ProjectBindingIssuer(cfg(tmp_path), [ws(tmp_path)]).issue(
        ws(tmp_path), owner="alice", task_id="t1")
    s.register_binding(b2)
    with pytest.raises(Exception):
        begin(s, b1, doc, ver)
    with pytest.raises(TypeError):
        s.begin_publication(
            b2, document_id=doc["document_id"], version_id=ver["version_id"],
            collection="ai_documents", schema_version=1, model_id="bge-m3",
            model_digest="d" * 64, dim=1024, expected_points=1,
            expected_ids_hash="e" * 64, expected_payload_hash="f" * 64,
            fence=999)


def test_corrupted_publication_record_detected(tmp_path):
    s = store(tmp_path)
    b = binding(tmp_path)
    s.register_binding(b)
    _, doc, ver = make_tree(tmp_path, s, b)
    r = begin(s, b, doc, ver)
    con = sqlite3.connect(s.db_path)
    con.execute("UPDATE publication_runs SET state='VERIFIED' WHERE run_id=?",
                (r["run_id"],))
    con.commit()
    con.close()
    with pytest.raises(IntegrityError):
        s.get_publication(b, r["run_id"])


def test_audit_chain_after_publication_transitions(tmp_path):
    s = store(tmp_path)
    b = binding(tmp_path)
    s.register_binding(b)
    _, doc, ver = make_tree(tmp_path, s, b)
    r = begin(s, b, doc, ver)
    s.transition_publication(b, r["run_id"], "PREPARED", "UPSERTING")
    s.transition_publication(b, r["run_id"], "UPSERTING", "UPSERTED")
    assert s.verify_audit_chain()["events"] >= 3


def test_concurrent_begin_creates_one_run(tmp_path):
    s = store(tmp_path)
    b = binding(tmp_path)
    s.register_binding(b)
    _, doc, ver = make_tree(tmp_path, s, b)
    out = []

    def worker():
        try:
            out.append(begin(s, b, doc, ver)["run_id"])
        except Exception as e:  # pragma: no cover - diagnostic
            out.append(type(e).__name__)

    threads = [threading.Thread(target=worker) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(set(out)) == 1
    con = sqlite3.connect(s.db_path)
    try:
        assert con.execute("SELECT COUNT(*) FROM publication_runs").fetchone()[0] == 1
    finally:
        con.close()
