# Baseline — LUNA 2.0 integrity assurance

Data da missão: 2026-11-08.

## Repositório

- Projeto: `/home/elromeu/ai-worktrees/luna2-final-reliability`
- Branch: `evolution/luna2-final-reliability`
- Base: `6cc409e170782364954003411824b9d89eb0849b`
- HEAD inicial confirmado: `8d7b6f5b8a4f0cb9e1afcce66383d9ad2230fef5`
- Worktree inicial: limpo; sem alterações locais de outros trabalhos.
- Código/testes herdados: `8e9303b5855cfc9e45d43221b7601a58654707a7`
- Contexto da agregadora herdado: `715db75f60f5114a753024b5c65e949e8755e589`

## Ambiente observado

- `AI_KNOWLEDGE_PLANE=0` preservado.
- Qdrant: indisponível (`127.0.0.1:6333` recusou ligação).
- Ollama: ativo; no início da missão estava residente `qwen3.8:27b-opencode`,
  usado por uma sessão AICO ativa.
- `qwen3.6:35b-a3b` não foi carregado nem substituído durante a auditoria.
- A sessão AICO não foi interrompida, administrada nem alterada.
- Nenhuma operação em AICO, D17, `/mnt/cofre` ou coleções persistentes.

## Invariantes em análise

| Invariante | Implementação | Teste existente | Lacuna identificada | Risco |
|---|---|---|---|---|
| Caminho A lê o workspace e fixa SHA curto | `validation.content_checks` / `_content_source` | `test_strict_independent_evidence`, `test_fase5_multi_step` | Nenhum isoladamente | Falso negativo por ficheiro alterado |
| Caminho B lê a cópia selada | `validation.artifact_content_evidence` | novos testes TOCTOU | Não verificava o workspace atual nem os bytes da cópia | Evidência obsoleta aceite |
| Dois caminhos independentes para HIGH | `verification.verify_criterion` | testes STRICT | Depende de B emitir evidência | STRICT degrada para PARTIAL, não para falso VERIFIED |
| Identidade da task no artefacto | `ArtifactStore.register_file(task_id=...)` | novos testes | `artifact_content_evidence` não comparava `task_id` | Reutilização entre execuções |
| Confinamento ao workspace | `_workspace_bytes`, `_localizar_alvo`, `realpath`/`commonpath` | `test_fase5_multi_step` | Nenhum demonstrável | Path traversal / symlink |
| Agregação parent e summary obrigatório | `hierarchy.close_parents`, parser de referências | `test_m28_hierarchy`, `test_strict_independent_evidence` | Nenhum nesta missão | Parent aceitar summary incompleto |
| Suite canónica | `pytest` completa | `integrity-full-suite-final.log` | Seis falhas externas / E2E | Suite não pode ser PASS |

## Estado posterior

- Commits desta missão: `3adeb2b` (rejeição de evidência obsoleta),
  `8ef4c7e` (preservar alvos em subpasta).
- O relatório final e o manifesto SHA256 registam o estado após a suite final.
