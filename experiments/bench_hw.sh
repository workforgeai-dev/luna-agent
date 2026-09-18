#!/usr/bin/env bash
# bench_hw.sh — snapshot de hardware da plataforma (missão §37): LAPTOP e/ou UM790.
# Uso: ./bench_hw.sh            (laptop local)
#      ./bench_hw.sh um790      (via ponte existente ~/osint/bin/um790 — sem nova ponte)
set -euo pipefail
if [ "${1:-}" = "um790" ]; then
  exec ~/osint/bin/um790 run "bash -s" <<'EOS'
echo "node=UM790"
echo "cpu=$(lscpu | grep 'Model name' | head -1 | sed 's/.*: *//')"
echo "mem=$(free -h | awk '/Mem/{print $2}')"
lspci 2>/dev/null | grep -iE 'vga|3d|display' | head -2 || true
echo "gpu_vram="$( (command -v rocm-smi >/dev/null && rocm-smi --showmeminfo vram | grep -i 'vram total' | head -1) || echo 'n/d' )
echo "ffmpeg=$(command -v ffmpeg >/dev/null && ffmpeg -version | head -1 || echo 'não instalado')"
echo "ollama=$(curl -s --max-time 2 http://localhost:11434/api/tags | head -c 200 || echo offline)"
echo "comfyui=$(curl -s --max-time 2 http://localhost:8188/system_stats | head -c 200 || echo offline)"
echo "disk_ai=$(df -h ~ | tail -1 | awk '{print $4}')"
EOS
else
  echo "node=LAPTOP ($(hostname))"
  echo "cpu=$(lscpu | grep 'Model name' | head -1 | sed 's/.*: *//' || lscpu | grep 'CPU\(s\):' | head -1)"
  echo "mem=$(free -h | awk '/Mem/{print $2}') available=$(free -h | awk '/Mem/{print $7}')"
  lspci | grep -iE 'vga|3d|display' | head -2 || true
  echo "gpu_driver=$( (command -v rocm-smi >/dev/null && rocm-smi --showproductname | head -2) || echo 'amdgpu/vulkan' )"
  echo "ffmpeg=$(command -v ffmpeg >/dev/null && ffmpeg -version | head -1 || echo 'não instalado')"
  echo "ollama=$(curl -s --max-time 2 http://localhost:11434/api/tags | head -c 200 || echo offline)"
  echo "load=$(uptime)"
fi
