#!/usr/bin/env python3
"""Short controlled inference soak for LUNA 2.0 qualification.

Direct Ollama API only. No downloads, no persistent data, no service changes.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

MODEL = "qwen3.6:35b-a3b"
BASE = "http://127.0.0.1:11434"
OUT = Path("/tmp/opencode/extended-soak")
OUT.mkdir(parents=True, exist_ok=True)
DURATION = 360.0
samples = []
requests_log = []
stop_reason = None
started = time.time()


def now():
    return datetime.now(timezone.utc).isoformat()


def api(path, body=None, timeout=180):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(
        BASE + path, data=data,
        headers={"Content-Type": "application/json"} if data else {},
        method="POST" if data else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def sensors():
    out = {}
    try:
        txt = subprocess.run(["sensors"], capture_output=True, text=True,
                             timeout=5).stdout
        for key in ("Tctl", "edge", "junction", "mem"):
            m = re.search(rf"^{key}:\s*\+?([0-9.]+)", txt, re.M)
            if m:
                out[key] = float(m.group(1))
    except Exception as e:
        out["error"] = str(e)
    return out


def gpu_busy():
    try:
        p = Path("/sys/class/drm/card1/device/gpu_busy_percent")
        if not p.exists():
            p = next(Path("/sys/class/drm").glob("card*/device/gpu_busy_percent"))
        return int(p.read_text().strip())
    except Exception:
        return None


def meminfo():
    d = {}
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            k, v = line.split(":", 1)
            if k in ("MemTotal", "MemAvailable", "SwapTotal", "SwapFree"):
                d[k] = int(v.strip().split()[0])
    except Exception:
        pass
    return d


def ps_models():
    try:
        return api("/api/ps").get("models", [])
    except Exception as e:
        return [{"error": str(e)}]


def one(i: int, tag: str):
    prompt = (f"[{tag} {i}] Explica em três frases porque é que a verificação "
              f"independente é importante num sistema agentic. Responde em "
              f"português de Portugal.")
    body = {
        "model": MODEL, "prompt": prompt, "stream": False, "keep_alive": "5m",
        "options": {"num_predict": 80, "temperature": 0.1, "num_ctx": 8192},
    }
    t0 = time.time()
    try:
        r = api("/api/generate", body)
        dt = time.time() - t0
        ec = int(r.get("eval_count") or 0)
        ed = float(r.get("eval_duration") or 0) / 1e9
        rec = {
            "tag": tag, "i": i, "ok": True, "wall_s": round(dt, 4),
            "eval_count": ec, "eval_s": round(ed, 4),
            "tok_s": round(ec / ed, 2) if ed else None,
            "load_ms": round(float(r.get("load_duration") or 0) / 1e6, 1),
            "response_chars": len(r.get("response") or ""),
            "at": now(),
        }
    except Exception as e:
        rec = {"tag": tag, "i": i, "ok": False, "wall_s": round(time.time() - t0, 4),
               "error": f"{type(e).__name__}: {e}", "at": now()}
    requests_log.append(rec)
    return rec


def sample(tag):
    s = {
        "at": now(), "elapsed_s": round(time.time() - started, 2), "tag": tag,
        "temp": sensors(), "gpu_busy": gpu_busy(), "mem_kb": meminfo(),
        "models": ps_models(),
    }
    samples.append(s)
    return s


def sequential(tag, n):
    return [one(i, tag) for i in range(1, n + 1)]


def concurrent(tag, n):
    out = []
    with ThreadPoolExecutor(max_workers=n) as ex:
        futs = [ex.submit(one, i, tag) for i in range(1, n + 1)]
        for f in as_completed(futs):
            out.append(f.result())
    return out


def main():
    global stop_reason
    # hard preconditions
    ps = ps_models()
    if ps:
        raise SystemExit(f"modelos já carregados, não invadir: {ps}")
    digest = api("/api/show", {"model": MODEL}).get("digest")
    sample("pre")
    t0 = time.time()
    warm = one(0, "warmup")
    sample("warmup")
    if not warm.get("ok"):
        raise SystemExit(f"warmup falhou: {warm}")
    stages = [
        ("baseline", lambda: sequential("baseline", 2)),
        ("light", lambda: sequential("light", 3)),
        ("moderate", lambda: sequential("moderate", 4)),
        ("conc2", lambda: concurrent("conc2", 2)),
        ("conc3", lambda: concurrent("conc3", 3)),
    ]
    for name, fn in stages:
        if time.time() - started > DURATION:
            stop_reason = "duration"
            break
        fn()
        sample(name)
        if stop_reason:
            break
    # sustained mild load until duration, with periodic samples
    i = 100
    while time.time() - started < DURATION:
        rec = one(i, "sustained")
        i += 1
        if not rec.get("ok"):
            stop_reason = "request_error"
            sample("error")
            break
        if i % 5 == 0:
            sample("sustained")
        # stop immediately if game-guard kills the service
        try:
            api("/api/ps", timeout=2)
        except Exception:
            stop_reason = "ollama_unreachable"
            sample("ollama_unreachable")
            break
    sample("final")
    # unload only our model
    try:
        api("/api/generate", {"model": MODEL, "keep_alive": 0, "prompt": ""})
    except Exception:
        pass
    payload = {
        "model": MODEL, "digest": digest, "duration_target_s": DURATION,
        "duration_s": round(time.time() - started, 2), "stop_reason": stop_reason,
        "started": datetime.fromtimestamp(started, timezone.utc).isoformat(),
        "requests": requests_log, "samples": samples,
    }
    (OUT / "extended-soak.json").write_text(json.dumps(payload, indent=2) + "\n")
    ok = [r for r in requests_log if r.get("ok")]
    bad = [r for r in requests_log if not r.get("ok")]
    print(json.dumps({
        "duration_s": payload["duration_s"], "stop_reason": stop_reason,
        "requests": len(requests_log), "ok": len(ok), "failed": len(bad),
        "tok_s_avg": round(sum(r["tok_s"] for r in ok if r.get("tok_s")) /
                            max(1, len([r for r in ok if r.get("tok_s")])), 2),
        "wall_avg_s": round(sum(r["wall_s"] for r in ok) / max(1, len(ok)), 3),
        "max_temp": max((max(s["temp"].values()) for s in samples
                         if s["temp"].get("Tctl") or s["temp"].get("edge")),
                        default=None),
        "max_vram_gb": round(max((m.get("size_vram", 0) for s in samples
                                  for m in s["models"]), default=0) / 1e9, 2),
    }, indent=2))
    (OUT / "summary.json").write_text(json.dumps({
        "duration_s": payload["duration_s"], "stop_reason": stop_reason,
        "requests": len(requests_log), "ok": len(ok), "failed": len(bad),
    }, indent=2) + "\n")


if __name__ == "__main__":
    main()
