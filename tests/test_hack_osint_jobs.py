"""Testes da missão LUNA M6: hack/osint como surfaces de primeira classe do
sistema de Job/Task existente (agent/jobs.py, agent/taskmanager.py). Sem rede,
sem LLM — mocka só o worker desanexado (_spawn_worker), como TestJobs em
tests/test_nextgen.py. Os smoke tests REAIS (subprocess real de bin/hack e
bin/osint) correm à parte, fora da bateria pytest.
"""
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

BIN = Path(__file__).resolve().parent.parent / "bin"


# ---------------------------------------------------------------------------
# JobManager.submit(): forced_cap é a MESMA chave que AgentRuntime.run() lê
# (runtime.py:89) — sem mecanismo novo, só threading correto do valor.
# ---------------------------------------------------------------------------
class TestForcedCapThreading(unittest.TestCase):
    def setUp(self):
        from agent.config import AgentConfig
        from agent.jobs import JobManager
        self.td = tempfile.TemporaryDirectory()
        self.cfg = AgentConfig(state_root=Path(self.td.name) / "state")
        self.cfg.rag_enabled = False
        self.jm = JobManager(self.cfg)
        self.ws = Path(self.td.name) / "workspace"
        self.ws.mkdir()

    def tearDown(self):
        self.td.cleanup()

    def test_submit_threads_forced_cap_into_context(self):
        with mock.patch.object(type(self.jm), "_spawn_worker", lambda self_, tid, env=None: None):
            t = self.jm.submit("audita este lab", working_directory=self.ws,
                               surface="hack", forced_cap="SECURITY")
        self.assertEqual(t.context.get("forced_cap"), "SECURITY")
        self.assertEqual(t.context.get("surface"), "hack")
        self.assertEqual(t.context.get("job"), 1)

    def test_submit_default_forced_cap_is_empty(self):
        """Sem --cap explícito, o job continua a auto-detectar a capability
        (mesmo comportamento do caminho síncrono sem --cap)."""
        with mock.patch.object(type(self.jm), "_spawn_worker", lambda self_, tid, env=None: None):
            t = self.jm.submit("pedido normal", working_directory=self.ws)
        self.assertEqual(t.context.get("forced_cap"), "")

    def test_runtime_reads_same_forced_cap_key(self):
        """Prova de data-flow: o valor escrito por submit() é o exacto valor que
        AgentRuntime.run() consulta para forçar route() — mesma fonte, sem
        segundo mecanismo de confirmação/routing."""
        with mock.patch.object(type(self.jm), "_spawn_worker", lambda self_, tid, env=None: None):
            t = self.jm.submit("investiga esta organização", working_directory=self.ws,
                               surface="osint", forced_cap="OSINT")
        from agent.routing import route
        r = route(t.request, forced=t.context.get("forced_cap", ""))
        self.assertEqual(r.intent, "OSINT")


# ---------------------------------------------------------------------------
# `ai job submit --cap DOMAIN` CLI: lê AI_SURFACE, valida --cap, rejeita lixo.
# ---------------------------------------------------------------------------
class TestJobSubmitCli(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.env = {"AI_STATE": str(Path(self.td.name) / "state")}

    def tearDown(self):
        self.td.cleanup()

    def test_submit_forwards_surface_and_cap(self):
        from agent.jobs import main
        captured = {}

        def fake_submit(self_, request, *, working_directory, project=None,
                        surface="ai", autonomy="standard", forced_cap="", team_mode=False,
                        team_force=False):
            captured.update(request=request, surface=surface, forced_cap=forced_cap)
            from agent.contracts import Task
            return Task(request=request, working_directory=working_directory)

        with mock.patch.dict(os.environ, {**self.env, "AI_SURFACE": "hack"}), \
             mock.patch("agent.jobs.JobManager.submit", fake_submit):
            rc = main(["submit", "--cap", "security", "analisa", "este", "lab"])
        self.assertEqual(rc, 0)
        self.assertEqual(captured["surface"], "hack")
        self.assertEqual(captured["forced_cap"], "SECURITY")
        self.assertEqual(captured["request"], "analisa este lab")

    def test_submit_without_cap_defaults_empty(self):
        from agent.jobs import main
        captured = {}

        def fake_submit(self_, request, *, working_directory, project=None,
                        surface="ai", autonomy="standard", forced_cap="", team_mode=False,
                        team_force=False):
            captured.update(surface=surface, forced_cap=forced_cap)
            from agent.contracts import Task
            return Task(request=request, working_directory=working_directory)

        with mock.patch.dict(os.environ, self.env, clear=False), \
             mock.patch("agent.jobs.JobManager.submit", fake_submit):
            os.environ.pop("AI_SURFACE", None)
            rc = main(["submit", "pedido", "sem", "cap"])
        self.assertEqual(rc, 0)
        self.assertEqual(captured["surface"], "ai")
        self.assertEqual(captured["forced_cap"], "")

    def test_submit_rejects_unknown_cap(self):
        from agent.jobs import main
        with mock.patch.dict(os.environ, self.env, clear=False):
            rc = main(["submit", "--cap", "not-a-real-domain", "pedido"])
        self.assertEqual(rc, 2)

    def test_submit_missing_cap_value_errors(self):
        from agent.jobs import main
        with mock.patch.dict(os.environ, self.env, clear=False):
            rc = main(["submit", "--cap"])
        self.assertEqual(rc, 2)


# ---------------------------------------------------------------------------
# `ai job show`: breakdown por passo reutiliza Step/StepStatus já existentes
# (nenhum sistema de progresso novo).
# ---------------------------------------------------------------------------
class TestJobShowProgress(unittest.TestCase):
    def setUp(self):
        from agent.config import AgentConfig
        from agent.jobs import JobManager
        self.td = tempfile.TemporaryDirectory()
        self.cfg = AgentConfig(state_root=Path(self.td.name) / "state")
        self.cfg.rag_enabled = False
        self.jm = JobManager(self.cfg)
        self.ws = Path(self.td.name) / "workspace"
        self.ws.mkdir()

    def tearDown(self):
        self.td.cleanup()

    def test_show_includes_per_step_breakdown(self):
        from agent.contracts import Step, StepStatus
        with mock.patch.object(type(self.jm), "_spawn_worker", lambda self_, tid, env=None: None):
            t = self.jm.submit("investigação em 2 passos", working_directory=self.ws,
                               surface="osint", forced_cap="OSINT")
        t.steps = [Step(n=1, description="entity discovery", status=StepStatus.DONE),
                  Step(n=2, description="source collection", status=StepStatus.RUNNING)]
        self.jm.tm.store.save(t)
        s = self.jm.show(t.id)
        self.assertEqual(len(s["steps"]), 2)
        self.assertEqual(s["steps"][0]["status"], "DONE")
        self.assertEqual(s["steps"][1]["status"], "RUNNING")

    def test_render_shows_step_marks(self):
        from agent.jobs import _render
        job = {"job_id": "x", "status": "RUNNING", "title": "t", "progress": "1/2 passos",
              "steps": [{"n": 1, "description": "entity discovery", "status": "DONE"},
                       {"n": 2, "description": "source collection", "status": "RUNNING"}]}
        out = _render(job)
        self.assertIn("[1/2] entity discovery", out)
        self.assertIn("✓", out)
        self.assertIn("[2/2] source collection", out)


# ---------------------------------------------------------------------------
# Estrutura dos scripts bash: job+--cap wiring existe, sem duplicar policy nem
# criar uma sintaxe nova onde a existente ('ai job ...') já chegava.
# ---------------------------------------------------------------------------
class TestSurfaceScriptWiring(unittest.TestCase):
    def test_hack_and_osint_pass_job_through(self):
        for name, cap in (("hack", "security"), ("osint", "osint")):
            src = (BIN / name).read_text()
            self.assertRegex(src, r"\bjob\)")
            self.assertIn(f"job submit --cap {cap}", src)
            self.assertIn("--background", src)

    def test_hack_and_osint_binaries_executable(self):
        for name in ("hack", "osint"):
            p = BIN / name
            self.assertTrue(p.is_file())
            self.assertTrue(os.access(p, os.X_OK))

    def test_hack_and_osint_never_relax_policy_comment(self):
        """Não é uma garantia em runtime (isso é o smoke test real), mas prova
        que a missão não apagou a declaração explícita de que a policy do
        backend permanece soberana — regressão documental fácil de detectar."""
        for name in ("hack", "osint"):
            src = (BIN / name).read_text()
            self.assertIn("NUNCA", src)
            self.assertIn("relaxada", src)

    def test_surface_template_also_wires_job_cap(self):
        """Simetria: as outras 6 surfaces (_surface.sh) ganham a MESMA correcção,
        para não criar uma nova assimetria hack/osint vs. code/content/.../ops."""
        src = (BIN / "_surface.sh").read_text()
        self.assertRegex(src, r"\bjob\)")
        self.assertIn('job submit --cap "$CAP"', src)

    def test_no_second_job_system_introduced(self):
        """candidato C: hack/osint reutilizam 'ai job ...'; não deve existir
        nenhuma menção a um sistema de fila próprio nos scripts."""
        for name in ("hack", "osint"):
            src = (BIN / name).read_text()
            self.assertNotIn("JobManager", src)   # é tudo Python/backend, não bash
            self.assertNotIn("class ", src)

    def test_team_flag_accumulates_instead_of_overwriting(self):
        """Achado do `verifier` (missão M9): TEAM_FLAG=(--team)/(--single) usava
        `=` (overwrite) em vez de `+=` (accumulate) — `hack --team --single "..."`
        só reencaminhava a ÚLTIMA flag para agent.cli, nunca disparando o erro
        de mutual-exclusividade de agent/cli.py::main(). Corrigido para `+=` nos
        3 scripts; esta prova evita a regressão silenciosa voltar."""
        for name in ("hack", "osint", "_surface.sh"):
            src = (BIN / name).read_text()
            self.assertIn("TEAM_FLAG+=(--team)", src)
            self.assertIn("TEAM_FLAG+=(--single)", src)
            self.assertNotIn("TEAM_FLAG=(--team)", src)
            self.assertNotIn("TEAM_FLAG=(--single)", src)


# ---------------------------------------------------------------------------
# CROSS-SURFACE: hack e osint usam a MESMA Task/Job/TaskManager que content
# (a única surface que já auto-submetia jobs antes da M6).
# ---------------------------------------------------------------------------
class TestCrossSurfaceSameInfra(unittest.TestCase):
    def setUp(self):
        from agent.config import AgentConfig
        from agent.jobs import JobManager
        self.td = tempfile.TemporaryDirectory()
        self.cfg = AgentConfig(state_root=Path(self.td.name) / "state")
        self.cfg.rag_enabled = False
        self.jm = JobManager(self.cfg)
        self.ws = Path(self.td.name) / "workspace"
        self.ws.mkdir()

    def tearDown(self):
        self.td.cleanup()

    def test_hack_osint_and_content_jobs_share_manager_and_store(self):
        with mock.patch.object(type(self.jm), "_spawn_worker", lambda self_, tid, env=None: None):
            h = self.jm.submit("hack job", working_directory=self.ws,
                               surface="hack", forced_cap="SECURITY")
            o = self.jm.submit("osint job", working_directory=self.ws,
                               surface="osint", forced_cap="OSINT")
            c = self.jm.submit("content job", working_directory=self.ws,
                               surface="content")
        ids = {t.id for t in self.jm.list()}
        self.assertEqual({h.id, o.id, c.id}, ids)          # mesma fila (JobManager.list)
        # mesmo TaskStore: as 3 tasks vivem no mesmo store, mesmo ficheiro-por-task
        for t in (h, o, c):
            self.assertTrue((self.cfg.tasks_dir / f"{t.id}.json").is_file())
            self.assertEqual(t.context.get("job"), 1)

    def test_cancel_is_the_same_mechanism_for_hack_and_content(self):
        with mock.patch.object(type(self.jm), "_spawn_worker", lambda self_, tid, env=None: None):
            h = self.jm.submit("hack job cancelável", working_directory=self.ws,
                               surface="hack", forced_cap="SECURITY")
            c = self.jm.submit("content job cancelável", working_directory=self.ws,
                               surface="content")
        self.assertEqual(self.jm.cancel(h.id).status.value, "CANCELLED")
        self.assertEqual(self.jm.cancel(c.id).status.value, "CANCELLED")


# ---------------------------------------------------------------------------
# POLICY: background != elevated privileges. Um passo DESTRUCTIVE num job
# hack continua a exigir CONFIRM (via PolicyEngine), exactamente como no
# caminho síncrono — o worker desanexado sem TTY não aprova sozinho.
# ---------------------------------------------------------------------------
class TestBackgroundPolicyUnchanged(unittest.TestCase):
    def setUp(self):
        from agent.config import AgentConfig
        from agent.jobs import JobManager
        self.td = tempfile.TemporaryDirectory()
        self.cfg = AgentConfig(state_root=Path(self.td.name) / "state")
        self.cfg.rag_enabled = False
        self.jm = JobManager(self.cfg)
        self.ws = Path(self.td.name) / "workspace"
        self.ws.mkdir()

    def tearDown(self):
        self.td.cleanup()

    def test_destructive_step_in_hack_job_defers_confirmation_not_auto_approve(self):
        import agent.runtime as rt_mod
        # missão M18: delete's precondition check (o recurso existe?) corre
        # ANTES da policy — um alvo inexistente seria bloqueado pela
        # simulação (honesto: a execução real falharia da mesma forma) antes
        # de sequer chegar a CONFIRM. Este teste verifica especificamente o
        # limite de confirmação, não a pré-condição — por isso o alvo tem de
        # existir mesmo.
        (self.ws / "x.txt").write_text("temp")
        with mock.patch.object(type(self.jm), "_spawn_worker", lambda self_, tid, env=None: None):
            j = self.jm.submit("hack: limpa ficheiros temporários do lab",
                               working_directory=self.ws, surface="hack",
                               forced_cap="SECURITY")

        def acao(llm, request, plan, registry, history, **kw):
            return {"thought": "apagar", "tool": "delete", "args": {"path": "x.txt"}}

        orig = (rt_mod.make_plan, rt_mod.next_action)
        rt_mod.make_plan = lambda llm, request, context: ["passo"]
        rt_mod.next_action = acao
        try:
            self.jm.run_worker(j.id)
        finally:
            rt_mod.make_plan, rt_mod.next_action = orig
        t = self.jm.tm.get(j.id)
        # sem TTY e sem AI_JOB_APPROVE: a policy pede CONFIRM, o worker DIFERE
        # (WAITING_CONFIRMATION) em vez de aprovar sozinho — background não é
        # bypass de policy.
        self.assertEqual(t.status.value, "WAITING_CONFIRMATION")
        self.assertEqual([s for s in t.steps if s.status.value == "DONE"], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
