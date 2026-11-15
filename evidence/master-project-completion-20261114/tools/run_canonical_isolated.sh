#!/usr/bin/env bash
# Suite canónica da LUNA no worktree autoritativo, sem rede externa: namespace
# de rede próprio (só loopback interno), logo Ollama/Qdrant/AICO ficam
# inalcançáveis e nenhum modelo é carregado. Testes que dependem desses
# serviços falham ou saltam; isso é registado, não escondido.
# Uso: run_canonical_isolated.sh <worktree> <log>
set -u
WT="${1:?worktree}"; LOG="${2:?log}"
cd "$WT" || exit 9
{
  echo "cwd=$(pwd -P)"
  echo "branch=$(git rev-parse --abbrev-ref HEAD)"
  echo "head=$(git rev-parse HEAD)"
  echo "diff_sha=$(git diff | sha256sum | cut -c1-16)"
  echo "python=$(.venv/bin/python -V 2>&1)"
  echo "pytest=$(.venv/bin/python -m pytest --version 2>&1)"
  echo "isolation=unshare -rn (loopback only)"
  echo "start=$(date -u +%FT%TZ)"
  S=$(date +%s)
  unshare -rn sh -c 'ip link set lo up; exec timeout 3300 .venv/bin/python -m pytest -q -p no:cacheprovider'
  rc=$?
  echo "exit=$rc duration=$(( $(date +%s) - S ))s"
  echo "end=$(date -u +%FT%TZ)"
} > "$LOG" 2>&1
exit "$rc"
