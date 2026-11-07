"""Regressions found during extended operational qualification."""
from __future__ import annotations

import tempfile
from pathlib import Path

from agent.config import AgentConfig
from agent.contracts import Task, TaskState
from agent.llm import LLMError
from agent.runtime import AgentRuntime


def test_budget_exhausted_without_detail_does_not_crash_after_effects():
    """A gate may raise budget_exhausted without pre-filling the detail.

    The runtime must not turn that into KeyError after side effects; it must
    remain INCOMPLETE and report the missing detail honestly.
    """
    with tempfile.TemporaryDirectory() as td:
        cfg = AgentConfig(state_root=Path(td) / "state")
        cfg.mcp_enabled = False
        cfg.rag_enabled = False
        cfg = cfg.ensure()
        ws = Path(td) / "ws"; ws.mkdir()
        task = Task(request="x", working_directory=str(ws))
        task.plan = ["passo que já correu"]
        rt = AgentRuntime(cfg, lambda step, decision: True)
        rt._execute = lambda task, log: (_ for _ in ()).throw(
            LLMError("budget esgotado", kind="budget_exhausted"))
        out = rt.run(task)
        assert out.status == TaskState.INCOMPLETE
        assert "budget esgotado" in out.result
        assert "KeyError" not in str(out.errors)
