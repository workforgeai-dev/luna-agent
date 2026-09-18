# MODEL-CATALOG (missão §38)

Fonte de dados do broker: **`MODEL-CATALOG.json`** (estruturada, validada por
`agent/catalog.py`). Este documento é a vista legível da mesma matriz — para
alterar modelos, edita o JSON (o markdown segue-o).

Data: 2026-09-18 (validação no host real) · versão do catálogo: 2

## Matriz factual (§21)

| CAPABILITY | MODEL | NODE | QUANT | LATENCY (medida) | MEM | QUALITY / USE | STATUS | FONTE |
|---|---|---|---|---|---|---|---|---|
| GENERAL/CODING/DATA/DOCS/OPS/RESEARCH/PLANNING | `qwen3.6:35b-a3b` | LAPTOP | Q4_K | cold 14.6s/256 tok · warm 3.5s · 78.9 tok/s gen frio, 75.5 quente · prompt 469 tok/s | 22GB | bateria next-gen: facto verificável PASS, JSON estruturado PASS; planner/executor de jobs reais PASS — modelo geral da plataforma: reasoning, coding, data, docs, ops | **PRIMARY** | BENCH 2026-09-18 (host real, laptop Strix Halo 58GB, Ollama 127.0.0.1:11434) |
| SECURITY | `cy4k:latest` | LAPTOP | Q4_K | cold TTFT 15.4s (load 30GB) · warm TTFT 0.67s · 57.3 tok/s gen | 29GB | triagem de log com SQLi identificada correctamente (bateria next-gen, REAL) — segurança: triagem, análise de log/payload. Arranque a frio caro (15s) — manter quente em sessões de segurança | **PRIMARY** | BENCH 2026-09-18 (host real, laptop Strix Halo 58GB, Ollama 127.0.0.1:11434) |
| VISION | `qwen3-vl:8b` | LAPTOP | Q4/Q8 | cold 10.1s · warm 6.4s · 41.3 tok/s gen · descrição de frame 640x360 em 6-12s | 7GB | lê texto em imagem: 3/3 frames de vídeo e 1/1 imagem isolada, sem erro — visão: frames, screenshots, diagramas; base da compreensão de vídeo (tool image_describe) | **PRIMARY** | BENCH 2026-09-18 (host real, laptop Strix Halo 58GB, Ollama 127.0.0.1:11434) |
| RAG/MEMORY/DOCUMENTS-INDEX | `bge-m3` | LAPTOP(embed)+UM790(Qdrant/sparse/rerank) | fp16 | embed local; Qdrant/rerank via túnel UM790 | 3GB | híbrido denso+sparse+rerank validado (doctor 11 checks) — ONE RAG / ONE MEMORY (§10) — nenhuma segunda vector DB | **PRIMARY** | BENCH: DOCS/BASELINE-FINAL.md |
| CODING | `qwen3-coder-next:80b-a3b` | UM790 | Q4_K | por medir no UM790 (não instalar no laptop: ~48GB disco/~51GB RAM) | 48GB | SWE-rebench jan-2026: líder open-weight (40.0%); MoE 80B-A3B, ctx 256K — CANDIDATO coding no UM790: só passa a PRIMARY depois de bench_model.sh | EXPERIMENTAL | PROSPECT: SWE-rebench 2026-01 + unsloth.ai/docs/models/qwen3-coder-next / 2026-09-18: NÃO avaliado — sem backend no host (ComfyUI ausente, sem torch/ROCm) e UM790 fora da rede |
| CONTENT-IMAGE/IMAGE-EDIT | `qwen-image-edit-2511-gguf-q4` | UM790 | Q4_K_M GGUF | por medir (ComfyUI API mode no MEDIA WORKER) | 14GB | referência local de image edit com texto; ~14GB por comunidades — CANDIDATO image gen/edit: Qwen-Image-2.0 é API-only (sem open weights) | EXPERIMENTAL | PROSPECT: localaimaster.com 2026-08 + reddit r/StableDiffusion guias / 2026-09-18: NÃO avaliado — sem backend no host (ComfyUI ausente, sem torch/ROCm) e UM790 fora da rede |
| CONTENT-VIDEO/AUDIO-SYNC | `ltx-2` | UM790 | fp8/gguf | por medir; classe 16GB referida para variantes | 16GB | áudio+vídeo sincronizados num passe; integração ComfyUI oficial — CANDIDATO vídeo: medir primeiro (Wan2.2 14B ~65-80GB descartado p/ consumer) | EXPERIMENTAL | PROSPECT: ltx.io/blog open-source-video 2026-07 + docs.comfy.org / 2026-09-18: NÃO avaliado — sem backend no host (ComfyUI ausente, sem torch/ROCm) e UM790 fora da rede |
| CONTENT-STT/TRANSCRIBE | `faster-whisper` | LAPTOP | int8 | tiny 1.0s · base 1.2s · small 2.0s para 7.3s de áudio (CPU int8) — small = 0.28x tempo-real | 1GB | small: frase completa correcta; base/tiny erram palavras ('lazy dog'->'laser dog'); tom puro devolve 0 segmentos (não alucina) — STT local (media_transcribe). Default small; tiny/base só quando a velocidade importa mais que a exactidão | **PRIMARY** | BENCH 2026-09-18 (host real, laptop Strix Halo 58GB, Ollama 127.0.0.1:11434) |
| CONTENT-TTS | `kokoro-82m` | LAPTOP | fp32/fp16 | tempo real em CPU (82M params) | 1GB | TTS leve multi-voz 20+ línguas; pt-Br disponível (pt-PT verificar) — CANDIDATO TTS local; CosyVoice fica WATCH (pesado p/ utilidade actual) | EXPERIMENTAL | PROSPECT: r/LocalLLaMA Best Audio Models 2026-02 / 2026-09-18: NÃO avaliado — sem backend no host (ComfyUI ausente, sem torch/ROCm) e UM790 fora da rede |
| CONTENT-3D | `hunyuan3d-2` | UM790 | fp16 | por medir; shape generation + texturing | 16GB | image->3D com Blender addon/API; integração ComfyUI workflow — CANDIDATO 3D (§18): experimentar em ~/ai/experiments antes de promover | EXPERIMENTAL | PROSPECT: github.com/Tencent-Hunyuan/Hunyuan3D-2 + comfy.org workflows / 2026-09-18: NÃO avaliado — sem backend no host (ComfyUI ausente, sem torch/ROCm) e UM790 fora da rede |
| CODING | `qwen3-coder:30b` | LAPTOP | Q4_K | cold TTFT 6.2s · warm TTFT 0.02s · 77.2 tok/s gen (o mais rápido a quente) | 19GB | escreveu slugify() e corrigiu bug off-by-one; ambos verificados por asserts executados — alternativa de coding; NÃO promovido: o geral passou os mesmos testes ao mesmo custo e serve também planner (um modelo quente em vez de dois) | **SECONDARY** | BENCH 2026-09-18 (host real, laptop Strix Halo 58GB, Ollama 127.0.0.1:11434) |
| GENERAL | `qwen3:4b` | LAPTOP | Q4_K | cold 5.7s · warm 3.6s · 72.5 tok/s gen | 3GB | não testado em tarefas agénticas; 2.5GB de RAM — fallback leve para máquina carregada ou chat trivial | **SECONDARY** | BENCH 2026-09-18 (host real, laptop Strix Halo 58GB, Ollama 127.0.0.1:11434) |
| SPEECH_TTS | `espeak-ng` | LAPTOP | n/a | <0.1s por frase (formant synthesis, CPU) | 0GB | EN: round-trip TTS->STT recupera o texto exacto. PT-PT: falha o round-trip (ininteligível para o whisper) — gap real de TTS em português — áudio de teste determinístico nas baterias; não serve para entregáveis | EXPERIMENTAL | BENCH 2026-09-18 (host real, laptop Strix Halo 58GB, Ollama 127.0.0.1:11434) |

## Como estes números foram obtidos

`experiments/bench_model.sh <modelo>` (Ollama `/api/generate` em streaming: TTFT,
tok/s frio e quente) e `tests/next_generation_benchmark/run.py` (qualidade com
validação objectiva: asserts executados no código gerado, texto lido de imagens
comparado com o conteúdo conhecido do frame, transcrição comparada com a frase
falada). Nenhuma linha desta tabela vem de auto-avaliação do modelo.

## Status e regras

- **PRIMARY** — servido por defeito pelo broker (via `agent/catalog.py`).
- **SECONDARY/SPECIALIST** — servido se não houver PRIMARY para a capability.
- **EXPERIMENTAL** — NUNCA servido sem `AI_CATALOG_ALLOW_EXPERIMENTAL=1`.
- **RETIRED** — registado por histório; nunca servido.
- ENV (`AI_MODEL_*`) / `AgentConfig` explícitos têm SEMPRE precedência sobre o
  catálogo (o catálogo é default, não ordem — zero model churn por acidente).

## Protocolo de promoção (§39/§42)

```
experiment (~/ai/experiments) → benchmark (bench_model.sh/bench_hw.sh)
→ security review → integration test → regression (suite completa) → PRIMARY
```

## Rejeitados/observados (decisão 2026-09-18)

| Modelo/projecto | Decisão | Motivo |
|---|---|---|
| Qwen-Image-2.0 | REJECT (por agora) | API-only, sem open weights — incompatível com local-first |
| FLUX.1/dev (licença não-comercial) | WATCH | licença + requisitos de VRAM altos |
| FLUX.2 / variantes open | WATCH | pesar no UM790 antes de qualquer promoção |
| Wan2.2-14B | REJECT (consumer) | ~65-80GB @ 720p; variante 5B: WATCH |
| HunyuanVideo-1.5 (8.3B) | WATCH | orientado a consumer — bench primeiro |
| CosyVoice | WATCH | peso vs kokoro para utilidade actual |
| gpt-oss / GLM / MiniMax / DeepSeek | WATCH | sem slot que bata o benchmark actual do qwen3.6; reavaliar com bench |
