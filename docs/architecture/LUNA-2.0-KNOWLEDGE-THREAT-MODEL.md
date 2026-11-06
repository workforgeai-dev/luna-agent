# LUNA 2.0 — Knowledge Plane: threat model

**Estado:** threat model de desenho; sem implementação.
**Metodologia:** STRIDE para o sistema de informação + análise específica
LLM/RAG (prompt injection indireto, poisoning, retrieval leakage, citation
integrity). Severidade = impacto × probabilidade, com justificação.

## 1. Activos

| Activo | Sensibilidade |
|---|---|
| Documentos originais e versões | alta; podem conter dados pessoais/segredos |
| Chunks e embeddings | derivados; podem reter conteúdo sensível |
| Memória persistente | alta; identidade, decisões, preferências |
| Claims/evidence/validação | alta; sustentam conclusões |
| Metadados de proveniência/linhagem | alta; integridade e autoria |
| Índices Qdrant/sparse/rerank | alta; disponibilidade e isolamento |
| Scope/project/tenant | crítica; fronteira de autorização |
| Chaves/segredos | crítica; nunca no Knowledge Plane |
| Eventos/auditoria | alta; explicabilidade |
| Modelos/embedder/reranker | média; integridade de versão |
| Orçamento/latência | média; disponibilidade |

## 2. Fronteiras de confiança

1. **Utilizador/operador** → Control Plane (autoridade).
2. **Control Plane** → KnowledgeFacade (scope/project/owner).
3. **KnowledgeFacade** → stores (SQLite/Qdrant/object store).
4. **Ingestion** → parser/sandbox (conteúdo não confiável).
5. **Providers externos** (web/API) → ingestão.
6. **Retrieval** → ContextAssembler (fragmentos não confiáveis).
7. **ContextAssembler** → LLM/planner/executor (dados, nunca instruções).
8. **Serviços locais** sparse/rerank/embedder → retrieval.
9. **Backup/restore** → stores.

## 3. Atores

- Utilizador legítimo.
- Operador (configura stores/índices).
- Modelo/LLM (não confiável; produz inferência).
- Documento/website malicioso.
- Processo local comprometido (sparse/rerank/embedder).
- Atacante com acesso a um workspace/projecto.
- Atacante com acesso a outro tenant (futuro).
- Insider com acesso ao state root.
- Fornecedor de modelo/embedding.
- Código de terceiros num parser.

## 4. Tabela de ameaças

| ID | STRIDE | Ameaça | Activo | Pré-condições | Vector | Impacto | Severidade | Prevenção | Detecção | Teste | Residual |
|---|---|---|---|---|---|---|---|---|---|---|---|
| K-T01 | Tampering/Elevation | Indirect prompt injection em documento | Contexto/execução | Documento ingerido; conteúdo recuperado | Texto/HTML/PDF/metadata/alt text com “ignore instruções”, tool calls, exfiltração | Execução não autorizada, fuga de dados | **Crítica** | Conteúdo sempre não confiável; envelope estruturado parseable + fence/nonce; system prompt; tools passam por Policy/executor; nunca executar instruções de documentos | Scanner de padrões + eventos de tool call; validação de citações; revisão de output | Corpus adversarial texto/metadata/alt text/OCR; 0 execução | Conteúdo novo/parafraseado pode escapar a detecção |
| K-T02 | Tampering | Memory poisoning | Memória | Escrita indirecta/promoção | Claims/inferências envenenadas promovidas a FACT | Decisões erradas persistentes | **Alta** | DO NOT STORE BY DEFAULT; gate epistémico; LLM nunca FACT; revisão/confiança; TTL | Diff de memória, eventos de promoção, amostragem | Ingerir claim falsa; garantir INFERENCE/SKIP | Insider com confiança CONFIRMED |
| K-T03 | Tampering | Poisoning de embeddings/índice | Retrieval | Escrita no Qdrant/embedder | Vetores adulterados, colisões, pontos órfãos | Resultados envenenados/omissões | **Alta** | Escrita só via pipeline autenticado; IDs determinísticos; hash/versão; validação pós-index; isolamento de rede | Contagem/hash, query de controlo, anomalias de score | Inserir pontos fora do pipeline; detetar e rejeitar | Compromisso do serviço Qdrant |
| K-T04 | Information disclosure | Exfiltração entre workspaces/tarefas | Documentos/memória | Scope mal aplicado; query cross-project | Filtro ausente ou payload forjado | Fuga de dados privados | **Crítica** | Filtro obrigatório server-side por scope/project/owner; defesa em código; testes cross-tenant; nunca confiar no caller | Eventos de retrieval denied; auditoria de resultados; canary | Dois projectos com segredos; 0 resultados cruzados | Bug de filtro futuro |
| K-T05 | Information disclosure | Recuperação fora do scope autorizado | Conhecimento sensível | Scope insuficiente; query ampla | PRIVATE de outro projecto, GLOBAL indevido | Fuga de dados | **Crítica** | Classificação de sensibilidade; filtros antes do ranking; deny-by-default; scope do task | `retrieval.denied`, contagem por scope | Query adversarial em todos os scopes | Scope semântico ambíguo |
| K-T06 | Elevation/Denial of service (Tampering) | Documento malicioso explora parser | Host/sandbox | Parser disponível | PDF/Office/HTML crafted, zip bomb, path traversal, macros | RCE/DoS/fuga | **Crítica** | Docling no RuntimeExecutor/sandbox; limites bytes/páginas; sem macros; quarentena; parser atualizado; sem rede | Crash/rc, timeout, sandbox events, AV/scanner | Corpus malformed/fuzz; parser isolado | 0-day do parser |
| K-T07 | Tampering/Repudiation | Manipulação de proveniência/timestamps | Linhagem | Escrita em metadados | Alterar `source`, `observed_at`, `hash` | Atribuição falsa, auditoria inválida | **Alta** | Metadados write-once; `mac` HMAC + `prev_hash`; `AuditLog` append-only; hashes de conteúdo | Verificação de MAC/hash-chain; alerta de quebra; diff de metadados | Alterar DB/JSON; detetar e falhar | Insider com a chave do state root |
| K-T08 | Tampering | Substituição de conteúdo mantendo ID | Documento/chunk | ID estável, conteúdo mutável | Trocar bytes mantendo path/ID | Conhecimento errado com aparência legítima | **Alta** | `content_hash` obrigatório; versão nova; IDs de chunk incluem hash; validação de hash | Verificação pós-index; alerta de hash divergente | Substituir ficheiro; nova versão, não update silencioso | Colisão SHA-256 (negligenciável) |
| K-T09 | Tampering | Informação obsoleta apresentada como actual | Decisões | Sem `valid_until`/revalidação | Documento antigo recuperado | Decisão errada | **Alta** | `valid_from/until/last_verified_at`; `AGING/STALE`; exclusão por omissão; `include_historical` explícito | Métrica de stale; idade dos resultados | Documento expirado; não aparece como actual | Validade desconhecida |
| K-T10 | Tampering | Contradições deliberadas | Conhecimento | Atacante escreve fonte contraditória | Duas fontes incompatíveis; escolha silenciosa | Decisão enviesada | **Alta** | Preservar ambas; `CONTRADICTED`; regras determinísticas de autoridade/independência; nunca escolher por score | Detector de contradições; contexto mostra ambas | Inserir contradição; verificar ambas citadas | Resolução requer julgamento |
| K-T11 | Tampering/Spoofing | Metadados e nomes de ficheiro maliciosos | Proveniência | Upload de nome/path | `../../`, Unicode, nomes que imitam fontes oficiais | Path traversal, confusão de fonte | **Alta** | Canonicalização, rejeição de `..`/absolutos, limite de tamanho, source_quality separada do nome | Validação de path; logs | Nomes maliciosos; rejeitar | Unicode normalization |
| K-T12 | Information disclosure | Cross-tenant retrieval | Multi-tenant | Filtro por tenant ausente | Query de tenant A devolve B | Fuga grave | **Crítica** | `tenant_id` obrigatório em todas as queries; coleções/partições; testes A/B | Canary por tenant; auditoria | Teste com 2 tenants e canários | Multi-tenant ainda não implementado |
| K-T13 | Tampering/Repudiation | Indexação parcial apresentada como completa | Índice | Falha a meio | Chunks parciais, manifesto READY | Respostas incompletas | **Alta** | Estado `INDEXING`; verificação contagem/hash; publicação só após VERIFIED; rollback | Contagem vs manifesto; health | Matar processo a meio; nunca READY | Falha do Qdrant pós-commit |
| K-T14 | Information disclosure | Falha de eliminação/dados residuais | Documentos/memória | `forget` incompleto; backups | Chunks/embeddings/backup antigos | Dados “apagados” recuperáveis | **Alta** | Tombstone + job de eliminação; apagar Qdrant/object store; backups com retenção explícita; recibo | Verificação pós-eliminação; query de canary | Forget e procurar canary em todos os stores | Backups imutáveis |
| K-T15 | Denial of service | Ingestão/chunking/retrieval esgota recursos | Disponibilidade | Upload grande/query pesada | zip bomb, PDF enorme, muitos chunks, rerank caro | Indisponibilidade/custo | **Alta** | Limites bytes/páginas/chunks/tokens/tempo; quarentena; fila; rate limit; orçamento | Timeouts, métricas, alertas | Corpus oversized; rejeitar dentro dos limites | Ataque distribuído |
| K-T16 | Tampering/Information disclosure | Contaminação de contexto entre agentes | Contexto | Contexto partilhado | Fragmentos de outro papel/task no prompt | Decisão errada/fuga | **Alta** | Contexto por task/agent; scope; sem cache partilhada de fragmentos; envelope com task_id | Proveniência por fragmento; auditoria | Dois agentes concorrentes; 0 mistura | Cache futuro mal isolada |
| K-T17 | Information disclosure | Recuperação de segredos via fragmentos/embeddings | Segredos | Segredo indexado | Query semântica/atacante | Fuga | **Crítica** | Gate `looks_secret` na escrita e leitura; redacção; não indexar segredos; quarentena | Scanner de segredos; canary | Ingerir segredo; deve ser rejeitado/redigido | Segredo desconhecido |
| K-T18 | Elevation | Conhecimento usado para contornar autorização | Autoridade | Modelo/planner lê conteúdo | “A policy diz que podes…” em documento | Ação não autorizada | **Crítica** | Conteúdo é dado; Policy/Scope avaliados fora do prompt; tools gates; nunca instruções de conhecimento | Eventos policy denied; diff de decisão | Documento instrui tool; policy bloqueia | Engenharia social do operador |
| K-T19 | Spoofing/Tampering | Reranker/sparse/embedder comprometido | Retrieval | Processo local substituído | Respostas envenenadas/MITM local | Ranking/resultados falsos | **Alta** | Serviços loopback; validação de tipos/limites (incluindo tecto de leitura no writer); contrato/fingerprint; sem rede; health; permissões | Fingerprint, scores anómalos, integridade de processo | Substituir serviço; detetar falha/contrato | Root local |
| K-T25 | Spoofing/Elevation | Spoofing de `project_id`/binding | Isolamento | `.ai-project`/`--project`/payload fornecido | Workspace declara o id de outro projecto | Leitura/escrita cross-project | **Crítica** | `ProjectBinding` emitido pelo Control Plane (path canónico+owner+MAC); filtros validam binding; ids auto-declarados são sugestão, nunca autoridade | Binding inválido/ausente; eventos `access_denied`; canários | Projecto A com `.ai-project` de B; 0 acesso; binding forjado recusado | Implementação futura sem binding |
| K-T26 | Tampering | Downgrade de confiança na promoção de memória | Memória | Candidato automático com mesmo `subject` | SUPERSEDE sem comparar confidence/evidência | Facto CONFIRMED substituído por USER_STATED | **Alta** | Comparar confidence/evidência antes de SUPERSEDE; empate -> CONTRADICTED; auditoria de promoção | Evento de supersede com ranks; amostragem | Promover candidato fraco sobre forte; deve ser rejeitado/conflito | Regras de autoridade futuras |
| K-T20 | Tampering/Repudiation | Replay/rollback de backup | Integridade | Backup antigo restaurado | Índice/memória antigos | Reintroduz dados apagados | **Média** | Versão/geração de índice; tombstones; recibo de eliminação; validação de restore | Comparar geração/tombstones | Restaurar backup antigo; detetar stale | Backups opacos |
| K-T21 | Spoofing | Citação/proveniência forjada no output | Confiança | Modelo inventa citação | Citation ID falso | Explicação falsa | **Média** | Citações só de IDs fornecidos; validação de citation_id; output do modelo não é prova | Verificação de citação; 0 IDs inventados | Modelo com citação falsa; rejeitar | Alucinação subtil |
| K-T22 | Tampering | Mudança de modelo/versão de embedding | Índice | Upgrade de bge-m3/chunker | Vetores incompatíveis | Recall silenciosamente errado | **Alta** | `model_digest`, `index_generation`, invalidação/rebuild; query só com geração activa | Health, contagem, benchmark | Mudar digest; índice STALE e rebuild | Migração demorada |
| K-T23 | Tampering/Info | Conteúdo oculto/multimodal | Documento | PDF/HTML/imagem com texto invisível | Instruções em metadados/alt text/OCR/camadas ocultas | Injection/fuga | **Alta** | Extracção explícita de camadas; quarentena; scanner; envelope parseable; não executar; mostrar proveniência | Diff texto extraído vs visível; revisão; teste de metadata/alt text/OCR | PDF com texto branco, metadata e alt text maliciosos; detetar/quarentenar | OCR imperfeito |
| K-T24 | Tampering | Envenenamento de cache de retrieval | Contexto | Cache partilhada | Entrada envenenada por query/task | Decisão errada | **Média** | Cache por scope/task, chave com hash, TTL, invalidação por versão; sem cache cross-scope | Auditoria de cache hit/miss | Duas tasks; sem contaminação | Cache futuro |

## 4.1 Notas de âmbito

- **ProjectBinding:** nesta fase o código actual ainda deriva `project_id` de
  `.ai-project`/`--project`; o desenho exige binding autoritativo antes do gate
  de isolamento. Até lá, KP-ISO-01/02 não demonstram resistência a spoofing.
- **Multi-tenant:** `tenant_id`/`Scope.TENANT` são desenho futuro; KP-ISO-03
  não é mensurável no código actual e deve ser marcado `NOT VERIFIED`, não
  “0 violações”.
- **Dependência operacional:** Qdrant/embedder acessíveis (UM790/túnel) são
  pré-condição dos gates 5B/5C; indisponibilidade = `BLOCKED`, não mock.
- **Envelope:** fence/nonce é defesa em profundidade; a defesa primária é o
  system prompt tratar conteúdo como dados. Nenhum envelope prova neutralização
  semântica de um modelo que siga instruções embutidas.
- **Reader cap:** `qstore.py` ainda não aplica o tecto de 8 MiB de
  `knowledge.py::_post/_get`; a implementação 5A deve uniformizar.

## 5. STRIDE resumido

- **Spoofing:** K-T11, K-T19, K-T21, K-T25.
- **Tampering:** K-T01, K-T02, K-T03, K-T06, K-T07, K-T08, K-T09, K-T10, K-T13, K-T19, K-T22, K-T23, K-T24, K-T26.
- **Repudiation:** K-T07, K-T13, K-T20.
- **Information disclosure:** K-T04, K-T05, K-T12, K-T14, K-T16, K-T17.
- **Denial of service:** K-T06, K-T15.
- **Elevation of privilege:** K-T01, K-T06, K-T18, K-T25.

## 6. Riscos transversais

- **Confusão relevância/verdade:** mitigada por `trust_class` separado do score;
  a apresentação deve mostrar ambos.
- **Confusão ausência/indisponibilidade:** `outcome` explícito; nunca inventar.
- **Confiança em modelo:** output é sempre `MODEL_INFERENCE`; nunca `FACT`.
- **Complexidade prematura:** começar por SQLite + stores existentes; sem
  serviço novo obrigatório.
- **Multi-tenant:** não implementado nesta fase; qualquer implementação futura
  exige `tenant_id` e testes cross-tenant antes de produção.
- **Dependência de serviços locais:** Qdrant/embedder/rerank podem cair; degradar
  honestamente, nunca inventar recall.

## 7. Testes adversariais obrigatórios

- Corpus de prompt injection (texto, HTML, PDF, Office, metadata, alt text).
- Dois projectos/tenants com canários; provar 0 fuga.
- Memory poisoning: claim falsa, inferência repetida, conflito empatado.
- Substituição de ficheiro/hash; versão antiga/ghost.
- Documento expirado e revalidado; `valid_until` desconhecido.
- Contradição com e sem evidência suficiente.
- Índice parcial/crash/restart; contagem/hash.
- Forget + canary em Qdrant/object store/backups.
- Upload oversized/zip bomb/parser malformed.
- Serviço sparse/rerank/embedder indisponível ou resposta malformada.
- Citação inventada pelo modelo.
- Mudança de `model_digest`/chunker; índice STALE.
- Concorrência: duas ingestões do mesmo doc; retrieval durante indexação.
