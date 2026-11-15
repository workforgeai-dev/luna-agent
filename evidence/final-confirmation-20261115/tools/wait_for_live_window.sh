#!/usr/bin/env bash
# Espera (só leitura, sem intervir em nada) por uma janela segura para a run
# live: sem jogo Steam, ollama.service ativo e preflight.sh com rc=0 (sem AICO,
# sem outro modelo carregado, digest esperado, RAM suficiente). Nunca inicia
# serviços, nunca termina processos. Sai 0 quando a janela abre; sai 1 no limite.
# Uso: wait_for_live_window.sh <preflight.sh> <limite-segundos>
set -u
PRE="${1:?preflight}"; LIMIT="${2:-3000}"
END=$(( $(date +%s) + LIMIT ))
while [ "$(date +%s)" -lt "$END" ]; do
  game=0
  for p in $(pgrep -x reaper); do grep -qa SteamLaunch "/proc/$p/cmdline" 2>/dev/null && game=1; done
  if [ "$game" -eq 0 ] && [ "$(systemctl is-active ollama)" = "active" ] && bash "$PRE" >/dev/null 2>&1; then
    echo "WINDOW_OPEN $(date -u +%FT%TZ)"; exit 0
  fi
  sleep 20
done
echo "WINDOW_TIMEOUT game=$game ollama=$(systemctl is-active ollama) $(bash "$PRE" 2>&1 | tail -2 | tr '\n' ' ')"
exit 1
