# Environment

Data: 2026-11-08.

## Repositório

- Projeto: `/home/elromeu/ai-worktrees/luna2-final-reliability`
- Branch: `evolution/luna2-final-reliability`
- Base: `6cc409e170782364954003411824b9d89eb0849b`
- HEAD inicial: `827fa2cc334fadca295fe28626075f60d239b828`
- Manifesto anterior: verificado com `sha256sum -c`.
- Worktree inicial limpo.

## Estado dos recursos

| Recurso | Estado |
|---|---|
| AICO | ativa; suite de missões em curso |
| Ollama | ativo |
| Modelo residente | `qwen3.8:27b-opencode` |
| Digest residente | `2aaaba0e05f5e691ac074c810676d5e1a1bb065a5a206dd90e0f4a2987df3dc0` |
| Modelo live pretendido | `qwen3.6:35b-a3b` |
| Digest pretendido | `096fdbd02fe620fc10cbeb6537e080f8041aece851e5d696aed024d4f70f2e47` |
| Qdrant | indisponível (`http=000`) |
| `AI_KNOWLEDGE_PLANE` | `0` |

## Gate

O harness recusou a execução live:

```
REFUSE: outro modelo carregado: "name":"qwen3.8:27b-opencode"
exit=2
```

Log: `logs/live-harness-refusal.log`.

Não foi descarregado nem substituído qualquer modelo. AICO não foi interrompida,
Ollama não foi reiniciado e D17, `/mnt/cofre`, Qdrant e coleções persistentes
não foram tocados.

## Fases

- Análise determinística: executada.
- E2E real: BLOCKED.
- Live 3/3: BLOCKED.
- Suite canónica: BLOCKED.
- Revisão independente: executada no âmbito estático.

## Desbloqueio

Sem AICO ativa, sem `qwen3.8` residente, com `qwen3.6:35b-a3b` disponível e
dependências de suite isoladas.
