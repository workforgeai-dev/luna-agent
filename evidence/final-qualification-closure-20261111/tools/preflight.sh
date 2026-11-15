#!/usr/bin/env bash
# Read-only environment gate for LUNA live qualification. Exit 0 = free to run.
# Never loads, unloads or touches a model: only /api/ps, /api/tags, ps, free.
set -u
MODEL="qwen3.6:35b-a3b"
DIGEST="096fdbd02fe620fc10cbeb6537e080f8041aece851e5d696aed024d4f70f2e47"
OLLAMA="${OLLAMA_HOST_URL:-http://127.0.0.1:11434}"
MIN_AVAIL_GB="${MIN_AVAIL_GB:-30}"
rc=0
aico=$(ps -eo pid,args | grep -E 'ai-worktrees/aico-|/aico[-_/]' | grep -v grep | wc -l)
if [ "$aico" -gt 0 ]; then echo "REFUSE: $aico processo(s) AICO ativos" >&2; rc=3; fi
ps_json=$(curl -fsS -m 3 "$OLLAMA/api/ps") || { echo "REFUSE: Ollama inacessível em $OLLAMA" >&2; exit 4; }
others=$(printf '%s' "$ps_json" | grep -o '"name":"[^"]*"' | sort -u | grep -v "\"name\":\"$MODEL\"" || true)
if [ -n "$others" ]; then echo "REFUSE: outro modelo carregado: $others" >&2; rc=2; fi
got=$(curl -fsS -m 5 "$OLLAMA/api/tags" | python3 -c '
import json, sys
m = [x for x in json.load(sys.stdin)["models"] if x["name"] == sys.argv[1]]
print(m[0]["digest"] if m else "")' "$MODEL")
if [ "$got" != "$DIGEST" ]; then echo "REFUSE: digest de $MODEL = '$got', esperado $DIGEST" >&2; rc=5; fi
avail=$(awk '/MemAvailable/ {printf "%d", $2/1048576}' /proc/meminfo)
if [ "$avail" -lt "$MIN_AVAIL_GB" ]; then echo "REFUSE: RAM disponível ${avail}G < ${MIN_AVAIL_GB}G" >&2; rc=6; fi
if [ "${AI_KNOWLEDGE_PLANE:-0}" != "0" ]; then echo "REFUSE: AI_KNOWLEDGE_PLANE != 0" >&2; rc=7; fi
echo "preflight rc=$rc model=$MODEL digest=$got loaded=$(printf '%s' "$ps_json" | grep -o '"name":"[^"]*"' | tr '\n' ' ') avail=${avail}G aico=$aico"
exit $rc
