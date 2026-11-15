#!/usr/bin/env bash
# One isolated live team E2E: forced team, real model, real tools (read + write).
# Usage: run_live_e2e.sh <base-tmp-dir> <out-dir>
# The base dir must be a fresh mktemp -d; nothing is written outside it and out-dir.
set -u
BASE="${1:?base}"; OUT="${2:?out dir}"
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(git -C "$HERE" rev-parse --show-toplevel)"
"$HERE/preflight.sh" || exit $?
WS="$BASE/ws-e2e"; STATE="$BASE/state-e2e"
[ -e "$WS" ] || [ -e "$STATE" ] && { echo "REFUSE: $WS/$STATE já existem" >&2; exit 8; }
mkdir -p "$WS" "$STATE" "$OUT"
RUN_ID="$(python3 -c 'import uuid; print(uuid.uuid4().hex)')"
NONCE="${RUN_ID:0:12}"
printf 'service=luna-e2e\ntoken=%s\nowner=qualification\n' "$NONCE" >"$WS/inventory.txt"
INV_SHA="$(sha256sum "$WS/inventory.txt" | cut -d' ' -f1)"

export AI_STATE="$STATE" AI_WORKSPACE_ROOTS="$BASE"
export AI_MODEL_GENERAL=qwen3.6:35b-a3b AI_MODEL_PLANNER=qwen3.6:35b-a3b
export AI_MODEL_CODING=qwen3.6:35b-a3b AI_MODEL_SECURITY=qwen3.6:35b-a3b
export AI_MODEL_HEAVY=qwen3.6:35b-a3b
export AI_RAG=0 AI_MEMORY=0 AI_DOCUMENTS=0 AI_MCP=0 AI_KNOWLEDGE_PLANE=0
export AI_DELEGATION=0 AI_TEAM_PARALLEL=3
env | grep -E '^AI_' | sort >"$OUT/effective-env.txt"

REQUEST="Lê o ficheiro inventory.txt deste diretório e descobre o valor do campo token. Depois cria o ficheiro answer.md com exatamente uma linha no formato \"token=<valor lido> verified=yes\", substituindo <valor lido> pelo valor real. Não alteres inventory.txt. Não executes shell nem Python. No fim, resume em duas frases o que foi feito."

start=$(date +%s)
( cd "$REPO" && timeout 1200 python3 -m agent.cli --agent --team --verbose-team --verbose --cwd "$WS" "$REQUEST" ) >"$OUT/stdout.log" 2>&1
rc=$?
end=$(date +%s)
curl -fsS -m 3 http://127.0.0.1:11434/api/ps >"$OUT/ollama-ps-after.json" 2>/dev/null || true
cp "$STATE"/tasks/*.json "$OUT/" 2>/dev/null
cp "$STATE"/logs/*.jsonl "$OUT/" 2>/dev/null
mkdir -p "$OUT/workspace" && cp -P "$WS"/* "$OUT/workspace/" 2>/dev/null
python3 "$HERE/oracle_e2e.py" "$WS" "$STATE" "$NONCE" "$INV_SHA" >"$OUT/oracle.json"; orc=$?
printf 'run=e2e run_id=%s nonce=%s inventory_sha256=%s head=%s dirty=%s cli_exit=%s oracle_exit=%s duration=%ss\n' \
  "$RUN_ID" "$NONCE" "$INV_SHA" "$(git -C "$REPO" rev-parse HEAD)" \
  "$(git -C "$REPO" status --porcelain -- agent tests | wc -l)" "$rc" "$orc" "$((end-start))" | tee "$OUT/run.meta"
[ "$rc" -eq 0 ] && [ "$orc" -eq 0 ]
