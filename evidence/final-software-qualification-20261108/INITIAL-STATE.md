# Initial state and environment

Data: 2026-11-08.

## Git

- Projeto: `/home/elromeu/ai-worktrees/luna2-final-reliability`
- Branch: `evolution/luna2-final-reliability`
- Base: `6cc409e170782364954003411824b9d89eb0849b`
- HEAD inicial: `32243d7cde456df6215c2262112a710cd8475652`
- Worktree inicial: limpo; sem staged/unstaged de terceiros.
- Manifesto anterior `evidence/team-e2e-final-qualification-20261108/SHA256SUMS`:
  verificado com sucesso.

## Recursos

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

O harness live recusou a execução:

```
REFUSE: outro modelo carregado: "name":"qwen3.8:27b-opencode"
exit=2
```

Não foi descarregado nem substituído qualquer modelo. AICO não foi
interrompida, Ollama não foi reiniciada e D17, `/mnt/cofre`, Qdrant e coleções
persistentes não foram tocados.

## Decisão

Os testes live e a suite canónica limpa ficam **BLOCKED** enquanto AICO usar o
Ollama e o modelo residente não for `qwen3.6:35b-a3b`.
