# LUNA 2.0 — Knowledge Plane: modelo de dados, confiança e contratos

**Estado:** proposta para a Fase 5. Não é um contrato de produção até implementação
e aprovação. Nomes e tipos são deliberadamente explícitos para permitir revisão.

## 1. Princípios do modelo

- Metadados transaccionais em SQLite; vetores no Qdrant; objectos no filesystem
  protegido do state root.
- IDs estáveis e opacos; conteúdo endereçado por hash; versões nunca sobrescritas.
- Toda a entidade tem `scope`, `owner`, `created_at`, `updated_at` e linhagem.
- Eliminação lógica primeiro; eliminação física é um job auditável.
- Nenhuma entidade de conhecimento concede autorização.
- `trust_class` é independente de `retrieval_score`.

## 2. Entidades

### ProjectIdentity / ProjectBinding

O `project_id` não é auto-afirmado. O Control Plane emite um binding verificável
entre identidade, path canónico, owner/tenant e scope; o KnowledgeFacade só
aceita leituras/escritas com binding válido.

| Campo | Tipo | Notas |
|---|---|---|
| `project_id` | TEXT PK | estável; não reutilizado |
| `canonical_root` | TEXT | path canónico do workspace (realpath) |
| `tenant_id` | TEXT NULL | NULL nesta fase (single-tenant) |
| `owner` | TEXT | operador/utilizador |
| `allowed_scopes` | TEXT | GLOBAL/PROJECT/PRIVATE permitidos |
| `issued_at`, `expires_at` | REAL | validade do binding |
| `mac` | TEXT | HMAC com chave do state root |
| `status` | TEXT | ACTIVE/REVOKED/EXPIRED |

`.ai-project`/`--project` podem sugerir um nome, mas nunca são autoridade: o
binding é que decide. Um id sem binding correspondente é `DENIED`.

### Source

Representa a origem lógica (ficheiro, URL, afirmação do utilizador, resultado de
execução, observação de mundo).

| Campo | Tipo | Notas |
|---|---|---|
| `source_id` | TEXT PK | UUIDv5/estável; nunca reutilizado |
| `kind` | TEXT | FILE, URL, USER_STATEMENT, TOOL_RESULT, WORLD_OBSERVATION, MODEL_OUTPUT, IMPORT |
| `canonical_uri` | TEXT | path canónico/hash/URL normalizado; sem segredos |
| `display_name` | TEXT | nome para UI; nunca usado para confiança |
| `owner` | TEXT | utilizador/projecto; obrigatório |
| `scope` | TEXT | GLOBAL/PROJECT/PRIVATE/TENANT |
| `sensitivity` | TEXT | PUBLIC/INTERNAL/CONFIDENTIAL/SECRET |
| `source_quality` | TEXT | OFFICIAL, PRIMARY, SECONDARY, UNKNOWN |
| `acquired_at` | REAL | timestamp de aquisição |
| `acquired_by` | TEXT | task/tool/operador |
| `content_hash` | TEXT | SHA-256 do conteúdo original |
| `metadata_json` | TEXT | metadados não confiáveis, sem injecção em SQL |
| `mac`, `prev_hash` | TEXT | integridade/encadeamento de proveniência |
| `created_at`, `updated_at` | REAL | imutáveis excepto updated |

Constraints: `(canonical_uri, content_hash, owner)` único para idempotência;
`scope`/`owner` imutáveis após primeira indexação (mudança = nova Source).

### Document / DocumentVersion

`Document` é a identidade lógica (path lógico); `DocumentVersion` é uma captura
imutável. O **enum canónico de ingestão** é:
`ADMITTED → QUARANTINED → PARSING → PARSED | PARSED_INCOMPLETE → CLASSIFIED →
INDEXING → VERIFIED → READY`, com `FAILED`, `REJECTED`, `INVALIDATED`.
`QUARANTINED`, `PARSED_INCOMPLETE`, `INDEXING` e `VERIFIED` nunca são
recuperáveis; só `READY` publicado e verificado é servido.

| Document | Tipo | Notas |
|---|---|---|
| `document_id` | TEXT PK | derivado de owner+canonical_uri |
| `source_id` | TEXT FK | |
| `project_id` | TEXT | |
| `scope` | TEXT | |
| `current_version_id` | TEXT FK | nullable até READY |
| `state` | TEXT | enum canónico acima; só `READY` é recuperável |
| `created_at`, `updated_at` | REAL | |

| DocumentVersion | Tipo | Notas |
|---|---|---|
| `version_id` | TEXT PK | UUID; nunca reciclado |
| `document_id` | TEXT FK | |
| `version` | TEXT | hash curto + sequência |
| `content_hash` | TEXT | SHA-256 bytes originais |
| `extracted_hash` | TEXT | SHA-256 do texto normalizado |
| `extractor`/`extractor_version` | TEXT | docling versão/commit |
| `mime_type`, `bytes`, `pages` | | limites |
| `state` | TEXT | ADMITTED/QUARANTINED/PARSING/PARSED/PARSED_INCOMPLETE/CLASSIFIED/INDEXING/VERIFIED/READY/FAILED/REJECTED/SUPERSEDED |
| `valid_from`, `valid_until` | REAL NULL | validade da afirmação, não do ficheiro |
| `last_verified_at` | REAL NULL | quando foi revalidado |
| `created_at` | REAL | |
| `manifest_json` | TEXT | blocos/estrutura; sem conteúdo sensível bruto |
| `mac` | TEXT | HMAC do registo (metadados críticos) |
| `prev_hash` | TEXT | hash-chain do registo anterior |
| `error` | TEXT | motivo de rejeição/falha |

Constraints: `(document_id, content_hash)` único; no máximo uma versão `READY`
activa; versões antigas `SUPERSEDED` e não recuperáveis por omissão.

### Chunk

| Campo | Tipo | Notas |
|---|---|---|
| `chunk_id` | TEXT PK | UUID determinístico `(version_id, ordinal, text_hash)` |
| `version_id` | TEXT FK | |
| `ordinal` | INTEGER | |
| `text_hash` | TEXT | SHA-256; conteúdo no object store |
| `page`, `section` | | proveniência |
| `char_start`, `char_end`, `tokens_est` | | limites |
| `chunker_version` | TEXT | invalidação quando muda |
| `state` | TEXT | ACTIVE/INVALIDATED |
| `created_at` | REAL | |

### Embedding

| Campo | Tipo | Notas |
|---|---|---|
| `embedding_id` | TEXT PK | |
| `chunk_id` | TEXT FK | |
| `model_id`, `model_digest` | TEXT | bge-m3 + digest; versão-bound |
| `dim` | INTEGER | 1024 |
| `index_generation` | TEXT | geração do índice |
| `qdrant_collection`, `point_id` | TEXT | |
| `state` | TEXT | ACTIVE/STALE/INVALIDATED |
| `created_at` | REAL | |

Mudança de `model_digest`/dim/prefixo invalida toda a geração; não se misturam
vetores de modelos diferentes numa query.

### Claim e Evidence

`Claim` é uma afirmação avaliável; `Evidence` é a proveniência que a suporta ou
contradiz.

| Claim | Tipo | Notas |
|---|---|---|
| `claim_id` | TEXT PK | |
| `subject`, `value` | TEXT | |
| `scope`, `owner` | TEXT | |
| `status` | TEXT | FACT/EVIDENCE_SUPPORTED/INFERENCE/ASSUMPTION/UNCERTAIN/UNKNOWN/CONFLICTING |
| `trust_class` | TEXT | ver §5 |
| `valid_from`, `valid_until`, `last_verified_at` | REAL NULL | |
| `created_at`, `updated_at` | REAL | |
| `mac`, `prev_hash` | TEXT | integridade/encadeamento de proveniência |
| `supersedes`, `superseded_by` | TEXT NULL | |
| `derived_from_json` | TEXT | IDs de claims/evidência; nunca um LLM como autoridade |

| Evidence | Tipo | Notas |
|---|---|---|
| `evidence_id` | TEXT PK | |
| `claim_id` | TEXT FK NULL | ou ligada a Source |
| `source_id` | TEXT FK | |
| `type` | TEXT | USER_STATEMENT/WORLD_OBSERVATION/TOOL_RESULT/DOCUMENT/WEB_SOURCE/MODEL_INFERENCE |
| `source_quality` | TEXT | |
| `excerpt_hash` | TEXT | hash; não guardar excerpt sensível sem política |
| `observed_at` | REAL | |
| `independence_group` | TEXT | fontes derivadas da mesma origem partilham grupo |
| `result` | TEXT | SUPPORTS/CONTRADICTS/NEUTRAL |
| `validation_id` | TEXT NULL | |

Regra: `MODEL_INFERENCE` nunca sobe acima de `MODEL_INFERENCE`/`HYPOTHESIS` sem
evidência não-modelo; repetição do mesmo modelo não é corroboração independente.

### MemoryRecord

Pode reutilizar `ai_memory`/`MemoryItem`, mas com campos explícitos:

`memory_id`, `category` (FACT/DECISION/PREFERENCE/CONSTRAINT/PROJECT_STATE/TODO/
REFERENCE/EPISODIC/LESSON/OUTCOME), `content_hash`, `content_ref`, `scope`,
`owner`, `confidence` (CONFIRMED/USER_STATED/INFERRED/MODEL_INFERRED),
`status` (ACTIVE/SUPERSEDED/INVALIDATED/EXPIRED), `valid_from`,
`valid_until`, `last_verified_at`, `supersedes`, `source_evidence_json`,
`created_at`, `updated_at`, `retention_class`, `mac`, `prev_hash`.

### Categorias de memória e política

| Categoria | Finalidade | Owner/scope | Escrita | Leitura | Retenção/expiração | Invalidação/eliminação | Auditoria/isolamento |
|---|---|---|---|---|---|---|---|
| **TASK/SESSION** | estado efémero da execução | task; PRIVATE | runtime, não LLM directamente | só a mesma task | vida da task; expira no fim | abort/cleanup; física no fim | evento por task; zero leitura cruzada |
| **OPERACIONAL** | passos, plano, observações | task/project; PROJECT/PRIVATE | runtime determinístico | mesma task/project | curta; TTL explícito | mudança de estado; purge no fim | proveniência de passo; sem cross-task |
| **PERSISTENTE** | factos/decisões/constraints | projecto/utilizador; PROJECT/GLOBAL | MemoryGovernor + aprovação explícita | scope autorizado | por tipo; TTL quando aplicável | `supersede`/`invalidate`/`forget` com tombstone | histórico e evento; isolamento por project |
| **PREFERÊNCIAS** | preferências do utilizador | utilizador; PRIVATE/PROJECT | declaração explícita | mesmo utilizador/projecto | longa, revisão periódica | substituição explícita; `forget` | evento de alteração; nunca GLOBAL por omissão |
| **DOCUMENT-DERIVED** | conhecimento extraído de documentos | documento/projecto; PROJECT/GLOBAL | pipeline de ingestão, nunca LLM | scope do documento | versão documental + validade | nova versão/invalidação/remove | linhagem documento→versão→chunk |
| **EXECUÇÃO/OBSERVABILIDADE** | desfechos/lições agregáveis | projecto; PROJECT | pós-task, claims/evidência; nunca INFERENCE como facto | agregação estatística | TTL (ex. 180 dias) | expiração/purge; preservar agregados sem PII | evento de outcome; sem conteúdo sensível |

Regras transversais: “DO NOT STORE BY DEFAULT”; LLM nunca escreve directamente;
inferência não sobe a facto por repetição; conflito entre categorias não é
resolvido por semelhança; eliminação lógica precede física; cada leitura
filtra por owner/scope/tenant e estado.

### ProvenanceEdge

`edge_id`, `from_kind`, `from_id`, `to_kind`, `to_id`, `relation`
(DERIVED_FROM/EXTRACTED_FROM/SUPERSEDES/SUPPORTS/CONTRADICTS/INDEXED_AS),
`method`, `created_at`, `metadata_json`.

### AuditLog

Tabela append-only (SQLite) com `audit_id`, `at`, `actor`, `action`,
`entity_kind`, `entity_id`, `before_hash`, `after_hash`, `mac`, `prev_hash`.
Nenhum update/delete; leitura para auditoria. O object store/DB pode ser
copiado, mas a cadeia de MACs detecta reescritas (insider sem a chave não a
reconstrói).

### ValidationRecord

`validation_id`, `entity_kind`, `entity_id`, `validator` (determinístico/serviço),
`validator_version`, `method`, `result` (PASS/FAIL/INCONCLUSIVE), `evidence_hash`,
`validated_at`, `details_json`.

### RetrievalRun / ContextFragment

`RetrievalRun`: `run_id`, `task_id`, `query_hash` (não query em claro por
omissão), `scope`, `filters_json`, `candidates`, `selected`, `rejected`,
`contradictions`, `latency_ms`, `outcome` (OK/NONE/DENIED/UNAVAILABLE/ERROR).

`ContextFragment`: `fragment_id`, `run_id`, `entity_kind`, `entity_id`,
`citation_label`, `text_hash`, `validity`, `trust_class`, `inserted`/`dropped`,
`drop_reason`.

### Retention / Invalidation

`RetentionPolicy(entity_kind, category, max_age, retain_history, legal_hold)`.
`Invalidation`: `invalidation_id`, `entity_kind`, `entity_id`, `reason`
(SUPERSEDED/EXPIRED/CONTRADICTED/DELETED/SECURITY/INDEX_STALE), `at`, `by`,
`replacement_id`, `tombstone` (bool), `physical_deleted_at`.

## 3. Estados

```
Ingestão canónica:
  DISCOVERED -> ADMITTED -> QUARANTINED -> PARSING
  -> PARSED | PARSED_INCOMPLETE -> CLASSIFIED -> INDEXING
  -> VERIFIED -> READY
  (FAILED/REJECTED/INVALIDATED em qualquer ponto; recuperação -> INDEXING)
Versão:   ACTIVE -> SUPERSEDED | INVALIDATED | EXPIRED
Memória:  ACTIVE -> SUPERSEDED | INVALIDATED | EXPIRED
Claim:    UNKNOWN/INFERENCE/... -> EVIDENCE_SUPPORTED/FACT
          divergência -> CONTRADICTED
Índice:   BUILDING -> VERIFIED | STALE | FAILED
```

`QUARANTINED`, `PARSED_INCOMPLETE`, `INDEXING` e `VERIFIED` nunca são
recuperáveis; `READY` exige verificação pós-índice.

Nenhum estado intermédio é apresentado como `READY`/`FACT`.

## 4. Contratos tipados (proposta)

```text
ingest(IngestRequest) -> IngestResult
  request: source_uri, project_id, owner, scope, sensitivity, declared_mime,
           max_bytes, max_pages, idempotency_key, requested_by
  result: document_id, version_id, state, content_hash, chunks_indexed,
          warnings, rejection_reason, provenance_ids

retrieve(RetrievalRequest) -> RetrievalResult
  request: query, task_id, project_id, owner, allowed_scopes, required_trust,
           valid_at, top_k, rerank_k, max_context_tokens, include_historical
  result: outcome(OK|NONE|DENIED|UNAVAILABLE|ERROR), fragments[], citations[],
          rejected[], contradictions[], index_generation, latency_ms

assemble(AssembleRequest) -> KnowledgeBundle
  fragments com citation_id, source_id, document_version, chunk_id, trust,
  validity, text_hash, fence_nonce; dropped[] com motivo

validate(ValidationRequest) -> ValidationRecord
invalidate(InvalidateRequest) -> Invalidation
forget(ForgetRequest) -> DeletionReceipt (tombstone + physical deletion job)
```

Todos os contratos são `dataclass`/typed; erros explícitos; nunca devolvem
`None` ambíguo para “não sei” vs “não há”.

## 5. Matriz de confiança e classificação

Dimensões independentes:

- **Relevância** (`relevance_score`, `rerank_score`): só ordena.
- **Trust class**: qualidade epistémica.

| Trust class | Significado | Pode subir? | Uso no contexto |
|---|---|---|---|
| `VERIFIED_FACT` | validação determinística independente | só novo ValidationRecord PASS | pode ser afirmado como facto, com citação |
| `CORROBORATED` | ≥2 fontes independentes concordam | nova evidência independente | afirmação suportada, com ressalva |
| `USER_ASSERTED` | declaração do utilizador | validação externa | tratar como intenção/contexto, não facto universal |
| `EXTERNAL_DECLARED` | fonte externa não verificada | validação/corroboração | apresentar como “a fonte diz” |
| `MODEL_INFERENCE` | inferência de LLM | nunca por repetição do modelo | hipótese, nunca facto |
| `HYPOTHESIS` | proposta/abdução | evidência | hipótese explícita |
| `UNKNOWN` | sem proveniência suficiente | validação | excluir de afirmações; pode ser listado como desconhecido |
| `CONTRADICTED` | evidência contraditória | resolução explícita | mostrar ambas as versões |

Regras:
- `retrieval_score` nunca altera `trust_class`.
- `source_quality` é um sinal, não uma classe final.
- Duas cópias do mesmo documento não são duas fontes independentes.
- Um LLM não pode declarar `VERIFIED_FACT`; só `ValidationRecord` determinístico
  ou evidência independente pode.
- Conflito sem evidência suficiente: preservar ambos como **`CONTRADICTED`** e
  apresentar no contexto; não escolher por score/recência sem regra explícita.
- `CONFLICTING` (estado epistémico existente) mapeia para `CONTRADICTED` na
  fronteira de conhecimento; `CONFLICTED` não é um termo canónico.
- Promoção automática de memória: antes de `SUPERSEDE`, comparar `confidence`
  e evidência (ordem CONFIRMED > USER_STATED > INFERRED > MODEL_INFERRED);
  candidato mais fraco não substitui mais forte; empate fica `CONTRADICTED` e
  exige resolução explícita.

## 6. Validade temporal

Separar:
- `created_at` — quando o registo foi criado.
- `observed_at` — quando o conteúdo foi observado/obtido.
- `valid_from`/`valid_until` — período em que a afirmação é válida (pode ser
  desconhecido).
- `last_verified_at` — última validação.
- `indexed_at`/`index_generation` — quando o índice foi construído.

Regras:
- `valid_until` desconhecido ≠ infinito; apresentar `UNKNOWN`.
- Informação histórica não é apagada só por idade; é marcada `HISTORICAL` e
  excluída por omissão de respostas actuais, disponível com `include_historical`.
- Nova versão do documento invalida chunks/embeddings antigos para retrieval
  normal; mantém-nos para auditoria.
- Mudança de modelo de embedding/chunker invalida a geração; índice antigo fica
  `STALE`, nunca misturado com o novo.
- `last_verified_at` expirado -> `AGING`/`STALE` conforme política, não
  silenciosamente actual.

## 7. Invariantes de integridade

- `content_hash` verificado antes de publicar `READY`.
- `chunks_indexed` = contagem verificada no Qdrant para a versão activa.
- Nenhum chunk órfão/ghost recuperável; versão activa única.
- `scope`/`owner` nunca mudam por update; nova identidade se necessário.
- `forget` produz tombstone imutável e recibo; eliminação física é separada.
- IDs nunca reciclados; re-submissão do mesmo conteúdo é idempotente.
- Transacções SQLite com `foreign_keys=ON`, WAL; indexação Qdrant é
  compensating action, não parte da transacção SQL.

## 8. Idempotência, concorrência, atomicidade e recuperação

- **Idempotência:** chave `(source_uri, content_hash, owner)`; repetir a mesma
  ingestão devolve o `document_id`/`version_id` existente sem duplicar chunks.
- **Concorrência:** lock lógico por `document_id` (SQLite `BEGIN IMMEDIATE` ou
  tabela `locks` com expiração); duas ingestões do mesmo documento serializam;
  ingestões de documentos distintos podem correr em paralelo limitado.
- **Atomicidade:** metadados numa transacção SQLite; objectos escritos antes do
  commit; Qdrant é actualizado depois do commit. O estado `INDEXING` é a
  intenção persistida; `VERIFIED` só após contagem/hash. Falha deixa
  `INDEXING`/`FAILED` recuperável, nunca `READY`.
- **Compensação:** se o Qdrant falhar após o commit, o job de recuperação
  reindexa a versão; se o object store falhar, a versão fica rejeitada e os
  metadados são marcados `FAILED`.
- **Crash/restart:** ao arrancar, varrer `INDEXING` antigos e reindexar ou
  invalidar; nunca servir essa versão enquanto não `VERIFIED`.
- **Eliminação:** tombstone transaccional + job de remoção física; se o job
  falhar, o estado `DELETION_PENDING` bloqueia retrieval e alerta.
- **Migração de índice:** nova `index_generation`; queries usam apenas a geração
  activa; a antiga fica `STALE` até purga.
- **Backup:** snapshot SQLite consistente + manifest do object store +
  snapshot Qdrant; restore verifica geração/tombstones antes de servir.
