"""L4.2: prova de que o Ollama liberta residentes ociosos para carregar outro
modelo quando a memória livre não chega (base de "residente = recuperável" no
cálculo de headroom do placement). Só localhost; nenhum modelo instalado ou
apagado; keep_alive=0 no fim deixa o Ollama como o Ollama o deixaria.

    .venv/bin/python experiments/l4_2_placement/eviction_probe.py
"""
import json
import re
import time
import urllib.request
from pathlib import Path

OL = "http://127.0.0.1:11434"
OUT = Path(__file__).with_name("eviction_2026-10-02.txt")


def _post(path, body, timeout=300):
    req = urllib.request.Request(OL + path, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(req, timeout=timeout))


def ps():
    with urllib.request.urlopen(OL + "/api/ps", timeout=2) as r:
        return {m["name"]: round(m["size"] / 1024 ** 3, 1) for m in json.load(r)["models"]}


def mem_avail():
    kb = int(re.search(r"MemAvailable:\s+(\d+)", Path("/proc/meminfo").read_text()).group(1))
    return round(kb / 1024 ** 2, 1)


def load(m):
    t = time.monotonic()
    _post("/api/generate", {"model": m, "prompt": "ok", "stream": False, "keep_alive": "10m",
                            "options": {"num_predict": 1}})
    return round(time.monotonic() - t, 1)


lines = []
log = lambda s: (print(s, flush=True), lines.append(s))  # noqa: E731
for n in ps():
    _post("/api/generate", {"model": n, "keep_alive": 0})
time.sleep(3)
log(f"inicio: residentes={ps()} MemAvailable={mem_avail()}GiB")
for m in ("qwen3.6:35b-a3b", "qwen3-coder:30b"):
    log(f"load {m}: {load(m)}s -> residentes={ps()} MemAvailable={mem_avail()}GiB")
log(f"load cy4k:latest (29GB, > MemAvailable): {load('cy4k:latest')}s -> "
    f"residentes={ps()} MemAvailable={mem_avail()}GiB")
for n in ps():
    _post("/api/generate", {"model": n, "keep_alive": 0})
log(f"fim (keep_alive=0): residentes={ps()}")
OUT.write_text(f"# {time.strftime('%Y-%m-%d %H:%M')} eviction_probe.py\n" + "\n".join(lines) + "\n")
