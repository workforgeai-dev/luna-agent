# Environment

## Verificação read-only

- Repositório confirmado como LUNA 2.0.
- Branch e base confirmadas no `INITIAL-STATE.md`.
- AICO presente e ativa.
- `qwen3.8:27b-opencode` residente no Ollama.
- `qwen3.6:35b-a3b` instalado, não residente.
- Qdrant indisponível.
- `AI_KNOWLEDGE_PLANE=0`.

## Configuração live exigida

- Modelo: `qwen3.6:35b-a3b`
- Digest: `096fdbd02fe620fc10cbeb6537e080f8041aece851e5d696aed024d4f70f2e47`
- Endpoint: Ollama local usado pelo harness existente.
- Workspaces temporários isolados.
- Nenhuma coleção persistente.
- `AI_KNOWLEDGE_PLANE=0`.

## Bloqueio

A execução live falha o gate antes de qualquer inferência:

```
REFUSE: outro modelo carregado: "name":"qwen3.8:27b-opencode"
exit=2
```

Log: `logs/live-harness-refusal.log`.

## Condições de desbloqueio

1. AICO termina ou deixa de usar o Ollama.
2. `qwen3.8` deixa de estar residente.
3. `qwen3.6:35b-a3b` pode ser carregado sem afetar outra sessão.
4. Dependências da suite estão disponíveis em instâncias isoladas.
