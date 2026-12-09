#!/usr/bin/env bash
# One isolated live STRICT delegation proof: three one-write leaves + parent
# summary, executed by the real agent CLI with a local model.
# Usage: run_live_strict.sh <base-tmp-dir> <run-number> <out-dir>
# The base dir must be a fresh directory under /tmp; nothing is written outside it and out-dir.
set -u
BASE="${1:?base}"; RUN="${2:?run number}"; OUT="${3:?out dir}"
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(git -C "$HERE" rev-parse --show-toplevel)"
"$HERE/preflight_live.sh" || exit $?
MODEL="${LUNA_LIVE_MODEL:-qwen4:35b-a3b}"
WS="$BASE/ws-$RUN"; STATE="$BASE/state-$RUN"
{ [ -e "$WS" ] || [ -e "$STATE" ]; } && { echo "REFUSE: $WS/$STATE já existem" >&2; exit 8; }
mkdir -p "$WS" "$STATE" "$OUT"
RUN_ID="$(python3 -c 'import uuid; print(uuid.uuid4().hex)')"
NONCE="${RUN_ID:0:8}"

export AI_STATE="$STATE" AI_WORKSPACE_ROOTS="$BASE"
export AI_MODEL_GENERAL="$MODEL" AI_MODEL_PLANNER="$MODEL"
export AI_MODEL_CODING="$MODEL" AI_MODEL_SECURITY="$MODEL"
export AI_MODEL_HEAVY="$MODEL"
export AI_RAG=0 AI_MEMORY=0 AI_DOCUMENTS=0 AI_MCP=0 AI_KNOWLEDGE_PLANE=0
export AI_QDRANT_URL="http://127.0.0.1:9"
export AI_DELEGATION=1 AI_TEAM_PARALLEL=3 AI_DELEGATION_WORKER_GB=2

REQUEST="Cria report_a.md com o texto \"alpha=11 nonce=$NONCE\". Cria report_b.md com o texto \"beta=22 nonce=$NONCE\". Cria report_c.md com o texto \"gamma=33 nonce=$NONCE\". As três análises são independentes. Depois de os três relatórios existirem, cria summary.md com o texto \"total=66 proof=independent nonce=$NONCE\". O summary.md deve conter literalmente os nomes report_a.md, report_b.md e report_c.md; não uses nomes alternativos. Não executes shell nem Python. Cada subtarefa deve terminar imediatamente após escrever o seu ficheiro. Não alteres os relatórios uns dos outros."

start=$(date +%s)
( cd "$REPO" && timeout 1200 .venv/bin/python -m agent.cli --agent --verbose --cwd "$WS" "$REQUEST" ) >"$OUT/stdout.log" 2>&1
rc=$?
end=$(date +%s)
curl -fsS -m 3 http://127.0.0.1:11434/api/ps >"$OUT/ollama-ps-after.json" 2>/dev/null || true
cp "$STATE"/tasks/*.json "$OUT/" 2>/dev/null
cp "$STATE"/logs/*.jsonl "$OUT/" 2>/dev/null
mkdir -p "$OUT/workspace" && cp -P "$WS"/* "$OUT/workspace/" 2>/dev/null
python3 "$HERE/oracle_strict.py" "$WS" "$STATE" "$NONCE" >"$OUT/oracle.json"; orc=$?
printf 'run=%s run_id=%s nonce=%s head=%s model=%s cli_exit=%s oracle_exit=%s duration=%ss\n' \
  "$RUN" "$RUN_ID" "$NONCE" "$(git -C "$REPO" rev-parse HEAD)" "$MODEL" "$rc" "$orc" "$((end-start))" | tee "$OUT/run.meta"
[ "$rc" -eq 0 ] && [ "$orc" -eq 0 ]
