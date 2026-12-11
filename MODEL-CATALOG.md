# MODEL-CATALOG (missão §38)

Fonte de dados do broker: **`MODEL-CATALOG.json`** (estruturada, validada por
`agent/catalog.py`). Este documento é a vista legível da mesma matriz — para
alterar modelos, edita o JSON (o markdown segue-o).

Data: 2026-09-21 (M23.2 — geração de media retirada do core activo:
CONTENT-IMAGE/CONTENT-VIDEO/IMAGE-EDIT passam a RETIRED. VISION e CONTENT-STT
intactos) · atualizado 2026-12-11: `qwen4:35b-a3b` PRIMARY (live strict 2026-12-09
+ bench host 2026-12-11); `qwen3.6:35b-a3b` não instalado neste host (o filtro de
instalados salta-o) · versão do catálogo: 4

## Matriz factual (§21)

| CAPABILITY | MODEL | NODE | QUANT | LATENCY (medida) | MEM | QUALITY / USE | STATUS | FONTE |
|---|---|---|---|---|---|---|---|---|
| GENERAL/CODING/DATA/DOCS/OPS/RESEARCH/PLANNING | `qwen4:35b-a3b` | LAPTOP | Q4_K_M | cold TTFT 17.12s (load, ctx 8192) · warm 0.19-0.27s · 36-60 tok/s | 24GB | LIVE 2026-12-11: JSON 3/3 verdade conhecida; LIVE strict 2026-12-09: delegação com oráculo ok=true (evidence/final-completion-20261209); gateway live 1/1 — modelo geral da plataforma neste host | **PRIMARY** | LIVE 2026-12-09 + BENCH 2026-12-11 (host real) |
| GENERAL/CODING/DATA/DOCS/OPS/RESEARCH/PLANNING | `qwen3.6:35b-a3b` | LAPTOP | Q4_K | cold 14.6s/256 tok · warm 3.5s · 78.9 tok/s gen frio, 75.5 quente · prompt 469 tok/s | 22GB | bateria next-gen: facto verificável PASS, JSON estruturado PASS; planner/executor de jobs reais PASS — modelo geral da plataforma: reasoning, coding, data, docs, ops | **PRIMARY** | BENCH 2026-09-18 (host real, laptop Strix Halo 58GB, Ollama 127.0.0.1:11434) |
| SECURITY | `cy4k:latest` | LAPTOP | Q4_K | cold TTFT 15.4s (load 30GB) · warm TTFT 0.67s · 57.3 tok/s gen | 29GB | triagem de log com SQLi identificada correctamente (bateria next-gen, REAL) — segurança: triagem, análise de log/payload. Arranque a frio caro (15s) — manter quente em sessões de segurança | **PRIMARY** | BENCH 2026-09-18 (host real, laptop Strix Halo 58GB, Ollama 127.0.0.1:11434) |
| SECURITY | `hf.co/fdtn-ai/Foundation-Sec-8B-Instruct-Q8_0-GGUF` | LAPTOP/UM790 | Q8_0 | cold 7.8s (load 6.88s) · warm 3.5-7.9s · 22-23 tok/s gen | 9GB | BENCH 2026-09-19: correcto e conciso em SQLi E em falso-positivo (query e-commerce benigna); paridade de acerto com cy4k mas 3.5x mais pequeno e ~4x mais rápido a carregar frio; Cisco, Apache-2.0, benchmarks CTI-MCQA/CTI-RCM publicados | **SECONDARY** | BENCH 2026-09-19 (Model Refresh 2026) |
| SECURITY | `hf.co/fdtn-ai/Foundation-Sec-8B-Reasoning-Q8_0-GGUF` | LAPTOP/UM790 | Q8_0 | cold 24.9s (load 6.16s) · 22.5-23.0 tok/s gen · CoT mesmo em prompts triviais | 9GB | BENCH 2026-09-19: correcto nos mesmos 2 testes que a variante Instruct mas mais lento/verboso (raciocínio visível, persona "Metis") — útil quando se quer rasto de raciocínio explícito | SPECIALIST | BENCH 2026-09-19 (Model Refresh 2026) |
| SECURITY | `hf.co/bartowski/WhiteRabbitNeo_WhiteRabbitNeo-V3-7B-GGUF` | LAPTOP/UM790 | Q4_K_M | cold 3.8s (load 2.87s) · 35.6-37.5 tok/s gen (o mais rápido/leve dos 3) | 5GB | BENCH 2026-09-19: correcto em SQLi mas FALHA o falso-positivo (classifica query benigna como MALICIOSO) — defeito real de precisão, risco de fadiga de alertas; REJEITADO apesar da velocidade | **RETIRED** | BENCH 2026-09-19 (Model Refresh 2026) |
| VISION | `qwen3-vl:30b-a3b` | LAPTOP | Q4_K | cold 13.4s (load 8.73s) · warm 0.8-2s · 63-68 tok/s gen (MoE) | 19GB | BENCH 2026-09-19: identifica correctamente objecto+cor em 2 imagens de verdade fundamental (maçã vermelha, bicicleta azul) — 2-8x mais rápido que qwen3-vl:8b e que a variante densa 32b, por ser MoE — promovido a PRIMARY (Model Refresh 2026) | **PRIMARY** | BENCH 2026-09-19 (Model Refresh 2026) |
| VISION | `qwen3-vl:8b` | LAPTOP | Q4/Q8 | cold 10.1s · warm 6.4s · 41.3 tok/s gen · descrição de frame 640x360 em 6-12s | 7GB | lê texto em imagem: 3/3 frames de vídeo e 1/1 imagem isolada, sem erro — substituído como PRIMARY por qwen3-vl:30b-a3b (mais rápido, igualmente correcto); mantido como fallback leve | **SECONDARY** | BENCH 2026-09-18 (host real, laptop Strix Halo 58GB, Ollama 127.0.0.1:11434) |
| VISION | `qwen3-vl:32b` | LAPTOP | Q4_K | cold 49.5s (load 13.02s) · 8.2 tok/s gen | 21GB | BENCH 2026-09-19: resposta correcta (maçã vermelha) mas denso — 8x mais lento que a variante MoE 30b-a3b para o mesmo resultado; REJEITADO | **RETIRED** | BENCH 2026-09-19 (Model Refresh 2026) |
| VISION/GENERAL | `gemma3:27b` | LAPTOP | Q4_K | cold 16.1s (load 8.70s) · 9.6 tok/s gen | 17GB | BENCH 2026-09-19: correcto e mais descritivo mas denso — mesma penalização de velocidade que qwen3-vl:32b; controlo de arquitectura fora da família Qwen, fica como referência | **RETIRED** | BENCH 2026-09-19 (Model Refresh 2026) |
| RAG/MEMORY/DOCUMENTS-INDEX | `bge-m3` | LAPTOP(embed)+UM790(Qdrant/sparse/rerank) | fp16 | embed local; Qdrant/rerank via túnel UM790 | 3GB | híbrido denso+sparse+rerank validado (doctor 11 checks) — ONE RAG / ONE MEMORY (§10) — nenhuma segunda vector DB | **PRIMARY** | BENCH: DOCS/BASELINE-FINAL.md |
| CODING | `qwen3-coder-next:80b-a3b` | UM790 | Q4_K | por medir no UM790 (não instalar no laptop: ~48GB disco/~51GB RAM) | 48GB | SWE-rebench jan-2026: líder open-weight (40.0%); MoE 80B-A3B, ctx 256K — CANDIDATO coding no UM790: só passa a PRIMARY depois de bench_model.sh | EXPERIMENTAL | PROSPECT: SWE-rebench 2026-01 + unsloth.ai/docs/models/qwen3-coder-next / 2026-09-18: NÃO avaliado — sem backend no host (ComfyUI ausente, sem torch/ROCm) e UM790 fora da rede |
| CONTENT-IMAGE | `sd1.5-sdcpp-vulkan` | UM790 | fp16 | 512x512/20 steps: **28s**, GPU Vulkan 90-98% medido (gpu_busy_percent). img2img: strength 0.5=18s, 0.85=27s | 2GB | PNG válido, reprodutível bit-a-bit. Edição: fundo muda bem a strength≥0.75; cor de objeto só muda de forma fiável a strength≥0.85; texto sobreposto sobrevive a strength≤0.25, destruído a ≥0.75 | **RETIRED** (M23.2) | BENCH 2026-09-18/19 (UM790 Radeon 780M gfx1103, backend vulkan0, Mesa RADV) |
| CONTENT-IMAGE | `sdxl-base-1.0-sdcpp-vulkan` | UM790 | fp16+vae fp16fix | 1024x1024/20 steps: **195s** (144s sampling+49s decode), GPU 97-99% sustentado, RSS~5GB — ~7x mais lento que SD1.5 p/ 4x pixels | 7GB | PNG 1024x1024 válido (PIL ok, stdev RGB 54, conteúdo coerente c/ prompt). Aviso cosmético de pinned memory na VAE, cai p/ fallback sem afetar resultado | **RETIRED** (M23.2) | BENCH 2026-09-18 (UM790, backend vulkan0) |
| CONTENT-IMAGE/IMAGE-EDIT | `qwen-image-edit-2511-gguf-q4` | UM790 | Q4_K_M GGUF | não medido | 14GB | suporte sd.cpp confirmado (PR#877) mas encoder Qwen2.5-VL-7B eleva footprint (~15-18GB) sem margem — testar só depois de Z-Image-Turbo/FLUX-Kontext | **RETIRED** (M23.2) | PROSPECT 2026-09-19 |
| CONTENT-IMAGE | `z-image-turbo` | UM790 | GGUF bf16..Q2_K | não medido | 10GB | **PRÓXIMO CANDIDATO RECOMENDADO**: 6B, encoder Qwen3-4B leve, sd.cpp docs dizem viável em GPU 4GB VRAM — melhor rácio qualidade/memória/velocidade da pesquisa | **RETIRED** (M23.2) | PROSPECT 2026-09-19: github.com/Tongyi-MAI/Z-Image |
| CONTENT-IMAGE/IMAGE-EDIT | `flux.1-kontext-dev` | UM790 | GGUF Q3_K/Q4_K | não medido | 14GB | candidato mais leve confirmado no sd.cpp p/ edição por instrução; licença BFL não-comercial | **RETIRED** (M23.2) | PROSPECT 2026-09-19 |
| CONTENT-VIDEO | `wan2.2-5b-ti2v-gguf` | UM790 | GGUF (Apache 2.0) | não medido | 20GB | único candidato de vídeo com licença limpa + suporte Vulkan confirmado no código sd.cpp; combinação real Vulkan+vídeo em gfx1103 NÃO confirmada por terceiros [não verificado] — plano B: AnimateDiff+ComfyUI --cpu (mais lento, relato real em hardware sem CUDA) | **RETIRED** (M23.2) | PROSPECT 2026-09-19 |
| CONTENT-VIDEO/AUDIO-SYNC | `ltx-2` | UM790 | fp8/gguf | não medido | 16GB | licença "LTX-2 Community" cobra acima de $10M receita; suporte AMD/Vulkan real não confirmado por terceiros | **RETIRED** (rejeitado) | PROSPECT 2026-09-19: risco de licença + suporte não confirmado |
| CONTENT-STT/TRANSCRIBE | `faster-whisper` | LAPTOP | int8 | tiny 1.0s · base 1.2s · small 2.0s para 7.3s de áudio (CPU int8) — small = 0.28x tempo-real | 1GB | small: frase completa correcta; base/tiny erram palavras ('lazy dog'->'laser dog'); tom puro devolve 0 segmentos (não alucina). Vídeo de 3 cenas conhecidas (2026-09-19): 100% de correspondência de palavras contra referência, timestamps de cena correctos | **PRIMARY** | BENCH 2026-09-18/19 |
| CONTENT-TTS | `kokoro-82m` | LAPTOP | fp32/fp16 | tempo real em CPU (82M params) | 1GB | verificado 2026-09-19: VOICES.md oficial só tem vozes pt-BR, SEM pt-PT | **RETIRED** (rejeitado p/ PT-PT) | BENCH 2026-09-19: huggingface.co/hexgrad/Kokoro-82M/VOICES.md |
| CONTENT-TTS | `piper-pt_PT-tugão-medium` | LAPTOP | onnx | RTF≈0.26 (5.7s de áudio sintetizados em 1.5s), CPU-only, sem GPU | 1GB | **PT-PT REAL confirmado**: única voz com dataset de treino PT-PT genuíno (Tugão 1.0, CC0). Ciclo TTS→STT fechado: whisper devolveu idioma pt(0.997), 100%/60% de correspondência de palavras em 2 frases — voz real e inteligível | EXPERIMENTAL | BENCH 2026-09-19 (venv isolado /tmp/piper-venv) — ver experiments/tts-pt-pt/ |
| CONTENT-3D | `hunyuan3d-2` | UM790 | fp16 | n/a — CUDA obrigatório | 29GB | ecossistema 3D-gen é esmagadoramente CUDA-only; forks ROCm visam GPUs discretas dedicadas, não iGPU — GAP confirmado para este hardware | **RETIRED** (rejeitado) | PROSPECT 2026-09-19 |
| CONTENT-3D | `trellis.cpp` | UM790 | GGUF | não medido | 8GB | único candidato 3D com Vulkan nativo relatado (Strix-Halo-like); gfx1103 não confirmado especificamente | EXPERIMENTAL (WATCH) | PROSPECT 2026-09-19: github.com/pwilkin/trellis.cpp |
| GENERAL | `gpt-oss:20b` | LAPTOP/UM790 | MXFP4 | cold 23.8s (load 7.78s) · warm 5.6s · 45.2 tok/s gen, 44.3 tok/s JSON | 13.8GB | BENCH 2026-09-19: correcto em matemática (16:59) e JSON limpo; MoE mais rápido que os candidatos densos mas ainda abaixo do baseline (~70 tok/s); viável como alternativa real, não promovido a PRIMARY | **SECONDARY** | BENCH 2026-09-19 (Model Refresh 2026) |
| GENERAL | `qwen3.8:27b` | LAPTOP | Q4_K_M | cold 59.9s (load 9.32s) · 22.0 tok/s (raciocínio), 15.7 (coding), 17.9 (JSON) | 17GB | BENCH 2026-09-19: qualidade em paridade com qwen3.6 (matemática, coding, JSON todos correctos) mas denso (27.3B activos) — 3.5-4x mais lento que o baseline MoE (68-73 tok/s nos mesmos 3 testes). Confirma que "3.8 > 3.6" NÃO se verifica neste hardware | **RETIRED** | BENCH 2026-09-19 (Model Refresh 2026, secção 6) |
| GENERAL/VISION | `hf.co/unsloth/Muse-Glimmer-30B-GGUF:UD-Q4_K_XL` | LAPTOP | Q4_K_XL | load 8.3s · integração por omissão QUEBRADA no Ollama 0.34.0 (stop token corta em 3 tokens); com workaround: 283 tokens de raciocínio interno só p/ "diz olá", ~11-12 tok/s efectivo | 19GB | BENCH 2026-09-19: stop sequence herdado do GGUF corta a geração antes do canal final; com `stop:[]` a resposta final é correcta mas extremamente verbosa. Tool-call "ATEM" nunca testado por bloqueio a montante. Consistente com review de terceiros (perde a qwen3.6-27B em coding/computer-use) | **RETIRED** | BENCH 2026-09-19 (Model Refresh 2026, secção 7) |
| GENERAL | `qwen3-next:80b` | UM790 | ~50GB [não verificado] | não medido — não descarregado | 50GB | manifest Ollama confirma 50.3GB reais; deixa <8GB de margem nos 58GB do portátil (sem espaço p/ KV-cache+SO), UM790 tem RAM total semelhante — NOT VIABLE com a memória livre actual em ambas as máquinas; não descarregado (regra: não descarregar gigantes só p/ confirmar que não cabem) | EXPERIMENTAL | PROSPECT 2026-09-19, reavaliado Model Refresh 2026 |
| GENERAL | `kimi-linear-48b-a3b` | LAPTOP/UM790 | n/a | não medido | 0GB | MoE, atenção linear, ctx 1M, MIT — sem tag oficial na registry Ollama (404 confirmado); exigiria GGUF de terceiros e Modelfile manual, não avaliado nesta ronda | **RETIRED** | PROSPECT 2026-09-19 (Model Refresh 2026) |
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
| FLUX.1-schnell | WATCH | Apache 2.0 (melhor licença), GGUF Q4≈6.4GB, 4 steps |
| FLUX.2 / variantes open | WATCH | pesar no UM790 antes de qualquer promoção |
| Wan2.2-14B | REJECT (consumer) | ~65-80GB @ 720p; variante 5B GGUF: EXPERIMENTAL (ver matriz) |
| HunyuanVideo-1.5 (8.3B) | REJECT (por agora) | 2026-09-19: sem confirmação de execução real em iGPU AMD |
| LTX-2 | REJECT | 2026-09-19: risco de licença ($10M threshold) + suporte AMD não confirmado |
| CosyVoice(2) | REJECT (p/ PT-PT) | 2026-09-19: português nem sequer suportado nativamente (zh/en/ja/ko) |
| XTTS-v2 (Coqui) | REJECT (p/ PT-PT base) | 2026-09-19: código "pt" tem viés forte PT-BR confirmado; licença CPML sem via comercial (empresa fechada) |
| Hunyuan3D / TRELLIS / TripoSR | REJECT | 2026-09-19: CUDA-only, sem fallback AMD/Vulkan/CPU real — GAP confirmado |
| Qwen3-Coder-30B-A3B-Instruct | REJECT | 2026-09-19: benchmark comunitário (~50-52% SWE-bench Verified) pior que qwen3.6 (73.4%) no mesmo footprint |
| GLM-4.6/4.7/5.2, Kimi K3 | REJECT | 2026-09-19: não cabem no hardware (73GB-1.5TB) |
| Gemma 3 27B | REJECT | 2026-09-19: Qwen3-32B-Base já supera Gemma-3-27B-Base na maioria dos benchmarks (MMLU-Pro), sem vantagem de MoE (denso) |
| DeepSeek-V3/R1 nativo | REJECT | 671B — não cabe; distills `deepseek-r1:32b` são Qwen2.5 recodificado, redundante com o baseline |
| GLM-4.6 | REJECT | 357B, não cabe |
| GLM-4.5-Air | WATCH (marginal) | só viável em Q2_K no UM790 (45GB), degradação de qualidade não quantificada, sem comparação directa a Qwen3 |
| MiniMax-M2 | REJECT | 230B, não cabe; M2.7 mudou para licença não-comercial (risco de compliance a assinalar) |
| gpt-oss:120b | REJECT | 65GB só o modelo, não cabe no UM790 (60GB) com margem para contexto |
| Qwen3-Coder-Next (80B-A3B) | REJECT | Model Refresh 2026: 70.6% SWE-bench Verified self-reported, abaixo dos 73.4% do baseline; não descarregado (~40-45GB, gap já claro) |
| GLM-4.7-Flash | REJECT | Model Refresh 2026: 59.2% SWE-bench Verified self-reported, muito abaixo do baseline; não descarregado |
| Devstral 2 (Mistral) | REJECT | Model Refresh 2026: 72.2% SWE-bench Verified (fonte secundária), ligeiramente abaixo do baseline, sem ganho; não descarregado |
| Muse Glimmer 30B (kingjones777/*-Strix-Halo-*) | NÃO USADO | nota de segurança: repo de terceiros com GGUF alegadamente optimizado para "Radeon 8060S/Strix Halo" — nome coincide de forma suspeita com o hardware-alvo desta missão; usámos antes o quantizador de confiança (unsloth) sem qualquer ganho, pelo que este nem chegou a ser necessário |
