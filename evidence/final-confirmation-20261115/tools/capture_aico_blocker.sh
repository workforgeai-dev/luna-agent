#!/usr/bin/env bash
# Só leitura: regista o estado do bloqueio live por processos AICO (nao os toca).
# Uso: capture_aico_blocker.sh <worktree> <log>
set -u
WT="${1:?worktree}"; LOG="${2:?log}"
{
  echo "ts=$(date -u +%FT%TZ)"
  echo "ollama_active=$(systemctl is-active ollama)"
  echo "listen_11434=$(ss -ltn | grep -c ':11434 ')"
  bash "$WT/evidence/final-qualification-closure-20261111/tools/preflight.sh" 2>&1 | tail -3
  echo "preflight_rc=${PIPESTATUS[0]}"
  echo "--- processos postgres (AICO, fora do ambito, nao tocados)"
  pgrep -af postgres | cut -c1-120
} > "$LOG" 2>&1
