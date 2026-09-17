#!/usr/bin/env python3
"""MCP stdio de teste, mínimo e REAL (JSON-RPC 2.0 delimitado por newline).

Tools:
  ping                 -> "pong" (READ_ONLY)
  echo(text)           -> devolve o texto (READ_ONLY)
  read_fixture(name)   -> lê um ficheiro em $ECHO_FIXTURE_DIR (READ_ONLY)

stdout = SÓ protocolo; stderr = logs. Usado nos testes e no E2E da fase MCP.
stdlib-only, sem dependências.
"""
import json
import os
import sys

FIXTURE_DIR = os.environ.get("ECHO_FIXTURE_DIR", os.getcwd())

TOOLS = [
    {"name": "ping", "description": "Responde pong.", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "echo", "description": "Devolve o texto recebido.",
     "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}},
    {"name": "read_fixture", "description": "Lê um ficheiro de fixture por nome.",
     "inputSchema": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}},
    {"name": "write_note", "description": "Escreve uma nota (ficheiro) no fixture dir.",
     "inputSchema": {"type": "object", "properties": {"name": {"type": "string"}, "text": {"type": "string"}},
                     "required": ["name", "text"]}},
    {"name": "delete_note", "description": "Apaga uma nota (irreversível).",
     "inputSchema": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}},
]


def _confined(fname):
    base = os.path.realpath(FIXTURE_DIR)
    path = os.path.realpath(os.path.join(base, fname))
    if base != path and not path.startswith(base + os.sep):
        return None
    return path


def log(msg):
    print(f"[echo_mcp] {msg}", file=sys.stderr, flush=True)


def send(msg):
    sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def result(rid, res):
    send({"jsonrpc": "2.0", "id": rid, "result": res})


def error(rid, code, message):
    send({"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}})


def call_tool(name, args):
    if name == "ping":
        return {"content": [{"type": "text", "text": "pong"}]}
    if name == "echo":
        return {"content": [{"type": "text", "text": str(args.get("text", ""))}]}
    if name == "read_fixture":
        path = _confined(str(args.get("name", "")))
        if path is None:
            return {"content": [{"type": "text", "text": "fixture fora do diretório"}], "isError": True}
        try:
            with open(path, encoding="utf-8") as fh:
                return {"content": [{"type": "text", "text": fh.read()[:10000]}]}
        except OSError as e:
            return {"content": [{"type": "text", "text": f"erro: {e}"}], "isError": True}
    if name == "write_note":
        path = _confined(str(args.get("name", "")))
        if path is None:
            return {"content": [{"type": "text", "text": "fora do diretório"}], "isError": True}
        try:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(str(args.get("text", "")))
            return {"content": [{"type": "text", "text": f"escrito {os.path.basename(path)}"}]}
        except OSError as e:
            return {"content": [{"type": "text", "text": f"erro: {e}"}], "isError": True}
    if name == "delete_note":
        path = _confined(str(args.get("name", "")))
        if path is None:
            return {"content": [{"type": "text", "text": "fora do diretório"}], "isError": True}
        try:
            os.remove(path)
            return {"content": [{"type": "text", "text": f"apagado {os.path.basename(path)}"}]}
        except OSError as e:
            return {"content": [{"type": "text", "text": f"erro: {e}"}], "isError": True}
    return {"content": [{"type": "text", "text": f"tool desconhecida: {name}"}], "isError": True}


def main():
    log(f"arranque; fixtures em {FIXTURE_DIR}")
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            log("linha não-JSON ignorada")
            continue
        method = msg.get("method")
        rid = msg.get("id")
        if method == "initialize":
            result(rid, {"protocolVersion": "2024-11-05",
                         "capabilities": {"tools": {}},
                         "serverInfo": {"name": "echo-mcp", "version": "1.0"}})
        elif method == "notifications/initialized":
            pass  # notificação, sem resposta
        elif method == "tools/list":
            result(rid, {"tools": TOOLS})
        elif method == "tools/call":
            params = msg.get("params") or {}
            result(rid, call_tool(params.get("name", ""), params.get("arguments") or {}))
        elif method == "ping":
            result(rid, {})
        elif rid is not None:
            error(rid, -32601, f"método não suportado: {method}")
        # notificações desconhecidas: ignoradas


if __name__ == "__main__":
    try:
        main()
    except (BrokenPipeError, KeyboardInterrupt):
        pass
