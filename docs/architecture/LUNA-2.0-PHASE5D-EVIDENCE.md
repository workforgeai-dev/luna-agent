# LUNA 2.0 — Phase 5D: memória e obsolescência

**Fonte do roadmap:** `docs/architecture/LUNA-2.0-KNOWLEDGE-PLANE.md` §9,
subfase **5D — Memória e obsolescência**; gate **G5D** em
`docs/architecture/LUNA-2.0-KNOWLEDGE-ACCEPTANCE.md`.

**Estado:** implementada; **G5D verificado no âmbito explícito** (validade,
stale, revalidação, tombstone/forget e conflitos persistidos). Crash entre
fases do tombstone, concorrência multi-processo e a suite integral permanecem
**NOT VERIFIED**.

## Objetivo

Fechar a lacuna entre “TTL/estado existentes” e uma política de memória
observável e auditável: validade explícita, leitura sem stale apresentado como
actual, revalidação com evidência, eliminação com recibo sem conteúdo,
persistência de conflitos e proibição de downgrade automático de confiança.

## Alterações

- `agent/memory.py`
  - `MemoryItem` ganhou `valid_from`, `valid_until`, `last_verified_at`,
    `verification` e `content_hash` (payload aditivo; registos antigos sem
    estes campos continuam válidos).
  - `effective_expiry()` usa o menor de `expires_at` e `valid_until`;
    `freshness()` nunca apresenta validade futura ou tombstone como actual.
  - `MemoryStore.add/supersede` aceitam validade explícita e rejeitam
    `valid_until < valid_from`.
  - `MemoryStore.search()` exclui stale, futuros e estados não-activos antes
    de devolver resultados ao contexto/Executive.
  - `revalidate()` exige `source`, `observed_at` e, quando fornecido,
    `content_hash` coincidente; não ressuscita item expirado.
  - `forget()` escreve primeiro um tombstone sem `text`/`content`, com
    `content_hash`, motivo e data; remove o original por identidade exacta e
    verifica a contagem residual. É idempotente e não toca noutro projeto.
  - `get_tombstone()` expõe o recibo; `record_conflict()` persiste conflitos
    resolvidos/empatados no `meta` dos dois itens (limite de 50 por item).
- `agent/memory_governance.py`
  - promoção automática compara confiança; candidato mais fraco não substitui
    memória mais forte (`SKIP`, sem escrita).
  - `consolidate()` persiste conflitos resolvidos e empatados, sem apagar os
    empatados.
  - candidatos de claim herdam `valid_from`/`valid_until` para a promoção.
- `agent/knowledge.py`, `agent/executive.py`, `agent/preferences.py`
  - `Chunk`/proveniência transportam validade e `last_verified_at`;
    preferências de apresentação respeitam `valid_from`.
- `agent/memory_cli.py`
  - `add` aceita `--valid-from/--valid-until`; `inspect` mostra validade,
    verificação e hash; `revalidate` exige `--source`; `forget` mostra o
    recibo e `audit` conta tombstones.

## Invariantes

- `ProjectBinding`/scope continuam a ser a fronteira de isolamento; o tombstone
  inclui `project_id` e o delete usa `mem_id + project_id`.
- `forget` não conserva conteúdo: o recibo tem `content=""`, `text=""` e
  apenas hash/metadados; o vector é neutro.
- Nenhum `last_verified_at` é escrito sem evidência explícita.
- Nenhum candidato automático mais fraco substitui uma memória mais forte.
- Conflitos empatados continuam ambos ACTIVE e ficam registados.
- `EXPLICIT_STORE` continua a ser autoridade directa do utilizador; não é
  tratado como downgrade silencioso.
- `ai_memory` e `ai_documents` persistentes não foram alteradas por dados de
  utilizador (a integração usa uma colecção temporária). Dois artefactos
  `OUTCOME` criados por um teste de runtime com Qdrant ligado foram removidos
  por ID exacto; a contagem final de `ai_memory` voltou a 594.

## Testes

| Comando | Resultado |
|---|---|
| `tests/test_phase5d_memory_obsolescence.py` + `tests/test_phase5d_memory_e2e.py` | **18 passed** |
| memory/governance/preferences/context/executive/knowledge/5A/5B/5C | **378 passed** em 60.21 s |
| epistemic, research, world model, outcome learning, planner, runtime robustness | **539 passed** em 134.19 s |
| publication/embedding/document 5B.5 | **95 passed** em 84.71 s |
| governance/auth/budget/write-back | **111 passed** em 4.61 s |

A integração real (`test_phase5d_memory_e2e.py`) usou Qdrant real temporário e
`bge-m3` local, verificou exclusão de stale/futuro, revalidação, tombstone com
contagem residual 0, conflito persistido e idempotência do `consolidate`.
O grupo de 539 testes teve uma segunda execução de 134.19 s (a primeira,
4.90 s) sem alteração de contagem; a diferença é atribuída a contenção/espera
do ambiente local (Qdrant/Ollama), não a uma regressão funcional.

**Nota de ambiente:** uma execução que mistura `test_l3_authorization.py`/
`test_l4_budget.py`/`test_budget_effects.py` com os testes 5B.5 no mesmo
processo herda `AI_RAG=0`/`AI_MEMORY=0`/`AI_DOCUMENTS=0` definidos no import
desses testes e falha 4 factories. Isolados, os dois grupos passam (95 e 111).
Não é uma regressão de 5D; é poluição de ambiente de teste pré-existente.

## Limitações

- **NOT VERIFIED:** SIGKILL/crash entre o recibo `TOMBSTONE_PENDING`, o delete
  do original e a finalização `TOMBSTONED` (o teste cobre falha de delete
  recuperável e retry, não SIGKILL real).
- **NOT VERIFIED:** concorrência multi-processo de `forget`, `revalidate` e
  `consolidate`.
- **NOT VERIFIED:** corpus grande com mais candidatos stale do que a janela
  de retrieval; a filtragem é aplicada depois do ranking Qdrant.
- **NOT VERIFIED:** suite integral e as falhas ambientais Docling legadas.
- **NÃO IMPLEMENTADO:** eliminação física de tombstones/recibos e audit log
  central de memória; `purge` continua a remover o que existe na colecção.
- `review_required` e acções mistas de 5C.2 permanecem fechadas por design.

## Estado operacional

- `AI_KNOWLEDGE_PLANE` OFF.
- Qdrant parado no fim; `bge-m3` descarregado.
- `ai_documents` persistente não tocada; `ai_memory` persistente não tocada.
- Sem push/merge/rebase/cherry-pick/deploy.
