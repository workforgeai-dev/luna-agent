#!/usr/bin/env bash
# Suite canónica completa, SEM isolamento de rede, com o Python da .venv (o do
# .claude/test-cmd). Salvaguarda: recusa-se a correr se Ollama (:11434) ou
# Qdrant (:6333) estiverem a escutar, porque o acesso a esses serviços é
# decidido na coleção (reachable() ao importar) e a suite poderia carregar
# modelos. NÃO impõe ausência de rede durante a execução: se um serviço
# arrancar a meio, os testes já recolhidos como "skip" mantêm-se skip, mas isto
# é uma observação e não uma garantia técnica.
# Uso: run_canonical_plain.sh <worktree> <log>
set -u
WT="${1:?worktree}"; LOG="${2:?log}"; PY="${3:-.venv/bin/python}"
cd "$WT" || exit 9
if ss -ltn | grep -qE ':11434 |:6333 '; then echo "REFUSE: Ollama ou Qdrant a escutar" | tee "$LOG"; exit 7; fi
{
  echo "cwd=$(pwd -P)"; echo "branch=$(git rev-parse --abbrev-ref HEAD)"
  echo "head=$(git rev-parse HEAD)"; echo "git_status=$(git status --short | tr '\n' ';')"
  echo "py_arg=$PY"; echo "py_resolved=$(command -v "$PY")"; echo "py_realpath=$(readlink -f "$(command -v "$PY")")"; echo "python=$($PY -V 2>&1)"; echo "pytest=$($PY -m pytest --version 2>&1)"
  echo "test_cmd=$(cat .claude/test-cmd)"; echo "uid=$(id -u) mode=plain"
  echo "ollama_active=$(systemctl is-active ollama)"
  echo "start=$(date -u +%FT%TZ)"; S=$(date +%s)
  timeout 3300 $PY -m pytest -q -p no:cacheprovider
  echo "exit=$? duration=$(( $(date +%s) - S ))s"
  echo "ollama_active_end=$(systemctl is-active ollama)"
  echo "end=$(date -u +%FT%TZ)"
} > "$LOG" 2>&1
