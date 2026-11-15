#!/usr/bin/env bash
# Corre os testes que falharam na suite canónica sobre uma cópia do HEAD limpo
# (git archive, sem diff), no mesmo isolamento de rede. Prova se as falhas são
# pré-existentes/ambientais. Uso: run_baseline19.sh <copia-HEAD> <python> <lista-ids> <log>
set -u
BASE="${1:?copia}"; PY="${2:?python}"; IDS="${3:?lista}"; LOG="${4:?log}"
cd "$BASE" || exit 9
{
  echo "cwd=$(pwd -P)"; echo "start=$(date -u +%FT%TZ)"
  unshare -rn sh -c "ip link set lo up; exec timeout 900 $PY -m pytest -q -p no:cacheprovider $(tr '\n' ' ' < "$IDS")"
  echo "exit=$?"; echo "end=$(date -u +%FT%TZ)"
} > "$LOG" 2>&1
