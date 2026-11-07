# LUNA 2.0 — Phase 5C.2 Durable Operations

**Estado:** PARTIAL — modelo durável de operações, planos persistentes,
recovery limitado e CLI implementados; republish APPLY, crash injection
completo e E2E persistente mutável continuam por demonstrar.

## 1. Durable operation model

`knowledge_operations` é criada de forma aditiva no SQLite existente. Cada
registo tem:

- `op_id`, tipo, projeto, binding/geração, documento/versão;
- payload canónico (sem texto documental/segredos);
- estado explícito, progresso, tentativas, erro, timestamps, expiração;
- MAC protegido pela chave do state root.

Estados usados: `AUTHORIZED`, `PLANNED`, `APPLYING`, `COMPLETED`,
`RECOVERY_REQUIRED`, `FAILED`.

Operações integradas:

- `document.revoke`;
- `document.delete`;
- `reconciliation.plan`.

O MAC é validado em leitura/transição; registos alterados são recusados.

## 2. Revoke/delete

- revoke: intento durável antes da mutação; `INVALIDATED`/`FAILED`; operação
  finalizada com auditoria.
- delete: identidades exatas de publication runs, limpeza Qdrant por filtro de
  seis chaves, chunks SQLite exatos quando `physical_content`.
- Document/version/audit permanecem como evidência; não há eliminação física de
  proveniência completa.
- Repetição é idempotente; delete cria operação com lista exata de runs para
  recovery.

## 3. Recovery

`recover_operations(binding, limit, qdrant)`:

- lista operações incompletas do projeto;
- valida MAC/binding/geração;
- revoke é reaplicado idempotentemente;
- delete reaplica revogação, Qdrant por identidade exata e chunks quando
  aplicável;
- planos ficam `RECOVERY_REQUIRED` e exigem APPLY explícito;
- operações não suportadas ficam explícitas, nunca convertidas em sucesso.

Não há testes SIGKILL completos de deleção/recovery.

## 4. Reconciliation plans

`reconciliation.plan` é persistido como operação `PLANNED`. O plano contém
`operation_id`, source fingerprint, IDs exatos, ações, expiração e fingerprint.
`apply_reconciliation_plan`:

- recupera a operação durável;
- recusa plano sem operação, fingerprint inválido, expirado, cross-project ou
  source fingerprint alterado;
- recusa planos com ações não-destrutivas;
- apaga exatamente `delete_point`, verifica ausência e mede deleções reais;
- marca `COMPLETED`; replay devolve `already_completed` sem repetir efeitos;
- `review_required` e `republish_required` nunca são aplicados.

## 5. CLI

Adicionado:

```text
ai documents operation-status <op_id> --binding ...
ai documents operations-list --binding ...
ai documents recover inspect --binding ...
ai documents recover apply --binding ...
ai documents reconcile inspect|plan|apply --binding ...
```

Sem `--force`; binding obrigatório; sem conteúdo privado nos outputs.

## 6. Limitações

- `republish_required` tem `apply_republish_plan` via `PublicationOrchestrator`
  com chunks fornecidos pelo caller e verificação de IDs; ainda não tem E2E
  persistente da CLI contra Qdrant real.
- Não há crash injection real entre todos os passos.
- Não há E2E persistente dos comandos mutáveis contra Qdrant real.
- Não há prova de count em todos os caminhos de delete; plan APPLY verifica
  IDs/scan.
- Não há eliminação física de provenance/audit; retenção explícita.
- Recovery não usa leases distribuídos; concorrência multi-operador não
  demonstrada.
- `AI_KNOWLEDGE_PLANE` OFF; sem documentos reais.
