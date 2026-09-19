#!/usr/bin/env bash
# _surface.sh — template das superfícies especializadas da AI Workstation.
# Cada superfície (code/content/data/docs/research/ops) é um INTERFACE do MESMO
# backend: router/policy/tools/validação/TaskManager/jobs partilhados (missão
# §10: os comandos são SUPERFÍCIES, não sistemas; NÃO há nove backends).
#
# Uso interno via symlink: o nome do binário (basename $0) escolhe a capability.
set -euo pipefail
export AI_STATE="${AI_STATE:-$HOME/ai/state}"
export PYTHONPATH="$HOME/ai:${PYTHONPATH:-}"

SURFACE="$(basename "$0")"
case "$SURFACE" in
  code)    CAP=coding ;;
  content) CAP=content ;;
  data)    CAP=data ;;
  docs)    CAP=docs ;;
  research) CAP=research ;;
  ops)     CAP=ops ;;
  *) echo "superfície desconhecida: $SURFACE" >&2; exit 2 ;;
esac
export AI_SURFACE="$SURFACE"

ARGS=("$@")
AGENT_FLAG=()
TEAM_FLAG=()
while true; do
  case "${1:-}" in
    --agent) AGENT_FLAG=(--agent); shift ;;
    --team) TEAM_FLAG+=(--team); shift ;;
    --single) TEAM_FLAG+=(--single); shift ;;
    *) break ;;
  esac
done
if [ "${1:-}" = "--background" ]; then shift; set -- job submit "$@"; fi

# subcomandos de gestão passam directos ao backend (uma só plataforma)
case "${1:-}" in
  doctor|status|task|mcp|memory|documents)
    exec python3 -m agent.cli "$@" ;;
  job)
    if [ "${2:-}" = "submit" ]; then
      shift 2
      exec python3 -m agent.cli job submit --cap "$CAP" "${TEAM_FLAG[@]}" "$@"
    fi
    exec python3 -m agent.cli "$@" ;;
esac

REQ="$*"
if [ -z "$REQ" ]; then
  echo "uso: $SURFACE \"<pedido>\"  |  $SURFACE --agent \"...\"  |  $SURFACE --team \"...\"  |  $SURFACE --single \"...\"  |  $SURFACE --background \"...\"  |  $SURFACE job submit|list|show|logs|cancel <id>  |  $SURFACE doctor"
  exit 2
fi

exec python3 -m agent.cli "${AGENT_FLAG[@]}" "${TEAM_FLAG[@]}" --cap "$CAP" "$REQ"
