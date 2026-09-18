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
| Qwen-Image-Edit-2511 | EXPERIMENTAL | open weights, GGUF Q4 ~14GB, gen+edit unificado |
| FLUX.1/dev | WATCH | licença não-comercial + requisitos altos |
| LTX-2 | EXPERIMENTAL | áudio+vídeo sincronizado, integração ComfyUI |
| Wan2.2 (14B) | REJECT p/ consumer | ~65-80GB @ 720p; variante 5B fica WATCH |
| HunyuanVideo-1.5 | WATCH | 8.3B orientado a consumer — bench no UM790 antes de promover |
| faster-whisper | PRIMARY (STT) | gold standard local, atividade contínua |
| CosyVoice | WATCH | peso/complexidade vs kokoro |
| kokoro-82m | EXPERIMENTAL | TTS leve multi-voz |
| Hunyuan3D-2.1 | EXPERIMENTAL | image→3D + Blender/API/ComfyUI |
| ComfyUI | INTEGRATE (backend) | API mode headless; NUNCA orquestrador |
| Qwen3-Coder-Next 80B | EXPERIMENTAL (UM790) | SWE-rebench jan-2026 líder; ~48GB — só UM790 |
| qwen3.6:35b-a3b | PRIMARY (mantém) | benchmark actual: não há razão medida para churn |
| OpenHands/Aider/OpenCode | WATCH | overlapping com o agente frozen; reavaliar só se gap real |
| Playwright MCP | WATCH | QA visual de sites; activar por superfície quando necessário |

Ecossistema mais detalhado: `~/ai/RELATORIO-NEXT-GENERATION.md`.
