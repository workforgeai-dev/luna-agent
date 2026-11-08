# Suite canónica

## Resultado desta missão

**BLOCKED / NOT RUN.** Não foi executada a suite canónica nesta missão porque o
ambiente não está limpo: AICO está ativa e `qwen3.8:27b-opencode` está
residente no Ollama.

Executar a suite agora produziria uma medição contaminada e violaria a regra de
não correr testes live/modelos em concorrência com AICO.

## Resultado histórico, não reutilizado como novo

A execução anterior, registada em
`evidence/final-integrity-assurance-20261108/logs/integrity-full-suite-final.log`,
terminou:

```
AI_KNOWLEDGE_PLANE=0 python3 -m pytest -q
11 failed, 8768 passed, 96 skipped, 3473 subtests passed
exit code 1
1106.44 s (0:18:26)
```

Classificação histórica das falhas:

- 5 ambientais: `bge-m3`, Qdrant, cache fastembed BM25;
- 5 transientes sob carga: 2 P1C e 3 SQLi, que passaram isoladamente;
- 1 E2E de equipa: `messages=[]`, agora com diagnóstico estático em
  `TEAM-E2E-DIAGNOSIS.md`.

Esta tabela é histórica. Não é uma execução nova e não valida o ambiente atual.

## O que falta para uma suite limpa

1. AICO sem sessão que dependa do Ollama.
2. Nenhum modelo de AICO residente.
3. Dependências isoladas para BGE/Qdrant/fastembed ou classificação explícita
   de que essas falhas continuam ambientais.
4. Executar a suite completa e registar exit code, tempos, skips e tracebacks.
5. Não converter falhas em skips.
