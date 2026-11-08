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

REQUEST='Cria report_a.md com o texto "alpha=11". Cria report_b.md com o texto "beta=22". Cria report_c.md com o texto "gamma=33". As três análises são independentes. Depois de os três relatórios existirem, cria summary.md com o texto "total=66 proof=independent". O summary.md deve conter literalmente os nomes report_a.md, report_b.md e report_c.md; não uses nomes alternativos. Não executes shell nem Python. Cada subtarefa deve terminar imediatamente após escrever o seu ficheiro. Não alteres os relatórios uns dos outros.'

start=$(date +%s)
timeout 600 python3 -m agent.cli --agent --verbose --cwd "$WS" "$REQUEST" >"$LOG" 2>&1
rc=$?
end=$(date +%s)
echo "run=$RUN exit=$rc duration=$((end-start))s" | tee -a "$LOG"
echo "--- files" | tee -a "$LOG"
find "$WS" -maxdepth 1 -type f -printf '%f %s bytes\n' | sort | tee -a "$LOG"
echo "--- state" | tee -a "$LOG"
find "$STATE" -maxdepth 2 -type f -printf '%p %s bytes\n' | sort | tee -a "$LOG"
exit "$rc"
