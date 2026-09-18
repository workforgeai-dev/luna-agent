#!/usr/bin/env bash
# bench_model.sh — mede load/TTFT/throughput de um modelo Ollama (missão §37).
# Uso: ./bench_model.sh <modelo> [prompt]   (ex.: ./bench_model.sh qwen3.6:35b-a3b)
# Requisito: Ollama acessível (AI_OLLAMA ou http://127.0.0.1:11434). Só métricas:
# não instala nada, não muda modelos, não toca no core.
set -euo pipefail
MODEL="${1:?uso: bench_model.sh <modelo> [prompt]}"
PROMPT="${2:-Explica em 3 frases como funciona o DuckDB.}"
HOST="${AI_OLLAMA:-http://127.0.0.1:11434}"

echo "== benchmark: $MODEL @ $HOST =="
# 1) load + TTFT: primeiro pedido (modelo frio se não estava em memória)
python3 - "$MODEL" "$PROMPT" "$HOST" <<'PY'
import json, sys, time, urllib.request
model, prompt, host = sys.argv[1], sys.argv[2], sys.argv[3]
def call(n_predict=256):
    body = json.dumps({"model": model, "prompt": prompt, "stream": True,
                       "options": {"num_ctx": 8192, "num_predict": n_predict}}).encode()
    req = urllib.request.Request(f"{host}/api/generate", data=body,
                                 headers={"Content-Type": "application/json"})
    t0 = time.perf_counter(); ttft = None; toks = 0
    with urllib.request.urlopen(req, timeout=600) as r:
        for line in r:
            d = json.loads(line)
            if d.get("response") and ttft is None:
                ttft = time.perf_counter() - t0
            if d.get("done"):
                toks = d.get("eval_count", toks)
                eval_ns = d.get("eval_duration", 0)
                p_eval_ns = d.get("prompt_eval_duration", 0)
                p_toks = d.get("prompt_eval_count", 0)
    total = time.perf_counter() - t0
    return {"ttft_s": round(ttft, 3) if ttft else None,
            "tok_s_gen": round(toks / (eval_ns / 1e9), 1) if eval_ns else None,
            "tok_s_prompt": round(p_toks / (p_eval_ns / 1e9), 1) if p_eval_ns else None,
            "total_s": round(total, 2), "n_gen": toks}
r1 = call()          # frio (inclui load)
r2 = call()          # quente (modelo já em memória)
print(json.dumps({"model": model, "cold": r1, "warm": r2}, ensure_ascii=False, indent=1))
PY
