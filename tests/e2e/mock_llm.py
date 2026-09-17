#!/usr/bin/env python3
"""Mock do endpoint OpenAI-compatible (Ollama) para E2E da plataforma sem GPU.
Comporta-se conforme o system prompt: planeador -> plano numerado; executor ->
acções JSON scriptadas (ficheiro de cenário); chat -> resposta fixa."""
import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer

SCENARIO = json.loads(os.environ.get("E2E_SCENARIO", "{}"))
STATE = {"actions": list(SCENARIO.get("actions", [])),
         "chat_reply": SCENARIO.get("chat_reply", "Olá! Sou a AI local.")}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):        # silencioso
        pass

    def do_GET(self):                 # readiness probe
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(n) or b"{}")
        messages = body.get("messages", [])
        system = (messages[0].get("content", "") if messages else "")
        user = (messages[-1].get("content", "") if messages else "")
        if "planeador" in system:
            plan = SCENARIO.get("plan", ["1. inspeciona o projeto", "2. conclui"])
            if isinstance(plan, list):
                content = "\n".join(f"{i}. {s}" for i, s in enumerate(plan, 1))
            else:
                content = plan
        elif "executor" in system:
            action = STATE["actions"].pop(0) if STATE["actions"] else \
                {"done": True, "result": "cenário esgotado"}
            content = json.dumps(action, ensure_ascii=False)
        else:
            content = STATE["chat_reply"]
        resp = {"choices": [{"message": {"content": content, "role": "assistant"}}]}
        data = json.dumps(resp).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


if __name__ == "__main__":
    port = int(os.environ.get("E2E_PORT", "21143"))
    HTTPServer(("127.0.0.1", port), Handler).serve_forever()
