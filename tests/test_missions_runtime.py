"""§16/§50 — integração da Mission no runtime (não só a função pura).

Prova que mission_gate está LIGADO em agent/runtime.py a seguir ao scope_gate:
uma tool que a policy permitiria (write_file = SAFE_WRITE -> ALLOW em standard)
mas que está fora da allow-list da missão PARA em WAITING_CONFIRMATION e não
corre. E que a missão só estreita: tool permitida corre, missão expirada pára,
kill-switch desliga, ausência de missão = baseline intacto.

Harness mockado idêntico a test_agent.make_runtime, com restauro próprio do
monkeypatch (não depende da ordem dos ficheiros de teste).
"""
import dataclasses
import tempfile
import unittest
from pathlib import Path

import agent.runtime as rt
from agent import missions
from agent.config import AgentConfig
from agent.contracts import Task, TaskState
from agent.runtime import AgentRuntime

_ORIG_MAKE_PLAN, _ORIG_NEXT_ACTION = rt.make_plan, rt.next_action


def tearDownModule():
    rt.make_plan, rt.next_action = _ORIG_MAKE_PLAN, _ORIG_NEXT_ACTION


def _runtime(tmp, actions):
    cfg = AgentConfig(state_root=Path(tmp) / "state")
    cfg.mcp_enabled = False
    cfg = cfg.ensure()
    seq = list(actions)
    rt.make_plan = lambda llm, request, context: ["passo"]

    def fake_next(llm, request, plan_, registry, history, **_kw):
        return seq.pop(0) if seq else {"done": True, "result": "fim"}
    rt.next_action = fake_next
    return AgentRuntime(cfg, lambda s, d: False), cfg


def _activate(cfg, spec, *, expired=False):
    mission = missions.build_from_cli(spec, config=cfg)
    if expired:
        key = missions.scope_key(cfg)
        mission = dataclasses.replace(mission, expires_at=mission.created_at - 10.0,
                                      fingerprint="", signature="")._signed(key)
    missions.save(mission, cfg)
    missions.set_active(mission.mission_id, cfg)
    return mission


class TestMissionRuntime(unittest.TestCase):
    def test_tool_outside_allowlist_stops_despite_policy_allow(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime, cfg = _runtime(tmp, [{"tool": "write_file",
                                           "args": {"path": "novo.txt", "content": "oi"}}])
            _activate(cfg, "objective=só ler;tools=list_dir,read_file;ttl=1h")
            task = runtime.run(Task(request="escreve", working_directory=tmp))
            self.assertEqual(task.status, TaskState.WAITING_CONFIRMATION)
            self.assertEqual(task.context["mission_block"]["code"], "TOOL_NOT_ALLOWED")
            self.assertFalse((Path(tmp) / "novo.txt").exists(),
                             "CRÍTICO: tool fora da missão correu")

    def test_allowed_tool_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "a.txt").write_text("x")
            runtime, cfg = _runtime(tmp, [{"tool": "list_dir", "args": {}}])
            _activate(cfg, "objective=listar;tools=list_dir;ttl=1h")
            task = runtime.run(Task(request="lista", working_directory=tmp))
            self.assertEqual(task.status, TaskState.COMPLETED)
            self.assertTrue(task.steps[0].ok)

    def test_expired_mission_stops(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "a.txt").write_text("x")
            runtime, cfg = _runtime(tmp, [{"tool": "list_dir", "args": {}}])
            _activate(cfg, "objective=listar;tools=list_dir;ttl=1h", expired=True)
            task = runtime.run(Task(request="lista", working_directory=tmp))
            self.assertEqual(task.status, TaskState.WAITING_CONFIRMATION)
            self.assertEqual(task.context["mission_block"]["code"], "MISSION_EXPIRED")

    def test_kill_switch_disables_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime, cfg = _runtime(tmp, [{"tool": "write_file",
                                           "args": {"path": "novo.txt", "content": "oi"}}])
            _activate(cfg, "objective=só ler;tools=list_dir;ttl=1h")
            import os
            os.environ["AI_MISSIONS"] = "0"
            try:
                task = runtime.run(Task(request="escreve", working_directory=tmp))
            finally:
                del os.environ["AI_MISSIONS"]
            # gate desligado -> write_file corre normalmente (baseline)
            self.assertTrue((Path(tmp) / "novo.txt").exists())

    def test_no_active_mission_is_baseline(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime, _ = _runtime(tmp, [{"tool": "write_file",
                                         "args": {"path": "novo.txt", "content": "oi"}}])
            task = runtime.run(Task(request="escreve", working_directory=tmp))
            self.assertTrue((Path(tmp) / "novo.txt").exists())


if __name__ == "__main__":
    unittest.main()
