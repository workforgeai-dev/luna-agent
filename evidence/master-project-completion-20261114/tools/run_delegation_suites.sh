#!/usr/bin/env bash
# Suites de delegação/equipa/hierarquia, isoladas da rede (sem Ollama/Qdrant).
# Uso: run_delegation_suites.sh <worktree> <log>
set -u
WT="${1:?worktree}"; LOG="${2:?log}"
cd "$WT" || exit 9
{
  echo "cwd=$(pwd -P)"; echo "branch=$(git rev-parse --abbrev-ref HEAD)"
  echo "head=$(git rev-parse HEAD)"; echo "diff_sha=$(git diff | sha256sum | cut -c1-16)"
  echo "start=$(date -u +%FT%TZ)"; S=$(date +%s)
  unshare -rn sh -c 'ip link set lo up; exec timeout 900 .venv/bin/python -m pytest tests/test_l5_write_ownership.py tests/test_l5_delegation.py tests/test_team.py tests/test_m28_hierarchy.py tests/test_ce5_team_verification_event.py -q -p no:cacheprovider'
  echo "exit=$? duration=$(( $(date +%s) - S ))s"; echo "end=$(date -u +%FT%TZ)"
} > "$LOG" 2>&1
