#!/bin/sh
# um790_inventory.sh — inventário UM790 para benchmarks (missão §6-§9).
# Uso: ./experiments/hostsh bash -s < experiments/um790_inventory.sh
U="$HOME/osint/bin/um790"
echo "===CPU/MEM==="
$U run "lscpu | grep -E 'Model name|^CPU\(s\)'; free -h | head -2"
echo "===DISK==="
$U run "df -h / /home 2>/dev/null | tail -2"
echo "===GPU==="
$U run "lspci 2>/dev/null | grep -iE 'vga|display' || echo 'sem GPU dedicada (iGPU)'"
echo "===OLLAMA-TAGS==="
$U models 2>&1 | tail -15
echo "===PYTHON/FFMPEG==="
$U run "python3 --version 2>&1; command -v ffmpeg >/dev/null && ffmpeg -version 2>/dev/null | head -1 || echo 'ffmpeg: ausente'"
echo "===SERVICOS==="
$U status 2>&1 | grep -v WARNING | grep -v openssh | tail -8
