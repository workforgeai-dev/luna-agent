# Revisão independente

## Execução

Foi usado um subagente `review` em sessão separada, read-only, com instruções
para não editar, não correr modelos Ollama, não tocar em AICO/Qdrant e produzir
findings próprios. A revisão inicial cobriu o commit `3adeb2b` contra
`8d7b6f5`; a re-review cobriu `8ef4c7e` contra `3adeb2b`.

## Veredicto da revisão

- Revisão inicial: **PARTIALLY VERIFIED**.
- Após correção e re-review: **VERIFIED** para o diff e os testes TOCTOU.
- A revisão global do núcleo de delegação continua **PARTIALLY VERIFIED**:
  o revisor não auditou integralmente autorização, executor, planner e
  agregação parent; auditou o diff de integridade e áreas adjacentes.

## Findings

### MEDIUM-1 — resolvido

Entregáveis em subpasta perdiam o caminho B porque a verificação TOCTOU lia
`working_directory/target`, enquanto o caminho A usava `_localizar_alvo`.
Corrigido no commit `8ef4c7e`; o teste `TestStrictSubpasta` confirma o caminho
B em `out/report_a.md`. O revisor confirmou empiricamente que o teste falhava
antes e passa depois.

### LOW-1 — resolvido

O teste de corrida usava o mesmo ficheiro como workspace e cópia selada, pelo
que a rejeição ocorria no check do SHA da cópia, não no recheck `after`.
Corrigido: a cópia é separada e o callback altera o workspace; o teste só passa
por causa do `after`.

### LOW-2 — aceite/documentado

A âncora é um prefixo SHA-256 de 16 hex (64 bits). É adequada a corrupção e
escrita acidental; não resiste a um adversário que possa forjar colisões de 64
bits. Herdado do desenho anterior; não justifica alterar o contrato nesta
missão.

### LOW-3 — defesa em profundidade

O guard de `task_id` é ignorado se o campo for vazio. O fluxo real
`register_file` exige `task_id`, pelo que não é explorável no caminho normal;
índices legados ficam numa limitação documentada.

### INFORMATIONAL

- Regras de conteúdo dependentes de `fonte` podem não ter caminho B; ficam em
  PARTIAL, não em falso VERIFIED.
- O oráculo determinístico tem hash igual nos três runs por ter o mesmo output;
  não é uma reutilização indevida do runtime.
- A suite tem cinco falhas ambientais e uma E2E não determinada.

## Limitações da revisão

O revisor não executou a suite canónica completa, não correu Ollama/Qdrant nem
repetiu a prova live. A sua revisão é independente em contexto, mas não
substitui uma auditoria externa humana de todo o sistema.
