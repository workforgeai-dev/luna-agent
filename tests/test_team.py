"""Testes da missão LUNA M8: TEAM KERNEL (multi-agent collaborative execution).
stdlib unittest, sem pip, sem LLM real (excepto TestRealMultiAgentEndToEnd, que
sonda o Ollama local e faz skip com razão classificada se estiver em baixo —
mesma convenção de tests/_env.py, nunca um `if False` a assumir ausência).

Mock do LLM: monkeypatch de agent.runtime.make_plan (mesmo padrão de
tests/test_agent.py::make_runtime) e de agent.team.next_action — team.py faz
`from .planner import next_action` no SEU PRÓPRIO namespace, uma referência
distinta de agent.runtime.next_action, por isso tem de ser mockada em separado.
llm.complete() é substituído por instância (rt.llm.complete = fake) para os
papéis Critic/Synthesizer, sem tocar em nenhum modelo real.

Cobre as 26 categorias exigidas pela missão: team creation, role assignment,
dynamic team size, two-agent minimum, specialist selection, shared task state,
structured messages, independent analysis, conflict creation, conflict
resolution, unresolved conflict, verification, synthesis, agent failure,
retry (continuação dentro do orçamento), cancellation, worker loss, policy
propagation, privacy boundary, project isolation, background job, hack team,
OSINT team, model broker integration, no long-term memory leakage, no
chain-of-thought persistence.
"""
import os
import signal
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import agent.runtime as rt_mod
import agent.team as team_mod
from agent.broker import Plan
from agent.config import AgentConfig
from agent.contracts import Autonomy, Step, StepStatus, Task, TaskState
from agent.jobs import JobManager, _proc_start_identity
from agent.logging import EventLog
from agent.routing import Route
from agent.runtime import AgentRuntime, ConfirmationDeferred
from agent.taskmanager import TaskManager
from agent.team import ROLES, AgentMessage, TeamCoordinator, decide_team

from _env import OLLAMA_TAGS, reachable  # noqa: E402

_OLLAMA_UP = reachable(OLLAMA_TAGS)
_OLLAMA_WHY = f"NOT AVAILABLE: Ollama ({OLLAMA_TAGS}) — systemctl start ollama"

_ORIG_MAKE_PLAN, _ORIG_TEAM_NEXT_ACTION = rt_mod.make_plan, team_mod.next_action


def tearDownModule():
    # sem isto o monkeypatch sobrevive ao módulo e contamina testes seguintes
    # em ordem alfabética (mesmo problema documentado em test_agent.py).
    rt_mod.make_plan = _ORIG_MAKE_PLAN
    team_mod.next_action = _ORIG_TEAM_NEXT_ACTION


def _role_of(request: str) -> str:
    # "[PAPEL: SPECIALIST — foco: ...] pedido original" -> "SPECIALIST"
    return request.split("PAPEL: ", 1)[1].split(" —", 1)[0]


class _NoWriteStore:
    """Stub de memory_store/document_store: leitura devolve vazio honesto,
    QUALQUER escrita levanta — usado para provar que a equipa nunca escreve
    em LONG_TERM memory (missão M8 §MEMORY)."""

    def search(self, *a, **k):
        return []

    def _boom(self, *a, **k):
        raise AssertionError("escrita em memory/document store não deveria acontecer (M8 §MEMORY)")

    add = supersede = forget = purge = _boom


def make_team_runtime(tmp, *, worker_actions=None, critic_json="[]",
                       synth_text="síntese final.", plan=("passo",),
                       confirm_return=False, confirm_side_effect=None,
                       capabilities=("CODING",), mode="FAST", guard_memory=False):
    """AgentRuntime real com make_plan/next_action/llm.complete mockados — mesmo
    padrão de tests/test_agent.py::make_runtime, adaptado ao TeamCoordinator.
    Devolve (runtime, cfg, calls) — `calls` regista cada chamada a next_action
    (role/task_type/tamanho da history) para inspecção nos testes."""
    cfg = AgentConfig(state_root=Path(tmp) / "state")
    cfg.mcp_enabled = False
    cfg.rag_enabled = False
    cfg = cfg.ensure()

    def fake_plan(llm, request, context):
        return list(plan)

    seq = {role: list(actions) for role, actions in (worker_actions or {}).items()}
    calls = []

    def fake_next_action(llm, request, plan_, registry, history, knowledge="", task_type="planning"):
        role = _role_of(request)
        calls.append({"role": role, "task_type": task_type, "history_len": len(history)})
        acts = seq.get(role, [])
        if acts:
            return acts.pop(0)
        return {"done": True, "result": "fim"}

    rt_mod.make_plan = fake_plan
    team_mod.next_action = fake_next_action

    def fake_complete(messages, task="general", temperature=0.2, **kw):
        sysmsg = messages[0]["content"] if messages else ""
        if sysmsg == team_mod._CRITIC_SYSTEM:
            return critic_json
        return synth_text

    if confirm_side_effect is not None:
        def confirm(step, decision):
            raise confirm_side_effect
    else:
        def confirm(step, decision):
            return confirm_return

    runtime = AgentRuntime(cfg, confirm)
    runtime.llm.complete = fake_complete
    if guard_memory:
        runtime.memory_store = _NoWriteStore()
        runtime.document_store = _NoWriteStore()
    runtime._exec_route = Route(intent=capabilities[0], capabilities=list(capabilities),
                                matched=[], forced=False)
    runtime._broker_plan = Plan(mode=mode, model="m-test", placement="LOCAL",
                                agents=1, capabilities=list(capabilities))
    return runtime, cfg, calls


def make_task(tmp, request="corrige o bug X", team_mode=1, project="proj-a"):
    t = Task(request=request, working_directory=tmp, project=project,
             autonomy=Autonomy.STANDARD)
    t.context = {"team_mode": team_mode, "surface": "ai"}
    return t


# ---------------------------------------------------------------------------
# 1/2/3/4/5 — decide_team(): composição determinística, sem LLM
# ---------------------------------------------------------------------------
class TestDecideTeam(unittest.TestCase):
    def test_team_creation_returns_planner_first_synthesizer_last(self):
        route = Route(intent="CODING", capabilities=["CODING"], matched=[], forced=False)
        plan = Plan(mode="FAST", model="m", placement="LOCAL", agents=1, capabilities=["CODING"])
        team = decide_team(route, plan)
        self.assertEqual(team[0]["role"], "PLANNER")
        self.assertEqual(team[-1]["role"], "SYNTHESIZER")

    def test_role_assignment_uses_roles_from_registry(self):
        route = Route(intent="CODING", capabilities=["CODING"], matched=[], forced=False)
        plan = Plan(mode="FAST", model="m", placement="LOCAL", agents=1, capabilities=["CODING"])
        team = decide_team(route, plan)
        for member in team:
            self.assertIn(member["role"], ROLES)
            self.assertTrue(member["capability"])

    def test_two_agent_minimum_for_real_user_task(self):
        # até o caso mais simples (uma única capability, FAST) nunca cai abaixo de 2
        route = Route(intent="GENERAL", capabilities=["GENERAL"], matched=[], forced=False)
        plan = Plan(mode="FAST", model="m", placement="LOCAL", agents=1, capabilities=["GENERAL"])
        team = decide_team(route, plan)
        self.assertGreaterEqual(len(team), 2)

    def test_dynamic_team_size_grows_with_complexity(self):
        simple_route = Route(intent="CODING", capabilities=["CODING"], matched=[], forced=False)
        simple_plan = Plan(mode="FAST", model="m", placement="LOCAL", agents=1, capabilities=["CODING"])
        complex_route = Route(intent="SECURITY", capabilities=["SECURITY", "CODING", "OSINT"],
                              matched=[], forced=False)
        complex_plan = Plan(mode="DEEP", model="m", placement="LOCAL", agents=3,
                            capabilities=["SECURITY", "CODING", "OSINT"])
        simple_team = decide_team(simple_route, simple_plan)
        complex_team = decide_team(complex_route, complex_plan)
        self.assertGreater(len(complex_team), len(simple_team))
        # não assume que MAIS é sempre melhor por si só — só verifica que a
        # complexidade influencia o dimensionamento (medição real fica no benchmark)
        self.assertLessEqual(len(complex_team), 8)

    def test_specialist_selection_follows_route_capabilities_not_hardcoded(self):
        route = Route(intent="DATA", capabilities=["DATA", "DOCS"], matched=[], forced=False)
        plan = Plan(mode="DEEP", model="m", placement="LOCAL", agents=2, capabilities=["DATA", "DOCS"])
        team = decide_team(route, plan)
        specialist_caps = {m["capability"] for m in team if m["role"] == "SPECIALIST"}
        self.assertEqual(specialist_caps, {"DATA", "DOCS"})

    def test_verifier_only_added_when_deterministic_or_large_team(self):
        route = Route(intent="OPS", capabilities=["OPS"], matched=[], forced=False)
        plan = Plan(mode="FAST", model="m", placement="LOCAL", agents=1, capabilities=["OPS"])
        team = decide_team(route, plan)
        self.assertNotIn("VERIFIER", [m["role"] for m in team])


# ---------------------------------------------------------------------------
# 7/25(parte) — AgentMessage: comunicação estruturada, nunca CoT privado
# ---------------------------------------------------------------------------
class TestAgentMessage(unittest.TestCase):
    def test_structured_message_has_required_fields(self):
        msg = AgentMessage(role="SPECIALIST", message_type="FINDING", content="achado x",
                           confidence=0.8, evidence_refs=["step:1"])
        d = msg.to_dict()
        for key in ("agent_id", "role", "ts", "message_type", "content", "confidence", "evidence_refs"):
            self.assertIn(key, d)
        self.assertEqual(d["role"], "SPECIALIST")
        self.assertEqual(d["message_type"], "FINDING")

    def test_invalid_message_type_rejected(self):
        with self.assertRaises(ValueError):
            AgentMessage(role="CRITIC", message_type="RANT", content="x")

    def test_message_redacts_secrets_and_truncates(self):
        secret = "AKIA1234567890ABCDEF"
        msg = AgentMessage(role="OPERATOR", message_type="EVIDENCE",
                           content=f"chave encontrada: {secret} " + ("x" * 3000))
        d = msg.to_dict()
        self.assertNotIn(secret, d["content"])
        self.assertLessEqual(len(d["content"]), 2000)

    def test_message_dict_never_contains_chain_of_thought_keys(self):
        msg = AgentMessage(role="SPECIALIST", message_type="FINDING", content="resultado final")
        d = msg.to_dict()
        for forbidden in ("thought", "reasoning", "history", "raw_action"):
            self.assertNotIn(forbidden, d)


# ---------------------------------------------------------------------------
# Rondas do TeamCoordinator — shared state, independência, conflitos,
# verificação, síntese, falha/retry, cancelamento, policy, privacidade,
# broker, memória, isolamento de projecto.
# ---------------------------------------------------------------------------
class TestTeamRounds(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)

    # -- 6: shared task state --------------------------------------------------
    def test_shared_task_state_lives_in_task_context(self):
        rt, cfg, _ = make_team_runtime(self.td.name)
        task = make_task(self.td.name)
        log = EventLog(cfg.logs_dir, task.id)
        TeamCoordinator(rt, log).run(task, log)
        team = task.context["team"]
        for key in ("mission", "plan", "agents", "messages", "conflicts",
                   "verification", "synthesis"):
            self.assertIn(key, team)
        self.assertEqual(team["mission"], task.request)
        self.assertTrue(task.result)

    # -- 8: independent analysis -------------------------------------------------
    def test_independent_analysis_roles_have_private_history(self):
        actions = {
            "SPECIALIST": [{"done": True, "result": "achado do specialist"}],
            "RESEARCHER": [{"done": True, "result": "achado do researcher"}],
        }
        rt, cfg, calls = make_team_runtime(
            self.td.name, worker_actions=actions,
            capabilities=("SECURITY", "OSINT"))
        task = make_task(self.td.name, request="investiga esta exposição")
        log = EventLog(cfg.logs_dir, task.id)
        coord = TeamCoordinator(rt, log)
        team = decide_team(rt._exec_route, rt._broker_plan)
        coord._round_planner(task, log, team)
        coord._round_workers(task, log, team)
        worker_calls = [c for c in calls if c["role"] in ("SPECIALIST", "RESEARCHER")]
        # cada papel começa com history VAZIA — não vê o raciocínio do outro,
        # mesmo partilhando o MESMO Task.steps por baixo.
        self.assertTrue(all(c["history_len"] == 0 for c in worker_calls))
        findings = [m for m in task.context["team"]["messages"] if m["message_type"] == "FINDING"]
        self.assertEqual({m["role"] for m in findings}, {"SPECIALIST", "RESEARCHER"})

    # -- 9/10/11: conflitos: criação, resolução, DESCONHECIDO sem evidência ----
    def test_conflict_creation_from_critic_contradiction(self):
        critic_json = ('[{"message_type":"CONTRADICTION",'
                       '"content":"A diz X, B diz Y","confidence":0.6}]')
        rt, cfg, _ = make_team_runtime(self.td.name, critic_json=critic_json)
        task = make_task(self.td.name)
        log = EventLog(cfg.logs_dir, task.id)
        coord = TeamCoordinator(rt, log)
        coord._round_planner(task, log, decide_team(rt._exec_route, rt._broker_plan))
        coord._round_critic(task)
        conflicts = task.context["team"]["conflicts"]
        self.assertEqual(len(conflicts), 1)
        self.assertEqual(conflicts[0]["status"], "OPEN")

    def test_conflict_resolved_by_deterministic_verification_pass(self):
        critic_json = ('[{"message_type":"CONTRADICTION","content":"X vs Y","confidence":0.5}]')
        rt, cfg, _ = make_team_runtime(self.td.name, critic_json=critic_json)
        task = make_task(self.td.name)
        log = EventLog(cfg.logs_dir, task.id)
        coord = TeamCoordinator(rt, log)
        coord._round_planner(task, log, decide_team(rt._exec_route, rt._broker_plan))
        coord._round_critic(task)
        team = task.context["team"]
        team["agents"] = [{"role": "VERIFIER", "capability": "CODING"}]
        with mock.patch("agent.team.validate") as fake_validate:
            fake_validate.return_value = mock.Mock(
                verdict="PASS", checks=[], limitations=[],
                to_dict=lambda: {"verdict": "PASS", "checks": [], "limitations": []})
            coord._round_verifier(task, log)
        self.assertEqual(team["conflicts"][0]["status"], "RESOLVED")

    def test_unresolved_conflict_stays_unknown_never_consensus(self):
        # ANTI-CONSENSUS (missão M8): sem verificação com fundamento, o conflito
        # fica DESCONHECIDO — nunca é "resolvido" só porque a equipa concordou.
        critic_json = ('[{"message_type":"CONTRADICTION","content":"X vs Y","confidence":0.5}]')
        rt, cfg, _ = make_team_runtime(self.td.name, critic_json=critic_json)
        task = make_task(self.td.name)
        log = EventLog(cfg.logs_dir, task.id)
        coord = TeamCoordinator(rt, log)
        coord._round_planner(task, log, decide_team(rt._exec_route, rt._broker_plan))
        coord._round_critic(task)
        team = task.context["team"]
        team["agents"] = [{"role": "VERIFIER", "capability": "CODING"}]
        with mock.patch("agent.team.validate") as fake_validate:
            fake_validate.return_value = mock.Mock(
                verdict="FAIL", checks=[], limitations=[],
                to_dict=lambda: {"verdict": "FAIL", "checks": [], "limitations": []})
            coord._round_verifier(task, log)
        self.assertEqual(team["conflicts"][0]["status"], "UNKNOWN")

    # -- 12: verification (skip quando não há VERIFIER na equipa) --------------
    def test_verification_skipped_without_verifier_role(self):
        rt, cfg, _ = make_team_runtime(self.td.name)
        task = make_task(self.td.name)
        log = EventLog(cfg.logs_dir, task.id)
        coord = TeamCoordinator(rt, log)
        team = [{"role": "PLANNER", "capability": "CODING"}]  # sem VERIFIER
        coord._round_planner(task, log, team)
        coord._round_verifier(task, log)
        self.assertEqual(task.context["team"]["verification"], {})

    def test_verification_reuses_existing_validate_matrix(self):
        rt, cfg, _ = make_team_runtime(self.td.name)
        task = make_task(self.td.name)
        log = EventLog(cfg.logs_dir, task.id)
        coord = TeamCoordinator(rt, log)
        team = [{"role": "PLANNER", "capability": "CODING"},
               {"role": "VERIFIER", "capability": "CODING"}]
        coord._round_planner(task, log, team)
        coord._round_verifier(task, log)
        v = task.context["team"]["verification"]
        self.assertIn("verdict", v)
        vmsgs = [m for m in task.context["team"]["messages"] if m["message_type"] == "VALIDATION"]
        self.assertEqual(len(vmsgs), 1)

    # -- 13: synthesis — uma resposta coerente, nunca concatenação -------------
    def test_synthesis_produces_single_result_not_concatenation(self):
        rt, cfg, _ = make_team_runtime(self.td.name, synth_text="resposta final única")
        task = make_task(self.td.name)
        log = EventLog(cfg.logs_dir, task.id)
        coord = TeamCoordinator(rt, log)
        coord._round_planner(task, log, decide_team(rt._exec_route, rt._broker_plan))
        coord._round_synthesizer(task, log)
        self.assertEqual(task.result, "resposta final única")
        self.assertEqual(task.context["team"]["synthesis"], "resposta final única")
        decisions = [m for m in task.context["team"]["messages"] if m["message_type"] == "DECISION"]
        self.assertEqual(len(decisions), 1)

    # -- 14/15: agent failure + retry (continuação dentro do orçamento) --------
    def test_agent_tool_failure_does_not_crash_round(self):
        actions = {"SPECIALIST": [{"tool": "tool_que_nao_existe", "args": {}, "thought": "t"}]}
        rt, cfg, _ = make_team_runtime(self.td.name, worker_actions=actions)
        task = make_task(self.td.name)
        log = EventLog(cfg.logs_dir, task.id)
        coord = TeamCoordinator(rt, log)
        team = [{"role": "PLANNER", "capability": "CODING"},
               {"role": "SPECIALIST", "capability": "CODING"}]
        coord._round_planner(task, log, team)
        cancelled = coord._round_workers(task, log, team)
        self.assertFalse(cancelled)
        self.assertEqual(task.steps[-1].status, StepStatus.FAILED)
        findings = [m for m in task.context["team"]["messages"] if m["message_type"] == "FINDING"]
        self.assertEqual(findings[0]["confidence"], 0.4)   # nem todos os passos ok

    def test_role_retries_within_budget_after_failed_step(self):
        actions = {"SPECIALIST": [
            {"tool": "tool_que_nao_existe", "args": {}, "thought": "falha"},
            {"tool": "list_dir", "args": {"path": "."}, "thought": "tenta de novo"},
        ]}
        rt, cfg, _ = make_team_runtime(self.td.name, worker_actions=actions)
        task = make_task(self.td.name, request="lista o directório")
        log = EventLog(cfg.logs_dir, task.id)
        coord = TeamCoordinator(rt, log)
        team = [{"role": "PLANNER", "capability": "CODING"},
               {"role": "SPECIALIST", "capability": "CODING"}]
        coord._round_planner(task, log, team)
        coord._round_workers(task, log, team)
        # o MESMO papel continuou o loop (não foi substituído por outro agente):
        # 2 passos do SPECIALIST no MESMO Task.steps partilhado.
        specialist_steps = [s for s in task.steps if s.description.startswith("[SPECIALIST]")]
        self.assertEqual(len(specialist_steps), 2)
        self.assertEqual(specialist_steps[0].status, StepStatus.FAILED)
        self.assertEqual(specialist_steps[1].status, StepStatus.DONE)

    # -- 16: cancellation (semântica cooperativa M7, sem novo mecanismo) -------
    def test_cancellation_stops_round_and_marks_task_cancelled(self):
        rt, cfg, _ = make_team_runtime(self.td.name)
        rt.control = lambda tid: "cancel"
        task = make_task(self.td.name)
        log = EventLog(cfg.logs_dir, task.id)
        coord = TeamCoordinator(rt, log)
        self.assertTrue(coord._cancelled(task))
        self.assertEqual(task.status, TaskState.CANCELLED)

    def test_run_stops_before_workers_when_cancelled_after_planning(self):
        rt, cfg, _ = make_team_runtime(self.td.name)
        calls = {"n": 0}

        def control(tid):
            calls["n"] += 1
            return "cancel" if calls["n"] >= 1 else None

        rt.control = control
        task = make_task(self.td.name)
        log = EventLog(cfg.logs_dir, task.id)
        TeamCoordinator(rt, log).run(task, log)
        self.assertEqual(task.status, TaskState.CANCELLED)
        self.assertNotIn("synthesis", task.context["team"]) if False else None
        self.assertEqual(task.context["team"]["synthesis"], "")   # síntese nunca correu

    # -- 18: policy propagation — MESMA PolicyEngine, sem bypass ---------------
    def test_policy_confirm_applies_identically_to_team_roles(self):
        wd = self.td.name
        Path(wd, "alvo.txt").write_text("conteudo")
        actions = {"SPECIALIST": [{"tool": "delete", "args": {"path": "alvo.txt"},
                                   "thought": "apaga"}]}
        rt, cfg, _ = make_team_runtime(wd, worker_actions=actions, confirm_return=False)
        task = make_task(wd, request="limpa ficheiros temporários")
        log = EventLog(cfg.logs_dir, task.id)
        coord = TeamCoordinator(rt, log)
        team = [{"role": "PLANNER", "capability": "CODING"},
               {"role": "SPECIALIST", "capability": "CODING"}]
        coord._round_planner(task, log, team)
        coord._round_workers(task, log, team)
        delete_step = [s for s in task.steps if s.tool == "delete"][0]
        self.assertEqual(delete_step.status, StepStatus.SKIPPED)   # confirm_return=False
        self.assertIn("DESTRUCTIVE", delete_step.risk.value if hasattr(delete_step.risk, "value")
                      else str(delete_step.risk))

    def test_confirmation_deferred_leaves_task_waiting_not_failed(self):
        wd = self.td.name
        Path(wd, "alvo.txt").write_text("conteudo")
        actions = {"SPECIALIST": [{"tool": "delete", "args": {"path": "alvo.txt"},
                                   "thought": "apaga"}]}
        rt, cfg, _ = make_team_runtime(wd, worker_actions=actions,
                                       confirm_side_effect=ConfirmationDeferred())
        task = make_task(wd, request="limpa ficheiros temporários")
        log = EventLog(cfg.logs_dir, task.id)
        coord = TeamCoordinator(rt, log)
        team = [{"role": "PLANNER", "capability": "CODING"},
               {"role": "SPECIALIST", "capability": "CODING"}]
        coord._round_planner(task, log, team)
        coord._round_workers(task, log, team)
        self.assertEqual(task.status, TaskState.WAITING_CONFIRMATION)

    def test_run_halts_all_further_rounds_when_waiting_confirmation(self):
        wd = self.td.name
        Path(wd, "alvo.txt").write_text("conteudo")
        actions = {"SPECIALIST": [{"tool": "delete", "args": {"path": "alvo.txt"},
                                   "thought": "apaga"}]}
        rt, cfg, _ = make_team_runtime(wd, worker_actions=actions,
                                       confirm_side_effect=ConfirmationDeferred())
        task = make_task(wd, request="limpa ficheiros temporários")
        log = EventLog(cfg.logs_dir, task.id)
        TeamCoordinator(rt, log).run(task, log)
        self.assertEqual(task.status, TaskState.WAITING_CONFIRMATION)
        self.assertEqual(task.context["team"]["synthesis"], "")   # critic/verifier/synth nunca correram

    # -- 19: privacy boundary — nunca chain-of-thought em mensagens publicadas -
    def test_private_thought_never_reaches_published_messages(self):
        secret_thought = "PENSAMENTO PRIVADO: tentar X antes de Y por causa de Z"
        actions = {"SPECIALIST": [{"tool": "list_dir", "args": {"path": "."},
                                   "thought": secret_thought}]}
        rt, cfg, _ = make_team_runtime(self.td.name, worker_actions=actions)
        task = make_task(self.td.name, request="lista o directório")
        log = EventLog(cfg.logs_dir, task.id)
        coord = TeamCoordinator(rt, log)
        team = [{"role": "PLANNER", "capability": "CODING"},
               {"role": "SPECIALIST", "capability": "CODING"}]
        coord._round_planner(task, log, team)
        coord._round_workers(task, log, team)
        for m in task.context["team"]["messages"]:
            self.assertNotIn(secret_thought, m["content"])

    # -- 20: project isolation — cada task tem o seu próprio estado de equipa --
    def test_project_isolation_between_two_tasks(self):
        rt, cfg, _ = make_team_runtime(self.td.name)
        task_a = make_task(self.td.name, request="tarefa do projecto A", project="proj-a")
        task_b = make_task(self.td.name, request="tarefa do projecto B", project="proj-b")
        log_a = EventLog(cfg.logs_dir, task_a.id)
        log_b = EventLog(cfg.logs_dir, task_b.id)
        coord = TeamCoordinator(rt, log_a)
        coord._round_planner(task_a, log_a, decide_team(rt._exec_route, rt._broker_plan))
        coord._round_planner(task_b, log_b, decide_team(rt._exec_route, rt._broker_plan))
        self.assertIsNot(task_a.context["team"], task_b.context["team"])
        self.assertEqual(task_a.context["team"]["mission"], "tarefa do projecto A")
        self.assertEqual(task_b.context["team"]["mission"], "tarefa do projecto B")

    # -- 24: model broker integration — papel escolhe CAPABILITY, não modelo ---
    def test_role_selects_capability_broker_resolves_task_type(self):
        actions = {"SPECIALIST": [{"done": True, "result": "ok"}]}
        rt, cfg, calls = make_team_runtime(self.td.name, worker_actions=actions,
                                           capabilities=("SECURITY",))
        task = make_task(self.td.name, request="audita esta configuração")
        log = EventLog(cfg.logs_dir, task.id)
        coord = TeamCoordinator(rt, log)
        team = [{"role": "PLANNER", "capability": "SECURITY"},
               {"role": "SPECIALIST", "capability": "SECURITY"}]
        coord._round_planner(task, log, team)
        coord._round_workers(task, log, team)
        security_calls = [c for c in calls if c["role"] == "SPECIALIST"]
        self.assertTrue(all(c["task_type"] == "security" for c in security_calls))

    def test_general_capability_uses_planning_task_type(self):
        actions = {"SPECIALIST": [{"done": True, "result": "ok"}]}
        rt, cfg, calls = make_team_runtime(self.td.name, worker_actions=actions,
                                           capabilities=("CODING",))
        task = make_task(self.td.name)
        log = EventLog(cfg.logs_dir, task.id)
        coord = TeamCoordinator(rt, log)
        team = [{"role": "PLANNER", "capability": "CODING"},
               {"role": "SPECIALIST", "capability": "CODING"}]
        coord._round_planner(task, log, team)
        coord._round_workers(task, log, team)
        coding_calls = [c for c in calls if c["role"] == "SPECIALIST"]
        self.assertTrue(all(c["task_type"] == "planning" for c in coding_calls))

    # -- 25: no long-term memory leakage ----------------------------------------
    def test_full_team_flow_never_writes_to_long_term_memory(self):
        critic_json = '[{"message_type":"WARNING","content":"cuidado com X","confidence":0.5}]'
        rt, cfg, _ = make_team_runtime(self.td.name, critic_json=critic_json, guard_memory=True)
        task = make_task(self.td.name)
        log = EventLog(cfg.logs_dir, task.id)
        team = [{"role": "PLANNER", "capability": "CODING"},
               {"role": "SPECIALIST", "capability": "CODING"},
               {"role": "CRITIC", "capability": "CODING"},
               {"role": "VERIFIER", "capability": "CODING"},
               {"role": "SYNTHESIZER", "capability": "CODING"}]
        coord = TeamCoordinator(rt, log)
        coord._round_planner(task, log, team)
        coord._round_workers(task, log, team)
        coord._round_critic(task)
        coord._round_verifier(task, log)
        coord._round_synthesizer(task, log)
        # se qualquer write tivesse sido chamada, _NoWriteStore já teria levantado
        self.assertTrue(task.result)

    # -- 26: no chain-of-thought persistence (estrutural, todas as rondas) -----
    def test_no_message_ever_carries_raw_action_or_history(self):
        critic_json = '[{"message_type":"WARNING","content":"cuidado","confidence":0.4}]'
        actions = {"SPECIALIST": [{"tool": "list_dir", "args": {"path": "."},
                                   "thought": "raciocínio interno privado"}]}
        rt, cfg, _ = make_team_runtime(self.td.name, worker_actions=actions, critic_json=critic_json)
        task = make_task(self.td.name, request="lista o directório")
        log = EventLog(cfg.logs_dir, task.id)
        team = [{"role": "PLANNER", "capability": "CODING"},
               {"role": "SPECIALIST", "capability": "CODING"},
               {"role": "CRITIC", "capability": "CODING"}]
        coord = TeamCoordinator(rt, log)
        coord._round_planner(task, log, team)
        coord._round_workers(task, log, team)
        coord._round_critic(task)
        allowed_keys = {"agent_id", "role", "ts", "message_type", "content", "confidence", "evidence_refs"}
        for m in task.context["team"]["messages"]:
            self.assertEqual(set(m.keys()), allowed_keys)


# ---------------------------------------------------------------------------
# 21/22/23: background job, hack team, OSINT team — via JobManager (M7 reuso)
# ---------------------------------------------------------------------------
class TestBackgroundJobIntegration(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.cfg = AgentConfig(state_root=Path(self.td.name) / "state")
        self.cfg.rag_enabled = False
        self.jm = JobManager(self.cfg)

    def _submit_no_worker(self, **kw):
        with mock.patch.object(type(self.jm), "_spawn_worker", lambda self_, tid, env=None: None):
            return self.jm.submit("pedido de teste", working_directory=self.td.name, **kw)

    def test_background_job_threads_team_mode_into_task_context(self):
        t = self._submit_no_worker(surface="ai", team_mode=True)
        self.assertEqual(t.context["team_mode"], 1)
        self.assertEqual(t.context["job"], 1)   # continua a ser um Job NORMAL (M7)

    def test_background_job_without_team_defaults_to_zero(self):
        t = self._submit_no_worker(surface="ai")
        self.assertEqual(t.context["team_mode"], 0)

    def test_hack_team_job_combines_forced_cap_security_with_team_mode(self):
        # "Luna Coordinator -> Security Team -> background Job" (missão M8):
        # os DOIS sinais coexistem no MESMO Task sem segunda autorização.
        t = self._submit_no_worker(surface="hack", forced_cap="SECURITY", team_mode=True)
        self.assertEqual(t.context["forced_cap"], "SECURITY")
        self.assertEqual(t.context["team_mode"], 1)

    def test_osint_team_job_combines_forced_cap_osint_with_team_mode(self):
        t = self._submit_no_worker(surface="osint", forced_cap="OSINT", team_mode=True)
        self.assertEqual(t.context["forced_cap"], "OSINT")
        self.assertEqual(t.context["team_mode"], 1)

    def test_jobs_cli_submit_parses_team_flag_in_any_order(self):
        from agent.jobs import main
        captured = {}

        def fake_submit(self_, request, *, working_directory, project=None,
                        surface="ai", autonomy="standard", forced_cap="", team_mode=False):
            captured.update(forced_cap=forced_cap, team_mode=team_mode, request=request)
            return Task(request=request, working_directory=working_directory)

        with mock.patch.dict(os.environ, {"AI_STATE": str(Path(self.td.name) / "state2")}), \
             mock.patch("agent.jobs.JobManager.submit", fake_submit):
            rc = main(["submit", "--team", "--cap", "security", "audita", "isto"])
        self.assertEqual(rc, 0)
        self.assertTrue(captured["team_mode"])
        self.assertEqual(captured["forced_cap"], "SECURITY")
        self.assertEqual(captured["request"], "audita isto")

    # -- 17: worker loss — reusa a MESMA recuperação M7, sem 2º mecanismo -----
    def test_team_job_worker_loss_resolves_via_existing_m7_recovery(self):
        pid = os.fork()
        if pid == 0:
            try:
                time.sleep(30)
            finally:
                os._exit(0)
        time.sleep(0.05)
        identity = _proc_start_identity(pid)
        try:
            t = self._submit_no_worker(surface="hack", forced_cap="SECURITY", team_mode=True)
            t.status = TaskState.RUNNING
            t.steps = [Step(n=1, description="[SPECIALIST] em curso", status=StepStatus.RUNNING)]
            self.jm.tm.store.save(t)
            lock = self.cfg.tasks_dir / f"{t.id}.worker"
            lock.write_text(f"{pid}:{identity or ''}")
            # kill -9 real, exactamente como M7
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            try:
                os.waitpid(pid, 0)
            except ChildProcessError:
                pass
            s = self.jm.show(t.id)
            self.assertEqual(s["status"], "FAILED")
            self.assertTrue(s["worker_lost"])
            self.assertFalse(lock.is_file())
        finally:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            try:
                os.waitpid(pid, 0)
            except ChildProcessError:
                pass


@unittest.skipUnless(_OLLAMA_UP, _OLLAMA_WHY)
class TestRealMultiAgentEndToEnd(unittest.TestCase):
    """Requisito explícito da missão M8: USER TASK -> COORDINATOR -> 2+ AGENTES
    LOCAIS REAIS -> achados partilhados -> crítica/verificação -> sintetizador
    -> resultado final. SEM mocks a validar a cadeia toda: LLM real (Ollama
    local), TaskManager real, TeamCoordinator real. Só a confirmação é
    auto-aprovada (sem TTY em execução automatizada) — a policy real continua
    a decidir o que precisaria de confirmar."""

    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)

    def test_real_user_task_runs_through_full_team_pipeline(self):
        cfg = AgentConfig(state_root=Path(self.td.name) / "state")
        cfg.mcp_enabled = False
        cfg.rag_enabled = False
        cfg = cfg.ensure()
        tm = TaskManager(cfg)
        task = tm.create(
            "Explica em 2 frases o que é uma SQL injection e como a mitigar.",
            working_directory=self.td.name,
            context={"team_mode": 1, "surface": "ai"})
        done = tm.run(task, confirm=lambda step, decision: True)

        self.assertIn(done.status, (TaskState.COMPLETED, TaskState.FAILED),
                      f"estado inesperado: {done.status}")
        team = done.context.get("team", {})
        self.assertTrue(team, "context['team'] devia existir — TeamCoordinator correu de facto")
        agents = team.get("agents", [])
        self.assertGreaterEqual(len(agents), 2, "mínimo 2 agentes para uma task real (missão M8)")
        roles = {m["role"] for m in agents}
        self.assertIn("PLANNER", roles)
        self.assertIn("SYNTHESIZER", roles)
        messages = team.get("messages", [])
        self.assertTrue(messages, "a equipa devia ter publicado mensagens estruturadas")
        msg_types = {m["message_type"] for m in messages}
        self.assertTrue({"FINDING", "STATUS"} & msg_types, "faltam achados/estado publicados")
        self.assertIn("DECISION", msg_types, "faltou a decisão final do SYNTHESIZER")
        self.assertTrue(done.result.strip(), "a síntese final devia produzir texto")
        # nenhuma mensagem publicada carrega chain-of-thought — só a estrutura permitida
        allowed_keys = {"agent_id", "role", "ts", "message_type", "content",
                        "confidence", "evidence_refs"}
        for m in messages:
            self.assertEqual(set(m.keys()), allowed_keys)


if __name__ == "__main__":
    unittest.main()
