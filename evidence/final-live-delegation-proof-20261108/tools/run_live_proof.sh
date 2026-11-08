#!/usr/bin/env bash
# One isolated live delegation proof: three one-action leaves + parent summary.
set -u
BASE="${1:?base}"
RUN="${2:?run number}"
WS="$BASE/ws-$RUN"
STATE="$BASE/state-$RUN"
LOG="$BASE/run-$RUN.log"
mkdir -p "$WS" "$STATE"

ps_json=$(curl -fsS -m 3 http://127.0.0.1:11434/api/ps 2>/dev/null || true)
names=$(printf '%s' "$ps_json" | grep -o '"name":"[^"]*"' | sort -u || true)
if [ -n "$names" ] && [ "$names" != '"name":"qwen3.6:35b-a3b"' ]; then
  echo "REFUSE: outro modelo carregado: $names" >&2
  exit 2
fi
if pgrep -f 'aico-integration-final' >/dev/null 2>&1 && [ "${ALLOW_AICO_CPU:-0}" != "1" ]; then
  echo "REFUSE: sessao AICO ativa" >&2
  exit 3
fi

export HOME=/home/elromeu
export AI_STATE="$STATE"
export AI_WORKSPACE_ROOTS="$BASE"
export AI_MODEL_GENERAL=qwen3.6:35b-a3b
export AI_MODEL_PLANNER=qwen3.6:35b-a3b
export AI_MODEL_CODING=qwen3.6:35b-a3b
export AI_MODEL_SECURITY=qwen3.6:35b-a3b
export AI_MODEL_HEAVY=qwen3.6:35b-a3b
export AI_RAG=0
export AI_MEMORY=0
export AI_DOCUMENTS=0
export AI_MCP=0
export AI_KNOWLEDGE_PLANE=0
export AI_DELEGATION=1
export AI_TEAM_PARALLEL=3
export AI_DELEGATION_WORKER_GB=2

REQUEST='Cria quatro artefactos no workspace. As três primeiras são independentes e cada uma deve ser uma única chamada write_file, sem ler ficheiros e sem executar comandos: report_a.md deve conter exatamente "alpha=11"; report_b.md deve conter exatamente "beta=22"; report_c.md deve conter exatamente "gamma=33". Depois de os três relatórios existirem, cria summary.md com exatamente "total=66" e "proof=independent", e menciona explicitamente report_a.md, report_b.md e report_c.md. Não executes shell nem Python. Cada subtarefa deve terminar imediatamente após escrever o seu ficheiro. Não alteres os relatórios uns dos outros.'

start=$(date +%s)
timeout 600 python3 -m agent.cli --deep --verbose --cwd "$WS" "$REQUEST" >"$LOG" 2>&1
rc=$?
end=$(date +%s)
echo "run=$RUN exit=$rc duration=$((end-start))s" | tee -a "$LOG"
echo "--- files" | tee -a "$LOG"
find "$WS" -maxdepth 1 -type f -printf '%f %s bytes\n' | sort | tee -a "$LOG"
echo "--- state" | tee -a "$LOG"
find "$STATE" -maxdepth 2 -type f -printf '%p %s bytes\n' | sort | tee -a "$LOG"
exit "$rc"
