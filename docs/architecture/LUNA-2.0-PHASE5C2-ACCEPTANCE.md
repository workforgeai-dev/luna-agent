# LUNA 2.0 — Phase 5C.2 Final Acceptance

**Decisão:** `PARTIAL — ACCEPTED WITH DOCUMENTED LIMITATIONS`.

A Phase 5C.2 é aceite como base técnica para a fase seguinte, sem expansão
adicional de 5C.2. Não é declarada totalmente verificada.

## Evidência de aceitação

- Governance suite: 18 passed.
- Core governance/5A/5B/5B-R/publication/embedding + real republish E2E:
  **210 passed** in 115.71s.
- Directed policy/auth/runtime/budget/write-back/audit: **312 passed,
  28 subtests** in 43.76s.
- E2E real `republish_required`: **1 passed** in 3.28s:
  - documento sintético, binding real, `bge-m3`, Qdrant temporário;
  - ponto exato removido;
  - deteção de `republish_required`;
  - reparação via `PublicationOrchestrator.repair_missing`;
  - count/IDs/payloads restaurados;
  - replay `already_completed`, sem efeitos adicionais;
  - coleção temporária removida.

## Accepted limitations

- SIGKILL em todas as fronteiras de operação: **NOT VERIFIED**.
- Concorrência multi-processo abrangente e leases de processos mortos:
  **NOT VERIFIED**.
- E2E persistente integral de todos os comandos CLI mutáveis: **NOT VERIFIED**.
- Count proof em todas as variantes de delete: **PARTIALLY VERIFIED**.
- Eliminação física integral de proveniência/AuditLog: **NOT IMPLEMENTED**,
  retenção explícita.
- `review_required` e ações mistas: mantidas bloqueadas por design.
- Crash injection completo e suíte integral: **NOT RUN**.
- Core 210 inclui o E2E real; a suite completa não foi executada.

## Security position

- `ProjectBinding` mantém autoridade.
- Operações e leases têm MAC; acquire/release verificam-no.
- Replay de plano concluído não repete efeitos.
- Recovery fail-closed não promove estados ambíguos.
- Delete usa identidade exata e verifica scan/IDs.
- `repair_missing` reutiliza o run VERIFIED, o provider e o verificador
  existentes; não cria READY nem altera o lifecycle SQLite.
- `AI_KNOWLEDGE_PLANE` permanece OFF; sem documentos reais.

## Persistent state

- `ai_documents`: 0 pontos, schema 1024/Cosine e índices intactos.
- `ai_memory` 594, `ai_skills` 16 854, `kb_hybrid` 25 703, `m35_skills` 64.
- Qdrant parado no fim; Ollama permaneceu ativo com `bge-m3` descarregado.
- Nenhuma coleção persistente alterada; nenhuma coleção temporária residual.

## Recomendação

Avançar para a próxima fase do plano LUNA, sem criar 5C.2.1/5C.2.2. As
limitações acima devem ser tratadas no âmbito dessa fase, não como novos ciclos
de hardening da Phase 5C.2.
