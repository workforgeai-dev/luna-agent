"""CE-3: ordem da recuperação no resume.

`TaskManager.resume()` revalidava o estado persistido ANTES de
`AgentRuntime._reconcile_inflight()` fechar os passos em RUNNING: a
revalidação via um RUNNING que ia deixar de existir e o replaneamento de
resume era alimentado por esse estado já obsoleto. A ordem exigida é
reconcile -> revalidate -> replan -> trabalho novo, com UMA reconciliação por
passo em voo, igual em single-agent e em equipa."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

from agent import execution_controller as execctl          # noqa: E402
from agent import runtime as rt                             # noqa: E402
from agent import simulation as sim                         # noqa: E402
from agent import team as team_mod                          # noqa: E402
from agent.config import AgentConfig                        # noqa: E402
from agent.contracts import StepStatus, Task, TaskState     # noqa: E402
from agent.llm import LLM                                   # noqa: E402
from agent.runtime import AgentRuntime                      # noqa: E402
from agent.taskmanager import TaskManager                   # noqa: E402


def _confirm_yes(step, decision):
    return True


def _fake_complete(self, messages, task="general", temperature=0.2, **kw):
    sys_msg = messages[0]["content"] if messages else ""
    return "[]" if sys_msg == team_mod._CRITIC_SYSTEM else "síntese final."


class _Base(unittest.TestCase):
    team = False

    def setUp(self):
        self.td = Path(tempfile.mkdtemp())
        self._env = os.environ.get("AI_STATE")
        os.environ["AI_STATE"] = str(self.td / "state")
        self.cfg = AgentConfig()
        self.cfg.rag_enabled = False
        self.cfg.mcp_enabled = False
        self.tm = TaskManager(self.cfg)
        self.wd = self.td / "proj"
        self.wd.mkdir()
        self._orig = (rt.make_plan, rt.next_action, team_mod.next_action)
        rt.make_plan = lambda llm, req, ctx: ["passo"]
        self._llm = mock.patch.object(LLM, "complete", _fake_complete)
        self._llm.start()

    def tearDown(self):
        self._llm.stop()
        rt.make_plan, rt.next_action, team_mod.next_action = self._orig
        if self._env is None:
            os.environ.pop("AI_STATE", None)
        else:
            os.environ["AI_STATE"] = self._env

    def _script(self, accoes):
        """Mesma sequência para o planner single-agent e para os papéis."""
        seq = list(accoes)

        def nxt(llm, request, plan_, registry, history, *a, **kw):
            return seq.pop(0) if seq else {"done": True, "result": "fim"}

        rt.next_action = nxt
        team_mod.next_action = nxt

    def _crash_em_write_file(self, *, aplicar_efeito=True):
        """Corre a task até ao instante em que `write_file` produz efeito e
        repõe no store o estado PERSISTIDO desse instante: o que um SIGKILL
        deixaria. Devolve o id da task."""
        t = self.tm.create("escreve a.txt", working_directory=str(self.wd), project="alpha")
        if self.team:
            t.context.update({"team_mode": 1, "team_force": 1})
            self.tm.store.save(t)
        self._script([{"tool": "write_file", "args": {"path": "a.txt", "content": "novo"},
                       "thought": "escrever"}])
        runtime = AgentRuntime(self.cfg, _confirm_yes)
        spec = runtime.local_registry.get("write_file")
        real = spec.run
        morto = {}

        def espiao(args, ctx):
            if "estado" not in morto:
                morto["estado"] = runtime.store.load(t.id).to_dict()
            return real(args, ctx) if aplicar_efeito else (True, "", "")

        spec.run = espiao
        try:
            runtime.run(t)
        finally:
            spec.run = real
        self.tm.store.save(Task.from_dict(morto["estado"]))
        return t.id

    def _retomar_instrumentado(self, tid):
        """Retoma pelo caminho real (`TaskManager.resume`) e regista a ordem de
        reconcile / classify / revalidate / replan / trabalho novo, e o estado
        dos passos que a revalidação efectivamente viu."""
        ordem, visto = [], {}
        real_rec = AgentRuntime._reconcile_inflight
        real_replan = AgentRuntime._replan
        real_reval = execctl.revalidate_before_resume
        real_classify = sim.classify_inflight_effect

        def rec(self_rt, task, tctx, log):
            ordem.append("reconcile:" + ",".join(
                str(s.n) for s in task.steps if s.status == StepStatus.RUNNING))
            return real_rec(self_rt, task, tctx, log)

        def classify(step, spec, ctx):
            ordem.append(f"classify:{step.n}")
            return real_classify(step, spec, ctx)

        def reval(task, config):
            ordem.append("revalidate")
            visto["steps"] = [(s.n, s.status.value, bool(s.recovery)) for s in task.steps]
            out = real_reval(task, config)
            visto["out"] = out
            return out

        def replan(self_rt, task, log, *, trigger, reason, **kw):
            ordem.append(f"replan:{trigger}")
            visto.setdefault("replan_reasons", []).append(reason)
            return real_replan(self_rt, task, log, trigger=trigger, reason=reason, **kw)

        def nxt(llm, request, plan_, registry, history, *a, **kw):
            ordem.append("next_action")
            return {"done": True, "result": "fim"}

        rt.next_action = nxt
        team_mod.next_action = nxt
        with mock.patch.object(AgentRuntime, "_reconcile_inflight", rec), \
                mock.patch.object(AgentRuntime, "_replan", replan), \
                mock.patch.object(execctl, "revalidate_before_resume", reval), \
                mock.patch.object(sim, "classify_inflight_effect", classify):
            t = self.tm.resume(tid, _confirm_yes)
        return t, ordem, visto


class _Contrato:
    """Corre igual em single-agent e em equipa."""

    def test_precondicao_o_store_tem_mesmo_um_running(self):
        tid = self._crash_em_write_file()
        lido = self.tm.store.load(tid)
        self.assertEqual([s.status for s in lido.steps], [StepStatus.RUNNING])
        self.assertTrue(lido.context.get("planning"),
                        "sem planning persistido o resume não replaneia e o cenário não prova nada")
        # e era isto que a revalidação via antes de CE-3
        antes = execctl.revalidate_before_resume(lido, self.cfg)
        self.assertTrue(any("efeito indeterminado" in r for r in antes["reasons"]))

    def test_reconcile_antes_de_revalidate_replan_e_trabalho_novo(self):
        tid = self._crash_em_write_file()
        _, ordem, _ = self._retomar_instrumentado(tid)
        self.assertEqual(ordem[:3], ["reconcile:1", "classify:1", "revalidate"], ordem)
        self.assertIn("replan:resume", ordem)
        self.assertLess(ordem.index("revalidate"), ordem.index("replan:resume"))
        self.assertLess(ordem.index("replan:resume"), ordem.index("next_action"))

    def test_uma_so_reconciliacao_efectiva(self):
        tid = self._crash_em_write_file()
        _, ordem, _ = self._retomar_instrumentado(tid)
        self.assertEqual(ordem.count("classify:1"), 1, ordem)
        # chamadas seguintes (em `_execute`/`TeamCoordinator.run`) não têm
        # RUNNING para fechar
        rec = [o for o in ordem if o.startswith("reconcile:")]
        self.assertEqual(rec[0], "reconcile:1")
        self.assertTrue(all(o == "reconcile:" for o in rec[1:]), rec)
        eventos = [e["event"] for e in self.tm.events(tid)]
        self.assertEqual(eventos.count("recovery.inflight_step"), 1)
        self.assertEqual(eventos.count("execution.stale_state"), 1)

    def test_revalidate_ve_o_estado_reconciliado_e_nao_running(self):
        tid = self._crash_em_write_file()
        t, _, visto = self._retomar_instrumentado(tid)
        self.assertEqual(visto["steps"], [(1, "FAILED", True)])
        razoes = visto["out"]["reasons"]
        self.assertFalse(any("efeito indeterminado" in r for r in razoes), razoes)
        # o sinal de transacção interrompida (M18) mantém-se intacto
        self.assertTrue(any("preparada mas nunca committed" in r for r in razoes), razoes)
        self.assertTrue(any("preparada mas nunca committed" in r
                            for r in visto["replan_reasons"]))
        passo = t.steps[0]
        self.assertEqual(passo.status, StepStatus.FAILED)
        self.assertTrue(passo.recovery.get("inflight"))

    def test_reconcile_nao_reexecuta_a_tool(self):
        tid = self._crash_em_write_file(aplicar_efeito=False)
        self.assertFalse((self.wd / "a.txt").exists())
        t, _, _ = self._retomar_instrumentado(tid)
        self.assertFalse((self.wd / "a.txt").exists(), "o reconcile nunca repete o efeito")
        self.assertEqual([s.tool for s in t.steps if s.tool == "write_file"], ["write_file"])

    def test_sinal_de_ficheiro_apagado_continua_igual(self):
        t = self.tm.create("escreve e pausa", working_directory=str(self.wd), project="alpha")
        if self.team:
            t.context.update({"team_mode": 1, "team_force": 1})
            self.tm.store.save(t)
        self._script([{"tool": "write_file", "args": {"path": "b.txt", "content": "x"}}])
        t = self.tm.run(t, _confirm_yes)
        feitos = [s for s in t.steps if s.tool == "write_file" and s.status == StepStatus.DONE]
        self.assertTrue(feitos)
        t.status = TaskState.PAUSED
        self.tm.store.save(t)
        (self.wd / "b.txt").unlink()
        _, ordem, visto = self._retomar_instrumentado(t.id)
        self.assertEqual(ordem[:2], ["reconcile:", "revalidate"], ordem)
        self.assertTrue(any("b.txt" in r for r in visto["out"]["reasons"]))
        self.assertNotIn("recovery.inflight_step", [e["event"] for e in self.tm.events(t.id)])


class TestSingleAgent(_Contrato, _Base):
    team = False


class TestEquipa(_Contrato, _Base):
    team = True


class TestSemResume(_Base):

    def test_run_normal_nao_revalida(self):
        t = self.tm.create("escreve a.txt", working_directory=str(self.wd), project="alpha")
        self._script([{"tool": "write_file", "args": {"path": "a.txt", "content": "x"}}])
        with mock.patch.object(execctl, "revalidate_before_resume",
                               side_effect=AssertionError("só o resume revalida")):
            t = self.tm.run(t, _confirm_yes)
        self.assertNotIn("execution.stale_state", [e["event"] for e in self.tm.events(t.id)])


if __name__ == "__main__":
    unittest.main()
