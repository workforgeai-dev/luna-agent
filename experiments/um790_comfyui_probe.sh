#!/bin/sh
# um790_comfyui_probe.sh — viabilidade ComfyUI no UM790 (missão §7). SÓ LEITURA.
U="$HOME/osint/bin/um790"
echo "===OS/KERNEL==="
$U run "uname -r; grep PRETTY /etc/os-release"
echo "===PYTHON==="
$U run "python3 --version; command -v pip3 >/dev/null && pip3 --version | cut -c1-40 || echo 'pip3 ausente'; command -v uv && uv --version || true; command -v git-remote && git --version || git --version"
echo "===ACCEL (rocm/vulkan/level-zero)==="
$U run "command -v rocminfo >/dev/null && rocminfo 2>/dev/null | grep -m1 'Marketing Name' || echo 'rocminfo: ausente'; command -v vulkaninfo >/dev/null && vulkaninfo 2>/dev/null | grep -m2 'deviceName' || echo 'vulkaninfo: ausente'"
echo "===RAM/DISK==="
$U run "free -g | head -2; df -h / | tail -1"
echo "===PORTAS EM USO (8188/8000/11434)==="
$U run "ss -ltn 2>/dev/null | grep -E ':(8188|8000|11434)\\b' || echo 'todas livres'"
echo "===FFMPEG==="
$U run "ffmpeg -version 2>/dev/null | head -1"
echo "===OLLAMA HEALTH==="
$U run "curl -s --max-time 4 http://127.0.0.1:11434/api/version"
echo
