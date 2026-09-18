# MEDIA WORKER — guia de setup no UM790 (missão §13/§22/§24)

> Documento de experimentação (`~/ai/experiments/`). NADA aqui é promovido
> sem: `experiment → benchmark → security review → integration test → regression`.

## Papel

O UM790 torna-se **LOCAL MEDIA WORKER** — um *backend* de media, nunca um
segundo orquestrador. O fluxo conceptual:

```
content "gera um vídeo de X"      (superfície, laptop)
   → router CONTENT → broker: exec_class=MEDIA, placement=REMOTE_CANDIDATE
   → ai job submit (fila local, §24; chat continua livre, §23)
   → worker desanexado reutiliza o MESMO AgentRuntime (policy/validação intactos)
   → ComfyUI API mode no UM790 (backend, NÃO orquestrador)
   → artefacto registado no ArtifactStore do projeto
   → ai job show <id> / approve <id> / cancel <id>
```

## Porque ComfyUI como backend (e não como cérebro)

- **API mode madura**: workflow JSON → `POST /prompt` → poll `/history` →
  `/view` para o ficheiro gerado. Headless, sem browser, automatizável.
- Modelos por workflow JSON: Qwen-Image/Edit (image), LTX-2 (vídeo com
  áudio sincronizado), Hunyuan3D (3D) — trocam-se sem alterar o broker.
- A decisão de QUE modelo corre continua no **broker + MODEL-CATALOG**
  (fonte única). O ComfyUI só executa o que lhe chega.

## Setup mínimo (UM790)

```bash
# 1. ComfyUI (container Podman recomendado — integra com a infra existente)
podman run -d --name comfyui -p 127.0.0.1:8188:8188 \
  -v ~/comfyui/models:/root/ComfyUI/models:Z ghcr.io/comfyanonymous/comfyui:latest

# 2. Só escuta em localhost; acesso do laptop via túnel EXISTENTE
#    (~/osint/bin/um790 tunnel — acrescentar 8188:localhost:8188)

# 3. Benchmark ANTES de instalar modelos grandes:
~/ai/experiments/bench_hw.sh um790
```

## Ordem de benchmark (não instalar tudo de uma vez)

1. **STT**: `faster-whisper` large-v3 int8 (barato, útil já — §16)
2. **Image**: `Qwen-Image-Edit-2511` GGUF Q4_K_M (~14GB) — gen+edit unificado
3. **Vídeo**: `LTX-2` (áudio+vídeo sincronizado) — medir fp8; Wan2.2-14B
   (~65-80GB) fica REJEITADO para consumer hardware salvo surpresa
4. **TTS**: `kokoro-82m` (leve) — CosyVoice só se qualidade pt-PT justificar
5. **3D**: `Hunyuan3D-2.1` — por último (niche, §18)

Cada passo: `bench_model.sh`/bench dedicado → registar em MODEL-CATALOG.json
como EXPERIMENTAL → só promover a PRIMARY após os 5 gates (§39).

## Privacidade (§34)

- ComfyUI escuta **só em localhost** no UM790; nada exposto à LAN além do túnel SSH.
- Modelos descarregados de HuggingFace (tráfego externo explícito, uma vez).
- Inferência é 100% local — nenhuma prompt/imagem sai da plataforma.
- Verificar com `ai doctor` + `ss -tlnp` no UM790 depois do setup.

## Integração com a plataforma (já implementado no laptop)

- `bin/content` → capability CONTENT, broker `exec_class=MEDIA`
- `ai job submit/show/logs/cancel` → fila local sobre o TaskManager frozen
- `agent/mediatools.py` → probe/convert/transcribe (passos rápidos locais)
- `AI_MODEL_MEDIA` → endpoint do MEDIA WORKER (ex.: ComfyUI API do UM790)
- `MODEL-CATALOG.json` → entradas EXPERIMENTAL + gate AI_CATALOG_ALLOW_EXPERIMENTAL
