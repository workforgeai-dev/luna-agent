# Ambiente da qualificação live

Data: 2026-11-08.

## Repositório

- Projeto: `/home/elromeu/ai-worktrees/luna2-final-reliability`
- Branch: `evolution/luna2-final-reliability`
- Base: `6cc409e170782364954003411824b9d89eb0849b`
- HEAD confirmado: `3d981d126465ec384c9f6e45b21e1cf8b0cddc00`
- Worktree no início: limpo; sem alterações locais de outros trabalhos.
- Manifesto anterior `evidence/final-integrity-assurance-20261108/SHA256SUMS`:
  `sha256sum -c` com todos os ficheiros verificados.

## Estado dos recursos

| Recurso | Estado observado |
|---|---|
| AICO | ativo; missão `mission_c` em curso |
| Ollama | ativo |
| Modelo residente | `qwen3.8:27b-opencode` |
| Digest residente | `2aaaba0e05f5e691ac074c810676d5e1a1bb065a5a206dd90e0f4a2987df3dc0` |
| Modelo pretendido para live | `qwen3.6:35b-a3b` |
| Digest de `qwen3.6` instalado | `096fdbd02fe620fc10cbeb6537e080f8041aece851e5d696aed024d4f70f2e47` |
| Quantização | `Q4_K_M` |
| Qdrant | indisponível em `127.0.0.1:6333` (`http=000`) |
| `AI_KNOWLEDGE_PLANE` | `0` |

O harness live foi executado apenas para provar a recusa do gate:

```
bash evidence/final-delegation-closure-20261108/tools/run_live_proof.sh /tmp/opencode/luna-live-probe 1
REFUSE: outro modelo carregado: "name":"qwen3.8:27b-opencode"
exit=2
```

Log: `logs/live-harness-refusal.log`.

## Decisão

A qualificação live não pode ser executada sem violar o gate: há uma sessão
AICO ativa e o modelo residente não é `qwen3.6:35b-a3b`. Não foi descarregado
nem substituído nenhum modelo, não se reiniciou Ollama e não se tocou em AICO,
D17, `/mnt/cofre`, Qdrant ou coleções persistentes.

A missão fica **BLOCKED** para os testes live e para a suite em ambiente limpo.
As únicas verificações realizadas são read-only ou de análise de código.

## Condições para desbloquear

1. AICO sem sessão que use o Ollama.
2. Nenhum modelo diferente de `qwen3.6:35b-a3b` residente.
3. `qwen3.6:35b-a3b` disponível com o digest acima.
4. Qdrant e cache fastembed preparados em instância/cache isolados, se a suite
   canónica for repetida.
5. Workspaces temporários fora do estado persistente.
