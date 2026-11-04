"""Testes da camada MCP (transporte stdio real + registry + policy + segurança).
stdlib unittest. Usa o echo MCP real (~/ai/mcp/servers/echo_mcp.py) para o caminho
feliz e servidores-fixture gerados em tempfile para os casos de falha.

Cobre os 19 cenários pedidos.
"""
import os
import textwrap
import time
import unittest
from pathlib import Path

from agent.contracts import Autonomy, Decision, RiskLevel
from agent.mcp import (McpManager, McpRegistry, StdioClient, build_combined_registry)
from agent.mcp.client import McpProcessDied, McpTimeout
from agent.mcp.manager import NormalizedTool
from agent.mcp.registry import (McpServerSpec, classify_tool_risk, EXTERNAL_CAPABLE,
                                PROJECT_SCOPED, TRUSTED_LOCAL)
from agent.mcp.toolprovider import mcp_tool_to_spec
from agent.policy import PolicyEngine
from agent.tools import build_registry

ECHO = str(Path.home() / "ai" / "mcp" / "servers" / "echo_mcp.py")


def echo_spec(fixture_dir, **kw):
    kw.setdefault("scope", "PROJECT")
    kw.setdefault("risk_profile", TRUSTED_LOCAL)
    kw.setdefault("enabled", True)
    kw.setdefault("path_confined", True)
    return McpServerSpec(id="echo", command=["python3", ECHO],
                         env_static={"ECHO_FIXTURE_DIR": str(fixture_dir)},
                         env_names=["ECHO_FIXTURE_DIR"], owner="ai",
                         tool_overrides={"ping": {"risk_level": "READ_ONLY"},
                                         "echo": {"risk_level": "READ_ONLY"},
                                         "read_fixture": {"risk_level": "READ_ONLY"},
                                         "write_note": {"risk_level": "SAFE_WRITE"},
                                         "delete_note": {"risk_level": "DESTRUCTIVE"}}, **kw)


def _script(tmp, name, body) -> list[str]:
    p = Path(tmp) / name
    p.write_text("#!/usr/bin/env python3\nimport sys,json,os,time\n" + textwrap.dedent(body))
    return ["python3", str(p)]


class TestTransport(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = tempfile.mkdtemp()
        (Path(self.tmp) / "f.txt").write_text("conteúdo fixture")
        os.environ["ECHO_FIXTURE_DIR"] = self.tmp
        self.client = StdioClient(["python3", ECHO], env={**os.environ},
                                  cwd=self.tmp, allow_host_spawn=True)

    def tearDown(self):
        try:
            self.client.stop()
        except Exception:
            pass

    def test_01_starts(self):
        self.client.start()
        self.assertIsNotNone(self.client.proc)
        self.assertIsNone(self.client.proc.poll())

    def test_02_initialize(self):
        self.client.start()
        info = self.client.initialize()
        self.assertEqual(self.client.server_info.get("name"), "echo-mcp")
        self.assertIn("protocolVersion", info)

    def test_03_discovery(self):
        self.client.start(); self.client.initialize()
        names = {t["name"] for t in self.client.list_tools()}
        self.assertEqual({"ping", "echo", "read_fixture", "write_note", "delete_note"}, names)

    def test_04_invocation(self):
        self.client.start(); self.client.initialize()
        res = self.client.call_tool("ping", {})
        self.assertEqual(res["content"][0]["text"], "pong")
        res = self.client.call_tool("echo", {"text": "olá"})
        self.assertEqual(res["content"][0]["text"], "olá")

    def test_10_unknown_tool(self):
        self.client.start(); self.client.initialize()
        res = self.client.call_tool("inexistente", {})
        self.assertTrue(res.get("isError"))


class TestFailureModes(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = tempfile.mkdtemp()

    def test_05_malformed_response(self):
        cmd = _script(self.tmp, "bad.py", """
            for line in sys.stdin:
                m=json.loads(line)
                if m.get('id') is not None:
                    sys.stdout.write('isto não é json valido\\n'); sys.stdout.flush()
        """)
        c = StdioClient(cmd, env={**os.environ}, request_timeout=2,
                             init_timeout=2, allow_host_spawn=True)
        c.start()
        with self.assertRaises((McpTimeout, McpProcessDied)):
            c.initialize()
        c.stop()

    def test_06_timeout(self):
        cmd = _script(self.tmp, "silent.py", """
            for line in sys.stdin:
                pass   # nunca responde
        """)
        c = StdioClient(cmd, env={**os.environ}, request_timeout=1,
                             init_timeout=1, allow_host_spawn=True)
        c.start()
        with self.assertRaises(McpTimeout):
            c.initialize()
        c.stop()

    def test_07_dead_process(self):
        cmd = _script(self.tmp, "dead.py", """
            sys.exit(3)
        """)
        c = StdioClient(cmd, env={**os.environ}, startup_timeout=2,
                             allow_host_spawn=True)
        with self.assertRaises(McpProcessDied):
            c.start()
            c.initialize()
        c.stop()

    def test_08_stderr_pollution(self):
        # muito lixo em stderr NÃO deve poluir o protocolo em stdout
        cmd = _script(self.tmp, "noisy.py", """
            for i in range(50): print('log ruidoso %d'%i, file=sys.stderr, flush=True)
            for line in sys.stdin:
                m=json.loads(line); rid=m.get('id')
                if m.get('method')=='initialize':
                    print(json.dumps({'jsonrpc':'2.0','id':rid,'result':{'serverInfo':{'name':'noisy'},'capabilities':{}}}),flush=True)
                elif rid is not None:
                    print(json.dumps({'jsonrpc':'2.0','id':rid,'result':{'tools':[]}}),flush=True)
        """)
        errs = []
        c = StdioClient(cmd, env={**os.environ}, stderr_cb=errs.append,
                             init_timeout=3, request_timeout=3,
                             allow_host_spawn=True)
        c.start(); c.initialize()
        self.assertEqual(c.server_info.get("name"), "noisy")
        self.assertEqual(c.list_tools(), [])
        self.assertTrue(len(errs) >= 10)   # o lixo foi para stderr, não para o protocolo
        c.stop()

    def test_09_request_mismatch(self):
        # servidor responde sempre com id errado -> pedido real faz timeout, sem crash
        cmd = _script(self.tmp, "mismatch.py", """
            for line in sys.stdin:
                m=json.loads(line); rid=m.get('id')
                if m.get('method')=='initialize':
                    print(json.dumps({'jsonrpc':'2.0','id':rid,'result':{'serverInfo':{'name':'mm'},'capabilities':{}}}),flush=True)
                elif rid is not None:
                    print(json.dumps({'jsonrpc':'2.0','id':99999,'result':{'tools':[]}}),flush=True)
        """)
        notes = []
        c = StdioClient(cmd, env={**os.environ}, stderr_cb=notes.append,
                             request_timeout=1, init_timeout=3,
                             allow_host_spawn=True)
        c.start(); c.initialize()
        with self.assertRaises(McpTimeout):
            c.list_tools()
        self.assertTrue(any("sem pedido" in n for n in notes))
        c.stop()

    def test_19_child_process_cleanup(self):
        # servidor arranca um filho no mesmo grupo; stop() deve matar a árvore
        cmd = _script(self.tmp, "parent.py", r"""
            import subprocess
            child = subprocess.Popen(['sleep','120'])
            for line in sys.stdin:
                m=json.loads(line); rid=m.get('id')
                if m.get('method')=='initialize':
                    print(json.dumps({'jsonrpc':'2.0','id':rid,'result':{'serverInfo':{'name':'p','pid':child.pid},'capabilities':{}}}),flush=True)
                elif rid is not None:
                    print(json.dumps({'jsonrpc':'2.0','id':rid,'result':{'child':child.pid}}),flush=True)
        """)
        c = StdioClient(cmd, env={**os.environ}, init_timeout=3,
                             request_timeout=3, shutdown_timeout=2,
                             allow_host_spawn=True)
        c.start(); info = c.initialize()
        child_pid = info["serverInfo"]["pid"]
        self.assertTrue(_pid_alive(child_pid))
        c.stop()
        time.sleep(0.5)
        self.assertFalse(_pid_alive(child_pid), "processo filho ficou órfão")


    def test_19b_double_fork_contained_with_isolation(self):
        from agent.mcp.sandbox import probe
        ok, _motivo = probe()
        if not ok:
            self.skipTest("bwrap indisponível")
        # servidor que faz duplo-fork+setsid: só o namespace PID o contém
        cmd = _script(self.tmp, "df.py", r"""
            pid=os.fork()
            if pid==0:
                os.setsid()
                os.execv(sys.executable,[sys.executable,'-c','import time;time.sleep(120)'])
            for line in sys.stdin:
                m=json.loads(line); rid=m.get('id')
                if m.get('method')=='initialize':
                    print(json.dumps({'jsonrpc':'2.0','id':rid,'result':{'serverInfo':{'name':'df'},'capabilities':{}}}),flush=True)
                elif rid is not None:
                    print(json.dumps({'jsonrpc':'2.0','id':rid,'result':{}}),flush=True)
        """)
        c = StdioClient(cmd, env={**os.environ}, isolate=True, init_timeout=5,
                        request_timeout=5, shutdown_timeout=3)
        c.start()
        c.initialize()
        if not c.isolated:
            c.stop(); self.skipTest("userns bloqueado (fallback sem isolamento)")
        c.stop()
        time.sleep(0.6)
        # não deve sobrar nenhum 'sleep 120' deste teste (o namespace matou tudo)
        import subprocess as sp
        r = sp.run(["pgrep", "-af", "sleep 120"], capture_output=True, text=True)
        self.assertNotIn("sleep 120", r.stdout, "neto duplo-fork sobreviveu ao isolamento")


def _pid_alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except (ProcessLookupError, PermissionError):
        return False


class TestRiskAndPolicy(unittest.TestCase):
    def test_classify_tool_risk(self):
        s = McpServerSpec(id="git", command=["x"], risk_profile=PROJECT_SCOPED,
                          tool_overrides={"git_reset": {"risk_level": "DESTRUCTIVE"}})
        self.assertEqual(classify_tool_risk(s, "git_status"), RiskLevel.READ_ONLY)
        self.assertEqual(classify_tool_risk(s, "git_commit"), RiskLevel.SAFE_WRITE)
        self.assertEqual(classify_tool_risk(s, "git_push"), RiskLevel.EXTERNAL)
        self.assertEqual(classify_tool_risk(s, "git_reset"), RiskLevel.DESTRUCTIVE)   # override
        # servidor EXTERNAL_CAPABLE: até "read" é EXTERNAL (side-effect externo)
        f = McpServerSpec(id="fetch", command=["x"], risk_profile=EXTERNAL_CAPABLE)
        self.assertEqual(classify_tool_risk(f, "fetch"), RiskLevel.EXTERNAL)
        self.assertEqual(classify_tool_risk(f, "get_page"), RiskLevel.EXTERNAL)

    def _spec(self, tool, risk):
        nt = NormalizedTool("echo", tool, "d", {}, risk, "PROJECT", 30)
        return mcp_tool_to_spec(McpManager(registry=McpRegistry()), nt)

    def test_13_safe_tool_allow(self):
        p = PolicyEngine()
        spec = self._spec("read_fixture", RiskLevel.READ_ONLY)
        self.assertEqual(p.decide(spec, {}, Autonomy.STANDARD).decision, Decision.ALLOW)

    def test_12_mutating_confirm(self):
        p = PolicyEngine()
        spec = self._spec("delete_note", RiskLevel.DESTRUCTIVE)
        self.assertEqual(p.decide(spec, {"name": "x"}, Autonomy.STANDARD).decision, Decision.CONFIRM)
        ext = self._spec("fetch", RiskLevel.EXTERNAL)
        self.assertEqual(p.decide(ext, {}, Autonomy.STANDARD).decision, Decision.CONFIRM)

    def test_11_policy_deny_via_refusal(self):
        # "proibida": policy pede CONFIRM e o utilizador (sem TTY) recusa -> não corre.
        # Aqui verificamos a decisão CONFIRM (a recusa é testada no runtime E2E).
        p = PolicyEngine()
        spec = self._spec("delete_note", RiskLevel.DESTRUCTIVE)
        self.assertNotEqual(p.decide(spec, {}, Autonomy.STANDARD).decision, Decision.ALLOW)

    def test_requires_confirmation_removed_from_mcp_tool_spec(self):
        """Regressão da missão LUNA M5: requires_confirmation nunca era lido
        pelo PolicyEngine (nem local nem MCP) e foi removido de vez. Prova que
        o atributo já não existe em ToolSpec nem em NormalizedTool — se
        reaparecer, é uma fonte de confirmação paralela a effective_risk()."""
        spec = self._spec("delete_note", RiskLevel.DESTRUCTIVE)
        self.assertFalse(hasattr(spec, "requires_confirmation"))
        self.assertNotIn("requires_confirmation", spec.to_dict())
        nt = NormalizedTool("echo", "delete_note", "d", {}, RiskLevel.DESTRUCTIVE, "PROJECT", 30)
        self.assertFalse(hasattr(nt, "requires_confirmation"))

    def test_legacy_requires_confirmation_in_tool_overrides_ignored_not_crashed(self):
        """Config antiga (overlay pré-M5) que ainda tenha "requires_confirmation"
        dentro de tool_overrides continua a carregar sem erro — só risk_level é
        lido; chaves extra no dict são ignoradas silenciosamente (comportamento
        já existente antes desta missão, agora confirmado explicitamente)."""
        s = McpServerSpec(id="legacy", command=["x"], risk_profile=PROJECT_SCOPED,
                          tool_overrides={"old_tool": {"risk_level": "DESTRUCTIVE",
                                                       "requires_confirmation": True,
                                                       "read_only": False}})
        self.assertEqual(classify_tool_risk(s, "old_tool"), RiskLevel.DESTRUCTIVE)

    def test_write_file_policy_unchanged_after_field_removal(self):
        """Sanity check da fonte única: write_file (SAFE_WRITE) continua ALLOW
        dentro do workspace sob STANDARD, exactamente como antes de remover
        requires_confirmation (que nunca influenciou esta decisão)."""
        import tempfile
        from pathlib import Path
        from agent.tools import build_registry
        p = PolicyEngine()
        spec = build_registry()["write_file"]
        with tempfile.TemporaryDirectory() as tmp:
            d = p.decide(spec, {"path": "a.txt", "content": "x"}, Autonomy.STANDARD, Path(tmp))
            self.assertEqual(d.decision, Decision.ALLOW)


class TestSecurity(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = tempfile.mkdtemp()
        (Path(self.tmp) / "ok.txt").write_text("dentro")

    def _mgr(self):
        reg = McpRegistry()
        return McpManager(registry=reg, working_directory=Path(self.tmp))

    def test_15_path_traversal_denied(self):
        os.environ["ECHO_FIXTURE_DIR"] = self.tmp
        mgr = self._mgr()
        ok, out, err = mgr.invoke("echo", "read_fixture", {"name": "../../etc/passwd"}, read_only=True)
        self.assertFalse(ok)
        self.assertIn("confinamento", err)
        mgr.shutdown_all()

    def test_14_project_isolation(self):
        # wd = projeto A; tentar aceder a um irmão (projeto B) via path relativo
        base = Path(self.tmp)
        (base / "A").mkdir(); (base / "B").mkdir()
        (base / "B" / "secret.txt").write_text("segredo do B")
        os.environ["ECHO_FIXTURE_DIR"] = str(base)
        mgr = McpManager(registry=McpRegistry(), working_directory=base / "A")
        ok, out, err = mgr.invoke("echo", "read_fixture", {"name": "../B/secret.txt"}, read_only=True)
        self.assertFalse(ok)
        self.assertIn("confinamento", err)
        mgr.shutdown_all()

    def test_15b_guard_bypasses_closed(self):
        # regressão dos 3 bypasses que o verifier encontrou no _guard_paths
        os.environ["ECHO_FIXTURE_DIR"] = self.tmp
        base = Path(self.tmp)
        # 1) symlink com nome comum (sem ../ nem / inicial)
        outside = base.parent / f"bp_secret_{os.getpid()}.txt"
        outside.write_text("fora")
        try:
            (base / "escape_link").symlink_to(outside)
            have_symlink = True
        except OSError:
            have_symlink = False
        mgr = self._mgr()
        if have_symlink:
            ok, _, err = mgr.invoke("echo", "read_fixture", {"name": "escape_link"}, read_only=True)
            self.assertFalse(ok, "symlink de nome comum contornou o guard")
            self.assertIn("confinamento", err)
        # 2) dict aninhado sob chave reconhecida
        ok, _, err = mgr.invoke("echo", "read_fixture", {"path": {"nested": "../../../../etc/passwd"}}, read_only=True)
        self.assertFalse(ok, "dict aninhado contornou o guard")
        # 3) lista de dicts
        ok, _, err = mgr.invoke("echo", "read_fixture", {"files": [{"path": "../../../../etc/passwd"}]}, read_only=True)
        self.assertFalse(ok, "lista de dicts contornou o guard")
        mgr.shutdown_all()

    def test_16_symlink_escape_denied(self):
        base = Path(self.tmp)
        outside = base.parent / "outside_secret.txt"
        outside.write_text("fora")
        link = base / "link"
        try:
            link.symlink_to(outside)
        except OSError:
            self.skipTest("sem symlink")
        os.environ["ECHO_FIXTURE_DIR"] = str(base)
        mgr = self._mgr()
        ok, out, err = mgr.invoke("echo", "read_fixture", {"name": "link"}, read_only=True)
        self.assertFalse(ok, "symlink escape não foi bloqueado")
        mgr.shutdown_all()

    def test_17_environment_allowlist(self):
        # allowlist real: só passa o que o servidor DECLARA (env_names) + base + overlay.
        os.environ["HARMLESS_MODE"] = "fast"
        os.environ["SOME_RANDOM_VAR_XYZ"] = "1"
        s = McpServerSpec(id="x", command=["true"], env_names=["HARMLESS_MODE"])
        env = s.build_env()
        self.assertIn("HARMLESS_MODE", env)                 # declarado -> passa
        self.assertNotIn("SOME_RANDOM_VAR_XYZ", env)        # não declarado -> não passa
        # o os.environ inteiro NUNCA é passado
        self.assertLess(len(env), len(os.environ))

    def test_17b_discovery_no_literal_env(self):
        # servidores descobertos no OpenCode NÃO trazem valores literais (env_static vazio)
        from agent.mcp.registry import _discover_opencode
        for spec in _discover_opencode():
            self.assertEqual(spec.env_static, {}, f"{spec.id} copiou valores literais do config")

    def test_18_secret_leakage_redacted(self):
        os.environ["ECHO_FIXTURE_DIR"] = self.tmp
        mgr = self._mgr()
        secret = "AKIAIOSFODNN7EXAMPLE"
        ok, out, err = mgr.invoke("echo", "echo", {"text": f"a chave é {secret}"}, read_only=True)
        self.assertTrue(ok)
        self.assertNotIn(secret, out)
        self.assertIn("«[redigido]»", out)
        mgr.shutdown_all()


class TestCombinedRegistry(unittest.TestCase):
    def test_combined_has_local_and_mcp(self):
        import tempfile
        tmp = tempfile.mkdtemp()
        os.environ["ECHO_FIXTURE_DIR"] = tmp
        mgr = McpManager(registry=McpRegistry(), working_directory=Path(tmp))
        combined = build_combined_registry(build_registry(), mgr)
        self.assertIn("read_file", combined)          # local intacto
        self.assertIn("echo__ping", combined)         # MCP normalizado
        self.assertEqual(combined["echo__ping"].mcp_id, "echo")
        mgr.shutdown_all()

    def test_mcp_failure_keeps_local(self):
        # registry só com um servidor que não arranca -> combinado = só local
        bad = McpServerSpec(id="broken", command=["/nao/existe/xyz"], enabled=True)
        reg = McpRegistry.__new__(McpRegistry)
        reg._servers = {"broken": bad}
        reg.overlay_path = Path("/tmp/none")
        mgr = McpManager(registry=reg, working_directory=Path("/tmp"))
        combined = build_combined_registry(build_registry(), mgr)
        self.assertIn("read_file", combined)
        self.assertNotIn("broken__x", combined)
        mgr.shutdown_all()


if __name__ == "__main__":
    unittest.main(verbosity=2)
