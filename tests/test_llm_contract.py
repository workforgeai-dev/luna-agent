"""Contrato HTTP do LLM: endpoint ausente, inválido, incompleto e válido.

Testes determinísticos, sem Ollama/GPU nem modelo externo. Não substituem o
teste real de integração; isolam a classificação de falhas que esse teste
consome.
"""
from __future__ import annotations

import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from agent.config import AgentConfig
from agent.llm import LLM, LLMError


class _Handler(BaseHTTPRequestHandler):
    payload = b'{"choices":[{"message":{"content":"ok"}}]}'
    status = 200

    def do_POST(self):  # noqa: N802
        self.rfile.read(int(self.headers.get("Content-Length", "0")))
        self.send_response(self.status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(self.payload)))
        self.end_headers()
        self.wfile.write(self.payload)

    def log_message(self, *args):
        pass


def _server(payload: bytes, status: int = 200):
    handler = type("H", (_Handler,), {"payload": payload, "status": status})
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}/v1/chat/completions"


def _cfg(tmp_path, endpoint: str) -> AgentConfig:
    cfg = AgentConfig(state_root=tmp_path / "state", llm_endpoint=endpoint,
                      llm_timeout=2, governor_enabled=False)
    return cfg


def test_endpoint_ausente_classifica_unreachable(tmp_path):
    sock = socket.socket(); sock.bind(("127.0.0.1", 0)); port = sock.getsockname()[1]; sock.close()
    cfg = _cfg(tmp_path, f"http://127.0.0.1:{port}/v1/chat/completions")
    with pytest.raises(LLMError) as exc:
        LLM(cfg).complete([{"role": "user", "content": "x"}])
    assert exc.value.kind in ("unreachable", "server")


def test_resposta_invalida_falha(tmp_path):
    srv, endpoint = _server(b"isto nao e json")
    try:
        with pytest.raises(LLMError) as exc:
            LLM(_cfg(tmp_path, endpoint)).complete([{"role": "user", "content": "x"}])
        assert exc.value.kind == "invalid"
    finally:
        srv.shutdown(); srv.server_close()


def test_resposta_sem_choices_falha(tmp_path):
    srv, endpoint = _server(b'{"choices":[]}')
    try:
        with pytest.raises(LLMError) as exc:
            LLM(_cfg(tmp_path, endpoint)).complete([{"role": "user", "content": "x"}])
        assert "conte" in str(exc.value).lower() or "sem" in str(exc.value).lower()
    finally:
        srv.shutdown(); srv.server_close()


def test_resposta_valida_devolve_conteudo(tmp_path):
    srv, endpoint = _server(json.dumps(
        {"choices": [{"message": {"content": "resposta-controlada"}}]}).encode())
    try:
        got = LLM(_cfg(tmp_path, endpoint)).complete([{"role": "user", "content": "x"}])
        assert got == "resposta-controlada"
    finally:
        srv.shutdown(); srv.server_close()
