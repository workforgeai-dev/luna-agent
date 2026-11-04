"""Testes da consolidação: self-review delimitado (repair round) e `ai doctor`."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import agent.runtime as rt
from agent.config import AgentConfig
from agent.contracts import Task, TaskState
from agent.runtime import AgentRuntime
from agent.validation import validate


class TestSelfReview(unittest.TestCase):
    def _runtime(self, tmp, actions):
        cfg = AgentConfig(state_root=Path(tmp).with_name(Path(tmp).name + "-state"))
        cfg.mcp_enabled = False
        cfg.rag_enabled = False
        cfg = cfg.ensure()
        seq = list(actions)

        rt.make_plan = lambda llm, request, context: ["passo"]

        def fake_next(llm, request, plan_, registry, history, **_):
            if seq:
                return seq.pop(0)
            return {"done": True, "result": "fim"}

        rt.next_action = fake_next
        return AgentRuntime(cfg, lambda s, d: True), cfg

    def test_self_review_retries_and_passes(self):
        """1ª escrita quebrada + self-review corrige → PASS com check self-review."""
        with tempfile.TemporaryDirectory() as tmp:
            actions = [
                {"thought": "escreve quebrado", "tool": "write_file",
                 "args": {"path": "mod.py", "content": "def x(:\n  pass\n"}},   # sintaxe má
                {"done": True, "result": "ronda 1"},
                # ronda de reparação (self-review reentra no _execute):
                {"thought": "corrige", "tool": "write_file",
                 "args": {"path": "mod.py", "content": "def x():\n  return 1\n"}},
                {"done": True, "result": "ronda 2"},
            ]
            runtime, _ = self._runtime(tmp, actions)
            task = Task(request="cria módulo", working_directory=tmp)
            task = runtime.run(task)
            self.assertEqual(task.status, TaskState.COMPLETED)
            checks = (task.validation or {}).get("checks", [])
            self.assertTrue(any(c["check"] == "self-review" for c in checks),
                            str(checks)[:200])
            self.assertEqual((task.validation or {}).get("verdict"), "PASS")

    def test_self_review_honest_fail(self):
        """Reparação impossível → veredicto FAIL e status FAILED (não finge sucesso).
        Missão maturity §5: 'Se não conseguir reparar: FAIL/PARTIAL e não sucesso
        artificial.'"""
        with tempfile.TemporaryDirectory() as tmp:
            actions = [
                {"thought": "escreve quebrado", "tool": "write_file",
                 "args": {"path": "mod.py", "content": "def x(:\n  pass\n"}},
                {"done": True, "result": "ronda 1"},
                {"thought": "não consigo corrigir", "tool": "write_file",
                 "args": {"path": "mod.py", "content": "def x(:\n  pass\n"}},  # continua má
                {"done": True, "result": "ronda 2 (ainda quebrado)"},
            ]
            runtime, _ = self._runtime(tmp, actions)
            task = Task(request="cria módulo", working_directory=tmp)
            task = runtime.run(task)
            # falha honesta: veredicto FAIL + status FAILED
            self.assertEqual((task.validation or {}).get("verdict"), "FAIL")
            self.assertEqual(task.status, TaskState.FAILED)
            self.assertTrue(task.error_records)  # erro registado com clareza

    def test_failed_probe_step_in_analysis_task_completes(self):
        """Task de análise cujo produto É a falha (step-sonda): COMPLETED com
        veredicto FAIL documentado, não FAILED artificial."""
        with tempfile.TemporaryDirectory() as tmp:
            actions = [
                {"thought": "confirma que o teste falha", "tool": "run",
                 "args": {"command": "pytest test_x.py -q"}},   # step falhado
                {"done": True, "result": "teste falha como esperado: bug reproduzido"},
            ]
            runtime, _ = self._runtime(tmp, actions)
            (Path(tmp) / "test_x.py").write_text("def test_x():\n    assert 1 == 2\n")
            task = Task(request="confirma se o bug reproduz", working_directory=tmp)
            task = runtime.run(task)
            self.assertEqual(task.status, TaskState.COMPLETED)
            # sonda pytest read-only ignorada (diagnóstico, não defeito): a task
            # não falha. Mas nada de conteúdo foi verificado, logo EXECUTED e não
            # PASS — o achado (bug reproduzido) vive no result, não no veredicto.
            self.assertEqual((task.validation or {}).get("verdict"), "EXECUTED")

    def test_no_self_review_when_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            actions = [
                {"thought": "ok", "tool": "write_file",
                 "args": {"path": "bom.py", "content": "x = 1\n"}},
                {"done": True, "result": "feito"},
            ]
            runtime, _ = self._runtime(tmp, actions)
            task = Task(request="x", working_directory=tmp)
            task = runtime.run(task)
            checks = (task.validation or {}).get("checks", [])
            self.assertFalse(any(c["check"] == "self-review" for c in checks))


class TestDoctor(unittest.TestCase):
    def _cfg(self, tmp):
        cfg = AgentConfig(state_root=Path(tmp).with_name(Path(tmp).name + "-state"))
        cfg.mcp_enabled = False
        cfg.rag_enabled = False
        return cfg.ensure()

    def test_llm_down_is_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._cfg(tmp)
            cfg.llm_endpoint = "http://127.0.0.1:9/v1/chat/completions"
            from agent.doctor import run_checks
            checks = run_checks(cfg)
            llm = [c for c in checks if c.name == "LLM"][0]
            self.assertEqual(llm.state, "FAIL")

    def test_corrupt_task_detected(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._cfg(tmp)
            bad = cfg.tasks_dir / "broken0001.json"
            bad.write_text("{ isto não é json")
            from agent.doctor import run_checks
            checks = run_checks(cfg)
            tasks = [c for c in checks if c.name == "TASKS"][0]
            self.assertEqual(tasks.state, "WARN")
            self.assertIn("broken0001", tasks.detail)

    def test_corrupt_task_fixed_with_flag(self):
        """Regressão da missão LUNA M4: _fix_corrupt() estava definida em
        run_checks() mas nunca era chamada — `ai doctor --fix` não reparava
        nada apesar do detail/README prometerem "renomeia para *.corrupt"."""
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._cfg(tmp)
            bad = cfg.tasks_dir / "broken0002.json"
            bad.write_text("{ isto não é json")
            from agent.doctor import run_checks
            checks = run_checks(cfg, fix=True)
            tasks = [c for c in checks if c.name == "TASKS"][0]
            self.assertEqual(tasks.state, "WARN")
            self.assertIn("RENOMEADOS", tasks.detail)
            self.assertFalse(bad.exists())
            self.assertTrue((cfg.tasks_dir / "broken0002.json.corrupt").is_file())
            # corrida seguinte (sem --fix): já não há JSON corrompido a detectar
            checks2 = run_checks(cfg)
            tasks2 = [c for c in checks2 if c.name == "TASKS"][0]
            self.assertEqual(tasks2.state, "OK")

    def test_corrupt_task_not_touched_without_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._cfg(tmp)
            bad = cfg.tasks_dir / "broken0003.json"
            bad.write_text("{ isto não é json")
            from agent.doctor import run_checks
            checks = run_checks(cfg)  # fix=False (default)
            tasks = [c for c in checks if c.name == "TASKS"][0]
            self.assertEqual(tasks.fix_fn, "corrupt")
            self.assertTrue(bad.exists(), "sem --fix, o ficheiro corrompido não é tocado")

    def test_mcp_broken_binary_detected(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._cfg(tmp)
            cfg.mcp_enabled = True
            cfg.mcp_registry_path = str(Path(tmp) / "reg.json")
            Path(cfg.mcp_registry_path).write_text(json.dumps({
                "servers": {"broken": {"command": ["/nao/existe"], "enabled": True}}}))
            from agent.doctor import run_checks
            checks = run_checks(cfg)
            mcp = [c for c in checks if c.name == "MCP"][0]
            self.assertEqual(mcp.state, "WARN")
            self.assertIn("broken", mcp.detail)

    def test_sparse_rerank_plain_text_ok_not_warn(self):
        # missão UM790 RECOVERY (2026-09-18): rag-rerank/rag-sparse (servidores
        # reais no UM790, /home/erico/rag-rerank e rag-sparse) respondem texto
        # simples "ok" (HTTP 200), não JSON. doctor.py fazia json.loads() e dava
        # falso WARN com o serviço saudável -- confirmado ao vivo com o túnel
        # aberto (curl real devolvia "ok"/200, ai doctor dizia "indisponível").
        import threading
        from http.server import BaseHTTPRequestHandler, HTTPServer

        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"ok")

            def log_message(self, *a):
                pass

        srv = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                cfg = self._cfg(tmp)
                url = f"http://127.0.0.1:{srv.server_port}/"
                cfg.sparse_url = url
                cfg.rerank_url = url
                from agent.doctor import run_checks
                checks = run_checks(cfg)
                for name in ("SPARSE", "RERANK"):
                    c = [x for x in checks if x.name == name][0]
                    self.assertEqual(c.state, "OK", f"{name}: {c.detail}")
                    self.assertNotIn("indisponível", c.detail)
        finally:
            srv.shutdown()

    def test_state_writable_ok(self):
        with tempfile.TemporaryDirectory() as tmp:
            from agent.doctor import run_checks
            checks = run_checks(self._cfg(tmp))
            est = [c for c in checks if c.name == "ESTADO"][0]
            self.assertEqual(est.state, "OK")


if __name__ == "__main__":
    unittest.main(verbosity=2)
