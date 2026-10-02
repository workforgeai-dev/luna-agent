"""L4.2: mede cold TTFT real (modelo NÃO residente) de cada candidato LLM
instalado, com o MESMO corpo de pedido que agent/llm.py::complete() envia
(OpenAI-compat, num_ctx 8192, reasoning_effort none), max_tokens=1.
Só local (Ollama em localhost). Descarrega o modelo antes (keep_alive=0)."""
import json, sys, time, urllib.request

BASE = "http://localhost:11434"
EP = BASE + "/v1/chat/completions"
MODELS = sys.argv[1:]

def post(url, body, timeout=300):
    req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode() or "{}")

def resident():
    with urllib.request.urlopen(BASE + "/api/ps", timeout=5) as r:
        return [m["name"] for m in json.loads(r.read().decode())["models"]]

out = {}
for m in MODELS:
    for r in resident():
        post(BASE + "/api/generate", {"model": r, "keep_alive": 0})
    time.sleep(2)
    assert not resident(), resident()
    body = {"model": m, "messages": [{"role": "user", "content": "ok"}], "stream": False,
            "temperature": 0.2, "max_tokens": 1, "options": {"num_ctx": 8192},
            "reasoning_effort": "none"}
    t0 = time.monotonic()
    post(EP, body)
    cold = time.monotonic() - t0
    t0 = time.monotonic()
    post(EP, body)
    warm = time.monotonic() - t0
    out[m] = {"cold_ttft_s": round(cold, 1), "warm_ttft_s": round(warm, 2)}
    print(m, out[m], flush=True)
for r in resident():
    post(BASE + "/api/generate", {"model": r, "keep_alive": 0})
print(json.dumps(out))
