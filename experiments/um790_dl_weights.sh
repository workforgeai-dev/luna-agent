#!/bin/sh
# um790_dl_weights.sh — descarrega pesos para ComfyUI no UM790 (missão §8).
# Uso (no UM790, desanexado): setsid nohup bash /tmp/um790_dl_weights.sh >~/media/dl.log 2>&1 &
M="$HOME/media/ComfyUI/models"
mkdir -p "$M/checkpoints" "$M/diffusion_models" "$M/text_encoders" "$M/vae"
dl() { # url destino
  [ -s "$2" ] && { echo "SKIP $2"; return; }
  curl -sL --retry 3 -o "$2.part" "$1" && mv "$2.part" "$2" && echo "OK $2"
}
# 1) SD1.5 fp16 (smoke test rápido de API)
dl "https://huggingface.co/Comfy-Org/stable-diffusion-v1-5-archive/resolve/main/v1-5-pruned-emaonly-fp16.safetensors" \
   "$M/checkpoints/v1-5-pruned-emaonly-fp16.safetensors"
# 2) Qwen-Image-Edit Q4_0 (candidato §8)
dl "https://huggingface.co/QuantStack/Qwen-Image-Edit-GGUF/resolve/main/Qwen_Image_Edit-Q4_0.gguf" \
   "$M/diffusion_models/Qwen_Image_Edit-Q4_0.gguf"
# 3) text encoder Qwen2.5-VL fp8 scaled + VAE (split_files Comfy-Org)
dl "https://huggingface.co/Comfy-Org/Qwen-Image_ComfyUI/resolve/main/split_files/text_encoders/qwen_2.5_vl_7b_fp8_scaled.safetensors" \
   "$M/text_encoders/qwen_2.5_vl_7b_fp8_scaled.safetensors"
dl "https://huggingface.co/Comfy-Org/Qwen-Image_ComfyUI/resolve/main/split_files/vae/qwen_image_vae.safetensors" \
   "$M/vae/qwen_image_vae.safetensors"
echo "DONE_ALL"
