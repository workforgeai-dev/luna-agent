"""Testes de integração da missão M18 — Simulation, Rehearsal &
Transactional Execution, ligados ao loop REAL de AgentRuntime/TaskManager
(mesmo padrão de tests/test_m17_execution.py: make_plan/next_action
monkeypatched, sem LLM/Qdrant reais)."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

from agent import simulation as sim                          # noqa: E402
from agent import runtime as runtime_mod                      # noqa: E402
from agent.config import AgentConfig                            # noqa: E402
from agent.contracts import StepStatus, TaskState              # noqa: E402
from agent.taskmanager import TaskManager                      # noqa: E402


def _confirm_yes(step, decision):
    return True


class _Base(unittest.TestCase):
    def setUp(self):
        self.td = Path(tempfile.mkdtemp())
        os.environ["AI_STATE"] = str(self.td / "state")
        self.cfg = AgentConfig()
        self.cfg.rag_enabled = False
        self.tm = TaskManager(self.cfg)
        self.wd = self.td / "proj"; self.wd.mkdir()
        self._orig_plan = runtime_mod.make_plan
        self._orig_next = runtime_mod.next_action
        runtime_mod.make_plan = lambda llm, req, ctx: ["passo único"]

    def tearDown(self):
        runtime_mod.make_plan = self._orig_plan
        runtime_mod.next_action = self._orig_next

    def _script(self, actions):
        it = iter(actions)
        runtime_mod.next_action = lambda llm, req, plan, reg, hist: next(it, {"done": True, "result": "fim"})


class TestSimulationWiredIntoExecute(_Base):
    def test_write_file_gets_preview_and_transaction(self):
        t = self.tm.create("cria ficheiro", working_directory=str(self.wd), project="alpha")
        self._script([{"tool": "write_file", "args": {"path": "a.txt", "content": "ola"}}])
        t = self.tm.run(t, _confirm_yes)
        self.assertEqual(t.status, TaskState.COMPLETED)
        step = t.steps[0]
        self.assertTrue(step.simulation.get("ok"))
        self.assertIn("cria novo ficheiro", step.simulation.get("predicted_effects", [""])[0])
        self.assertEqual(step.transaction.get("class"), "REVERSIBLE")
        self.assertTrue(step.transaction.get("committed"))
        self.assertTrue(step.transaction.get("verification", {}).get("ok"))

    def test_read_only_step_never_gets_simulated(self):
        (self.wd / "x.txt").write_text("conteudo")
        t = self.tm.create("le ficheiro", working_directory=str(self.wd), project="alpha")
        self._script([{"tool": "read_file", "args": {"path": "x.txt"}}])
        t = self.tm.run(t, _confirm_yes)
        step = t.steps[0]
        self.assertEqual(step.simulation, {})
        self.assertEqual(step.transaction, {})
        evs = [e["event"] for e in self.tm.events(t.id)]
        self.assertNotIn("simulation.performed", evs)

    def test_delete_missing_target_blocked_before_touching_policy_or_tool(self):
        t = self.tm.create("apaga ficheiro inexistente", working_directory=str(self.wd), project="alpha")
        self._script([{"tool": "delete", "args": {"path": "nao-existe.txt"}}])
        spy = mock.Mock(wraps=lambda args, ctx: (False, "", "não devia ter sido chamado"))
        from agent.tools import build_registry
        real_registry = build_registry()
        with mock.patch.object(real_registry["delete"], "run", spy):
            rt = runtime_mod.AgentRuntime(self.cfg, _confirm_yes)
            rt.local_registry = real_registry
            rt.registry = real_registry
            t = rt.run(t)
        spy.assert_not_called()
        step = t.steps[0]
        self.assertEqual(step.status, StepStatus.FAILED)
        self.assertIn("PRECONDITION_FAILED", step.error)
        evs = [e["event"] for e in self.tm.events(t.id)]
        self.assertIn("simulation.blocked", evs)
        self.assertNotIn("tool.requested", evs)   # nunca chegou à policy

    def test_write_file_secret_path_content_blocked_before_disk(self):
        t = self.tm.create("cria ficheiro com segredo", working_directory=str(self.wd), project="alpha")
        self._script([{"tool": "write_file",
                       "args": {"path": "s.txt", "content": "aws_secret_access_key=AKIAABCDEFGHIJKLMNOP"}}])
        t = self.tm.run(t, _confirm_yes)
        self.assertFalse((self.wd / "s.txt").exists())
        step = t.steps[0]
        self.assertEqual(step.status, StepStatus.FAILED)
        self.assertIn("PRECONDITION_FAILED", step.error)

    def test_run_tool_never_gets_a_transaction(self):
        t = self.tm.create("corre comando", working_directory=str(self.wd), project="alpha")
        # "touch" tem efeito real (SAFE_WRITE dinâmico via classify_command),
        # ao contrário de "echo"/"ls" (READ_ONLY) — dispara rehearsal, mas
        # continua UNKNOWN em transaction class (comando shell arbitrário).
        self._script([{"tool": "run", "args": {"command": "touch novo.txt"}}])
        t = self.tm.run(t, _confirm_yes)
        step = t.steps[0]
        self.assertEqual(step.transaction, {})   # UNKNOWN nunca ganha bookkeeping de transação
        self.assertTrue(step.simulation)          # mas continua a ser simulado (classificação estática)


class TestResumeTransactionRevalidation(_Base):
    def test_uncommitted_transaction_flagged_and_feeds_replan(self):
        t = self.tm.create("cria ficheiro", working_directory=str(self.wd), project="alpha")
        self._script([{"tool": "write_file", "args": {"path": "a.txt", "content": "x"}},
                      {"tool": "write_file", "args": {"path": "b.txt", "content": "y"}}])
        calls = {"n": 0}

        def ctrl(tid):
            calls["n"] += 1
            return "pause" if calls["n"] >= 2 else None
        rt = runtime_mod.AgentRuntime(self.cfg, _confirm_yes, control=ctrl)
        t = rt.run(t)
        self.assertEqual(t.status, TaskState.PAUSED)
        # simula uma transação preparada mas nunca committed (processo morto
        # a meio) — inserida directamente porque _execute() legítimo nunca
        # persiste um passo nesse estado exacto (ver LIMITATIONS do doc M18).
        t.steps[0].transaction["committed"] = None
        self.tm.store.save(t)
        self._script([{"done": True, "result": "ok"}])
        self.tm.resume(t.id, _confirm_yes)
        evs = self.tm.events(t.id)
        names = [e["event"] for e in evs]
        self.assertIn("execution.stale_state", names)
        stale_ev = next(e for e in evs if e["event"] == "execution.stale_state")
        self.assertTrue(any("nunca committed" in r for r in stale_ev.get("reasons", [])))


class TestRollbackAfterRealExecution(_Base):
    def test_rollback_reverts_a_real_committed_write(self):
        (self.wd / "a.txt").write_text("original")
        t = self.tm.create("edita ficheiro", working_directory=str(self.wd), project="alpha")
        self._script([{"tool": "write_file", "args": {"path": "a.txt", "content": "modificado"}}])
        rt = runtime_mod.AgentRuntime(self.cfg, _confirm_yes)
        t = rt.run(t)
        self.assertEqual((self.wd / "a.txt").read_text(), "modificado")
        step = t.steps[0]
        from agent.tools import ToolContext
        from agent.contracts import Autonomy
        result = sim.rollback_transaction(
            step, registry=rt.registry, tctx=ToolContext(self.wd, 30), policy=rt.policy,
            autonomy=Autonomy.STANDARD, wd=self.wd, task=t, confirm=_confirm_yes)
        self.assertTrue(result["rolled_back"])
        self.assertEqual((self.wd / "a.txt").read_text(), "original")


if __name__ == "__main__":
    unittest.main()
