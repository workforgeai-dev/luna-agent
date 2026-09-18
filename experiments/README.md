# EXPERIMENTS — área de experimentação (missão §39)

Candidatos testam-se AQUI antes de tocarem no FROZEN CORE.

```
experiment → benchmark → security review → integration test → regression → (produção)
```

Um candidato só entra no `MODEL-CATALOG.json` como PRIMARY depois do ciclo
completo. Enquanto isso: EXPERIMENTAL (nunca servido sem
`AI_CATALOG_ALLOW_EXPERIMENTAL=1`).

## Ferramentas

| Script | Função |
|---|---|
| `bench_model.sh <modelo> [prompt]` | load/TTFT/tok-s frio+quente via Ollama (§37) |
| `bench_hw.sh` / `bench_hw.sh um790` | snapshot de hardware laptop/UM790 (ponte existente) |
| `MEDIA-WORKER-UM790.md` | setup ComfyUI como backend de media (não orquestrador) |

## Decisões de pesquisa (2026-09-18) — resumo

| Área | Decisão | Motivo (evidência) |
|---|---|---|
| Qwen-Image-2.0 | **REJECT (por agora)** | API-only, sem open weights — incompatível com local-first |
| Qwen-Image / Qwen-Image-Edit (2509/2511/2512) | WATCH | 2026-09-19: suporte confirmado no sd.cpp (PR#851/#877), mas encoder Qwen2.5-VL-7B obrigatório eleva footprint (Q4+Q4 ~15-18GB) sem margem de segurança no budget UMA — testar só depois de Z-Image |
| **Z-Image-Turbo** (Tongyi-MAI/Alibaba, 6B) | **WATCH — próximo candidato recomendado** | 2026-09-19: suporte confirmado sd.cpp (PR#1020, doc dedicado diz "4GB VRAM ou menos"), encoder leve Qwen3-4B, VAE FLUX.1-schnell já familiar — melhor rácio qualidade/memória/velocidade dos candidatos pesquisados. Não descarregado nem testado nesta sessão (gestão de tempo) |
| FLUX.1-dev | WATCH | licença não-comercial + requisitos altos |
| FLUX.1-schnell | WATCH | Apache 2.0 (comercial ok), GGUF Q4≈6.4GB, mais rápido (4 steps) — melhor licença que dev |
| FLUX.1-Kontext-dev | WATCH | candidato mais leve confirmado para EDIÇÃO por instrução no sd.cpp; não testado |
| LTX-2 | REJECT p/ já | 2026-09-19: licença "LTX-2 Community" cobra acima de $10M receita (risco legal); suporte AMD/Vulkan não confirmado por terceiros, só coexistência no código |
| Wan2.2 (14B) | REJECT p/ consumer | ~65-80GB @ 720p |
| Wan2.2-5B (TI2V) GGUF | WATCH | 2026-09-19: único candidato de VÍDEO com licença limpa (Apache 2.0) + suporte Vulkan nativo confirmado no sd.cpp; combinação "Vulkan+vídeo" não confirmada por terceiros em gfx1103 — [não verificado], testar com cautela e budget curto |
| AnimateDiff (SD1.5+ComfyUI --cpu) | WATCH | único vídeo com relato real de utilizador em hardware sem CUDA (CPU puro, lento) — plano B se Wan2.2-5B falhar |
| HunyuanVideo-1.5 | REJECT p/ já | sem confirmação de execução real em iGPU AMD; caminho só via sd.cpp, não priorizado |
| trellis.cpp (3D, Vulkan) | WATCH | único candidato 3D com Vulkan nativo relatado (Strix-Halo-like); gfx1103 especificamente não confirmado — ecossistema 3D é quase todo CUDA-only (Hunyuan3D/TRELLIS/TripoSR = GAP confirmado) |
| Qwen3-Coder-30B-A3B | **REJECT** | 2026-09-19: benchmark comunitário (~50-52% SWE-bench Verified) pior que o baseline qwen3.6 (73.4% oficial) no mesmo footprint — não vale a pena trocar |
| GLM-4.6/4.7/5.2, Kimi K3 | **REJECT** | não cabem no hardware (73GB-1.5TB) ou números vêm de fontes terciárias não confirmadas |
| faster-whisper | PRIMARY (STT) | gold standard local, atividade contínua |
| CosyVoice | WATCH | peso/complexidade vs kokoro |
| kokoro-82m | **REJECT p/ PT-PT** | 2026-09-19: só tem vozes pt-BR (VOICES.md oficial), sem pt-PT — não serve o requisito |
| **Piper (voz `pt_PT-tugão-medium`)** | **EXPERIMENTAL — PT-PT REAL confirmado** | 2026-09-19: única voz com dataset de treino PT-PT genuíno confirmado (Mozilla Data Collective "Tugão 1.0", CC0). Testado: síntese local CPU-only (venv isolado `/tmp/piper-venv`, `pip install piper-tts`), RTF≈0.26 (5.7s de áudio em 1.5s, 572% CPU multi-thread) — mais rápido que tempo real sem GPU. Fechado o ciclo TTS→STT: texto→voz→`media_transcribe` (whisper) devolveu idioma `pt(0.997)` e 100% de correspondência de palavras numa frase, 60% noutra (troca de palavras, não ruído — sinal de voz real, não sintética-ilegível como o espeak-ng). Licença da voz: MIT; o motor `piper` original (`rhasspy/piper`) está read-only, activo agora em `OHF-Voice/piper1-gpl` sob GPL-3.0 — risco de licença a documentar antes de promover a produção. Ver `experiments/tts-pt-pt/` |
| Hunyuan3D-2.1 | EXPERIMENTAL | image→3D + Blender/API/ComfyUI |
| ComfyUI | INTEGRATE (backend, adiado) | 11GB clonado + venv torch CPU em `~/media` no UM790 (tentativa anterior); servidor arrancou (CPU). NÃO relançado nesta missão (hardware-first pediu Vulkan primeiro) |
| **stable-diffusion.cpp (Vulkan)** | **EXPERIMENTAL — smoke test REAL passou (SD1.5 + SDXL)** | 2026-09-18: compilado em `~/media/sd.cpp` no UM790 com `-DSD_VULKAN=ON`. SD1.5 512x512/20 steps: 28s, GPU 90-98% confirmado via `gpu_busy_percent` (não só exit 0), PNG válido com conteúdo real, reprodutível bit-a-bit. **SDXL 1024x1024/20 steps: 195s** (144s sampling + 49s decode VAE; `[WARN] falha a alocar pinned memory na VAE` — cosmético, fallback funcionou), GPU 97-99% sustentado, RSS ~5GB, PNG 1024x1024 válido (`PIL.verify()` ok, stdev RGB 54 — conteúdo real, não ruído/flat) com tons coerentes com o prompt ("maçã vermelha em mesa de madeira" → RGB médio 132/106/98, vermelho dominante). ~7x mais lento que SD1.5 para 4x os pixels — escala como esperado, sem degradação anómala. Ver `experiments/sdcpp-smoke/`. Candidato preferencial a backend de imagem: usa o Vulkan já provado (Ollama), evita ROCm 6.x/PyTorch que este UM790 não tem |
| Qwen3-Coder-Next 80B | EXPERIMENTAL (UM790) | SWE-rebench jan-2026 líder; ~48GB — só UM790 |
| qwen3.6:35b-a3b | PRIMARY (mantém) | benchmark actual: não há razão medida para churn |
| OpenHands/Aider/OpenCode | WATCH | overlapping com o agente frozen; reavaliar só se gap real |
| Playwright MCP | WATCH | QA visual de sites; activar por superfície quando necessário |

| **Edição de imagem (sd.cpp img2img)** | **EXPERIMENTAL — smoke test REAL passou, com limite real medido** | 2026-09-18: `-i src --strength N`. Fundo/estilo (praia+palmeiras) muda bem a `strength=0.75` mantendo o objeto reconhecível (verificado por visão). Mudança de atributo único (cor do objeto) **falha a strength=0.5** (ficou azul, não vermelho) e **só funciona a partir de strength≈0.85**. Preservação de texto sobreposto: sobrevive a `strength=0.25` ("SALE TODAY" lido de volta sem erro), é destruído a `strength=0.75`. Trade-off real: força de edição vs preservação de detalhe fino, não documentado no README do sd.cpp — medido aqui. Inpainting com `--mask` não testado (convenção preto/branco não confirmada na doc; ver `experiments/image-edit-smoke/`) |

Ecossistema mais detalhado: `~/ai/RELATORIO-NEXT-GENERATION.md`.
