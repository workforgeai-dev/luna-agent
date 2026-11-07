# LUNA 2.0 — Phase 5E: observabilidade e avaliação

**Fonte:** `LUNA-2.0-KNOWLEDGE-PLANE.md` §8–§9; `LUNA-2.0-KNOWLEDGE-ACCEPTANCE.md` §1.8 e gate **G5E**.

**Princípio:** observabilidade não é autoridade. Falha de telemetria não pode
alterar autorização, validade, confiança, publicação ou recovery.

## 1. Modelo de eventos

`agent/knowledge_observability.py` define um catálogo fechado. O sink é JSONL
append-only, com rotação de 5 MiB, `0600`, escrita `O_APPEND`, e nunca lança
para o chamador.

| Família | Eventos |
|---|---|
| Ingestão/extração | `knowledge.ingest`, `knowledge.extract` |
| Publicação | `knowledge.index`, `knowledge.publish`, `knowledge.publication` |
| Retrieval/contexto | `knowledge.retrieval`, `knowledge.context`, `knowledge.memory.search` |
| Memória | `knowledge.memory.add`, `.supersede`, `.invalidate`, `.expire`, `.revalidate`, `.forget` |
| Conflito/confiança | `knowledge.memory.conflict`, `.consolidate`, `.promote`, `.downgrade_blocked` |
| Governação | `knowledge.revoke`, `.delete`, `.reconcile`, `.recovery`, `.authorization` |
| Auditoria | `knowledge.audit` (projecção read-only do AuditLog) |

Cada evento tem `ts`, `event`, `category`, `outcome`, `project_ref` e
`task_ref`. `project_ref`/`task_ref` são SHA-256 truncados; nomes, paths e IDs
brutos não são armazenados. Só campos numéricos, booleanos e enums fechados
são aceites. `content`, `text`, `prompt`, `embedding`, `chunk`, `path`,
credenciais e campos desconhecidos são descartados. `reason` é convertido num
`reason_code` fechado. Eventos de lifecycle/autorização vêm do AuditLog
existente (`read_audit_events()`/`KnowledgeStore.audit_events()`), sem duplicar a autoridade.

## 2. Métricas

`aggregate()` calcula, a partir dos eventos e da projecção de auditoria:

- retrieval: buscas, vazios, candidatos, aceites, rejeitados, stale/futuro
  filtrados, rejeições cross-project, latência p50/p95/p99/max;
- freshness: revalidações OK/negadas, expirados, esquecidos;
- confiança: distribuição e downgrades bloqueados;
- conflitos: detetados, resolvidos, empatados, pendentes;
- isolamento: denied, cross-project, scope mismatch;
- auditoria: contagens por ação e denied;
- recursos de avaliação: CPU user/system e max RSS.

O CLI é `ai knowledge metrics [--project P] [--events PATH] [--db PATH] [--json]`.
É read-only, agrega e pseudonimiza; não oferece `--force`.

## 3. Métricas de avaliação

`agent/knowledge_observability.evaluate_cases()` implementa:

- Precision@K = relevantes nos K primeiros / K devolvidos;
- Recall@K = relevantes nos K primeiros / total de relevantes;
- MRR = 1/posição do primeiro relevante;
- nDCG@K com ganho binário e IDCG limitado a K;
- stale leakage e rate = labels stale devolvidos / devolvidos;
- future leakage e rate;
- cross-project leakage e rate;
- temporal validity accuracy = 1 − (stale+future leaks)/devolvidos;
- conflict preservation = ambos os lados de um conflito empatado devolvidos;
- context assembly correctness = sem stale/futuro/outro projeto e cobertura
  dos relevantes (ou vazio quando explicitamente esperado);
- latência p50/p95/p99.

Thresholds de **segurança**: stale leakage = 0, future leakage = 0,
cross-project leakage = 0 e conflict preservation = 1.0 nos cenários cobertos.
Não há threshold arbitrário de qualidade para precision/recall; os valores
observados são reportados como baseline sintético.

## 4. Datasets e campanha

`agent/knowledge_eval.build_synthetic_dataset(size)` gera documentos com labels
`LABEL_dNNNN_`, validade corrente/stale/futura, um projeto “other”, um par
contraditório com a mesma confiança e casos de ground truth. `run_live_campaign`
usa Qdrant real, `bge-m3` local, colecção temporária e cleanup; mede embedding e
retrieval. Também testa uma colecção real vazia para `empty` honesto.

Tamanhos executados: **12, 36 e 72 documentos sintéticos** (14/38/74 pontos
incluindo casos de conflito), 10 casos por corpus. A campanha é reproduzível
por `ai knowledge eval --live --sizes 12,36,72`.

## 5. Resultados observados

Ver `LUNA-2.0-PHASE5E-EVAL.json` para o relatório bruto. Resumo:

| Corpus | Precision@5 | Recall@5 | MRR | nDCG@5 | stale/future/cross | conflito | contexto | p50 retrieval |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 12 | 0.16 | 0.70 | 0.65 | 0.663 | 0 / 0 / 0 | 1.00 | 1.00 | 23.92 ms |
| 36 | 0.16 | 0.70 | 0.65 | 0.663 | 0 / 0 / 0 | 1.00 | 1.00 | 24.87 ms |
| 72 | 0.16 | 0.70 | 0.65 | 0.663 | 0 / 0 / 0 | 1.00 | 1.00 | 24.42 ms |

A precisão baixa é consequência do `top_k=5` com um relevante por consulta
sintética e do caso de conflito com dois lados; **não** é um resultado de
qualidade de documentos reais. O recall de 0.70 inclui os casos temporais e
cross-project, deliberadamente sem relevante devolvido.

Overhead de instrumentação: **1000 eventos em 17.06 ms = 17.06 µs/evento**.
Recursos da campanha: CPU user 0.630 s, system 0.100 s, max RSS 36 752 KiB.
Embedding real: ~40–70 ms média, p95 ~65–133 ms. A colecção vazia devolveu
0 resultados (`empty_collection_ok=true`).

## 6. Privacidade e limites

- Sem conteúdo, prompts, chunks, embeddings, paths ou segredos no sink.
- Project/task pseudonimizados; aggregate não expõe IDs.
- Cardialidade fechada por catálogo e enum; campos desconhecidos descartados.
- Sem telemetria externa, sem novos serviços ou dashboards.
- A projecção de AuditLog não é autoridade e não substitui a auditoria.
- Observabilidade é opt-in por injecção de `observer` nos factories; o
  Knowledge Plane continua OFF e não há documentos reais.
- **NOT VERIFIED:** overhead em produção sob carga, SIGKILL a meio do append,
  rotação testada em disco cheio, telemetria multi-host e campanha com
  documentos reais. O `empty_ok` da métrica de ranking é `null` porque o
  dataset não inclui um caso explicitamente vazio; o vazio é provado pela
  colecção real vazia (`empty_collection_ok=true`).
