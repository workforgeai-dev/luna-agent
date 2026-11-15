#!/usr/bin/env bash
# G5: os mesmos 19 testes da suite canónica, SEM isolamento de rede/userns,
# sobre o código commitado. Uso: run_g5_plain.sh <worktree> <lista-ids> <log> [python]
# O QUE ESTE SCRIPT GARANTE: recusa-se a correr se :6333 (Qdrant) estiver a
# escutar. NADA MAIS: não bloqueia rede nem acesso ao Ollama.
# O QUE A ANÁLISE ESTÁTICA MOSTROU (rg aos 8 ficheiros de teste, 2026-11-15): nenhum
# referencia "ollama"/"11434"; tests/conftest.py mocka a lista de modelos
# instalados. MAS vários usam sockets/urllib (testes de sandbox, proxy de egress,
# DNS) e podem tentar ligações; que não alcançam serviços externos NÃO está
# demonstrado. A afirmação "não usa Ollama" é uma observação, não uma garantia
# técnica. Observado em execução: `ollama ps` vazio (2026-11-15).
# Nota histórica: a 1.ª versão deste cabeçalho dizia "Nenhum destes testes usa o
# Ollama (verificado por rg)"; foi corrigida por ser mais forte do que a prova.
set -u
WT="${1:?worktree}"; IDS="${2:?lista}"; LOG="${3:?log}"; PY="${4:-$WT/.venv/bin/python}"
cd "$WT" || exit 9
if ss -ltn | grep -q ':6333 '; then echo "REFUSE: Qdrant ativo em :6333" | tee "$LOG"; exit 7; fi
{
  echo "cwd=$(pwd -P)"; echo "branch=$(git rev-parse --abbrev-ref HEAD)"
  echo "head=$(git rev-parse HEAD)"; echo "python=$($PY -V 2>&1)"
  echo "pytest=$($PY -m pytest --version 2>&1)"; echo "uid=$(id -u) mode=plain (sem unshare)"
  echo "start=$(date -u +%FT%TZ)"
  # shellcheck disable=SC2046
  $PY -m pytest -q -p no:cacheprovider --tb=short -rf $(tr '\n' ' ' < "$IDS")
  echo "exit=$?"; echo "end=$(date -u +%FT%TZ)"
} > "$LOG" 2>&1
