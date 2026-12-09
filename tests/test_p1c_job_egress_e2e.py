"""E2E: Job real através de supervisor cgroup, bwrap, relay e P1-B.

O endpoint é um LLM simulado local: prova transporte/contrato HTTP e o fluxo
Job completo, NÃO inferência de um modelo real. Nenhum modelo é carregado.
"""
from __future__ import annotations

import json
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from agent.config import AgentConfig
from agent.jobs import JobManager

import _env


def _require_job_runtime():
    """Pré-requisitos reais do Job: cgroup/systemd user e bwrap verificado.
    Local salta com razão; qualificação estrita falha."""
    from agent import cgroup_supervisor as cg
    from agent import tools
    ok, why = cg.available()
    _env.service_gate(ok, _env.missing(f"jobs P1-C: {why}"))
    _env.service_gate(tools._sandbox_disponivel(), _env.missing("bwrap com isolamento verificado"))


class _MockLLM(BaseHTTPRequestHandler):
    hits: list[str] = []

    def log_message(self, *_a):
        pass

    def _send(self, obj):
        raw = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        self.hits.append(self.path)
        self._send({"models": []})

    def do_POST(self):
        n = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(n).decode("utf-8", "replace")
        try:
            req = json.loads(raw)
        except json.JSONDecodeError:
            req = {}
        prompt = " ".join(m.get("content", "") for m in req.get("messages", [])
                          if isinstance(m, dict))
        self.hits.append(self.path)
        if self.path.endswith("/api/tags") or self.path.endswith("/api/ps"):
            content = '{"models":[]}'
        elif "Próxima ação" in prompt:
            content = '{"done": true, "result": "ok"}'
        elif "ESTRUTURA do trabalho" in prompt or "array JSON" in prompt:
            content = "[]"
        elif "planeador" in prompt:
            content = "1. responder"
        else:
            content = '{"done": true, "result": "ok"}'
        self._send({"choices": [{"message": {"content": content}}],
                    "usage": {"prompt_tokens": 1, "completion_tokens": 1}})


def test_job_llm_transport_through_p1b_and_cgroup():
    _require_job_runtime()
    _MockLLM.hits = []
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _MockLLM)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    td = tempfile.mkdtemp(prefix="m512-job-e2e-")
    ws = Path(td) / "workspace"
    ws.mkdir()
    try:
        cfg = AgentConfig(state_root=Path(td) / "state")
        cfg.rag_enabled = False
        cfg.memory_enabled = False
        cfg.mcp_enabled = False
        cfg.llm_endpoint = f"http://127.0.0.1:{port}/v1/chat/completions"
        cfg.ensure()
        jm = JobManager(cfg)
        cur = None
        task = None
        # O supervisor systemd pode sofrer uma falha transitória de arranque
        # sob carga; repetimos o fluxo completo, nunca substituindo por mock.
        for _ in range(3):
            task = jm.submit("Diz apenas ok", working_directory=str(ws), surface="ai")
            deadline = time.time() + 60
            while time.time() < deadline:
                cur = jm.tm.get(task.id)
                if cur is not None and cur.status.terminal:
                    break
                time.sleep(0.25)
            cur = jm.tm.get(task.id)
            if cur is not None and cur.status.value == "COMPLETED":
                break
        assert cur is not None and cur.status.terminal
        assert cur.status.value == "COMPLETED", (cur.status, cur.errors)
        assert cur.result == "ok"
        assert "/v1/chat/completions" in _MockLLM.hits
        lock = cfg.tasks_dir / f"{task.id}.worker"
        deadline = time.time() + 10
        while lock.exists() and time.time() < deadline:
            time.sleep(0.1)
        assert not lock.exists()
        events = jm.tm.events(task.id)
        kinds = [e.get("event") for e in events]
        assert "job.supervisor_started" in kinds
        assert "job.worker_started" in kinds
        # scope/cgroup já não deve estar activo; consultar a unit real registada
        # na linha job.supervisor_started (não inventar um nome).
        import subprocess
        deadline = time.time() + 10
        listed = ""
        while time.time() < deadline:
            listed = subprocess.run(
                ["systemctl", "--user", "list-units", "--all", "--no-legend",
                 f"luna-job-{task.id}-*"],
                capture_output=True, text=True, timeout=5).stdout
            if not any("active" in line for line in listed.splitlines()):
                break
            time.sleep(0.1)
        assert not any("active" in line for line in listed.splitlines()), listed
    finally:
        srv.shutdown()


def test_job_scope_is_cleaned_after_llm_failure(monkeypatch):
    """Falha do LLM não pode deixar scope/worker do job activo."""
    _require_job_runtime()
    import subprocess
    import pytest
    from agent import cgroup_supervisor as cg
    from agent.contracts import TaskState

    class _BadLLM(BaseHTTPRequestHandler):
        def log_message(self, *_a):
            pass

        def do_POST(self):
            self.send_response(403)
            self.send_header("Content-Length", "0")
            self.end_headers()

    srv = ThreadingHTTPServer(("127.0.0.1", 0), _BadLLM)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    td = tempfile.mkdtemp(prefix="m512-job-fail-")
    ws = Path(td) / "workspace"; ws.mkdir()
    monkeypatch.setenv("AI_LLM_TIMEOUT", "2")
    try:
        cfg = AgentConfig(state_root=Path(td) / "state")
        cfg.llm_endpoint = f"http://127.0.0.1:{srv.server_address[1]}/v1/chat/completions"
        cfg.llm_timeout = 2
        cfg.rag_enabled = cfg.memory_enabled = cfg.mcp_enabled = False
        cfg.ensure()
        jm = JobManager(cfg)
        task = jm.submit("falha controlada", working_directory=str(ws), surface="ai")
        deadline = time.time() + 30
        cur = None
        while time.time() < deadline:
            cur = jm.tm.get(task.id)
            if cur is not None and cur.status.terminal:
                break
            time.sleep(0.1)
        assert cur is not None and cur.status == TaskState.FAILED, (cur.status if cur else None, cur.errors if cur else None)
        deadline = time.time() + 15
        listed = ""
        while time.time() < deadline:
            listed = subprocess.run(
                ["systemctl", "--user", "list-units", "--all", "--no-legend",
                 f"luna-job-{task.id}-*"], capture_output=True, text=True, timeout=5).stdout
            if not any("active" in line for line in listed.splitlines()):
                break
            time.sleep(0.1)
        assert not any("active" in line for line in listed.splitlines()), listed
    finally:
        srv.shutdown()
