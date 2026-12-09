#!/usr/bin/env bash
# Read-only environment gate for LUNA live qualification (2026-12-09).
# Never loads/unloads a model: only /api/ps, /api/tags, ps and /proc/meminfo.
set -u
MODEL="${LUNA_LIVE_MODEL:-qwen4:35b-a3b}"
OLLAMA="${OLLAMA_HOST_URL:-http://127.0.0.1:11434}"
MIN_AVAIL_GB="${MIN_AVAIL_GB:-36}"
MIN_AVAIL_LOADED_GB="${MIN_AVAIL_LOADED_GB:-8}"
rc=0
aico=$(ps -eo pid,args | grep -E 'ai-worktrees/aico-|/aico[-_/]' | grep -v grep | wc -l)
if [ "$aico" -gt 0 ]; then echo "REFUSE: $aico processo(s) AICO ativos" >&2; rc=3; fi
ps_json=$(curl -fsS -m 3 "$OLLAMA/api/ps") || { echo "REFUSE: Ollama inacessível em $OLLAMA" >&2; exit 4; }
others=$(printf '%s' "$ps_json" | grep -o '"name":"[^"]*"' | sort -u | grep -v "\"name\":\"$MODEL\"" || true)
if [ -n "$others" ]; then echo "REFUSE: outro modelo carregado: $others" >&2; rc=2; fi
digest=$(curl -fsS -m 5 "$OLLAMA/api/tags" | python3 -c '
import json, sys
m = [x for x in json.load(sys.stdin)["models"] if x["name"] == sys.argv[1]]
print(m[0]["digest"] if m else "")' "$MODEL")
if [ -z "$digest" ]; then echo "REFUSE: modelo $MODEL ausente do Ollama" >&2; rc=5; fi
avail=$(awk '/MemAvailable/ {printf "%d", $2/1048576}' /proc/meminfo)
# Se o modelo já está carregado não é preciso espaço para o carregar outra vez;
# exige-se apenas folga para o processo do agente e ferramentas.
if printf '%s' "$ps_json" | grep -q "\"name\":\"$MODEL\""; then
  MIN_AVAIL_GB="$MIN_AVAIL_LOADED_GB"
  note=" (modelo ja carregado)"
fi
if [ "$avail" -lt "$MIN_AVAIL_GB" ]; then echo "REFUSE: RAM disponível ${avail}G < ${MIN_AVAIL_GB}G${note:-}" >&2; rc=6; fi
if [ "${AI_KNOWLEDGE_PLANE:-0}" != "0" ]; then echo "REFUSE: AI_KNOWLEDGE_PLANE != 0" >&2; rc=7; fi
echo "preflight rc=$rc model=$MODEL digest=$digest loaded=$(printf '%s' "$ps_json" | grep -o '"name":"[^"]*"' | tr '\n' ' ') avail=${avail}G aico=$aico"
exit $rc
