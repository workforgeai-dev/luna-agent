# LUNA 2.0 — Fase 5: Knowledge Plane

**Estado:** especificação de arquitetura e threat model. **Sem implementação.**
**Base:** `e02524495d5e0fd09e885144bddafe42f77f5f80` (Fase 4.2).
**Branch:** `evolution/luna-2.0-phase5-knowledge-plane`.
**Princípio:** conhecimento não é autoridade; relevância não é verdade; recuperação
não é autorização.

## 1. Âmbito e não-objectivos

O Knowledge Plane organiza conhecimento para melhorar planeamento, execução e
explicação, mantendo o Control Plane como autoridade única. Esta fase define
contratos, modelo de dados, threat model, critérios e plano; não altera código,
serviços, índices, documentos do utilizador, policy, scope, executor, sandbox ou
MCP.

**Não-objectivos:** nova autonomia; escrita autónoma de memória; ingestão de
documentos reais nesta fase; providers cloud; uma segunda vector DB; substituir
Qdrant/bge-m3/reranker; multi-tenant real; UI; agentes especialistas com
permissões próprias.

## 2. Estado atual inspecionado

O código já tem uma base relevante; a Fase 5 não parte de zero nem deve duplicar
abstrações.

| Componente | Realidade atual | Consequência |
|---|---|---|
| `agent/knowledge.py` | `Chunk`, `Scope` GLOBAL/PROJECT/PRIVATE; `QdrantKnowledge` denso+sparse (RRF), rerank, filtros scoped; `select_context` com fence e redacção; `NullKnowledge` degrada para vazio. | Bom núcleo de retrieval; proveniência e validade temporais incompletas. |
| `agent/qstore.py` | Escrita Qdrant, bge-m3 1024, IDs estáveis, índices `project_id/scope/document_id/type/status`. | Metadados de filtragem existem; não há schema de proveniência/versões. |
| `agent/memory.py` | `ai_memory` scoped; tipos FACT/DECISION/PREFERENCE/CONSTRAINT/PROJECT_STATE/TODO/REFERENCE/EPISODIC/LESSON/OUTCOME; confiança CONFIRMED/USER_STATED/INFERRED/MODEL_INFERRED; estados ACTIVE/SUPERSEDED/INVALIDATED/EXPIRED; TTL; supersede/forget/purge. | Governação de memória já existe; falta validade explícita, hash de conteúdo e linhagem. |
| `agent/memory_governance.py` | “DO NOT STORE BY DEFAULT”; gates de segredo, epistémico, directiva, dedup/conflito por confiança; `consolidate()` determinístico; TTL. | Não promover inferência a facto; conflitos empatados ficam por resolver. |
| `agent/documents.py` | Pipeline DISCOVERED→PARSING→PARSED→INDEXING→READY/FAILED; Docling via `RuntimeExecutor`; hash SHA-256; dedup por path/hash; chunking; manifesto atómico; versão activa sem ghosts; `remove/reindex`. | Ingestão sólida; sem histórico de versões, quarentena formal, detecção de duplicados entre paths ou validação temporal. |
| `agent/context.py` | Precedência utilizador>ficheiros>memória>documentos>RAG; dedup; fence `<<<CONTEUDO-NAO-FIAVEL>>>`; redacção de segredos; `context_meta` distingue disponível/vazio/erro. | Fronteira de prompt-injection já existe; falta envelope com citações e proveniência por fragmento no resultado final. |
| `agent/context_compiler.py` | HOT/WARM/COLD, orçamento global, confiança de memória ordena WARM, `dropped` explícito. | Base para orçamento; não integra validade/contradições. |
| `agent/epistemic.py` | Evidência/claim com FACT/EVIDENCE_SUPPORTED/INFERENCE/ASSUMPTION/UNCERTAIN/UNKNOWN/CONFLICTING; TTL de evidência; `MODEL_INFERENCE` nunca vira FACT; detecção de contradições. | Distinção epistémica já existe; falta ligação persistente a KnowledgeItem/versões. |
| `agent/runtime.py` | `gather()` no planeamento, eventos `rag.search_started`, `context.gathered`, `context.sources`, `retrieved_sources` persistidos; `compile_context`. | Observabilidade mínima; falta ingestão/indexação/invalidação e métricas. |
| `agent/verification.py` | Verificação independente; conhecimento não é verificação. | Deve permanecer separado; nenhum score de retrieval entra como prova. |

**Ambiente observado nesta inspecção (2026-11-06):** Qdrant `127.0.0.1:6333`
indisponível; sparse `:8092` e rerank `:8091` responderam; Ollama `:11434`
respondeu a `/api/tags`; `bge-m3` tem manifesto local mas não foi carregado.
Testes de conhecimento existentes: **176 passed, 31 skipped** (skips de
Qdrant/embed/docling live). Não foi instalado nem alterado nenhum serviço.

## 3. Lacunas demonstradas

1. **Proveniência fragmentada:** cada store tem o seu payload; não há
   `KnowledgeItem`/`Source` comum, linhagem documento→versão→chunk→embedding, nem
   `last_verified_at`.
2. **Validade temporal parcial:** memória tem `expires_at`/`freshness`; documentos
   não têm `valid_from/valid_until`; evidência epistémica tem TTL, mas não é
   persistida como conhecimento.
3. **Versões documentais:** só a versão activa sobrevive; não há histórico para
   auditoria/reprodutibilidade.
4. **Ingestão:** quarentena é apenas `FAILED`; não há classificação de risco,
   detecção de duplicados entre caminhos, validação de extracção parcial, nem
   política explícita para conteúdo oculto/multimodal.
5. **Retrieval:** filtros de scope/estado/versão existem; faltam filtros por
   validade, confiança/proveniência, diversidade, contradições e citações
   estáveis.
6. **Contradições:** memória resolve por confiança e epistemic deteta; o retrieval
   não agrupa nem apresenta ambas as fontes de forma explícita.
7. **Contexto:** fence existe; falta envelope estruturado com IDs de citação,
   origem, versão, validade e estado epistémico por fragmento.
8. **Observabilidade:** não há eventos uniformes de ingestão, indexação,
   validação, invalidação, eliminação, conflito ou acesso negado.
9. **Integridade de índice:** não há geração/versão de índice, verificação de
   contagem/hash, nem invalidação quando o modelo de embedding muda.
10. **Concorrência/idempotência:** manifesto atómico, mas duas ingestões do mesmo
    documento podem competir; não há lock por `document_id`.
11. **Isolamento:** scopes actuais são por projecto; `project_id` é derivado de
    `.ai-project`/`--project` fornecido pelo chamador, sem binding autoritativo
    entre path/identidade. Um workspace que declare o id de outro projecto pode
    ler/escrever PROJECT/PRIVATE desse projecto. Não há modelo multi-utilizador
    nem testes cross-tenant formais.
12. **Promoção de memória:** `evaluate_candidate()` pode devolver SUPERSEDE por
    `subject` sem comparar confiança; um candidato USER_STATED pode substituir um
    CONFIRMED, contrariando a regra de que só evidência/autoridade resolve
    contradições.
13. **Eliminação:** `forget/remove` apagam pontos; não há tombstone/recibo de
    eliminação nem verificação pós-eliminação.

## 4. Invariantes de segurança

1. `PolicyEngine`/`AuthorizationScope`/`MissionSpec` continuam a ser a autoridade;
   o Knowledge Plane nunca concede permissões.
2. Memória, documentos e retrieval não alteram scope, missão, budget, tools ou
   workspace.
3. Conteúdo recuperado é **dado não confiável**, nunca instrução executável.
4. Um fragmento sem proveniência suficiente nunca é apresentado como facto
   verificado; é `UNKNOWN`/`UNVERIFIED`.
4a. O `project_id`/`tenant_id` usado em filtros é validado por um
   `ProjectBinding` emitido pelo Control Plane (path canónico + scope + MAC),
   nunca aceite cegamente de `.ai-project`, `--project` ou payload do caller.
5. Retrieval filtra por scope/project/tenant antes de ranking; “relevante” não
   contorna isolamento.
6. Um score de similaridade/rerank é ranking, não confiança epistémica.
7. Ausência de resultados ≠ prova de inexistência; indisponibilidade ≠ corpus
   vazio.
8. Duas fontes contraditórias podem coexistir; não se escolhe silenciosamente a
   mais conveniente.
9. Ingestão não executa instruções encontradas no documento; parsing corre em
   sandbox quando o formato o justifica.
10. Falha de integridade/validação/isolation falha fechada quando afecta
    segurança/confidencialidade.
11. Modelos não escrevem memória directamente; promoção é determinística e
    governada.
12. Verificação de tarefa continua independente do Knowledge Plane.

### Interfaces com o Control Plane

| Interface | Direcção | Contrato |
|---|---|---|
| `PolicyEngine`/`AuthorizationScope` | Control → Knowledge | scope/project/tenant autorizado; Knowledge só lê dentro dele |
| `MissionSpec`/`Task` | Control → Knowledge | identidade, sensibilidade, finalidade, orçamento |
| `ContextAssembler` | Knowledge → Runtime | fragmentos com proveniência/validade/estado; nunca instruções |
| `Epistemic`/`Verification` | Knowledge ↔ Control | evidência é input; verificação decide |
| `RuntimeExecutor` | Knowledge → Execução | parsing/ingestão usam o executor/sandbox existente |
| EventLog | Knowledge → Control | eventos estruturados, sem conteúdo sensível |

## 5. Arquitetura lógica proposta

Monólito modular, sem serviço novo obrigatório. Cinco componentes lógicos:

```
                 Control Plane (autoridade)
                          |
             KnowledgeFacade (contratos tipados)
        /          |             |             \
 Provenance   Ingestion     Retrieval      ContextAssembler
  Registry     Pipeline     Orchestrator    (+ citations)
      |           |              |
  SQLite meta  sandbox      Qdrant + sparse + rerank
      |           |              |
      +-------> Object store <---+
              (state, protegido)
```

- **KnowledgeFacade:** única entrada para o runtime; valida `ProjectBinding`
  (identidade/scope/path canónico/MAC), aplica orçamento e devolve
  `KnowledgeBundle` com citações. Um id de projecto auto-declarado só é aceite
  se o binding corresponder ao path/owner autorizado.
- **ProvenanceRegistry:** SQLite transaccional (WAL) para sources, documents,
  versions, chunks, claims, evidence, validação, invalidação e linhagem.
- **IngestionPipeline:** quarentena, detecção de tipo, extracção sandboxed,
  normalização, hash, classificação, chunking, embeddings, indexação atómica.
- **RetrievalOrchestrator:** lexical+dense+RRF+rerank, filtros de scope/validade/
  estado, dedup, diversidade, contradições, citações e “sem resultado” honesto.
- **ContextAssembler:** selecção por orçamento/tier, envelope de citação,
  fence não confiável, separação instruções/dados; entrega ao planner/executor.

### Fluxo de ingestão

`ADMITTED → QUARANTINED → PARSING → PARSED → CLASSIFIED → INDEXING → VERIFIED → READY`
com `REJECTED`/`FAILED`/`INVALIDATED` explícitos. A transacção de metadados
commit antes da publicação do índice; falha após commit deixa estado
`INDEXING` recuperável, nunca `READY`. A publicação só ocorre após verificação de
contagem/hash/versão activa. Ingestão é idempotente por
`(source_uri, content_hash)`; lock por `document_id`; versões antigas ficam
históricas, não recuperáveis por omissão.

### 5.1 Política de ingestão

| Tópico | Regra proposta |
|---|---|
| Formatos | `.pdf`, `.docx`, `.pptx`, `.xlsx`, `.html/.htm` via Docling sandbox; `.txt/.md/.rst/.csv` leitura directa limitada; imagens/áudio/vídeo só com pipeline multimodal explícito (fase posterior). |
| Limites | bytes (actual 50 MiB), páginas, blocos, chunks, tokens, tempo de parse; exceder = `REJECTED`/`QUARANTINED`, nunca truncar em silêncio. |
| Malformados | erro tipado, estado `FAILED/REJECTED`, sem chunks parciais; zip bombs/loops/recursão limitados. |
| Duplicados | hash de conteúdo entre caminhos, não só mesmo path; duplicado exacto reutiliza versão, não cria nova. |
| Versões | nova versão imutável; antiga `SUPERSEDED`; retrieval normal só activa. |
| Extracção parcial | falha de página/bloco relevante -> `PARSED_INCOMPLETE`/`FAILED`, nunca `READY` silencioso; `warnings` explícitos. |
| Isolamento | parser de risco no `RuntimeExecutor`/bwrap, sem rede, com timeout/limites; leitura de texto directa só para formatos sem código. |
| Conteúdo hostil | instruções, tool calls, HTML/JS, macros, links e texto oculto são dados; nunca executados. |
| Conteúdo oculto/multimodal | extrair camadas explícitas (texto, metadata, alt text, OCR quando autorizado) e registar método; não inferir que o visível é tudo. |
| Segredos | `looks_secret` e redacção antes de indexar; segredo detectado não é indexado nem devolvido. |
| Quarentena | conteúdo suspeito/ambíguo fica isolado com motivo e acesso negado até decisão do operador. |

### 5.2 Política de retrieval

1. Normalizar query e validar scope/project/tenant/sensibilidade.
2. Aplicar filtros obrigatórios **antes** do ranking: `scope`, `project_id`,
   `tenant_id`, `state=ACTIVE/READY`, validade, versão activa, geração de índice.
3. Executar lexical (sparse) e denso (bge-m3), fundir por RRF, rerank local;
   se sparse/rerank cair, degradar para denso e registar `degraded=true`.
4. Deduplicar por `text_hash` e por `independence_group`; não contar cópias da
   mesma fonte como corroboração.
5. Diversidade por fonte/secção quando uma fonte domina; preservar cobertura.
6. Agrupar contradições e devolver ambas com `CONTRADICTED`; nunca escolher por
   score.
7. Aplicar orçamento de contexto; produzir `citation_id` estável por fragmento.
8. Distinguir `OK`, `NONE` (corpus vivo sem resultados), `DENIED` (scope),
   `UNAVAILABLE` (serviço em baixo), `ERROR`; nunca inventar resultados.

### Fluxo de retrieval

1. validar pedido/scope/project/tenant e sensibilidade;
2. construir filtros obrigatórios (scope, project, estado, validade, versão);
3. lexical+dense+RRF+rerank;
4. dedup por hash/linhagem/independência; diversidade por fonte;
5. agrupar contradições; não colapsar;
6. seleccionar por orçamento/tier; produzir citações e rejeições;
7. devolver `available/none/denied/error` distinto; nunca inventar.

## 6. Modelo de confiança (resumo)

Duas dimensões independentes:

- **Relevância** (`retrieval_score`, `rerank_score`): ranking, nunca verdade.
- **Confiança epistémica** (`trust_class`): qualidade/proveniência/validação.

`trust_class`: `VERIFIED_FACT` > `CORROBORATED` > `USER_ASSERTED` >
`EXTERNAL_DECLARED` > `MODEL_INFERENCE` > `HYPOTHESIS` > `UNKNOWN` >
`CONTRADICTED`. A classe é atribuída por regras determinísticas e evidência
registada; um LLM não a pode subir. Retrieval pode ordenar por relevância, mas a
apresentação mostra sempre a classe e a fonte. Detalhe na matriz de confiança em
`LUNA-2.0-KNOWLEDGE-DATA-MODEL.md`.

## 7. Tecnologia recomendada

| Necessidade | Recomendação | Alternativas/rejeições |
|---|---|---|
| Metadados/linhagem | **SQLite WAL** (stdlib) em `state/knowledge/knowledge.db` | Postgres só com multi-tenant real; JSON stores não dão transacções/consultas |
| Vetores | **Qdrant existente** (UM790 via túnel), colecções scoped | Não introduzir segunda vector DB; FAISS não dá filtros/isolamento |
| Embeddings | **bge-m3 local** via Ollama, 1024-d, versão/digest registados | Não usar embeddings externos; mudança de modelo invalida índice |
| Lexical | **sparse BM25 existente** (`:8092`) | Fallback denso explícito; sem segundo motor lexical |
| Rerank | **jina-reranker local existente** (`:8091`, logits) | Limiar calibrado; não trocar sem reavaliar |
| Documentos | ficheiros em state protegido + Docling sandboxed | Não indexar in-place no workspace; não executar parsers fora do executor |
| Object store | filesystem sob state root, hash-addressed | S3/cloud rejeitado por privacidade/complexidade |
| Fila | começar síncrono com lock/idempotência; fila local só se latência exigir | Sem broker externo nesta fase |

Hardware: AMD Strix Halo / Radeon 8060S, memória unificada, sem CUDA; bge-m3
~3 GB e reranker local. Qdrant não estava disponível na inspecção; a
especificação assume o serviço existente no UM790/túnel e exige um gate de
disponibilidade, não um novo deployment. **Pré-condição dos gates 5B/5C:**
Qdrant + embedder acessíveis; se o túnel/UM790 estiver em baixo, o gate fica
`BLOCKED`, não se substitui por mock nem por um índice local implícito.

### 7.1 Comparação de opções

| Opção | Segurança/isolamento | Fiabilidade/proveniência | Backup/recuperação | RAM/VRAM e latência | Escala/operação |
|---|---|---|---|---|---|
| **SQLite WAL** (recomendado) | ficheiro no state root, permissões do SO; sem rede | ACID, FKs, consultas de linhagem; schema versionado | cópia consistente do ficheiro + WAL checkpoint | baixa RAM; latência local | single-writer; suficiente para um host; Postgres só com multi-tenant |
| Postgres | autenticação/rede; mais superfície | excelente, transacções/concorrência | pg_dump/restore maduro | serviço extra; RAM permanente | multi-tenant/escala; complexidade operacional |
| JSON/manifestos (atual) | simples, sem rede | sem transacções/consultas; estados parciais | cópia de ficheiros | baixa | frágil a concorrência; não serve de fonte única |
| **Qdrant existente** | filtros scoped server-side; loopback/túnel | payloads versionados; sem transacções SQL | snapshots Qdrant; requer coordenação | já em uso; RAM/VRAM no UM790 | boa escala vetorial; operação já existente |
| FAISS | biblioteca local; sem filtros/isolamento nativo | sem metadados/versões | ficheiro de índice | baixa latência, RAM conforme índice | exigiria camada própria de filtros/backup |
| Chroma/LanceDB | novo serviço/DB; superfície e duplicação | duplica embeddings/proveniência | nova estratégia | Memória extra | rejeitado por duplicação sem requisito |
| **bge-m3 local** | sem egress; Ollama local | digest/versão registados | modelo reinstalável | ~3 GB; latência local | um modelo partilhado; batch pequeno |
| Embedding externo | egress/privacidade | dependência de fornecedor | fora do controlo | latência rede | rejeitado por privacidade |
| **sparse BM25 existente** | loopback | índices compatíveis com corpus | reconstruível | leve | já em uso; requer contrato de fingerprint |
| SQLite FTS5 | local | bom para léxico | incluído no SQLite | leve | alternativa se sparse cair; não decidido |
| **reranker jina local** | loopback; sem egress | logits calibrados; versão | modelo reinstalável | GPU/CPU local; latência | já em uso; não trocar sem reavaliar limiar |
| Parser Docling sandbox | executor/bwrap, sem rede | extracção + proveniência | output descartável | CPU/GPU conforme modelo | já integrado; formatos de risco exigem quarentena |
| Parser in-process | sem sandbox | mais simples | n/a | baixo | rejeitado para formatos não textuais |
| Object store no state | permissões do state root | hash-addressed, versionado | backup do state | disco local | simples; sem cloud |
| S3/cloud | egress/credenciais | fora do controlo | fornecedor | rede | rejeitado nesta fase |

## 8. Observabilidade e auditoria

Eventos estruturados (nunca conteúdo/prompt/segredo):

| Evento | Campos mínimos |
|---|---|
| `knowledge.ingest.*` | run_id, project_id, tenant_id, source_id, document_id, version, content_hash, state, bytes, pages, chunks, reason |
| `knowledge.parse.*` | document_id, version, extractor, extractor_version, state, duration_ms, error_class |
| `knowledge.index.*` | document_id, version, collection, index_generation, points, verified, count_expected, count_actual |
| `knowledge.validate.*` | entity_kind/id, validator, validator_version, result, evidence_hash |
| `knowledge.invalidate` | entity_kind/id, reason, replacement_id, at |
| `knowledge.delete.*` | entity_kind/id, tombstone, physical_deleted_at, residual_check |
| `knowledge.retrieval.*` | run_id, task_id, project_id, scope, query_hash, candidates, selected, rejected, contradictions, outcome, latency_ms, index_generation |
| `knowledge.contradiction` | claim_a, claim_b, source_a, source_b, resolution, evidence |
| `knowledge.integrity.failed` | entity_kind/id, expected_hash, actual_hash, index_generation |
| `knowledge.access_denied` | task_id, project_id, requested_scope, reason |

Métricas: recall@k/precisão (benchmark), percentagem de fragmentos sem
proveniência, stale rate, contradições não resolvidas, falsos positivos de
confiança, violações de isolamento (deve ser 0), latência p50/p95, RAM/VRAM,
taxa de ingestão falhada/parcial, integridade de índice, taxa de citações
inválidas, taxa de resultados `NONE/UNAVAILABLE/DENIED`.

`KnowledgeBundle`/`RetrievalRun` devem permitir reconstruir que fontes/versões
entraram e por que razão outras foram rejeitadas.

## 9. Plano faseado (gates independentes)

| Subfase | Entrega | Gate |
|---|---|---|
| **5A — Contratos, identidade e proveniência** | `ProjectBinding` autoritativo, SQLite schema, `KnowledgeItem/Source/Version/Chunk/Evidence/AuditLog`, migração read-only, feature flag off | schema + testes de binding/contrato; spoofing de project_id negado; nenhum retrieval alterado |
| **5B — Ingestão endurecida** | quarentena, limites, dedup entre paths, versões históricas, índice atómico, validação pós-index | corpus adversarial; zero READY parcial; zero execução de conteúdo |
| **5C — Retrieval e citações** | filtros de validade/scope/trust, dedup/diversidade, contradições, `KnowledgeBundle` citado | benchmark com ground truth; zero fuga entre scopes; citações 100% |
| **5D — Memória e obsolescência** | validade explícita, revalidação, tombstone/eliminação, conflitos persistidos; promoção compara confiança e nunca faz downgrade silencioso | testes de expiração/contradição/forget; zero stale como actual; SUPERSEDE só com confiança/evidência suficiente |
| **5E — Observabilidade e avaliação** | eventos/métricas, dashboards, campanha de avaliação | métricas definidas; auditoria independente |

Nenhuma subfase altera Policy/Scope/Executor/sandbox. A implementação começa
apenas após aprovação deste desenho.

## 10. Decisões em aberto

- Multi-tenant real (utilizador/organização) vs project scopes atuais.
- Retenção de versões históricas: quanto tempo e com que custo.
- Encriptação em repouso do object store/DB (chave operacional vs SO).
- Limiar de “corroboração independente” e diversidade de fontes.
- Política para conteúdo multimodal (OCR/visão) e conteúdo oculto.
- Fila assíncrona vs ingestão síncrona com lock.
- Backups/restore do Qdrant e verificação de integridade.
- Estratégia de migração dos pontos existentes sem reindexação total.

## 11. Referências internas

- `agent/knowledge.py`, `agent/qstore.py`, `agent/memory.py`,
  `agent/memory_governance.py`, `agent/documents.py`, `agent/context.py`,
  `agent/context_compiler.py`, `agent/epistemic.py`, `agent/runtime.py`.
- `docs/architecture/LUNA-2.0-SPEC.md` §Knowledge Plane.
- `docs/architecture/LUNA-2.0-KNOWLEDGE-THREAT-MODEL.md`,
  `LUNA-2.0-KNOWLEDGE-DATA-MODEL.md`, `LUNA-2.0-KNOWLEDGE-ACCEPTANCE.md`.
