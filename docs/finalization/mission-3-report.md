# LUNA — Missão 3: relatório

Base: `34f181f`. Branch `evolution/agentic-master-2026-09-28`. Sem push/merge/deploy.

## Resultado por objetivo

| # | Objetivo | Estado |
|---|---|---|
| 1 | Fallback PRIMARY→SECONDARY (lógica) | VERIFIED — 70 testes + 8 subtests |
| 1b | Fallback real com SECONDARY instalado | **BLOCKED** — nenhum SECONDARY GENERAL instalado |
| 2 | Execução multiagente `--team` | **VERIFIED** — 2 tarefas reais com prova no disco |
| 2b | Controlos negativos (sem falso sucesso) | VERIFIED — 2 tarefas terminam `INCOMPLETE` |
| 3 | Persistência do Qdrant | **VERIFIED** — restart controlado + CRUD em coleção isolada |
| 3b | Arranque automático do Qdrant | PREPARADO, não ativado (autorização) |
| 4 | Benchmarks | VERIFIED — frio/quente, TTFT, 128/256 tokens, VRAM |
| 5 | Verificação independente dos resultados | VERIFIED — 30 testes; positivo e negativo reais |
| 6 | Testes de tempo SQLi / perfil de energia | BLOCKED — alteração de sistema exige autorização |

## Causas raiz

1. **Lentidão do modelo (missão 1):** pressão de memória com dois modelos grandes residentes
   (22 GB + 10 GB), não GPU, quantização ou configuração. Com um modelo de cada vez, o custo é
   carregamento (4,8 s / 12,6 s) e não geração (44 / 74 tok/s).
2. **Testes de tempo SQLi:** governor `powersave` (~1,9 GHz). O mesmo teste passa a ~3,1 s com
   o CPU livre segundo o registo do autor; medimos 4,47 s com tecto 4 s. Não é regressão.
3. **Qdrant em baixo:** container parado por SIGTERM há 12 dias, sem política de reinício.

## Evidência

Ver `mission-3-evidence.json` e `10h-progress.md`. Artefactos com sha256 em
`state/finalization-smoke/`.

## Limitações

- A troca real de modelo para um SECONDARY não foi exercitada (sem modelo instalado).
- Revisão de segurança do delta r4j/r4k continua **aberta** (declarada incompleta no próprio
  `.claude/NOTAS.md`); esta missão não a fechou.
- Os testes de desempenho continuam condicionados pelo perfil de energia.

## Próximo passo

1. Autorizar `ollama pull qwen3:4b` e validar a troca real de modelo.
2. Autorizar `powerprofilesctl set performance` para a suite a verde (experiência controlada
   documentada, com restauro do perfil).
3. Fechar a sec-review do delta r4j/r4k.
