# LUNA 2.0 — Fase 5A: ProjectBinding e fundação de proveniência

**Estado:** implementação 5A; feature flag OFF por omissão. Não implementa 5B–5E.
**Base:** `ca3abbfef0136294d92463d5fc1e8145aa777375` (especificação Fase 5).
**Branch:** `evolution/luna-2.0-phase5a-project-binding`.

## 1. Causa raiz e solução

`agent/project.py::project_id_for/resolve_project` aceitava `.ai-project`,
`.ai-project.json` e `--project` como identidade efetiva, sem binding entre
`project_id` e o path/owner. Um workspace podia declarar o id de outro e ler/
escrever PROJECT/PRIVATE desse projeto.

A correção introduz `agent/project_binding.py`:

- `ProjectBinding` imutável com `binding_id`, `project_id`, `root`, `root_dev`,
  `root_ino`, `owner`, `scopes`, `task_id`, `generation`, `key_id`,
  `issued_at`, `expires_at`, `provenance`, `version`, `mac`.
- `ProjectBindingIssuer` só aceita roots autorizadas explícitas (não `AI_WORKSPACE_ROOTS`
  implícito), canonicaliza o path, recusa symlink/`/`/HOME, deriva o
  `project_id` de `owner + root` (ignora `.ai-project`) e assina com HMAC.
- `ProjectBindingVerifier` recalcula a identidade, inode/path, expiração, scopes,
  task/owner/project esperados e MAC; ausência/invalidade falha fechada.
- Chave em `state_root/authorization/knowledge.key` (0600, diretório 0700),
  separada da base e da chave de AuthorizationScope. Rotação muda `key_id` e
  invalida bindings antigos; não há chave fixa no código.
- Nenhuma integração com retrieval/runtime; `AI_KNOWLEDGE_PLANE=1` é a única
  ativação, apenas config/ambiente.

## 2. Schema e migração

`agent/knowledge_store.py` cria `state_root/knowledge/knowledge.db` (0600, WAL,
`foreign_keys=ON`) com `schema_meta`, `project_identities`, `project_bindings`,
`sources`, `documents`, `document_versions`, `chunks`, `evidence` e `audit_log`.
A migração v1 é transaccional, idempotente, recusa versão futura/base
desconhecida/corrompida e não lê, reindexa, importa ou altera documentos,
memória, Qdrant ou manifestos. A recuperação é: corrigir a falha e repetir; a
base nova pode ser removida (não contém dados existentes). Não há rollback
destrutivo automático.

Limitação documentada: SQLite local não é imutável contra um administrador com
acesso ao state root. O MAC protege contra alteração/remoção/reordenação sem a
chave; a chave no state root é o limite de confiança atual (mesma fronteira do
AuthorizationScope).

## 3. Proveniência e AuditLog

`register_binding`, `register_source`, `register_document`, `register_version`,
`register_chunk` e `register_evidence` exigem binding válido, validam
project/scope/FKs e calculam MAC dos registos críticos (documents, versions,
chunks, sources, evidence e bindings). `audit_log` é append-only por API e por
triggers SQLite, encadeado por `prev_hash`/MAC. Uma **âncora externa**
(`authorization/knowledge.audit.head`, 0600, MAC próprio) deteta remoção da
cauda, lacunas, reordenação e inserção; `verify_audit_chain()` falha fechado.
Não são guardados prompts, conteúdo integral, metadata bruta ou segredos; só
IDs, hashes, contagens e metadados mínimos.

## 4. Feature flag e não-regressão

- `AgentConfig.knowledge_plane_enabled` lê `AI_KNOWLEDGE_PLANE` (default `0`).
- Nenhum payload/model hint/MCP ativa a flag; `ProjectBindingIssuer`,
  `ProjectBindingVerifier` e `KnowledgeStore` recusam com a flag off.
- `agent/context.py`, `memory.py`, `documents.py`, `knowledge.py`, retrieval e
  Qdrant não importam os novos módulos; o comportamento atual mantém-se.
- Nenhuma ingestão/indexação/embedding/retrieval é executada.

## 5. Testes

`tests/test_knowledge_plane_5a.py` (42 testes) cobre binding legítimo,
spoofing de `project_id`, root divergente/symlink/substituído, task/owner/scope,
MAC adulterado, expiração/TTL, chave ausente/inválida/rotada, flag off, schema
limpo/repetido/base existente/falha parcial/corrupção/concorrência, FKs/cross-
project, proveniência, AuditLog append-only, tamper de entidade/identidade,
remoção de cauda, reordenação, inserção forjada, âncora adulterada e
concorrência de escrita.

Comando executado: `pytest tests/test_knowledge_plane_5a.py tests/test_knowledge.py
tests/test_memory.py tests/test_memory_governance.py tests/test_documents.py
tests/test_context_compiler.py tests/test_epistemic.py
tests/test_epistemic_security.py tests/test_rag_e2e_degradation.py -q` —
**191 passed, 25 skipped**, exit 0 (skips live Qdrant/embed/docling).

Suite integral: **8556 passed, 12 failed, 73 skipped, 3473 subtests**, 962.99 s,
**EXIT 1** (`/tmp/opencode/phase5a-full-1.txt`, SHA-256
`5fb02094fff53591c40a17a11fbff6aabc4341f1921313b56eec6d945921f3e3`). As 12 falhas são exactamente as ambientais da Fase A/4/5 (m19
venv, MCP rede/bwrap, jobs systemd, redteam guard); nenhuma é regressão da 5A.

## 6. Limitações / gates

- 5B–5E não implementadas: sem ingestão, indexação, retrieval filters,
  contradições/promoção ou métricas.
- A chave é local e legível pelo mesmo uid do processo; um agente com execução
  arbitrária no mesmo uid pode lê-la. O MAC protege a base em repouso e
  alterações sem chave, não um processo comprometido. É a mesma fronteira da
  chave de AuthorizationScope.
- A âncora externa deteta remoção/adulteração do AuditLog; um atacante com a
  chave pode reconstruir a cadeia. **Replay de um snapshot consistente DB+âncora**
  (rollback para um estado antigo válido) não é detetável sem uma testemunha
  monótona externa; é uma limitação inerente a um ledger local.
- `documents`, `chunks`, `document_versions`, `sources`, `evidence` e
  `project_bindings` têm MAC; `verify_entity` cobre-os. O schema v1 verifica o
  checksum e repõe triggers/índices no caminho idempotente. O checksum deteta
  drift de `_SQL`/schema_meta; alterações de colunas são detetadas pelos MACs
  nos campos cobertos, não por re-hash automático do schema real.
- `KnowledgeStore` pode ser ligado a uma `task_id`; bindings task-specific são
  recusados noutra task.
- Sem Qdrant/embeddings; nada nesta subfase depende deles.
