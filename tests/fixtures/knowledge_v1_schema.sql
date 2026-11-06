CREATE TABLE IF NOT EXISTS schema_meta (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        version INTEGER NOT NULL,
        applied_at REAL NOT NULL,
        checksum TEXT NOT NULL
    );
CREATE TABLE IF NOT EXISTS project_identities (
        project_id TEXT PRIMARY KEY,
        canonical_root TEXT NOT NULL UNIQUE,
        owner TEXT NOT NULL,
        created_at REAL NOT NULL,
        mac TEXT NOT NULL
    );
CREATE TABLE IF NOT EXISTS project_bindings (
        binding_id TEXT PRIMARY KEY,
        project_id TEXT NOT NULL REFERENCES project_identities(project_id),
        root TEXT NOT NULL,
        root_dev INTEGER NOT NULL,
        root_ino INTEGER NOT NULL,
        owner TEXT NOT NULL,
        scopes TEXT NOT NULL,
        task_id TEXT NOT NULL DEFAULT '',
        generation INTEGER NOT NULL,
        key_id TEXT NOT NULL,
        issued_at REAL NOT NULL,
        expires_at REAL NOT NULL,
        provenance TEXT NOT NULL,
        version INTEGER NOT NULL,
        mac TEXT NOT NULL,
        UNIQUE (project_id, generation)
    );
CREATE TABLE IF NOT EXISTS sources (
        source_id TEXT PRIMARY KEY,
        project_id TEXT NOT NULL REFERENCES project_identities(project_id),
        kind TEXT NOT NULL,
        canonical_uri TEXT NOT NULL,
        content_hash TEXT NOT NULL,
        scope TEXT NOT NULL,
        sensitivity TEXT NOT NULL,
        source_quality TEXT NOT NULL,
        acquired_at REAL NOT NULL,
        metadata_hash TEXT NOT NULL,
        mac TEXT NOT NULL,
        UNIQUE (project_id, kind, canonical_uri, content_hash)
    );
CREATE TABLE IF NOT EXISTS documents (
        document_id TEXT PRIMARY KEY,
        source_id TEXT NOT NULL REFERENCES sources(source_id),
        project_id TEXT NOT NULL REFERENCES project_identities(project_id),
        canonical_path TEXT NOT NULL,
        scope TEXT NOT NULL,
        state TEXT NOT NULL,
        current_version_id TEXT,
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL,
        mac TEXT NOT NULL,
        UNIQUE (project_id, source_id, canonical_path)
    );
CREATE TABLE IF NOT EXISTS document_versions (
        version_id TEXT PRIMARY KEY,
        document_id TEXT NOT NULL REFERENCES documents(document_id),
        project_id TEXT NOT NULL REFERENCES project_identities(project_id),
        version TEXT NOT NULL,
        content_hash TEXT NOT NULL,
        extracted_hash TEXT NOT NULL,
        extractor TEXT NOT NULL,
        extractor_version TEXT NOT NULL,
        state TEXT NOT NULL,
        valid_from REAL,
        valid_until REAL,
        last_verified_at REAL,
        created_at REAL NOT NULL,
        mac TEXT NOT NULL,
        UNIQUE (document_id, content_hash)
    );
CREATE TABLE IF NOT EXISTS chunks (
        chunk_id TEXT PRIMARY KEY,
        version_id TEXT NOT NULL REFERENCES document_versions(version_id),
        project_id TEXT NOT NULL REFERENCES project_identities(project_id),
        ordinal INTEGER NOT NULL,
        text_hash TEXT NOT NULL,
        page INTEGER,
        section TEXT NOT NULL DEFAULT '',
        char_start INTEGER,
        char_end INTEGER,
        tokens_est INTEGER,
        chunker_version TEXT NOT NULL,
        state TEXT NOT NULL,
        created_at REAL NOT NULL,
        mac TEXT NOT NULL,
        UNIQUE (version_id, ordinal, text_hash)
    );
CREATE TABLE IF NOT EXISTS evidence (
        evidence_id TEXT PRIMARY KEY,
        project_id TEXT NOT NULL REFERENCES project_identities(project_id),
        source_id TEXT NOT NULL REFERENCES sources(source_id),
        evidence_type TEXT NOT NULL,
        excerpt_hash TEXT NOT NULL,
        observed_at REAL NOT NULL,
        independence_group TEXT NOT NULL DEFAULT '',
        result TEXT NOT NULL,
        created_at REAL NOT NULL,
        mac TEXT NOT NULL
    );
CREATE TABLE IF NOT EXISTS audit_log (
        seq INTEGER PRIMARY KEY AUTOINCREMENT,
        audit_id TEXT NOT NULL UNIQUE,
        at REAL NOT NULL,
        actor TEXT NOT NULL,
        action TEXT NOT NULL,
        entity_kind TEXT NOT NULL,
        entity_id TEXT NOT NULL,
        before_hash TEXT NOT NULL DEFAULT '',
        after_hash TEXT NOT NULL DEFAULT '',
        prev_hash TEXT NOT NULL,
        mac TEXT NOT NULL
    );
CREATE INDEX IF NOT EXISTS idx_sources_project ON sources(project_id);
CREATE INDEX IF NOT EXISTS idx_documents_project ON documents(project_id);
CREATE INDEX IF NOT EXISTS idx_versions_document ON document_versions(document_id);
CREATE INDEX IF NOT EXISTS idx_chunks_version ON chunks(version_id);
CREATE INDEX IF NOT EXISTS idx_evidence_source ON evidence(source_id);
CREATE INDEX IF NOT EXISTS idx_audit_entity ON audit_log(entity_kind, entity_id);
CREATE TRIGGER IF NOT EXISTS audit_log_no_update
       BEFORE UPDATE ON audit_log
       BEGIN SELECT RAISE(ABORT, 'audit_log é append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_log_no_delete
       BEFORE DELETE ON audit_log
       BEGIN SELECT RAISE(ABORT, 'audit_log é append-only'); END
