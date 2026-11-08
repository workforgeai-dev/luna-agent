# Prova live STRICT 3/3

## Resultado

**BLOCKED.** Nenhuma execução live foi realizada nesta missão.

## Motivo

O gate de segurança do harness recusou a execução:

```
REFUSE: outro modelo carregado: "name":"qwen3.8:27b-opencode"
exit=2
```

A sessão AICO estava ativa e `qwen3.6:35b-a3b`, o modelo da prova, não estava
residente. Não foi permitido descarregar o modelo de AICO, reiniciar Ollama ou
alterar configurações globais.

## O que não foi produzido

Não existem, nesta missão:

- Task IDs novos;
- Run IDs novos;
- artefactos de execução live;
- hashes de artefactos live;
- referências de evidência live;
- resultados de oráculo live.

Não foram copiados Task IDs, artefactos, hashes ou oráculos históricos para
esta diretoria.

## Evidência histórica, não reutilizada

A prova 3/3 anterior pertence a `8d7b6f5` e usou:

- `f2225179cfa7`
- `2ff873a3022d`
- `f5a0c1cb45a9`

Esses resultados são referência histórica e **não** são prova do HEAD
`3d981d1`. O relatório anterior e os respetivos hashes permanecem intactos em
`evidence/final-delegation-closure-20261108/`.

## Requisitos por execução que ficaram por cumprir

1. Criação de parent.
2. Planeamento e delegação real.
3. Três folhas distintas.
4. Uma operação efetiva por folha.
5. Ausência de escritas cruzadas.
6. Verificação individual.
7. Dois caminhos STRICT.
8. Agregação parent.
9. Summary com referências.
10. Resultado coerente.
11. Estados finais consistentes.
12. Oráculo independente por execução.

Nenhum destes itens foi classificado como verificado nesta missão.

## Como desbloquear

Executar três runs independentes com:

```bash
AI_KNOWLEDGE_PLANE=0
AI_MODEL_GENERAL=qwen3.6:35b-a3b
```

num ambiente sem AICO e sem outro modelo residente, com o harness real
`evidence/final-delegation-closure-20261108/tools/run_live_proof.sh`.
