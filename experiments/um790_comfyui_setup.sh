#!/bin/sh
# um790_comfyui_setup.sh — setup ComfyUI no UM790 em ~/media (missão §7).
# Uso (no UM790): um790_comfyui_setup.sh clone|deps|weights|launch|stop
set -e
DIR="$HOME/media"
COMFY="$DIR/ComfyUI"
VENV="$DIR/venv"
case "${1:-}" in
  clone)
    mkdir -p "$DIR"
    [ -d "$COMFY" ] || git clone --depth 1 https://github.com/comfyanonymous/ComfyUI "$COMFY"
    echo "clone OK: $(du -sh "$COMFY" | cut -f1)"
    ;;
  deps)
    python3 -m venv "$VENV"
    "$VENV/bin/pip" install --quiet --upgrade pip
    # torch CPU primeiro (estágio seguro); aceleração ROCm/Vulkan decide-se por benchmark depois
    "$VENV/bin/pip" install --quiet torch torchvision --index-url https://download.pytorch.org/whl/cpu
    "$VENV/bin/pip" install --quiet -r "$COMFY/requirements.txt"
    "$VENV/bin/python" -c "import torch; print('torch', torch.__version__)"
    echo "deps OK (cpu)"
    ;;
  weights)
    # Qwen-Image-Edit GGUF Q4 (~7GB) via huggingface-cli (estágio §8; só descarrega)
    "$VENV/bin/pip" install --quiet huggingface_hub
    mkdir -p "$COMFY/models/diffusion_models" "$COMFY/models/text_encoders" "$COMFY/models/vae"
    "$VENV/bin/huggingface-cli" download QuantStack/Qwen-Image-Edit-GGUF \
        qwen-image-edit-Q4_K_M.gguf --local-dir "$COMFY/models/diffusion_models"
    echo "weights OK"
    ;;
  launch)
    pkill -f "ComfyUI/main.py" 2>/dev/null || true
    cd "$COMFY"
    # --cpu: torch CPU build; com ROCm a funcionar, remover (benchmark decide)
    nohup "$VENV/bin/python" main.py --listen 127.0.0.1 --port 8188 --cpu \
        >"$DIR/comfyui.log" 2>&1 &
    sleep 12
    curl -s --max-time 5 http://127.0.0.1:8188/system_stats || echo "ainda a arrancar"
    echo
    ;;
  stop)
    pkill -f "ComfyUI/main.py" 2>/dev/null || true
    echo "stop OK"
    ;;
  *)
    echo "uso: $0 clone|deps|weights|launch|stop" >&2
    exit 1
    ;;
esac
