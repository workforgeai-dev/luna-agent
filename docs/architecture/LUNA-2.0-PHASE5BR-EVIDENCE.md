# LUNA 2.0 — Phase 5B-R: reliability and security remediation

**Estado:** implementação concluída para C1/H1/H2/H4/M3/H5/M1/doctor;
5B.5, 5B.6, 5B.7 e 5C **não implementados**.
**Base:** `6bb0ff1d3bb04a21555146e99d7937e8655359a2`
**Branch:** `evolution/luna-2.0-phase5b-reliability-hardening`
**Worktree:** `/home/elromeu/ai-worktrees/luna-2.0-phase5b-reliability`

## 1. C1 — binding generation and restart

Correção:

- `ProjectBindingIssuer` persiste um contador monotónico por `project_id` em
  `authorization/knowledge.generations/`, protegido por `flock`.
- A chave HMAC também é criada sob `flock`, eliminando a corrida entre
  `_read_key` e a criação atómica.
- `KnowledgeStore.register_binding` rejeita gerações antigas, aceita o caminho
  de upgrade apenas se root/inode/owner/task/scopes/key_id forem idênticos e
  nunca faz merge de identidades diferentes.
- `KnowledgeStore._check_binding` compara a geração com `MAX(generation)` e
  falha fechado para bindings antigos.
- A MACE é recalculada pelo emissor; a verificação MAC e as validações de
  root/inode/owner/task/scopes/expiração não foram enfraquecidas.

Testes: incremento, instâncias diferentes, concorrência, replay de geração
antiga, MAC/root/task inválidos.

## 2. H1 — Docling through secure ingestion

Correção:

- O parser recebe uma cópia da quarentena num workspace de parsing dedicado,
  fora do state root, criado com 0700 e nome único.
- O workspace e o `temp_root` do Docling ficam sob uma raiz de workspace
  autorizada; o output é o único writable root e tem prefixo fixo
  `luna-docling-`.
- `DocumentStore.ingest_bound` aceita `lease_id` do Control Plane, cria o
  workspace de parsing, copia o input com `O_NOFOLLOW` e limpa workspace,
  temporários e quarentena no `finally`.
- `DoclingParser` passou a usar `cwd=workspace`, `workspace=workspace` e
  `temp_root` explícito. Não recebe acesso ao state root.
- `RuntimeExecutor._validate_mount_roots` foi ajustado para permitir o output
  Docling sob uma workspace root autorizada, em vez de exigir o TMPDIR global.
  Isto não amplia o acesso ao state root; o writable root continua a ser um
  único `luna-docling-*` com prefixo fixo.
- Sem lease, o caminho seguro falha fechado; não há shortcut privilegiado.

Testes reais com `ingest_bound` e Docling 2.124.0: PDF, DOCX, XLSX, PPTX e HTML
classificados; PDF com prompt injection/segredo rejeitado; PDF malformado
falhado; nenhum READY.

## 3. H2 — version-first recovery

Correção:

- `recover_secure` reconcilia primeiro as versões `PARSED`,
  `PARSED_INCOMPLETE` e `CLASSIFIED` para `FAILED`, depois o documento para
  `FAILED`, com MAC/AuditLog.
- O retry deixa de fazer skip apenas porque a versão existe: só faz skip se
  documento, versão e `current_version_id` estiverem consistentes.
- Um retry após `FAILED` reutiliza a versão (sem duplicar conteúdo), repara o
  documento e termina em `CLASSIFIED`.
- Nenhuma recuperação transita para `READY`.

Teste de processo real (SIGKILL): documento `PARSING`, versão `CLASSIFIED`,
recovery marca ambos `FAILED`, retry termina `CLASSIFIED`; AuditLog válido.

## 4. H4/M3 — quarantine ownership

Correção:

- Cada admissão tem nome final único (`{digest}-{token}{ext}`), lock
  `.{token}.lock` e metadata `.{token}.json`.
- O lock `flock` identifica admissões ativas; o metadata regista o ficheiro
  final exato.
- `Admission.cleanup` liberta o lock e remove somente os seus três ficheiros.
- `cleanup_orphan_admissions` tenta adquirir o lock; se estiver livre, remove
  o final, metadata e lock; se estiver ativo, preserva. Metadata corrompida é
  fail-closed (não apaga).
- `recover_secure` chama o cleanup de admissões órfãs após reconciliar estados.

Testes: SIGKILL real, identidade concorrente, cleanup ativo, cleanup repetido,
metadata corrompida, quarentena final órfã.

## 5. H5 — false READY in legacy path

Correção:

- O caminho legacy deixou de escrever `READY` após um `upsert` sem prova.
- `_verify_legacy_published` exige count exato, conjunto de IDs e payload
  crítico (`document_id`, `project_id`, `version`, `hash`) antes de READY.
- Uma indisponibilidade ou divergência marca `FAILED` e elimina chunks
  parciais, sem READY.
- 5B.5 continua por implementar; esta é uma verificação mínima de contenção,
  não o protocolo completo de publicação.

Teste real com Qdrant temporário e vetores sintéticos: count/IDs/payload
verificados; uma falha de count resulta em `FAILED`.

## 6. M1 — Qdrant count fail-closed

`QdrantWriter.count` deixou de devolver 0 em `KnowledgeUnavailable`. Uma
resposta inválida também é erro. `skills`/`memory` que usem `count` deixam de
interpretar indisponibilidade como coleção vazia. Testes: endpoint indisponível
e empty collection real.

## 7. Doctor exit codes

- `doctor.main` calcula o veredicto antes do JSON.
- `--json` devolve o mesmo exit code que o modo humano: 1 com `FAIL`, 0 com
  `OK`/`WARN`.
- O output JSON continua válido em caso de falha.
- Testes: FAIL LLM, WARN opcional, JSON/humanos consistentes.

## 8. Qdrant schema contract

Decisão confirmada: `ai_documents` será **dense-only**, com um único vector
sem nome, 1024 dimensões, Cosine, e payload indexes `project_id`, `scope`,
`document_id`, `version_id`, `state`, `content_hash`, `chunk_id`. Não se
reutiliza `kb_hybrid` (dense nomeado + sparse IDF) nem se cria/altera uma
coleção persistente nesta fase. `QdrantWriter`/`QdrantKnowledge` mantêm o
contrato single-vector; a publicação versionada fica para 5B.5.

## 9. Ficheiros alterados

- `agent/project_binding.py`
- `agent/knowledge_store.py`
- `agent/ingestion.py`
- `agent/documents.py`
- `agent/runtime_exec.py`
- `agent/qstore.py`
- `agent/doctor.py`
- `tests/test_knowledge_plane_5b_reliability.py` (novo)
- `tests/test_freeze_a4_rag_ghosts.py` (fake writer compatível com count)
- `tests/fixtures/canary.pptx` (fixture sintético)
- `.gitignore`

## 10. Testes

- `tests/test_knowledge_plane_5b_reliability.py`: **20 passed**.
- Grupo dirigido: ver log `/tmp/opencode/phase5br-targeted-1.txt`:
  **263 passed, 24 skipped**, exit 0.
- Suite integral: **8610 passed, 12 failed, 73 skipped, 3473 subtests**,
  1134.89 s, exit 1. As 12 falhas são exatamente as ambientais conhecidas
  (4 `test_m19_exit_code`, 4 `test_p1ab_sandbox`, 1 `test_p0b1_mcp_network`,
  2 `test_p1c_job_egress_e2e`, 1 `test_redteam_catalog`). Baseline anterior:
  8590 passed/12 failed/73 skipped; +20 testes verdes, sem falha nova.
- Logs de crash:
  - `/tmp/opencode/luna5br-crash.txt`
  - `/tmp/opencode/luna5br-crash-version.txt`

## 11. Limitações / BLOCKED

- 5B.5 publication, 5B.6 publication recovery, 5B.7 E2E, 5C e UI não
  implementados.
- Docling timeout/cancelamento real e exaustão de recursos não foram testados
  nesta fase; o caminho usa RuntimeExecutor e timeout, mas o teste real ficou
  limitado a sucesso, malformado e injection.
- O `ai_documents` persistente não foi criado e nenhuma publicação real foi
  feita.
- A suite não está verde (12 falhas ambientais); não foi alterada para verde.
- O embedding de produção continua dependente de Ollama/GPU; não foi iniciado.
- A mudança de contrato do RuntimeExecutor (output Docling sob workspace root)
  deve ser incluída na revisão de segurança do HEAD exato.

## 12. Próxima ação

Revisão independente read-only do HEAD final; se aprovada, preparar 5B.5 a
partir do design revisto. Não avançar para 5B.5 automaticamente sem essa
revisão.
