#!/usr/bin/env bash
# Regista (só leitura) porque a run live não é segura: jogo Steam ativo,
# ollama.service parado pelo game-guard. Uso: capture_live_blocker.sh <log>
set -u
LOG="${1:?log}"
{
  echo "# capturado $(date -u +%FT%TZ)"
  echo "## processos reaper SteamLaunch"
  for p in $(pgrep -x reaper); do tr '\0' ' ' < "/proc/$p/cmdline" | cut -c1-200; echo; done
  echo "## journal ollama"
  journalctl -u ollama --since '2026-11-15 16:35' --no-pager 2>/dev/null | tail -4 | cut -c1-200
  echo "## ollama.service: $(systemctl is-active ollama)"
  echo "## listeners 11434/6333"
  ss -ltn | grep -E ':11434 |:6333 ' || echo "nenhum listener"
  echo "## RAM/GTT/temperatura"
  free -m | sed -n 2p
  cat /sys/class/drm/card1/device/mem_info_gtt_used /sys/class/drm/card1/device/mem_info_gtt_total 2>/dev/null
  sensors 2>/dev/null | grep -E 'Tctl|edge' | head -2
} > "$LOG" 2>&1
