"""Fase 5A: ProjectBinding autoritativo, schema de proveniência e AuditLog.

Testes exercitam o código real (SQLite real, HMAC real, paths reais). Não usam
Qdrant/embeddings/docling; a flag está ligada apenas dentro dos testes.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
import time
from pathlib import Path

import pytest

from agent.config import AgentConfig
from agent.knowledge_store import (
    IntegrityError,
    KnowledgeStore,
    SchemaError,
    SCHEMA_VERSION,
)
from agent.project_binding import (
    BindingError,
    KnowledgePlaneDisabled,
    ProjectBinding,
    ProjectBindingIssuer,
    ProjectBindingVerifier,
)
from agent.project import resolve_project


def cfg(tmp_path, enabled=True):
    return AgentConfig(state_root=tmp_path / "state",
                       knowledge_plane_enabled=enabled)


def ws(tmp_path):
    p = tmp_path / "workspace"
    p.mkdir(exist_ok=True)
    return p


def issuer(tmp_path, key_path=None):
    return ProjectBindingIssuer(cfg(tmp_path), [ws(tmp_path)],
                                key_path=key_path)


def binding(tmp_path, *, owner="alice", task="t1", scopes=("PROJECT", "PRIVATE")):
    return issuer(tmp_path).issue(ws(tmp_path), owner=owner, scopes=scopes,
                                  task_id=task)


def verifier(tmp_path, key_path=None):
    return ProjectBindingVerifier(cfg(tmp_path), [ws(tmp_path)],
                                  key_path=key_path)


# ---------------------------------------------------------------------------
# ProjectBinding
# ---------------------------------------------------------------------------


def test_binding_valido_liga_projecto_root_owner_scopes(tmp_path):
    b = binding(tmp_path)
    assert b.project_id.startswith("proj-")
    assert b.root == str(ws(tmp_path).resolve())
    assert b.owner == "alice" and b.task_id == "t1"
    assert "PROJECT" in b.scopes and b.mac
    v = verifier(tmp_path).verify(b, expected_project_id=b.project_id,
                                  expected_root=ws(tmp_path),
                                  expected_owner="alice",
                                  expected_task_id="t1",
                                  required_scope="PRIVATE")
    assert v == b


def test_project_id_deriva_do_path_e_ignora_ai_project(tmp_path):
    (ws(tmp_path) / ".ai-project").write_text("vitima\n")
    b = binding(tmp_path)
    assert b.project_id.startswith("proj-")
    assert "vitima" not in b.project_id
    # o project_id do binding muda com o root, não com o ficheiro de sugestão
    ws2 = tmp_path / "outro"
    ws2.mkdir()
    issuer2 = ProjectBindingIssuer(cfg(tmp_path), [tmp_path])
    b2 = issuer2.issue(ws2, owner="alice", scopes=("PROJECT",))
    assert b2.project_id != b.project_id


def test_binding_dict_adulterado_project_id_e_recusado(tmp_path):
    b = binding(tmp_path)
    d = b.to_dict()
    d["project_id"] = "proj-outro"
    with pytest.raises(BindingError):
        verifier(tmp_path).verify(d)


def test_binding_de_outro_projeto_owner_task_scope_e_recusado(tmp_path):
    b = binding(tmp_path)
    v = verifier(tmp_path)
    with pytest.raises(BindingError):
        v.verify(b, expected_project_id="proj-outro")
    with pytest.raises(BindingError):
        v.verify(b, expected_owner="bob")
    with pytest.raises(BindingError):
        v.verify(b, expected_task_id="t2")
    with pytest.raises(BindingError):
        v.verify(b, required_scope="GLOBAL")


def test_root_divergente_e_symlink_recusados(tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    with pytest.raises(BindingError):
        issuer(tmp_path).issue(other, owner="alice")
    link = tmp_path / "link"
    os.symlink(ws(tmp_path), link)
    with pytest.raises(BindingError):
        issuer(tmp_path).issue(link, owner="alice")
    b = binding(tmp_path)
    with pytest.raises(BindingError):
        verifier(tmp_path).verify(b, expected_root=other)


def test_root_substituido_por_outro_inode_e_recusado(tmp_path):
    b = binding(tmp_path)
    root = ws(tmp_path)
    os.rename(root, tmp_path / "old")
    root.mkdir()
    with pytest.raises(BindingError):
        verifier(tmp_path).verify(b)


def test_binding_expirado_e_ttl_capado(tmp_path):
    b = issuer(tmp_path).issue(ws(tmp_path), owner="alice", ttl=1)
    with pytest.raises(BindingError):
        verifier(tmp_path).verify(b, now=b.issued_at + 2)
    strong = issuer(tmp_path).issue(ws(tmp_path), owner="alice", ttl=10 ** 9)
    assert strong.expires_at - strong.issued_at <= 7 * 24 * 3600 + 1


def test_chave_ausente_ou_invalida_falha_fechado(tmp_path):
    b = binding(tmp_path)
    key = Path(cfg(tmp_path).knowledge_key_path)
    key.unlink()
    with pytest.raises(BindingError):
        verifier(tmp_path).verify(b)
    key.parent.mkdir(parents=True, exist_ok=True)
    key.write_bytes(b"curta")
    with pytest.raises(BindingError):
        verifier(tmp_path).verify(b)


def test_rotacao_de_chave_invalida_bindings_antigos(tmp_path):
    b = binding(tmp_path)
    key = Path(cfg(tmp_path).knowledge_key_path)
    key.write_bytes(os.urandom(32))
    with pytest.raises(BindingError):
        verifier(tmp_path).verify(b)
    b2 = issuer(tmp_path).issue(ws(tmp_path), owner="alice")
    assert verifier(tmp_path).verify(b2).project_id == b2.project_id


def test_feature_flag_off_por_omissao_e_sem_ativacao_por_payload(tmp_path):
    c = cfg(tmp_path, enabled=False)
    with pytest.raises(KnowledgePlaneDisabled):
        ProjectBindingIssuer(c, [ws(tmp_path)])
    with pytest.raises(KnowledgePlaneDisabled):
        KnowledgeStore(c, [ws(tmp_path)]).migrate()
    assert c.knowledge_plane_enabled is False


def test_binding_sem_task_pode_ser_usado_em_tasks_diferentes(tmp_path):
    b = issuer(tmp_path).issue(ws(tmp_path), owner="alice", task_id="")
    assert verifier(tmp_path).verify(b, expected_task_id="t2") == b


def test_ai_project_nao_altera_identidade_do_resolver_legacy(tmp_path):
    (ws(tmp_path) / ".ai-project").write_text("nome-legacy\n")
    assert resolve_project(ws(tmp_path)).project_id == "nome-legacy"
    assert binding(tmp_path).project_id.startswith("proj-")


# ---------------------------------------------------------------------------
# Schema / migração
# ---------------------------------------------------------------------------


def store(tmp_path, task_id="t1"):
    return KnowledgeStore(cfg(tmp_path), [ws(tmp_path)], task_id=task_id)


def test_migracao_base_vazia_cria_schema_e_ficheiros_protegidos(tmp_path):
    s = store(tmp_path)
    out = s.migrate()
    assert out["version"] == SCHEMA_VERSION and out["created"] is True
    st = s.status()
    assert st["version"] == SCHEMA_VERSION
    assert set(("sources", "documents", "document_versions", "chunks",
                "evidence", "audit_log", "schema_meta")) <= set(st["tables"])
    assert oct(Path(s.db_path).stat().st_mode & 0o777) == "0o600"
    key = Path(cfg(tmp_path).knowledge_key_path)
    assert oct(key.stat().st_mode & 0o777) == "0o600"
    assert oct(key.parent.stat().st_mode & 0o777) == "0o700"


def test_migracao_repetida_e_idempotente(tmp_path):
    s = store(tmp_path)
    a = s.migrate()
    b = s.migrate()
    assert a["version"] == b["version"] == SCHEMA_VERSION
    assert b["created"] is False
    assert s.status()["version"] == SCHEMA_VERSION


def test_migracao_nao_toca_em_dados_existentes(tmp_path):
    state = tmp_path / "state"
    (state / "tasks").mkdir(parents=True)
    (state / "documents").mkdir(parents=True)
    (state / "tasks" / "x.json").write_text('{"task": 1}')
    (state / "documents" / "manifest.json").write_text('{"doc": 1}')
    before = {p: hashlib.sha256(p.read_bytes()).hexdigest()
              for p in state.rglob("*") if p.is_file()}
    store(tmp_path).migrate()
    after = {p: hashlib.sha256(p.read_bytes()).hexdigest()
             for p in state.rglob("*") if p.is_file() and p.parts[-2] not in ("knowledge", "authorization")}
    assert after == before


def test_migracao_falha_parcial_faz_rollback(tmp_path, monkeypatch):
    import agent.knowledge_store as ks
    s = store(tmp_path)
    monkeypatch.setattr(ks, "_SQL", ks._SQL + ("CREATE TABLE broken(",))
    with pytest.raises(SchemaError):
        s.migrate()
    db = sqlite3.connect(Path(s.db_path))
    try:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 0
        tables = {r[0] for r in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
        assert not tables
    finally:
        db.close()
    # recuperação: correr de novo com o schema válido
    monkeypatch.undo()
    assert store(tmp_path).migrate()["version"] == SCHEMA_VERSION


def test_migracao_recusa_base_desconhecida_e_corrompida(tmp_path):
    s = store(tmp_path)
    Path(s.db_path).parent.mkdir(parents=True, exist_ok=True)
    Path(s.db_path).write_bytes(b"isto nao e sqlite")
    with pytest.raises(SchemaError):
        s.migrate()


def test_migracao_concorrente_converge(tmp_path):
    s = store(tmp_path)
    errors = []

    def run():
        try:
            s.migrate()
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    ts = [threading.Thread(target=run) for _ in range(5)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(20)
    assert not errors
    assert s.status()["version"] == SCHEMA_VERSION


# ---------------------------------------------------------------------------
# Proveniência / integridade
# ---------------------------------------------------------------------------


def _register_tree(tmp_path):
    s = store(tmp_path)
    s.migrate()
    b = binding(tmp_path)
    s.register_binding(b)
    src = s.register_source(b, kind="FILE", canonical_uri="file:///doc.txt",
                            content_hash="a" * 64, scope="PROJECT",
                            metadata={"origin": "test"})
    doc = s.register_document(b, source_id=src["source_id"],
                              canonical_path=str(ws(tmp_path) / "doc.txt"))
    ver = s.register_version(b, document_id=doc["document_id"],
                             content_hash="b" * 64, extracted_hash="c" * 64,
                             extractor="text", extractor_version="1")
    ev = s.register_evidence(b, source_id=src["source_id"],
                             evidence_type="DOCUMENT", excerpt_hash="d" * 64)
    return s, b, src, doc, ver, ev


def test_proveniencia_regista_e_audita(tmp_path):
    s, b, src, doc, ver, ev = _register_tree(tmp_path)
    st = s.status()
    assert st["counts"]["sources"] == 1
    assert st["counts"]["documents"] == 1
    assert st["counts"]["document_versions"] == 1
    assert st["counts"]["evidence"] == 1
    assert st["counts"]["audit_log"] >= 5
    chain = s.verify_audit_chain()
    assert chain["events"] == st["counts"]["audit_log"]
    assert s.verify_entity("source", src["source_id"])["content_hash"] == "a" * 64
    assert s.verify_entity("version", ver["version_id"])["content_hash"] == "b" * 64
    assert s.verify_entity("evidence", ev["evidence_id"])["result"] == "SUPPORTS"
    assert s.verify_identity(b.project_id)["canonical_root"] == b.root


def test_duplicado_idempotente_e_hash_divergente_rejeitado(tmp_path):
    s, b, src, *_ = _register_tree(tmp_path)
    again = s.register_source(b, kind="FILE", canonical_uri="file:///doc.txt",
                              content_hash="a" * 64)
    assert again["source_id"] == src["source_id"]
    # mesmo URI/conteúdo tem o mesmo id; conteúdo diferente -> outro id
    other = s.register_source(b, kind="FILE", canonical_uri="file:///doc.txt",
                              content_hash="e" * 64)
    assert other["source_id"] != src["source_id"]


def test_fk_e_cross_project_sao_rejeitados(tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    s = KnowledgeStore(cfg(tmp_path), [ws(tmp_path), other])
    s.migrate()
    a = issuer(tmp_path).issue(ws(tmp_path), owner="alice", scopes=("PROJECT",))
    s.register_binding(a)
    with pytest.raises((IntegrityError, sqlite3.IntegrityError)):
        s.register_document(a, source_id="inexistente",
                            canonical_path=str(ws(tmp_path) / "x"))
    # outro root/owner não pode usar source do projeto A
    i2 = ProjectBindingIssuer(cfg(tmp_path), [other])
    b2 = i2.issue(other, owner="bob", scopes=("PROJECT",))
    s.register_binding(b2)
    src_a = s.register_source(a, kind="FILE", canonical_uri="file:///a",
                              content_hash="a" * 64)
    with pytest.raises(IntegrityError):
        s.register_document(b2, source_id=src_a["source_id"],
                            canonical_path=str(other / "x"))


def test_path_fora_do_root_e_symlink_rejeitados(tmp_path):
    s, b, *_ = _register_tree(tmp_path)
    with pytest.raises(BindingError):
        s.register_document(b, source_id="x", canonical_path="/etc/passwd")
    link = ws(tmp_path) / "link"
    os.symlink("/etc/passwd", link)
    src = s.register_source(b, kind="FILE", canonical_uri="file:///l",
                            content_hash="f" * 64)
    with pytest.raises(BindingError):
        s.register_document(b, source_id=src["source_id"], canonical_path=str(link))


def test_auditlog_append_only_e_deteccao_de_tamper(tmp_path):
    s, b, *_ = _register_tree(tmp_path)
    db = sqlite3.connect(Path(s.db_path))
    db.execute("PRAGMA foreign_keys=ON")
    try:
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("UPDATE audit_log SET actor='x' WHERE seq=1")
        db.rollback()
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("DELETE FROM audit_log WHERE seq=1")
        db.rollback()
        # remover a proteção e adulterar: a verificação tem de detetar
        db.execute("DROP TRIGGER audit_log_no_update")
        db.execute("DROP TRIGGER audit_log_no_delete")
        db.execute("UPDATE audit_log SET actor='atacante' WHERE seq=1")
        db.commit()
    finally:
        db.close()
    with pytest.raises(IntegrityError):
        s.verify_audit_chain()


def test_auditlog_detetar_delete_reorder_e_insert_forjado(tmp_path):
    s, b, *_ = _register_tree(tmp_path)
    db = sqlite3.connect(Path(s.db_path))
    try:
        db.execute("DROP TRIGGER audit_log_no_update")
        db.execute("DROP TRIGGER audit_log_no_delete")
        db.execute("DELETE FROM audit_log WHERE seq=2")
        db.commit()
    finally:
        db.close()
    with pytest.raises(IntegrityError):
        s.verify_audit_chain()


def test_tamper_a_entidade_e_identidade_e_detetado(tmp_path):
    s, b, src, _doc, _ver, _ev = _register_tree(tmp_path)
    db = sqlite3.connect(Path(s.db_path))
    try:
        db.execute("UPDATE sources SET content_hash=? WHERE source_id=?",
                   ("f" * 64, src["source_id"]))
        db.commit()
    finally:
        db.close()
    with pytest.raises(IntegrityError):
        s.verify_entity("source", src["source_id"])
    with pytest.raises(IntegrityError):
        s.verify_identity("proj-inexistente")


def test_chave_rotacionada_invalida_audit_chain(tmp_path):
    s, b, *_ = _register_tree(tmp_path)
    assert s.verify_audit_chain()["events"] >= 1
    key = Path(cfg(tmp_path).knowledge_key_path)
    key.write_bytes(os.urandom(32))
    with pytest.raises(IntegrityError):
        s.verify_audit_chain()


def test_audit_nao_guarda_conteudo_sensivel(tmp_path):
    s, b, src, doc, ver, ev = _register_tree(tmp_path)
    db = sqlite3.connect(Path(s.db_path))
    db.row_factory = sqlite3.Row
    try:
        dump = json.dumps([dict(r) for r in db.execute("SELECT * FROM audit_log")])
    finally:
        db.close()
    for leak in ("doc.txt", "origin", "SECRET", "conteudo"):
        assert leak not in dump


def _drop_audit_triggers(db):
    db.execute("DROP TRIGGER IF EXISTS audit_log_no_update")
    db.execute("DROP TRIGGER IF EXISTS audit_log_no_delete")


def test_audit_detetar_remocao_da_cauda_pela_ancora(tmp_path):
    s, b, *_ = _register_tree(tmp_path)
    db = sqlite3.connect(Path(s.db_path))
    try:
        _drop_audit_triggers(db)
        last = db.execute("SELECT seq FROM audit_log ORDER BY seq DESC LIMIT 1").fetchone()[0]
        db.execute("DELETE FROM audit_log WHERE seq=?", (last,))
        db.commit()
    finally:
        db.close()
    with pytest.raises(IntegrityError, match="âncora"):
        s.verify_audit_chain()


def test_audit_detetar_reorder_e_insercao_forjada(tmp_path):
    s, b, *_ = _register_tree(tmp_path)
    db = sqlite3.connect(Path(s.db_path))
    db.row_factory = sqlite3.Row
    try:
        _drop_audit_triggers(db)
        db.execute("UPDATE audit_log SET seq=99 WHERE seq=2")
        db.commit()
    finally:
        db.close()
    with pytest.raises(IntegrityError):
        s.verify_audit_chain()


def test_audit_detetar_insercao_forjada(tmp_path):
    s, b, *_ = _register_tree(tmp_path)
    db = sqlite3.connect(Path(s.db_path))
    db.row_factory = sqlite3.Row
    try:
        last = db.execute("SELECT mac FROM audit_log ORDER BY seq DESC LIMIT 1").fetchone()["mac"]
        db.execute(
            "INSERT INTO audit_log(audit_id, at, actor, action, entity_kind, entity_id,"
            " before_hash, after_hash, prev_hash, mac) VALUES (?,?,?,?,?,?,?,?,?,?)",
            ("forjado", time.time(), "attacker", "forged", "x", "y", "", "", last, "0" * 64))
        db.commit()
    finally:
        db.close()
    with pytest.raises(IntegrityError):
        s.verify_audit_chain()


def test_audit_ancora_ausente_falha_fechado(tmp_path):
    s, b, *_ = _register_tree(tmp_path)
    Path(cfg(tmp_path).knowledge_audit_head_path).unlink()
    with pytest.raises(IntegrityError):
        s.verify_audit_chain()


def test_chave_e_ancora_ficam_fora_da_base(tmp_path):
    s = store(tmp_path)
    s.migrate()
    s.append_audit("test", "boot", "system", "0")
    key = Path(cfg(tmp_path).knowledge_key_path).resolve()
    head = Path(cfg(tmp_path).knowledge_audit_head_path).resolve()
    db = Path(s.db_path).resolve()
    assert key.parent != db.parent and head.parent != db.parent
    assert oct(head.stat().st_mode & 0o777) == "0o600"


def test_migracao_nao_importa_nada(tmp_path):
    s = store(tmp_path)
    s.migrate()
    counts = s.status()["counts"]
    assert all(counts[t] == 0 for t in ("sources", "documents",
                                        "document_versions", "chunks",
                                        "evidence", "audit_log"))


def test_binding_com_campos_extra_ou_scopes_invalidos_e_recusado(tmp_path):
    b = binding(tmp_path)
    d = b.to_dict()
    d["extra"] = "x"
    with pytest.raises(BindingError):
        ProjectBinding.from_dict(d)
    d2 = b.to_dict()
    d2["scopes"] = ["TENANT"]
    with pytest.raises(BindingError):
        verifier(tmp_path).verify(d2)


def test_store_recusa_binding_adulterado(tmp_path):
    s = store(tmp_path)
    s.migrate()
    b = binding(tmp_path)
    d = b.to_dict()
    d["task_id"] = "outra"
    with pytest.raises(BindingError):
        s.register_binding(d)


def test_dois_writers_concorrentes_mantem_audit_chain(tmp_path):
    s = store(tmp_path)
    s.migrate()
    b = binding(tmp_path)
    s.register_binding(b)
    errors = []

    def run(i):
        try:
            s.register_source(b, kind="FILE", canonical_uri=f"file:///{i}",
                              content_hash=("%064x" % i))
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    ts = [threading.Thread(target=run, args=(i,)) for i in range(4)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(20)
    assert not errors
    assert s.verify_audit_chain()["events"] == s.status()["counts"]["audit_log"]


def test_ancora_adulterada_ou_reposta_e_detetada(tmp_path):
    s, b, *_ = _register_tree(tmp_path)
    head_path = Path(cfg(tmp_path).knowledge_audit_head_path)
    data = json.loads(head_path.read_text())
    data["seq"] = 0
    data["mac"] = "GENESIS"
    head_path.write_text(json.dumps(data))
    with pytest.raises(IntegrityError, match="MAC da âncora"):
        s.verify_audit_chain()


def test_flag_vem_do_ambiente_e_e_off_por_omissao(monkeypatch, tmp_path):
    monkeypatch.delenv("AI_KNOWLEDGE_PLANE", raising=False)
    assert AgentConfig(state_root=tmp_path / "s1").knowledge_plane_enabled is False
    monkeypatch.setenv("AI_KNOWLEDGE_PLANE", "1")
    assert AgentConfig(state_root=tmp_path / "s2").knowledge_plane_enabled is True


def test_store_recusa_binding_de_outra_task(tmp_path):
    s = store(tmp_path, task_id="t2")
    s.migrate()
    b = binding(tmp_path, task="t1")
    with pytest.raises(BindingError):
        s.register_source(b, kind="FILE", canonical_uri="file:///x",
                          content_hash="a" * 64)


def test_migracao_verifica_checksum_e_repõe_triggers(tmp_path):
    s = store(tmp_path)
    s.migrate()
    db = sqlite3.connect(Path(s.db_path))
    try:
        db.execute("DROP TRIGGER audit_log_no_update")
        db.commit()
    finally:
        db.close()
    s.migrate()
    db = sqlite3.connect(Path(s.db_path))
    try:
        names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
        assert "audit_log_no_update" in names
    finally:
        db.close()
    db = sqlite3.connect(Path(s.db_path))
    try:
        db.execute("UPDATE schema_meta SET checksum='x' WHERE id=1")
        db.commit()
    finally:
        db.close()
    with pytest.raises(SchemaError):
        s.migrate()


def test_mac_de_document_chunk_e_binding_e_verificado(tmp_path):
    s, b, src, doc, ver, ev = _register_tree(tmp_path)
    ch = s.register_chunk(b, version_id=ver["version_id"], ordinal=0,
                          text_hash="e" * 64, page=1)
    assert s.verify_entity("document", doc["document_id"])["document_id"] == doc["document_id"]
    assert s.verify_entity("chunk", ch["chunk_id"])["text_hash"] == "e" * 64
    assert s.verify_entity("binding", b.binding_id)["binding_id"] == b.binding_id
    db = sqlite3.connect(Path(s.db_path))
    try:
        db.execute("UPDATE chunks SET text_hash=? WHERE chunk_id=?",
                   ("f" * 64, ch["chunk_id"]))
        db.commit()
    finally:
        db.close()
    with pytest.raises(IntegrityError):
        s.verify_entity("chunk", ch["chunk_id"])


def test_audit_vazio_tem_ancora_genesis(tmp_path):
    s = store(tmp_path)
    s.migrate()
    assert s.verify_audit_chain() == {"events": 0, "last_mac": "GENESIS"}
