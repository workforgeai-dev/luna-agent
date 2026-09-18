#!/usr/bin/env bash
# Media Worker wrapper (PROTOTIPO, nao produção) — fixo, nao gerado por pedido.
# $1 = ficheiro com o prompt (texto, dados — nunca reinterpretado como shell)
# $2 = nome do ficheiro de saida (dentro de jobs/)
# $3 = steps (opcional, default 16)
set -euo pipefail
cd ~/media/sd.cpp
promptfile="$1"
outname="$2"
steps="${3:-16}"
prompt="$(cat -- "$promptfile")"
./build/bin/sd-cli -M img_gen \
  -m /home/erico/media/ComfyUI/models/checkpoints/v1-5-pruned-emaonly-fp16.safetensors \
  -p "$prompt" --cfg-scale 7.0 --steps "$steps" -H 512 -W 512 -s 123 \
  --backend vulkan0 -o "jobs/$outname"
echo "WRAPPER_DONE"
