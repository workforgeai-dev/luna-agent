# Live delegation 3/3

## Resultado

**BLOCKED.** Nenhuma execução live foi realizada nesta missão.

AICO está ativa e o Ollama tem residente `qwen3.8:27b-opencode`. O harness
recusa executar com outro modelo residente ou com AICO ativa.

```
REFUSE: outro modelo carregado: "name":"qwen3.8:27b-opencode"
exit=2
```

Log: `logs/live-harness-refusal.log`.

## Modelo

- Pretendido: `qwen3.6:35b-a3b`
- Digest: `096fdbd02fe620fc10cbeb6537e080f8041aece851e5d696aed024d4f70f2e47`
- Quantização: `Q4_K_M`
- Residente incompatível: `qwen3.8:27b-opencode`
- Digest: `2aaaba0e05f5e691ac074c810676d5e1a1bb065a5a206dd90e0f4a2987df3dc0`

## Runs

Nenhum run novo. Não existem:

- Task ID;
- Run ID;
- artefactos;
- hashes;
- referências STRICT;
- resultados de oráculo.

Não foram reutilizados `f2225179cfa7`, `2ff873a3022d`, `f5a0c1cb45a9` nem
qualquer resultado histórico.

## Requisitos pendentes

1. Parent criado.
2. Delegação real.
3. Três folhas.
4. Uma operação por folha.
5. Sem escritas cruzadas.
6. Verificação individual.
7. Dois caminhos STRICT.
8. Summary com referências.
9. Agregação parent.
10. `COMPLETED`.
11. Oráculo positivo por run.

## Desbloqueio

Executar três runs no HEAD final com `AI_KNOWLEDGE_PLANE=0`, sem AICO e sem
`qwen3.8` residente, usando o harness de delegação e oráculo independente.
