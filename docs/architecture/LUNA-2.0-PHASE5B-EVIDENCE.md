# LUNA 2.0 — Fase 5B.1–5B.4: ingestão local segura

**Estado:** concluído para 5B.1–5B.4; **Fase 5B completa NÃO aprovada**.
**Data:** 2026-11-06
**Base:** `ba17ce5a9b42d511ab3b9c38f92200f74d255ed1` (Phase 5A aprovada)
**Branch:** `evolution/luna-2.0-phase5b-secure-ingestion`
**Worktree:** `/home/elromeu/ai-worktrees/luna-2.0-phase5b`
**Feature flag:** `AI_KNOWLEDGE_PLANE=0` por omissão; ligada apenas dentro de testes isolados.

## 1. Causa raiz e correção

O caminho legacy `DocumentStore.ingest(project_id=...)` aceitava identidade escolhida pelo caller
e `path.resolve()` seguia symlinks antes de ler o ficheiro. Também não existia quarentena,
limites de extracção, classificação de conteúdo, versões históricas nem prova de proveniência
no fluxo de documentos.

A correção adiciona um entry point autoritativo `DocumentStore.ingest_bound(path, binding=...)`:

1. verifica o `ProjectBinding` (MAC, root/inode, owner, task, scope, expiração) **antes** de
   aceder ao documento;
2. admite o ficheiro por `openat` com `O_NOFOLLOW` em cada componente, `fstat` antes/depois,
   limite de bytes e identificação real de conteúdo;
3. copia os bytes para quarentena privada (diretório 0700, ficheiro 0600) e passa **apenas**
   essa cópia ao parser;
4. corre o parser com limites explícitos, classifica conteúdo e rejeita segredos/prompt
   injection;
5. persiste `Source`, `Document`, `DocumentVersion`, hashes e chunks candidatos no
   `KnowledgeStore` 5A, com MAC e AuditLog;
6. termina em `CLASSIFIED` ou `PARSED_INCOMPLETE`; nunca `READY` e nunca publica no Qdrant.

O caminho legacy fica disponível apenas com a flag desligada e é recusado quando
`AI_KNOWLEDGE_PLANE=1`. Não é declarado protegido.

## 2. Arquitetura e contratos

### 2.1 Admissão e quarentena (`agent/ingestion.py`)

- `IngestionLimits`: bytes, páginas, blocos, chunks, tokens, chars e timeout de parse.
- `admit_to_quarantine()`: path lexical dentro do root canónico do binding; rejeita `..`,
  symlink em qualquer componente, ficheiro especial, extensão não suportada, magic mismatch,
  ZIP com path inseguro/encriptado/rácio excessivo, NUL/control chars e ficheiro alterado
  durante a leitura.
- `Admission.cleanup()` e `cleanup_stale_quarantine()`: limpeza de temporários `.admit-*.tmp`
  sem seguir symlinks; nunca remove cópias finais.
- `detect_mime()`: valida PDF (`%PDF-`), OOXML por estrutura ZIP (`word/document.xml`,
  `xl/workbook.xml`, `ppt/presentation.xml`), HTML e texto UTF-8.
- `scan_text()`: `looks_secret` + heurísticas de prompt injection sobre texto e metadata;
  devolve apenas razões estáticas, nunca o conteúdo.
- `validate_transition()`: máquina de estados explícita:
  `ADMITTED -> QUARANTINED -> PARSING -> PARSED/PARSED_INCOMPLETE -> CLASSIFIED`;
  `FAILED`/`REJECTED`/`INVALIDATED` explícitos; `CLASSIFIED -> READY` é inválido.

### 2.2 Ingestão segura (`agent/documents.py`)

- `DocumentStore` aceita `config`, `authorized_roots`, `task_id`, `limits`, `quarantine_dir`.
- `ingest_bound()`: binding verificado, lock por `(project_id, path)`, admissão/quarentena,
  provenance, parser, classificação e chunks candidatos.
- Idempotência por `(document_id, content_hash)`. Conteúdo igual reutiliza a versão imutável.
- `FAILED` transitório é retryable; `force=True` permite retry explícito. O retry atualiza
  apenas o estado de ciclo de vida e o `extracted_hash` real, com MAC/audit; `content_hash`,
  `version_id` e extractor não mudam.
- `recover_secure()`: converte `QUARANTINED/PARSING/INDEXING` interrompidos em `FAILED` e
  limpa temporários antigos; não promove nada a `READY`.
- `_set_state()` passou a usar temp único e lock por projeto; o manifesto legacy é apenas
  read model, nunca autoridade.
- `ingest(project_id=...)` legacy é recusado com a flag ligada.

### 2.3 Proveniência (`agent/knowledge_store.py`)

Novos métodos sobre o schema 5A, sem duplicação de tabelas:

- `get_document`, `get_version`, `get_version_by_hash`, `versions_for_document`,
  `chunks_for_version`, `documents_in_states`;
- `update_document_state` e `update_version_state`, com validação de transição, MAC
  recalculado e evento no AuditLog append-only;
- `register_document(..., verified_identity=(dev, ino))`: no caminho seguro registra o path
  lexical já verificado sem novo `resolve()`, fechando a janela de substituição de path;
- `document_id` deriva de `project_id + canonical_path` (não do source de conteúdo), para que
  nova versão do mesmo documento mantenha o mesmo `document_id`;
- linhas de `document_versions` mantêm conteúdo, hashes e extractor; só o estado de ciclo de
  vida/`extracted_hash` de retry é atualizado, sempre com MAC e audit.

### 2.4 CLI

`ai documents ingest --binding FILE` usa o caminho seguro quando
`AI_KNOWLEDGE_PLANE=1`; sem binding falha com exit 2. Com a flag desligada, `--binding` é
recusado e mantém-se o fluxo legacy. O tamanho do ficheiro de binding é verificado antes da
leitura.

## 3. Ficheiros alterados

- `agent/ingestion.py` (novo)
- `agent/documents.py`
- `agent/documents_cli.py`
- `agent/knowledge_store.py`
- `tests/test_knowledge_plane_5b.py` (novo)
- `docs/superpowers/plans/2026-11-06-phase5b-secure-ingestion.md` (novo)

Não foram alterados `agent/knowledge.py`, `agent/qstore.py`, retrieval, PolicyEngine,
AuthorizationScope, MissionSpec, RuntimeExecutor ou semântica de sandbox.

## 4. Git

- Base confirmada: `ba17ce5a9b42d511ab3b9c38f92200f74d255ed1`
- Branch: `evolution/luna-2.0-phase5b-secure-ingestion`
- Commits:
  - `85473ec` feat(luna2): add secure local ingestion admission and provenance
  - `194ebb8` fix(luna2): harden 5B concurrency, retry and provenance identity
  - `f90cde7` fix(luna2): preserve real extracted hash on parser retry
  - `6318bfb` test(luna2): isolate secure CLI test from AI_DOCUMENTS env
  - `368b9bb` docs(luna2): record phase 5b secure ingestion evidence
  - `ae642e9` fix(luna2): close low audit findings in 5B ingestion
- **HEAD de código validado:** `ae642e929355c4f48049d62949df8714488f3334`
- O commit de evidência seguinte contém apenas este documento; o HEAD final é o commit
  que o contém.
- Worktree limpo; sem remotes, push, merge, rebase ou cherry-pick.
- `main` e `evolution/luna-2.0-phaseA-hardening` inalterados.

## 5. Testes

### 5.1 Finais dirigidos

```bash
/home/elromeu/ai/.venv/bin/python -m pytest \
  tests/test_knowledge_plane_5b.py tests/test_knowledge_plane_5a.py \
  tests/test_documents.py tests/test_documents_cli_prefix.py \
  tests/test_knowledge.py tests/test_memory.py tests/test_memory_governance.py \
  tests/test_context_compiler.py tests/test_epistemic.py \
  tests/test_epistemic_security.py tests/test_rag_e2e_degradation.py -q
```

Resultado: **229 passed, 25 skipped, exit 0**, 4.09 s.
Log: `/tmp/opencode/phase5b-targeted-final2.txt`
SHA-256: `5ffe7964a07fe02d03e8cbbf01ffd65826210420222eb24b3899bdcd7ed16904`

Grupo de política/autorização/runtime/sandbox/MCP/write-back/budget executado numa
passagem anterior: **500 passed, 5 failed, 31 subtests passed, exit 1**, 62.39 s. As 5 falhas
são as ambientais conhecidas (1 `test_p0b1_mcp_network`, 4 `test_p1ab_sandbox`). A suite
integral seguinte inclui os mesmos testes com o mesmo resultado.

### 5.2 Suite integral

```bash
/home/elromeu/ai/.venv/bin/python -m pytest -q
```

Resultado: **8590 passed, 12 failed, 73 skipped, 3473 subtests, exit 1**, 947.19 s.
Log: `/tmp/opencode/phase5b-full-3.txt`
SHA-256: `7d68110805cc78c23d4b01c84520bad5c53c8c021280f628e51e200a4315300d`

Comparação com a baseline 5A (`ba17ce5`): 8556 passed / 12 failed / 73 skipped. As 12
falhas são exatamente o conjunto ambiental conhecido:
4 `test_m19_exit_code`, 4 `test_p1ab_sandbox`, 1 `test_p0b1_mcp_network`,
2 `test_p1c_job_egress_e2e`, 1 `test_redteam_catalog`. Não há novas falhas materiais.
**A suite não está verde.**

### 5.3 Cobertura 5B

34 testes em `tests/test_knowledge_plane_5b.py`, incluindo:

- binding válido, ausente, adulterado, task/scope/root divergentes, cross-project, root
  substituído;
- symlink direto/indireto, traversal, FIFO, tamanho, magic mismatch, NUL/control chars;
- quarentena 0700/0600, cópia imune à substituição do original, cleanup sem seguir symlink;
- conteúdo vazio, partial extraction, timeout, prompt injection, segredo, metadata hostil;
- dedup, nova versão com retenção da antiga, retry de `FAILED` com hash real, recuperação de
  estado interrompido, concorrência same-document e cross-document;
- nenhum `READY` no caminho seguro, nenhuma chamada ao writer Qdrant, manifesto apenas
  read model, MAC/AuditLog.

## 6. Segurança

Security Review independente inicial: **APPROVED WITH FINDINGS** (0 CRITICAL/HIGH, 3 MEDIUM,
3 LOW). Correções aplicadas e re-review: **APPROVED** para o finding final F1.
Auditoria independente final do HEAD de código anterior (`368b9bb`): **APPROVED WITH
FINDINGS** (0 CRITICAL/HIGH/MEDIUM; 3 LOW).

Findings fechados:

- M1: `FileExistsError` na criação concorrente do subdiretório de quarentena.
- M2: colisão no `.tmp` do manifesto / perda de entradas; temp único + lock por projeto.
- M3: `FAILED` permanente e `force` ignorado; retry explícito e atualização de estado auditada.
- L1: cleanup apagava cópias finais; limitado a `.admit-*.tmp`.
- L2: binding gigante era lido antes do limite; `stat` antes de ler.
- L3: `register_document` re-resolvia o path; `verified_identity=(dev, ino)`.
- F1: retry deixava `extracted_hash` vazio; atualização opcional do hash real com MAC/audit.
- LOW final 2: binding CLI lia FIFO/symlink antes de validar; leitura com `O_NOFOLLOW`,
  `fstat` regular e limite antes de ler.
- LOW final 3: auto-referência de HEAD na evidência; corrigida para distinguir o HEAD de
  código validado do commit que contém este documento.
- Informativo: `recover_secure` cobre agora também `ADMITTED`; retry de `CLASSIFIED` pode
  refrescar o `extracted_hash`; `ContentRejected` morto removido.

Riscos residuais:

- `scan_text` é heurístico; prompt injection/segredo parafraseado pode escapar. Nenhum
  conteúdo é executado; a defesa primária continua fora do parser.
- Docling real (PDF/DOCX/XLSX) não foi executado; interação sandbox↔quarentena por validar.
- A chave HMAC e a SQLite vivem no state root; mesmo uid/admin pode ler a chave. MAC protege
  em repouso, não um processo comprometido (limitação 5A).
- Âncora do AuditLog é fail-closed, mas uma corrida cross-instância de escrita da cabeça é
  teoricamente possível; não reproduzida em stress (LOW pré-existente).
- `_secure_failure` continua a engolir uma falha de persistência do estado terminal; o
  resultado é fail-closed (nunca `READY`) e `recover_secure` corrige depois, mas a falha não
  é registada (LOW residual aceite).
- `list`, `search`, `inspect`, `remove` e `reindex` legacy continuam a aceitar `project_id`
  controlado pelo caller; **não são declarados protegidos** e não foram alterados.

## 7. Formatos e gates

| Formato / gate | Estado |
|---|---|
| Texto `.txt/.md/.rst/.csv` | **VERIFIED** no caminho real, sem Qdrant |
| `.pdf/.docx/.pptx/.xlsx/.html` | **PARTIALLY VERIFIED**: sniffing/limites unitários; Docling real não executado |
| Qdrant / publicação / embeddings | **BLOCKED**: indisponível; nenhuma publicação nesta fase |
| E2E ingestão→retrieval | **BLOCKED** |
| Retry/crash local SQLite | **VERIFIED** para estados e cleanup; sem crash de processo real |

## 8. Limitações e próxima ação

- Não ativar `AI_KNOWLEDGE_PLANE` globalmente.
- Não publicar no Qdrant nesta subfase.
- Antes de 5B.5–5B.7: validar Qdrant/UM790, endpoint de embedding, Docling real e a interação
  sandbox↔quarentena; depois implementar publicação atómica, verificação pós-índice,
  compensação e crash/restart real.
- O gate final é a auditoria independente read-only do commit que contém este documento.
  O HEAD de código validado por testes é `ae642e929355c4f48049d62949df8714488f3334`; o
  commit de evidência seguinte não altera código, apenas este documento.
