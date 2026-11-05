#!/usr/bin/env python3
"""Benchmark mínimo e opt-in do Model Gateway contra Ollama local.

Não corre em CI nem na suite. Exemplo:
    AI_GATEWAY_LIVE=1 python benchmarks/model_gateway_benchmark.py \
        --model qwen3:4b --out /tmp/gateway-bench.json

Separar capability (forma válida) de qualidade (resposta correta) é
intencional: passar o JSON não prova raciocínio geral.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent.config import AgentConfig  # noqa: E402
from agent.llm import LLM  # noqa: E402
from agent.model_gateway import (  # noqa: E402
    InferenceRequest, ModelGateway, ProviderResponse, Status,
)

CASES = [
    ("texto", "Responde apenas com a palavra OK.", None, None),
    ("json", 'Responde APENAS com JSON válido: {"cidade": "Lisboa", "populacao": 545000}.',
     {"type": "object", "required": ["cidade", "populacao"],
      "properties": {"cidade": {"type": "string"},
                     "populacao": {"type": "integer"}}}, None),
    ("tool", "Propõe uma chamada à tool read_file para /tmp/x, em JSON "
             '{"tool_calls":[{"name":"read_file","arguments":{"path":"/tmp/x"}}]}.', None,
     [{"type": "function", "function": {"name": "read_file"}}]),
    ("long_context", "Resume em uma frase o texto seguinte: " + ("luna " * 400), None, None),
]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=os.environ.get("AI_GATEWAY_LIVE_MODEL", "qwen3:4b"))
    ap.add_argument("--out", default="/tmp/gateway-bench.json")
    ap.add_argument("--max-tokens", type=int, default=64)
    args = ap.parse_args()
    if os.environ.get("AI_GATEWAY_LIVE") != "1":
        print("AI_GATEWAY_LIVE=1 é obrigatório; benchmark não corre por omissão")
        return 2
    cfg = AgentConfig(governor_enabled=False)
    if os.environ.get("AI_LLM_ENDPOINT"):
        cfg.llm_endpoint = os.environ["AI_LLM_ENDPOINT"]
    llm = LLM(cfg)
    gw = ModelGateway(config=cfg, dispatch=lambda **kw: ProviderResponse(
        *llm._complete_direct(kw["model"], kw["messages"],
                              temperature=kw["temperature"],
                              max_tokens=kw["max_tokens"],
                              no_think=kw["no_think"], timeout=kw["timeout"])))
    rows = []
    for name, prompt, schema, tools in CASES:
        t0 = time.monotonic()
        r = gw.complete(InferenceRequest(
            messages=[{"role": "user", "content": prompt}],
            task_id=f"bench-{name}", model_hint=args.model,
            required_capabilities=(), max_output_tokens=args.max_tokens,
            timeout_s=180, temperature=0.0, json_schema=schema, tools=tools,
        ))
        rows.append({
            "case": name, "model": r.model, "status": r.status.value,
            "latency_ms": int((time.monotonic() - t0) * 1000),
            "tokens": r.usage, "truncated": r.truncated,
            "valid_structured": r.structured is not None,
            "error": r.error,
        })
    out = {"model": args.model, "endpoint": cfg.llm_endpoint, "rows": rows}
    Path(args.out).write_text(json.dumps(out, indent=2, ensure_ascii=False))
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0 if all(r["status"] == Status.COMPLETED.value for r in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
