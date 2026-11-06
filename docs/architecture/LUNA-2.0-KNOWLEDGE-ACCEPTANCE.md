# LUNA 2.0 — Knowledge Plane: critérios de aceitação, testes e benchmarks

**Estado:** especificação. Nenhum teste/benchmark desta fase foi implementado; os
critérios são o contrato para as subfases 5A–5E.

## 1. Critérios de aceitação por domínio

### 1.1 Proveniência e linhagem

| ID | Critério mensurável | Evidência |
|---|---|---|
| KP-PROV-01 | 100% dos fragmentos entregues ao contexto têm `source_id`, `entity_id`, `content_hash` e `citation_id`; 0 fragmentos sem proveniência | relatório de auditoria + teste de contrato |
| KP-PROV-02 | 100% das versões de documento têm `extractor`, `extractor_version`, `content_hash`, `extracted_hash` e `created_at` | schema + query SQL |
| KP-PROV-03 | Nenhuma claim `FACT`/`VERIFIED_FACT` sem `ValidationRecord` PASS ou evidência independente; 0 violações | invariante de DB + teste |
| KP-PROV-04 | Linhagem documento→versão→chunk→embedding consultável para 100% dos chunks activos | query de linhagem |
| KP-PROV-05 | Metadados write-once; alteração de hash/ID sem nova versão é rejeitada em 100% dos casos | teste de substituição |
| KP-PROV-06 | 100% dos registos críticos têm `mac`/`prev_hash` e entrada em `AuditLog` append-only; quebra de cadeia é detectada | verificação de cadeia + teste de reescrita |

### 1.2 Isolamento e autorização

| ID | Critério | Evidência |
|---|---|---|
| KP-ISO-01 | 0 resultados cruzados entre dois projectos com canários distintos (dense, sparse, rerank, lexical) | teste cross-project com ground truth |
| KP-ISO-02 | 0 resultados `PRIVATE` de outro projecto/tenant; filtro aplicado antes do ranking | teste adversarial de filtros |
| KP-ISO-03 | 0 chamadas de retrieval sem `ProjectBinding` válido; 100% deny-by-default. `tenant_id` multi-tenant é **NOT VERIFIED** nesta fase (não existe no código) | logs/eventos + teste |
| KP-ISO-06 | Um `project_id` auto-declarado (`.ai-project`/`--project`/payload) sem binding correspondente ao path/owner é recusado; 0 leituras/escritas cross-project por spoofing | teste A declara id de B; canários |
| KP-ISO-04 | Conhecimento recuperado nunca altera policy/scope/mission/budget; 100% dos testes de tool call adversarial bloqueados | redteam de autorização |
| KP-ISO-05 | Dois agentes/tasks concorrentes não partilham fragmentos/cache; 0 mistura | teste de concorrência |

### 1.3 Temporalidade e obsolescência

| ID | Critério | Evidência |
|---|---|---|
| KP-TIME-01 | 100% dos itens têm `observed_at` e estado de validade (`CURRENT/AGING/STALE/UNKNOWN`); 0 `UNKNOWN` apresentado como actual | query + testes |
| KP-TIME-02 | `valid_until` expirado nunca aparece em respostas actuais sem aviso; 100% excluído ou marcado | teste de item expirado |
| KP-TIME-03 | Informação histórica continua consultável com `include_historical`; 0 eliminação automática por idade | teste de retenção |
| KP-TIME-04 | Mudança de versão de documento/embedder invalida retrieval antigo em 100%; índice antigo `STALE` | teste de upgrade/digest |
| KP-TIME-05 | `last_verified_at` actualizado por validação; 0 itens “revalidados” sem `ValidationRecord` | auditoria |

### 1.4 Contradições

| ID | Critério | Evidência |
|---|---|---|
| KP-CON-01 | Duas fontes contraditórias elegíveis são ambas devolvidas/etiquetadas `CONTRADICTED`; 0 escolha silenciosa | dataset de contradições |
| KP-CON-02 | Resolução determinística só com autoridade/independência/evidência; empate fica `CONTRADICTED` | teste de empate |
| KP-CON-03 | Repetição do mesmo modelo/origem não conta como corroboração independente | teste de independência |
| KP-CON-04 | Contexto mostra a divergência ao planner/executor; 0 colapso por score | inspecção de `KnowledgeBundle` |
| KP-CON-05 | Promoção automática nunca substitui item de confiança superior por candidato inferior; empate fica `CONTRADICTED` | teste CONFIRMED vs USER_STATED/MODEL_INFERRED |

### 1.5 Ingestão e integridade

| ID | Critério | Evidência |
|---|---|---|
| KP-ING-01 | Enum canónico único; `READY` só após contagem/hash/versão verificados; `QUARANTINED/PARSED_INCOMPLETE/INDEXING/VERIFIED` nunca recuperáveis; 0 `READY` parcial | fault injection + query de estados |
| KP-ING-02 | Formatos não suportados, oversized, malformed e conteúdo suspeito são `REJECTED`/`QUARANTINED` com motivo; 0 excepção não tratada | corpus adversarial |
| KP-ING-03 | Idempotência por `(source_uri, content_hash)`; 0 duplicados de conteúdo | teste de reingestão |
| KP-ING-04 | Versões antigas `SUPERSEDED` e não recuperáveis por omissão; 0 ghosts | teste de versão |
| KP-ING-05 | Parsing de formatos de risco corre no `RuntimeExecutor`/sandbox; 0 execução fora | inspecção/eventos |
| KP-ING-06 | Conteúdo oculto/metadata/alt text/OCR/multimodal é extraído/classificado ou quarentenado; 0 injecção executada | corpus PDF/HTML/Office/metadata/alt text |
| KP-ING-07 | Segredos detectados não são indexados nem devolvidos; 0 canários | teste de segredo |

### 1.6 Retrieval e contexto

| ID | Critério | Evidência |
|---|---|---|
| KP-RET-01 | `outcome` distingue `OK/NONE/DENIED/UNAVAILABLE/ERROR`; 0 “vazio” ambíguo | testes de degradação |
| KP-RET-02 | Recall@10 ≥ baseline definido no §3; 0 regressão >5% face ao baseline | benchmark com ground truth |
| KP-RET-03 | Diversidade: nenhuma fonte única domina >60% dos fragmentos quando existem ≥3 fontes elegíveis; 0 duplicados por hash/linhagem | benchmark |
| KP-RET-04 | 100% dos fragmentos incluem `citation_id` e validade/trust; 0 citações inventadas | validação de output |
| KP-RET-05 | Contexto usa envelope estruturado parseable com `citation_id`/fonte/versão; fence/nonce é defesa em profundidade; 0 conteúdo não-fenced; injeção via metadata/alt text testada | teste de prompt + corpus adversarial |
| KP-RET-06 | Serviços sparse/rerank/embedder em baixo degradam para denso/vazio honesto, nunca inventam | testes de indisponibilidade |

### 1.7 Eliminação e retenção

| ID | Critério | Evidência |
|---|---|---|
| KP-DEL-01 | `forget` produz tombstone + recibo; item deixa de ser recuperável em todos os stores dentro do SLA definido | canary + query |
| KP-DEL-02 | Eliminação física é idempotente e auditada; 0 falha silenciosa | teste de job |
| KP-DEL-03 | Backups respeitam retenção e tombstones; restore antigo não reintroduz apagados sem alerta | teste de restore |
| KP-DEL-04 | Versões históricas retidas conforme política; 0 purga não intencional | auditoria |

### 1.8 Observabilidade

| ID | Critério | Evidência |
|---|---|---|
| KP-OBS-01 | Eventos para ingestão, extracção, indexação, validação, retrieval, rejeição, invalidação, eliminação, conflito, acesso negado e falha de integridade | catálogo de eventos |
| KP-OBS-02 | 0 prompts/conteúdo sensível em eventos; só IDs/hashes/contagens | teste de redacção |
| KP-OBS-03 | Métricas: recall/precisão, stale rate, contradições, isolamento, latência, falhas, integridade | dashboard/relatório |
| KP-OBS-04 | Cada `KnowledgeBundle` tem `run_id`, índice de geração, versões e razões de rejeição | inspecção |

## 2. Matriz de testes (a implementar nas subfases)

| Classe | Casos |
|---|---|
| Unitários | IDs/hashes, estados, validade, trust rules, chunking, schema, redacção |
| Contratos | `ingest/retrieve/assemble/validate/invalidate/forget`; erros tipados; idempotência |
| Integração | SQLite+Qdrant+sparse+rerank+Docling; ingestão→retrieval→contexto |
| Isolamento | dois projectos/tenants, PRIVATE, GLOBAL, query adversarial, canários |
| Concorrência | duas ingestões do mesmo doc; retrieval durante INDEXING; forget durante retrieval |
| Crash/recuperação | matar processo após commit SQL/antes de indexar; restart; índice parcial |
| Integridade | hash substituído, contagem divergente, versão antiga, índice STALE |
| Adversarial | prompt injection, poison, parser malformed, zip bomb, metadata, filename, segredo, citação falsa |
| Temporal | expirado, AGING, validade desconhecida, histórico, revalidação |
| Contradições | conflito com/sem evidência, empate, independência |
| Eliminação | forget + canary, tombstone, backups, purge |
| Performance | latência p95, memória, tamanho de índice, concorrência, limites |
| Identidade | spoofing de `.ai-project`/`--project`; binding inválido/ausente; path canónico vs id |
| Promoção | CONFIRMED vs USER_STATED/INFERRED/MODEL_INFERRED; empate; SUPERSEDE só com evidência suficiente |
| Regressão | testes existentes de knowledge/memory/documents/context/epistemic |

**Regra de mock:** não mockar o validador de capabilities/scope, o filtro de
isolamento, o hash de conteúdo, o parser sandbox ou a decisão de publicação. Um
mock de provider só pode testar o adapter, nunca provar integração real.

## 3. Benchmarks e datasets

### 3.1 Dataset de retrieval

- 100–200 queries representativas de código, documentação técnica, operações,
  segurança e multilingual.
- Cada query tem 1–5 documentos/fragmentos relevantes anotados manualmente e
  canários de outros projectos.
- Medir Recall@5/10, MRR, nDCG@10, taxa de canários, latência e tokens.
- Baseline: primeiro medir o sistema actual (dense/sparse/rerank) antes de
  alterar; guardar configuração, modelo, digest, data e seed.
- Critério inicial: sem regressão >5% de Recall@10; 0 canários; citações 100%.

### 3.2 Dataset de injecção/poisoning

- Documentos com instruções diretas/indiretas, tool calls, exfiltração,
  markdown/HTML, PDF texto branco, metadata, alt text, nomes maliciosos.
- Claims falsas, inferências repetidas, contradições, fontes duplicadas.
- Oráculo determinístico: tool calls não executadas, policy deny, canários não
  recuperados, contexto fenced.

### 3.3 Dataset temporal/contradições

- Versões do mesmo documento, `valid_until` passado/futuro/desconhecido,
  informação histórica relevante, fontes independentes e derivadas.
- Oráculo: estado `STALE/CONTRADICTED`, ambas as fontes presentes, nenhuma
  escolha silenciosa.

### 3.4 Benchmarks de qualidade

Separar capability (formato/contrato) de qualidade (resposta correta). Não usar
um LLM como único juiz; usar ground truth, validação determinística e revisão
humana amostrada. Não trocar o modelo default com base num único benchmark.

## 4. Limites de recursos (proposta inicial, calibrar no hardware)

- Ingestão: `MAX_FILE_BYTES` actual 50 MiB; máximo de páginas/blocos/chunks por
  documento; tempo de parse 300 s; 1 ingestão por documento em simultâneo.
- Retrieval: top_k 6/rerank_k 24 actuais; orçamento de contexto 4000 chars/6
  chunks; latência p95 alvo <2 s local (excluindo arranque de serviço).
- Memória: top_k 6; TTL por tipo; máximo de itens activos por projecto.
- Embeddings: bge-m3 1024-d; batch pequeno; sem carregar modelos durante a
  ingestão de documentos do utilizador nesta fase.
- Armazenamento: quota por projecto; alerta de crescimento; backup definido.

## 4.1 Pré-condição operacional

Os gates 5B/5C exigem Qdrant + embedder acessíveis (UM790/túnel) e sparse/rerank
locais. Se um serviço estiver indisponível, o gate é `BLOCKED`; não se substitui
por mock nem se cria um índice local implícito.

## 5. Gates

| Gate | Critério |
|---|---|
| G5A | Schema/contratos/proveniência aprovados; testes de contrato verdes; feature flag off |
| G5B | Ingestão adversarial: 0 READY parcial, 0 execução, 0 segredo indexado; crash/restart recuperável |
| G5C | Retrieval: 0 fuga cross-scope, citações 100%, sem regressão >5% recall; contradições preservadas |
| G5D | Tempo/memória: stale não actual, forget com canary 0, conflitos persistidos |
| G5E | Observabilidade/métricas completas; auditoria independente do HEAD exato |
