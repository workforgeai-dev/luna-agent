"""Testes de integração da missão M17 — LUNA Long-Horizon Execution &
Closed-Loop Autonomy: estagnação -> replaneamento real ou falha honesta,
replaneamento material a regenerar task.plan, e revalidação de estado
obsoleto ao retomar (TaskManager.resume()).

Mesmo padrão de tests/test_taskmanager.py: make_plan/next_action
monkeypatched (sem LLM), AI_MEMORY/AI_DOCUMENTS/AI_RAG=0 (sem Qdrant)."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

from agent import execution_controller as execctl          # noqa: E402
from agent import runtime as runtime_mod                    # noqa: E402
from agent.adaptive_planner import PlanningDecision          # noqa: E402
from agent.config import AgentConfig                          # noqa: E402
from agent.contracts import Task, TaskState                   # noqa: E402
from agent.executive import establish_goal                    # noqa: E402
from agent.logging import EventLog                            # noqa: E402
from agent.routing import route                                # noqa: E402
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


class TestStagnation(_Base):
    def test_identical_failures_without_material_change_end_honestly_failed(self):
        t = self.tm.create("le um ficheiro inexistente", working_directory=str(self.wd), project="alpha")
        falha = {"tool": "read_file", "args": {"path": "nope.txt"}}
        self._script([falha, falha, falha, falha, falha])
        t = self.tm.run(t, _confirm_yes)
        # decide_strategy() recomputado com os MESMOS sinais (mesmo pedido,
        # mesma rota) não muda materialmente -> replan() não fabrica versão
        # nova -> a task termina FAILED, nunca um loop sem fim nem COMPLETED
        # com o mesmo passo repetido indefinidamente.
        self.assertEqual(t.status, TaskState.FAILED)
        self.assertTrue(any("estagnação" in e for e in t.errors), t.errors)
        # nunca gastou mais passos do que o necessário para detectar (3
        # falhas idênticas, não os 5 disponíveis no script)
        self.assertEqual(len(t.steps), 3)
        evs = [e["event"] for e in self.tm.events(t.id)]
        self.assertIn("execution.escalated", evs)

    def test_distinct_failures_never_trigger_stagnation(self):
        t = self.tm.create("faz três coisas diferentes", working_directory=str(self.wd), project="alpha")
        self._script([
            {"tool": "read_file", "args": {"path": "a.txt"}},
            {"tool": "read_file", "args": {"path": "b.txt"}},
            {"tool": "read_file", "args": {"path": "c.txt"}},
            {"done": True, "result": "fim"},
        ])
        t = self.tm.run(t, _confirm_yes)
        # três falhas, mas com assinaturas DIFERENTES (caminhos distintos) —
        # nunca conta como estagnação, a task chega ao fim honestamente.
        self.assertNotEqual(t.status, TaskState.FAILED)
        evs = [e["event"] for e in self.tm.events(t.id)]
        self.assertNotIn("execution.escalated", evs)


class TestStagnationLeavesTaskRunning(_Base):
    def test_status_never_stuck_in_planning_after_a_material_replan(self):
        """Achado do verifier adversarial: self._replan() chama self._plan(),
        que deixa task.status em PLANNING — sem repor RUNNING a seguir, um
        pause/cancel vindo de outro processo via TaskManager via-se enganado
        pelo mesmo atalho que trata QUEUED/WAITING_CONFIRMATION/PLANNING como
        "sem loop activo a consumir o sinal"."""
        t = self.tm.create("le repetidamente", working_directory=str(self.wd), project="alpha")
        falha = {"tool": "read_file", "args": {"path": "nope.txt"}}
        self._script([falha, falha, falha,
                      {"tool": "read_file", "args": {"path": "outro.txt"}},
                      {"done": True, "result": "ok"}])
        decision_a = PlanningDecision(strategy="DIRECT", complexity="LIGHT", team_mode=False)
        decision_b = PlanningDecision(strategy="TEAM", complexity="COMPLEX", team_mode=True)
        statuses_during_steps = []

        def progress(event, **kw):
            if event in ("step", "result"):
                statuses_during_steps.append(t.status)
        rt = runtime_mod.AgentRuntime(self.cfg, _confirm_yes, progress)
        with mock.patch("agent.adaptive_planner.decide_strategy", side_effect=[decision_a, decision_b]):
            rt.run(t)
        self.assertTrue(statuses_during_steps, "nenhum passo pós-replan foi observado")
        self.assertNotIn(TaskState.PLANNING, statuses_during_steps)
        self.assertTrue(all(s == TaskState.RUNNING for s in statuses_during_steps), statuses_during_steps)


class TestReplanUnit(_Base):
    def test_material_change_regenerates_plan_and_resets_failures(self):
        rt = runtime_mod.AgentRuntime(self.cfg, _confirm_yes)
        task = Task(request="explica o projecto", working_directory=str(self.wd))
        r = route(task.request)
        rt._exec_route = r
        from agent.broker import decide
        rt._broker_plan = decide(r, general="m", security="m", text=task.request, surface="ai")
        establish_goal(task, r)
        task.context["planning"] = {
            "strategy": "DIRECT", "complexity": "LIGHT", "skill_id": "", "skill_action": "",
            "team_mode": False, "evidence_requirement": "NONE", "plan_version": 1, "history": []}
        task.plan = ["plano antigo"]
        execctl.state(task)["consecutive_failures"] = 3
        log = EventLog(self.cfg.logs_dir, task.id)
        runtime_mod.make_plan = lambda llm, req, ctx: ["plano novo"]
        with mock.patch("agent.adaptive_planner.decide_strategy",
                       return_value=PlanningDecision(strategy="TEAM", complexity="COMPLEX", team_mode=True)):
            result = rt._replan(task, log, trigger="stagnation", reason="teste")
        self.assertTrue(result["replanned"])
        self.assertTrue(result["material"])
        self.assertEqual(task.plan, ["plano novo"])
        self.assertEqual(execctl.state(task)["consecutive_failures"], 0)
        self.assertEqual(task.context["planning"]["plan_version"], 2)
        self.assertEqual(len(task.context["planning"]["history"]), 1)

    def test_non_material_change_never_touches_plan(self):
        rt = runtime_mod.AgentRuntime(self.cfg, _confirm_yes)
        task = Task(request="explica o projecto", working_directory=str(self.wd))
        r = route(task.request)
        rt._exec_route = r
        from agent.broker import decide
        rt._broker_plan = decide(r, general="m", security="m", text=task.request, surface="ai")
        establish_goal(task, r)
        task.context["planning"] = {
            "strategy": "DIRECT", "complexity": "LIGHT", "skill_id": "", "skill_action": "",
            "team_mode": False, "evidence_requirement": "NONE", "plan_version": 1, "history": []}
        task.plan = ["plano antigo"]
        log = EventLog(self.cfg.logs_dir, task.id)
        with mock.patch("agent.adaptive_planner.decide_strategy",
                       return_value=PlanningDecision(strategy="DIRECT", complexity="LIGHT", team_mode=False)):
            result = rt._replan(task, log, trigger="resume", reason="teste")
        self.assertFalse(result["replanned"])
        self.assertEqual(task.plan, ["plano antigo"])       # nunca fabrica trabalho novo sem mudança real
        self.assertEqual(task.context["planning"]["plan_version"], 1)


class TestLoopProtection(_Base):
    def test_loop_detected_escalates_even_with_material_change(self):
        t = self.tm.create("le repetidamente", working_directory=str(self.wd), project="alpha")
        falha = {"tool": "read_file", "args": {"path": "nope.txt"}}
        self._script([falha] * 7)
        decision_a = PlanningDecision(strategy="DIRECT", complexity="LIGHT", team_mode=False)
        decision_b = PlanningDecision(strategy="TEAM", complexity="COMPLEX", team_mode=True)
        # 1ª decisão (run() inicial) = A; 1º replan (estagnação) recomputa
        # para B (material, ciclo ainda não visto); 2º replan recomputa
        # outra vez para A — a MESMA chave material já no histórico do 1º
        # replan -> ciclo v(A) -> v(B) -> v(A), nunca desbloqueado a null-loop.
        with mock.patch("agent.adaptive_planner.decide_strategy",
                       side_effect=[decision_a, decision_b, decision_a]):
            t = self.tm.run(t, _confirm_yes)
        self.assertEqual(t.status, TaskState.FAILED)
        evs = self.tm.events(t.id)
        escalations = [e for e in evs if e["event"] == "execution.escalated"]
        self.assertEqual(len(escalations), 1)
        self.assertTrue(escalations[0].get("loop_detected"))
        self.assertTrue(any("ciclo de replaneamento" in e for e in t.errors))


class TestResumeRevalidation(_Base):
    def test_deleted_artifact_is_flagged_and_feeds_a_real_replan_attempt(self):
        t = self.tm.create("cria e depois pausa", working_directory=str(self.wd), project="alpha")
        self._script([{"tool": "write_file", "args": {"path": "saida.txt", "content": "x"}},
                      {"tool": "write_file", "args": {"path": "outro.txt", "content": "y"}}])
        calls = {"n": 0}

        def ctrl(tid):
            calls["n"] += 1
            return "pause" if calls["n"] >= 2 else None
        rt = runtime_mod.AgentRuntime(self.cfg, _confirm_yes, control=ctrl)
        t = rt.run(t)
        self.assertEqual(t.status, TaskState.PAUSED)
        self.assertTrue((self.wd / "saida.txt").exists())
        (self.wd / "saida.txt").unlink()      # alterado fora da LUNA entre a pausa e o resume
        self._script([{"done": True, "result": "revisto"}])
        t2 = self.tm.resume(t.id, _confirm_yes)
        evs = self.tm.events(t.id)
        names = [e["event"] for e in evs]
        self.assertIn("execution.stale_state", names)
        stale_ev = next(e for e in evs if e["event"] == "execution.stale_state")
        self.assertTrue(any("saida.txt" in r for r in stale_ev.get("reasons", [])))
        # a revalidação alimenta um replaneamento real no resume (trigger
        # "resume"), nunca corrige/repete o passo sozinha (sem rollback
        # automático nem reescrita do ficheiro apagado).
        self.assertIn("execution.replan", names)
        self.assertFalse((self.wd / "saida.txt").exists())
        self.assertEqual(t2.status, TaskState.COMPLETED)

    def test_no_staleness_when_nothing_changed(self):
        t = self.tm.create("cria e depois pausa", working_directory=str(self.wd), project="alpha")
        self._script([{"tool": "write_file", "args": {"path": "saida.txt", "content": "x"}},
                      {"tool": "write_file", "args": {"path": "outro.txt", "content": "y"}}])
        calls = {"n": 0}

        def ctrl(tid):
            calls["n"] += 1
            return "pause" if calls["n"] >= 2 else None
        rt = runtime_mod.AgentRuntime(self.cfg, _confirm_yes, control=ctrl)
        t = rt.run(t)
        self._script([{"done": True, "result": "revisto"}])
        self.tm.resume(t.id, _confirm_yes)
        evs = [e["event"] for e in self.tm.events(t.id)]
        self.assertNotIn("execution.stale_state", evs)


class TestResumeWorkingState(_Base):
    """Regressão (working-state no resume): self._knowledge/_preferences são
    atributos de instância que SÓ nascem em _plan(). Um resume num processo novo
    sem replan material não chama _plan() (ver run()/_replan()), e o executor
    corria cego ao objectivo/critérios/memória/RAG já compilados. _plan() passa
    a persistir o working-state COM a task e o resume rehidrata-o."""

    def test_plan_persists_executor_working_state(self):
        t = self.tm.create("escreve um ficheiro", working_directory=str(self.wd), project="alpha")
        self._script([{"done": True, "result": "ok"}])
        t = self.tm.run(t, _confirm_yes)
        est = t.context.get("executive", {})
        # _plan() escreveu sempre as chaves (vazias com AI_MEMORY/AI_RAG=0, mas
        # presentes): é o que a rehidratação do resume lê.
        self.assertIn("executor_knowledge", est)
        self.assertIn("executor_preferences", est)

    def test_resume_without_material_change_rehydrates_executor_context(self):
        t = self.tm.create("cria e depois pausa", working_directory=str(self.wd), project="alpha")
        self._script([{"tool": "write_file", "args": {"path": "saida.txt", "content": "x"}},
                      {"tool": "write_file", "args": {"path": "outro.txt", "content": "y"}}])
        calls = {"n": 0}

        def ctrl(tid):
            calls["n"] += 1
            return "pause" if calls["n"] >= 2 else None
        rt = runtime_mod.AgentRuntime(self.cfg, _confirm_yes, control=ctrl)
        t = rt.run(t)
        self.assertEqual(t.status, TaskState.PAUSED)
        # working-state compilado persistido COM a task (em produção vem de
        # memória/RAG/docs; aqui injecta-se um marcador, com AI_MEMORY/AI_RAG=0)
        t.context["executive"]["executor_knowledge"] = "MARCADOR-WS-RESUME"
        self.tm.store.save(t)
        captured = {}

        def _capture(llm, req, plan, reg, hist, **kw):
            captured.update(kw)
            return {"done": True, "result": "revisto"}
        runtime_mod.next_action = _capture
        self.tm.resume(t.id, _confirm_yes)
        evs = [e["event"] for e in self.tm.events(t.id)]
        # é mesmo o caminho sem replan material (o cenário do bug): nada mudou
        self.assertNotIn("execution.stale_state", evs)
        # sem o fix, self._knowledge ficava por inicializar e next_action() era
        # chamado sem knowledge= (captured vazio); com o fix o executor recebe o
        # working-state rehidratado e fenced.
        self.assertIn("MARCADOR-WS-RESUME", captured.get("knowledge", ""))


if __name__ == "__main__":
    unittest.main()
