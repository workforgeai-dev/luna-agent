"""Testes da missão M17 — LUNA Execution Controller (progresso de longo
horizonte, estagnação, checkpoints, revalidação ao retomar).

Determinísticos, sem LLM nem infra real: agent/execution_controller.py é
lógica pura sobre task.context/task.steps. World Model (capability_readiness)
é mockado com o mesmo padrão de tests/test_adaptive_planner.py."""
import unittest
from unittest import mock

from agent.config import AgentConfig
from agent.contracts import Step, StepStatus, Task
import agent.execution_controller as execctl


def _task(**context) -> Task:
    t = Task(request="corrige o bug X", working_directory="/tmp")
    t.context = dict(context)
    return t


def _step(n, ok, *, tool="run", error="", output="") -> Step:
    s = Step(n=n, description="", tool=tool)
    s.ok = ok
    s.status = StepStatus.DONE if ok else StepStatus.FAILED
    s.error = error
    s.output = output
    return s


class TestState(unittest.TestCase):
    def test_state_is_idempotent_and_shared(self):
        t = _task()
        st1 = execctl.state(t)
        st1["consecutive_failures"] = 5
        st2 = execctl.state(t)
        self.assertEqual(st2["consecutive_failures"], 5)
        self.assertIs(st1, st2)


class TestRecordStepOutcome(unittest.TestCase):
    def test_success_resets_consecutive_failures(self):
        t = _task()
        execctl.state(t)["consecutive_failures"] = 3
        execctl.record_step_outcome(t, _step(1, True))
        self.assertEqual(execctl.state(t)["consecutive_failures"], 0)

    def test_same_signature_failures_accumulate(self):
        t = _task()
        for n in range(1, 4):
            execctl.record_step_outcome(t, _step(n, False, tool="run_command", error="timeout"))
        self.assertEqual(execctl.state(t)["consecutive_failures"], 3)
        self.assertEqual(execctl.state(t)["total_failures"], 3)

    def test_different_signature_resets_the_streak(self):
        t = _task()
        execctl.record_step_outcome(t, _step(1, False, tool="run_command", error="timeout"))
        execctl.record_step_outcome(t, _step(2, False, tool="run_command", error="timeout"))
        execctl.record_step_outcome(t, _step(3, False, tool="write_file", error="disk full"))
        self.assertEqual(execctl.state(t)["consecutive_failures"], 1)
        self.assertEqual(execctl.state(t)["total_failures"], 3)

    def test_pending_or_running_step_does_not_count(self):
        t = _task()
        s = _step(1, False, tool="run_command", error="timeout")
        execctl.record_step_outcome(t, s)
        neutral = Step(n=2, description="", tool="run_command")   # ok=None (ainda RUNNING)
        execctl.record_step_outcome(t, neutral)
        self.assertEqual(execctl.state(t)["consecutive_failures"], 1)


class TestStagnation(unittest.TestCase):
    def test_below_threshold_is_not_stagnation(self):
        t = _task()
        cfg = AgentConfig(); cfg.max_consecutive_failures = 3
        for n in range(1, 3):
            execctl.record_step_outcome(t, _step(n, False, tool="x", error="e"))
        self.assertFalse(execctl.detect_stagnation(t, cfg))

    def test_at_threshold_is_stagnation(self):
        t = _task()
        cfg = AgentConfig(); cfg.max_consecutive_failures = 3
        for n in range(1, 4):
            execctl.record_step_outcome(t, _step(n, False, tool="x", error="e"))
        self.assertTrue(execctl.detect_stagnation(t, cfg))

    def test_distinct_failures_never_trigger_stagnation(self):
        t = _task()
        cfg = AgentConfig(); cfg.max_consecutive_failures = 3
        for n in range(1, 4):
            execctl.record_step_outcome(t, _step(n, False, tool="x", error=f"erro-{n}"))
        self.assertFalse(execctl.detect_stagnation(t, cfg))


class TestBudgetExhausted(unittest.TestCase):
    def test_no_planning_history_is_within_budget(self):
        t = _task(planning={"history": []})
        cfg = AgentConfig(); cfg.max_replans = 3
        self.assertIsNone(execctl.budget_exhausted(t, cfg))

    def test_reaching_max_replans_is_exhausted(self):
        t = _task(planning={"history": [{"v": 1, "material": True}, {"v": 2, "material": True}, {"v": 3, "material": True}]})
        cfg = AgentConfig(); cfg.max_replans = 3
        self.assertEqual(execctl.budget_exhausted(t, cfg), "max_replans")

    def test_missing_planning_key_defaults_to_within_budget(self):
        t = _task()
        cfg = AgentConfig(); cfg.max_replans = 3
        self.assertIsNone(execctl.budget_exhausted(t, cfg))


class TestCheckpoint(unittest.TestCase):
    def test_summary_counts_done_and_failed_steps(self):
        t = _task(planning={"plan_version": 2, "history": [{"v": 1, "material": True}]},
                  executive={"uncertainty": "LOW"})
        t.steps = [_step(1, True), _step(2, False), _step(3, True)]
        t.current_step = 3
        summary = execctl.checkpoint_summary(t)
        self.assertEqual(summary["steps_done"], 2)
        self.assertEqual(summary["steps_failed"], 1)
        self.assertEqual(summary["plan_version"], 2)
        self.assertEqual(summary["replans"], 1)
        self.assertEqual(summary["uncertainty"], "LOW")

    def test_record_checkpoint_increments_counter_and_persists(self):
        t = _task()
        execctl.record_checkpoint(t)
        execctl.record_checkpoint(t)
        self.assertEqual(execctl.state(t)["checkpoints"], 2)

    def test_never_leaks_raw_step_output_or_error(self):
        t = _task()
        t.steps = [_step(1, False, tool="run_command", error="senha=hunter2 no stderr")]
        summary = execctl.checkpoint_summary(t)
        dumped = str(summary)
        self.assertNotIn("hunter2", dumped)


class TestRevalidateBeforeResume(unittest.TestCase):
    def test_no_write_file_steps_is_never_stale(self):
        t = _task()
        t.steps = [_step(1, True, tool="run_command")]
        cfg = AgentConfig()
        result = execctl.revalidate_before_resume(t, cfg)
        self.assertFalse(result["stale"])
        self.assertEqual(result["reasons"], [])

    def test_missing_file_from_done_step_is_flagged(self):
        t = _task()
        s = _step(1, True, tool="write_file")
        s.args = {"path": "output/does-not-exist.txt"}
        t.steps = [s]
        cfg = AgentConfig()
        result = execctl.revalidate_before_resume(t, cfg)
        self.assertTrue(result["stale"])
        self.assertIn("output/does-not-exist.txt", result["reasons"][0])

    def test_existing_file_from_done_step_is_not_flagged(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "real.txt").write_text("x")
            t = Task(request="r", working_directory=td)
            t.context = {}
            s = _step(1, True, tool="write_file")
            s.args = {"path": "real.txt"}
            t.steps = [s]
            cfg = AgentConfig()
            result = execctl.revalidate_before_resume(t, cfg)
            self.assertFalse(result["stale"])

    def test_non_done_write_file_step_is_ignored(self):
        t = _task()
        s = _step(1, False, tool="write_file")
        s.args = {"path": "nope.txt"}
        t.steps = [s]
        cfg = AgentConfig()
        result = execctl.revalidate_before_resume(t, cfg)
        self.assertFalse(result["stale"])

    def test_missing_capability_is_flagged_when_routed(self):
        t = _task(routed={"intent": "RESEARCH", "capabilities": ["RESEARCH"]})
        cfg = AgentConfig()
        with mock.patch("agent.executive.capability_readiness",
                       return_value={"all_ready": False, "missing": ["RESEARCH"]}):
            result = execctl.revalidate_before_resume(t, cfg)
        self.assertTrue(result["stale"])
        self.assertTrue(any("RESEARCH" in r for r in result["reasons"]))

    def test_world_model_failure_never_blocks_resume(self):
        t = _task(routed={"intent": "RESEARCH", "capabilities": ["RESEARCH"]})
        cfg = AgentConfig()
        with mock.patch("agent.executive.capability_readiness", side_effect=RuntimeError("boom")):
            result = execctl.revalidate_before_resume(t, cfg)
        self.assertFalse(result["stale"])


if __name__ == "__main__":
    unittest.main()
