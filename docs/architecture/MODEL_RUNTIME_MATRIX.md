# MODEL RUNTIME MATRIX — 2026-09-21 (síntese auditada)

Fonte primária: `MODEL-CATALOG.json` v4 (30 entradas, fonte BENCH/PROSPECT em cada uma) +
manifests reais do Ollama em `~/ai/.cache/ollama/manifests` (lidos nesta auditoria).
Runtime: Ollama 0.34 + Vulkan + iGPU 8060S, KV f16, FA=1, keep_alive 20m, max 3 modelos.

## Slots de produção (o que realmente corre, com a cadeia de decisão)
| Slot (config) | Modelo actual | Status catálogo | Medição (BENCH 2026-09-18/19, host real) | Nota |
|---|---|---|---|---|
| GENERAL / PLANNING / CODING / HEAVY | `qwen3.6:35b-a3b` (MoE A3B, Q4_K, 22 GB) | PRIMARY | 78.9 tok/s frio, 75.5 quente, prompt 469 tok/s | SWE-bench 73.4% (oficial); nenhum candidato 2026 bateu dentro do footprint |
| SECURITY | `cy4k` (CyberStrike 35B Q4_K, 29 GB) | PRIMARY | warm TTFT 0.67s, 57-61 tok/s | frio 15.4s — manter quente em sessões de segurança; Q6_K manual-only (OOM) |
| VISION | `qwen3-vl:8b` (config) | SECONDARY | 41.3 tok/s, leitura de texto 3/3+1/1 | ⚠ drift: catalog-PRIMARY é `qwen3-vl:30b-a3b` (MoE, 63-68 tok/s) mas NÃO está nos manifests do disco — produção usa o 8b via config (precedência config>catálogo funciona, mas o PRIMARY declarado não é executável hoje) |
| EMBED | `bge-m3` (fp16, 3 GB) | PRIMARY | local; Qdrant/sparse/rerank no UM790 | ONE RAG / ONE MEMORY |
| STT | `faster-whisper` small (int8) | PRIMARY | 0.28x tempo-real CPU | tiny/base erram palavras |
| TTS PT-PT | `piper` voz tugão | EXPERIMENTAL | RTF 0.26 | pendente decisão de licença do motor (GPL-3.0) antes de PRIMARY |
| Fallback rápido | `qwen3:4b` | SECONDARY | 72.5 tok/s, 2.5 GB | chat trivial / máquina carregada |

## Alternativas medidas e mantidas
- `gpt-oss:20b` (MXFP4) GENERAL SECONDARY: correcto, 45 tok/s, licença limpa, lineage
  independente — reserva de diversidade.
- `qwen3-coder:30b` CODING SECONDARY: 77.2 tok/s quente (o mais rápido), não promovido
  (o geral serve planner+executor com um modelo quente só).
- `Foundation-Sec-8B-Instruct` SECURITY SECONDARY: paridade de acerto com cy4k, 8.5 GB,
  ~4x mais rápido a carregar — candidato a co-primary p/ triagem.
- `Foundation-Sec-8B-Reasoning` SPECIALIST: correcto mas verboso (CoT sempre).

## Rejeições com causa medida (não apagar: são a memória de decisão)
WhiteRabbitNeo-V3 (falso-positivo SQLi em query benigna) · Muse Glimmer 30B (stop-token
quebrado no Ollama 0.34, CoT descontrolado) · qwen3.8:27b e gemma3:27b e qwen3-vl:32b
(densos: 3.5-8x mais lentos na iGPU, qualidade igual — throughput correlaciona com
parâmetros ACTIVOS, não totais) · qwen3-coder-30b-a3b (SWE-bench inferior ao baseline) ·
qwen3-next:80b (50 GB, NOT VIABLE em ambas as máquinas) · espeak-ng (PT-PT ininteligível
em round-trip) · Kokoro (sem voz pt-PT).

## Gaps de modelo (honestos)
- CODING: sem candidato 2026 que bata qwen3.6 sem CUDA (candidatos rejeitados por
  evidência publicada, não descarregados — regra "não descarregar só para rejeitar").
- CONTENT-VIDEO e CONTENT-3D: GAP confirmado para este hardware (ecossistema CUDA-only;
  WATCH: trellis.cpp, wan2.2 — não medidos).
- CONTENT-IMAGE/EDIT: medidos no UM790 (sd.cpp+Vulkan) mas RETIRED do core na M23.2.

## Drift e acções pendentes (P2)
1. `qwen3-vl:30b-a3b` declarado PRIMARY mas ausente dos manifests → re-pull ou rebaixar
   entrada do catálogo (nunca editar à mão sem BENCH — regra do próprio catálogo).
2. Re-bench geral (`experiments/bench_model.sh`) recomendado: medições de 2026-09-18/19
   precedem as missões M30-M33; nenhuma alteração de modelo desde então.
