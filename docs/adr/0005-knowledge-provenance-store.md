# ADR 0005 — Proveniência em SQLite, vetores no Qdrant existente

**Estado:** proposto para a Fase 5; não implementado.
**Data:** 2026-11-06.

## Contexto

Memória, documentos e RAG partilham Qdrant + bge-m3 + reranker, mas os metadados
de proveniência/versão/validação estão dispersos em payloads e manifestos JSON.
É necessário linhagem consultável, transacções, unicidade e recuperação após
falha sem introduzir uma segunda vector DB nem um serviço pesado.

## Decisão

1. Metadados transaccionais de conhecimento numa base **SQLite** local, em
   `state/knowledge/knowledge.db`, com WAL e `foreign_keys=ON`.
2. Qdrant continua a ser o índice vetorial; nenhum vetor é duplicado em SQLite.
3. Objectos originais/normalizados ficam no filesystem sob o state root,
   endereçados por hash e protegidos como state.
4. O pipeline faz commit dos metadados antes de publicar o índice; a indexação
   tem estados compensatórios e verificação pós-índice.
5. Registos críticos têm `mac`/`prev_hash` e um `AuditLog` append-only; a
   integridade é verificável mesmo com acesso ao ficheiro SQLite.
6. Postgres só será considerado com multi-tenant real ou requisito de
   concorrência demonstrado.

## Alternativas rejeitadas

- **Só JSON/manifestos:** sem transacções/consultas de linhagem, propenso a
  estados parciais.
- **Postgres agora:** dependência e operação extra sem requisito atual.
- **Segunda vector DB (LanceDB/Chroma/FAISS):** duplica embeddings, isolamento e
  backup; não resolve proveniência.
- **Guardar conteúdo no Qdrant:** dificulta retenção/eliminação e auditoria.

## Consequências

- Uma dependência stdlib, sem serviço novo.
- Necessidade de migração/ida e volta entre payloads actuais e o schema.
- Qdrant e SQLite podem divergir; a verificação de contagem/hash e o estado
  `INDEXING/STALE` são obrigatórios.
- Backup/restore tem de cobrir DB, object store e Qdrant de forma consistente.

## Critérios de reversão

Se SQLite não suportar o volume/concorrência exigidos, migrar para Postgres
mantendo o mesmo contrato lógico; nunca por reset destrutivo dos dados.
