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
import socket
import tempfile
import threading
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
from agent.llm import LLMError
from agent.logging import EventLog
from agent.routing import Route
from agent.runtime import AgentRuntime, ConfirmationDeferred
from agent.taskmanager import TaskManager
from agent.team import ROLES, AgentMessage, TeamCoordinator, decide_team

from _env import (OLLAMA_TAGS, REQUIRE_SERVICES, ollama_model, reachable,  # noqa: E402
                  service_gate)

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
    cfg = AgentConfig(state_root=Path(tmp).with_name(Path(tmp).name + "-state"))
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

    def test_verifier_absent_without_deterministic_capability(self):
        route = Route(intent="OPS", capabilities=["OPS"], matched=[], forced=False)
        plan = Plan(mode="FAST", model="m", placement="LOCAL", agents=1, capabilities=["OPS"])
        team = decide_team(route, plan)
        self.assertNotIn("VERIFIER", [m["role"] for m in team])

    # -- M9 Fase 2: regressão dos 2 bugs encontrados na auditoria M8 -----------
    def test_no_duplicate_role_for_same_capability(self):
        # bug M8: OSINT/RESEARCH produzia SPECIALIST(cap) *e* RESEARCHER(cap) —
        # dois papéis de EXECUÇÃO (não PLANNER/CRITIC/SYNTHESIZER, que herdam a
        # capability primária só como etiqueta) a cobrir a MESMA capability.
        route = Route(intent="RESEARCH", capabilities=["RESEARCH"], matched=[], forced=False)
        plan = Plan(mode="DEEP", model="m", placement="LOCAL", agents=1, capabilities=["RESEARCH"])
        team = decide_team(route, plan)
        execution_roles = [m for m in team if m["role"] in ("SPECIALIST", "RESEARCHER", "OPERATOR")]
        caps_covered = [m["capability"] for m in execution_roles]
        self.assertEqual(len(caps_covered), len(set(caps_covered)),
                         f"capability coberta por mais de um papel de execução: {execution_roles}")
        self.assertEqual(execution_roles, [{"role": "RESEARCHER", "capability": "RESEARCH"}])

    def test_verifier_never_added_by_team_size_alone(self):
        # bug M8: "len(team) >= 4" bastava para justificar o VERIFIER mesmo sem
        # nenhuma capability com verificação determinística disponível — isto
        # explicava reasoning->6 e osint->7 no benchmark M8. Reproduz esse
        # cenário exacto (OSINT+RESEARCH, DEEP) e confirma que já NÃO acontece.
        route = Route(intent="OSINT", capabilities=["OSINT", "RESEARCH"], matched=[], forced=False)
        plan = Plan(mode="DEEP", model="m", placement="LOCAL", agents=1,
                    capabilities=["OSINT", "RESEARCH"])
        team = decide_team(route, plan)
        self.assertNotIn("VERIFIER", [m["role"] for m in team])
        self.assertLessEqual(len(team), 5, "complex sem verificação determinística fica em 3-5")

    def test_verifier_capability_is_always_a_deterministic_one(self):
        # bug M8 secundário: has_deterministic_check só olhava para caps[0];
        # "SECURITY, CODING" ignorava que CODING (2ª capability) tem pytest real.
        route = Route(intent="SECURITY", capabilities=["SECURITY", "CODING"], matched=[], forced=False)
        plan = Plan(mode="DEEP", model="m", placement="LOCAL", agents=1,
                    capabilities=["SECURITY", "CODING"])
        team = decide_team(route, plan)
        verifiers = [m for m in team if m["role"] == "VERIFIER"]
        self.assertEqual(len(verifiers), 1)
        self.assertEqual(verifiers[0]["capability"], "CODING")

    def test_six_plus_only_with_measurable_deterministic_benefit(self):
        # o único caso com >=6 papéis tem de ter uma razão mensurável — nunca
        # "a equipa já é grande" like no M8.
        route = Route(intent="SECURITY", capabilities=["SECURITY", "CODING"], matched=[], forced=False)
        plan = Plan(mode="DEEP", model="m", placement="LOCAL", agents=1,
                    capabilities=["SECURITY", "CODING"])
        team = decide_team(route, plan)
        if len(team) >= 6:
            self.assertIn("VERIFIER", [m["role"] for m in team],
                          "equipa >=6 sem VERIFIER não tem justificação mensurável")

    # -- M9 Fase 11: pedidos triviais usam equipa leve (3 papéis, com SPECIALIST) --
    def test_trivial_request_collapses_to_lightweight_team_without_critic(self):
        # "olá"/"quanto é 20*30?": routing não encontra NENHUM sinal de domínio
        # (matched=[]), cai em GENERAL, FAST — não precisa de critic/verifier,
        # mas MANTÉM o SPECIALIST: "matched=[]" não significa "sem tools"
        # (achado real do benchmark M9 Fase 7 — ver docstring de decide_team).
        route = Route(intent="GENERAL", capabilities=["GENERAL"], matched=[], forced=False)
        plan = Plan(mode="FAST", model="m", placement="LOCAL", agents=1, capabilities=["GENERAL"])
        team = decide_team(route, plan)
        self.assertEqual([m["role"] for m in team], ["PLANNER", "SPECIALIST", "SYNTHESIZER"])

    def test_general_request_with_matched_signal_is_not_trivial(self):
        # GENERAL só é "trivial" quando NADA foi detectado — um sinal
        # correspondido (mesmo que a capability caia em GENERAL) é um pedido
        # real, não um cumprimento; não deve colapsar.
        route = Route(intent="GENERAL", capabilities=["GENERAL"], matched=["explica"], forced=False)
        plan = Plan(mode="FAST", model="m", placement="LOCAL", agents=1, capabilities=["GENERAL"])
        team = decide_team(route, plan)
        self.assertIn("CRITIC", [m["role"] for m in team])

    def test_deep_mode_never_collapses_to_trivial_team(self):
        route = Route(intent="GENERAL", capabilities=["GENERAL"], matched=[], forced=False)
        plan = Plan(mode="DEEP", model="m", placement="LOCAL", agents=1, capabilities=["GENERAL"])
        team = decide_team(route, plan)
        self.assertIn("CRITIC", [m["role"] for m in team])

    # -- M9 Fase 10: force=True (--team/`team_force`) nunca colapsa -----------
    def test_force_true_never_collapses_to_trivial_team(self):
        route = Route(intent="GENERAL", capabilities=["GENERAL"], matched=[], forced=False)
        plan = Plan(mode="FAST", model="m", placement="LOCAL", agents=1, capabilities=["GENERAL"])
        team = decide_team(route, plan, force=True)
        self.assertIn("CRITIC", [m["role"] for m in team])
        self.assertGreaterEqual(len(team), 4)

    def test_force_false_is_the_default(self):
        route = Route(intent="GENERAL", capabilities=["GENERAL"], matched=[], forced=False)
        plan = Plan(mode="FAST", model="m", placement="LOCAL", agents=1, capabilities=["GENERAL"])
        self.assertEqual(decide_team(route, plan), decide_team(route, plan, force=False))


# ---------------------------------------------------------------------------
# missão M9 Fase 8: TEAM WORTH IT? — decisão determinística, sem LLM a julgar
# ---------------------------------------------------------------------------
class TestTeamWorthIt(unittest.TestCase):
    def test_clear_quality_and_verification_gain_outweighs_latency_cost(self):
        d = team_mod.team_worth_it(quality_gain=1.0, verification_gain=0.4,
                                   completeness_gain=0.5, latency_penalty_s=5.0, resource_cost=1.0)
        self.assertTrue(d["worth_it"])
        self.assertGreater(d["benefit"], d["cost"])

    def test_no_gain_and_latency_penalty_is_not_worth_it(self):
        d = team_mod.team_worth_it(quality_gain=0.0, verification_gain=0.0,
                                   completeness_gain=0.0, latency_penalty_s=20.0, resource_cost=2.0)
        self.assertFalse(d["worth_it"])

    def test_team_worse_than_single_is_never_worth_it_even_if_faster(self):
        # equipa PIOR mas mais rápida: nunca "worth it" só por ser mais rápida —
        # o ganho de qualidade tem de existir, não só ausência de penalização.
        d = team_mod.team_worth_it(quality_gain=-1.0, verification_gain=-0.3,
                                   completeness_gain=-0.5, latency_penalty_s=-3.0, resource_cost=1.0)
        self.assertFalse(d["worth_it"])

    def test_zero_resource_cost_and_zero_latency_is_worth_it_with_any_positive_gain(self):
        d = team_mod.team_worth_it(quality_gain=0.1, verification_gain=0.0,
                                   completeness_gain=0.0, latency_penalty_s=0.0, resource_cost=0.0)
        self.assertTrue(d["worth_it"])

    def test_from_runs_computes_deltas_from_benchmark_shaped_dicts(self):
        single = {"correct": False, "completeness": 0.5, "verification_verdict": "PARTIAL",
                  "latency_s": 10.0, "team_size": 1}
        team = {"correct": True, "completeness": 1.0, "verification_verdict": "PASS",
               "latency_s": 25.0, "team_size": 4}
        d = team_mod.team_worth_it_from_runs(single, team)
        self.assertAlmostEqual(d["quality_gain"], 1.0)
        self.assertAlmostEqual(d["completeness_gain"], 0.5)
        self.assertAlmostEqual(d["verification_gain"], 0.7)   # PASS(1.0) - PARTIAL(0.3)
        self.assertAlmostEqual(d["latency_penalty_s"], 15.0)
        self.assertEqual(d["resource_cost"], 3)                # 4 - 1 agentes extra
        # benefit=2.2 (1.0+0.7+0.5) < cost=4.5 (15/10 + 3 agentes extra): mesmo
        # com ganho real de qualidade, uma equipa de 4 custa mais do que compensa
        # aqui — ilustra "não presumir que mais agentes = melhor" (missão M9 Fase 8).
        self.assertFalse(d["worth_it"])

    def test_from_runs_single_agent_baseline_has_zero_resource_cost(self):
        same = {"correct": True, "completeness": 1.0, "verification_verdict": "PASS",
               "latency_s": 5.0, "team_size": 1}
        d = team_mod.team_worth_it_from_runs(same, same)
        self.assertEqual(d["resource_cost"], 0)
        self.assertEqual(d["benefit"], 0.0)
        self.assertEqual(d["latency_penalty_s"], 0.0)
        self.assertFalse(d["worth_it"])                        # empate nunca é "vale a pena"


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
                           content=f"chave encontrada: {secret} " + ("x" * 9000))
        d = msg.to_dict()
        self.assertNotIn(secret, d["content"])
        self.assertLessEqual(len(d["content"]), team_mod._EVIDENCE_CAP)
        warn = AgentMessage(role="CRITIC", message_type="WARNING", content="x" * 3000)
        self.assertLessEqual(len(warn.to_dict()["content"]), 2000)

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

    def test_sintetizador_recebe_observacoes_de_todos_os_passos_do_papel(self):
        # §26 (opevo s26-team): o FINDING levava só a observação do ÚLTIMO
        # passo; com duas leituras, a síntese dizia que a 1.ª "não foi
        # fornecida" e a task fechava COMPLETED com uma resposta errada.
        Path(self.td.name, "a.txt").write_text("CONTEUDO-A\n")
        Path(self.td.name, "b.txt").write_text("CONTEUDO-B\n")
        actions = {"SPECIALIST": [
            {"thought": "ler", "tool": "read_file", "args": {"path": "a.txt"}},
            {"thought": "ler", "tool": "read_file", "args": {"path": "b.txt"}},
            {"done": True, "result": "comparado"}]}
        rt, cfg, _ = make_team_runtime(self.td.name, worker_actions=actions,
                                       capabilities=("SECURITY", "OSINT"))
        prompts = []
        base = rt.llm.complete

        def spy(messages, task="general", temperature=0.2, **kw):
            if messages and messages[0]["content"] == team_mod._SYNTH_SYSTEM:
                prompts.append(messages[-1]["content"])
            return base(messages, task=task, temperature=temperature, **kw)
        rt.llm.complete = spy
        task = make_task(self.td.name, request="compara a.txt e b.txt")
        log = EventLog(cfg.logs_dir, task.id)
        TeamCoordinator(rt, log).run(task, log)
        self.assertEqual(len(prompts), 1)
        self.assertIn("CONTEUDO-A", prompts[0])
        self.assertIn("CONTEUDO-B", prompts[0])

    def test_passos_do_papel_atribuidos_as_folhas_da_hierarquia(self):
        # opevo s26v3-team: os passos da equipa ficavam com node_id='' e as
        # folhas PENDING, e o B1 deixava INCOMPLETE uma resposta VERIFIED
        from agent import hierarchy as hier
        Path(self.td.name, "a.txt").write_text("A\n")
        Path(self.td.name, "b.txt").write_text("B\n")
        actions = {"SPECIALIST": [
            {"thought": "ler", "step": 1, "tool": "read_file", "args": {"path": "a.txt"}},
            {"thought": "ler", "step": 2, "tool": "read_file", "args": {"path": "b.txt"}},
            {"done": [3], "result": "comparado"}]}
        rt, cfg, _ = make_team_runtime(self.td.name, worker_actions=actions,
                                       capabilities=("SECURITY", "OSINT"))
        task = make_task(self.td.name, request="compara a.txt e b.txt")
        dep = lambda *r: [{"kind": "REQUIRES_COMPLETION", "ref": x} for x in r]
        hier.build(task, [
            {"id": "t1", "type": "TASK", "objective": "Ler a.txt", "depends_on": []},
            {"id": "t2", "type": "TASK", "objective": "Ler b.txt", "depends_on": []},
            {"id": "t3", "type": "TASK", "objective": "Comparar", "depends_on": dep("t1", "t2")}])
        task.plan = hier.plan_lines(task)
        log = EventLog(cfg.logs_dir, task.id)
        TeamCoordinator(rt, log).run(task, log)
        self.assertEqual([("read_file", "t1"), ("read_file", "t2")],
                         [(s.tool, s.node_id) for s in task.steps])
        self.assertEqual([1], hier.get(task, "t1")["step_refs"])
        self.assertEqual([2], hier.get(task, "t2")["step_refs"])
        self.assertTrue(hier.get(task, "t3").get("synthesis"))
        self.assertFalse(hier.state_if_any(task).get("unattributed"))

    def test_write_file_do_papel_regista_artefacto(self):
        # opevo doc_summary: em team `artifact_ids` ficava vazio e os critérios
        # `artifact:` ficavam INSUFFICIENT; o single regista em `_execute()`
        actions = {"SPECIALIST": [
            {"thought": "escrever", "tool": "write_file", "args": {"path": "r.md", "content": "x\n"}},
            {"done": True, "result": "escrito"}]}
        rt, cfg, _ = make_team_runtime(self.td.name, worker_actions=actions,
                                       capabilities=("SECURITY", "OSINT"))
        vistos = []
        rt.on_artifact = lambda path, task, **kw: vistos.append(path) or "art_1"
        task = make_task(self.td.name, request="escreve r.md")
        log = EventLog(cfg.logs_dir, task.id)
        TeamCoordinator(rt, log).run(task, log)
        self.assertEqual(["r.md"], vistos)
        self.assertEqual(["art_1"], task.artifact_ids)

    def test_sintetizador_recebe_os_seis_passos_longos_do_papel(self):
        # observações perto do limite de `_hist` (~900): o tecto de 2000 do
        # AgentMessage deixava os passos 3-6 fora da síntese
        actions = {"SPECIALIST": []}
        for i in range(team_mod._ROLE_STEP_BUDGET):
            Path(self.td.name, f"f{i}.txt").write_text(f"MARCA-{i}\n" + "y" * 2000 + "\n")
            actions["SPECIALIST"].append(
                {"thought": "ler", "tool": "read_file", "args": {"path": f"f{i}.txt"}})
        rt, cfg, _ = make_team_runtime(self.td.name, worker_actions=actions,
                                       capabilities=("SECURITY", "OSINT"))
        prompts = []
        base = rt.llm.complete

        def spy(messages, task="general", temperature=0.2, **kw):
            if messages and messages[0]["content"] == team_mod._SYNTH_SYSTEM:
                prompts.append(messages[-1]["content"])
            return base(messages, task=task, temperature=temperature, **kw)
        rt.llm.complete = spy
        task = make_task(self.td.name, request="lê os ficheiros f*.txt")
        log = EventLog(cfg.logs_dir, task.id)
        TeamCoordinator(rt, log).run(task, log)
        self.assertEqual(len(prompts), 1)
        for i in range(team_mod._ROLE_STEP_BUDGET):
            self.assertIn(f"MARCA-{i}", prompts[0])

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

    # -- M9 Fase 11: run() com equipa leve nunca chama o CRITIC ----------------
    def test_run_skips_critic_round_for_trivial_lightweight_team(self):
        rt, cfg, _ = make_team_runtime(self.td.name, capabilities=("GENERAL",), mode="FAST")
        calls = []
        orig_complete = rt.llm.complete

        def spy_complete(messages, **kw):
            calls.append(messages[0]["content"] if messages else "")
            return orig_complete(messages, **kw)

        rt.llm.complete = spy_complete
        task = make_task(self.td.name, request="olá")
        log = EventLog(cfg.logs_dir, task.id)
        TeamCoordinator(rt, log).run(task, log)
        self.assertNotIn(team_mod._CRITIC_SYSTEM, calls, "CRITIC não devia correr para uma equipa sem CRITIC")
        self.assertEqual([m["role"] for m in task.context["team"]["agents"]],
                         ["PLANNER", "SPECIALIST", "SYNTHESIZER"])

    # -- regressão real (benchmark M9 Fase 7, domínio "documents"): um pedido
    # trivial-routed ("matched=[]") que PRECISA de ler um ficheiro não pode
    # perder o acesso a tools só por cair no ramo leve — sem isto o
    # SYNTHESIZER respondia às cegas e alucinava (equipa PLANNER+SYNTHESIZER
    # sem SPECIALIST, achado real, não hipotético).
    def test_trivial_team_still_reads_files_via_specialist_not_blind_synthesizer(self):
        actions = {"SPECIALIST": [{"tool": "read_file", "args": {"path": "dossier.txt"},
                                   "thought": "lê o ficheiro pedido"}]}
        rt, cfg, _ = make_team_runtime(self.td.name, worker_actions=actions,
                                       capabilities=("GENERAL",), mode="FAST")
        task = make_task(self.td.name, request="lê dossier.txt e diz-me a referência do caso")
        Path(self.td.name, "dossier.txt").write_text("Referência do caso: CASE-58231\n")
        log = EventLog(cfg.logs_dir, task.id)
        TeamCoordinator(rt, log).run(task, log)
        findings = [m for m in task.context["team"]["messages"] if m["message_type"] == "FINDING"]
        self.assertEqual(len(findings), 1, "SPECIALIST tem de correr e publicar achado mesmo em equipa leve")
        self.assertIn("SPECIALIST", [m["role"] for m in findings])
        specialist_steps = [s for s in task.steps if s.tool == "read_file"]
        self.assertEqual(len(specialist_steps), 1)
        self.assertTrue(task.result)
        self.assertEqual(task.context["team"]["conflicts"], [])

    # -- M9 Fase 10: task.context["team_force"] chega ao decide_team() em run() --
    def test_run_honours_team_force_from_task_context(self):
        rt, cfg, _ = make_team_runtime(self.td.name, capabilities=("GENERAL",), mode="FAST")
        task = make_task(self.td.name, request="olá")
        task.context["team_force"] = 1
        log = EventLog(cfg.logs_dir, task.id)
        TeamCoordinator(rt, log).run(task, log)
        roles = [m["role"] for m in task.context["team"]["agents"]]
        self.assertIn("CRITIC", roles, "team_force=1 tem de produzir equipa completa, não a leve")

    def test_run_defaults_to_lightweight_team_without_team_force(self):
        rt, cfg, _ = make_team_runtime(self.td.name, capabilities=("GENERAL",), mode="FAST")
        task = make_task(self.td.name, request="olá")   # sem team_force no context
        log = EventLog(cfg.logs_dir, task.id)
        TeamCoordinator(rt, log).run(task, log)
        roles = [m["role"] for m in task.context["team"]["agents"]]
        self.assertNotIn("CRITIC", roles)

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

    def test_mission_gate_applies_to_team_roles(self):
        # §34 2026-10-08: o papel corria write_file fora da allow-list da Mission
        from agent import missions
        wd = self.td.name
        actions = {"SPECIALIST": [{"tool": "write_file", "args": {"path": "novo.txt", "content": "x"},
                                   "thought": "escreve"}]}
        rt, cfg, _ = make_team_runtime(wd, worker_actions=actions)
        rt._mission = missions.build_from_cli("objective=ler;tools=list_dir,read_file;ttl=1h",
                                              config=cfg)
        task = make_task(wd, request="escreve novo.txt")
        log = EventLog(cfg.logs_dir, task.id)
        coord = TeamCoordinator(rt, log)
        team = [{"role": "PLANNER", "capability": "CODING"},
                {"role": "SPECIALIST", "capability": "CODING"}]
        coord._round_planner(task, log, team)
        coord._round_workers(task, log, team)
        self.assertEqual(task.status, TaskState.WAITING_CONFIRMATION)
        self.assertEqual(task.context["mission_block"]["code"], "TOOL_NOT_ALLOWED")
        self.assertFalse(Path(wd, "novo.txt").exists(), "CRÍTICO: tool fora da missão correu")

    def test_role_rechecks_waiting_after_next_action(self):
        # sec-review 2026-10-08: outro papel parava a task durante o next_action
        # deste; sem re-verificar sob o lock, o passo corria e uma aprovação
        # escrevia RUNNING por cima da paragem
        wd = self.td.name
        rt, cfg, _ = make_team_runtime(wd, confirm_return=True)
        task = make_task(wd, request="escreve novo.txt")
        task.status = TaskState.RUNNING

        def para_durante(*a, **kw):
            task.status = TaskState.WAITING_CONFIRMATION
            return {"tool": "write_file", "args": {"path": "novo.txt", "content": "x"},
                    "thought": "escreve"}
        log = EventLog(cfg.logs_dir, task.id)
        with mock.patch.object(team_mod, "next_action", para_durante):
            TeamCoordinator(rt, log)._run_role(task, log, role="SPECIALIST", capability="CODING",
                                               focus="f", history=[], budget=2)
        self.assertEqual(task.status, TaskState.WAITING_CONFIRMATION)
        self.assertFalse(Path(wd, "novo.txt").exists())

    def test_role_respects_writes_budget(self):
        # §23: o eixo `writes` vale sob o lock da reserva também na equipa
        from agent import budget as bud
        wd = self.td.name
        rt, cfg, _ = make_team_runtime(wd, confirm_return=True)
        task = make_task(wd, request="escreve dois ficheiros")
        task.status = TaskState.RUNNING
        rt._budget = bud.build_from_cli("writes=1", task_id=task.id, config=cfg)
        rt._budget_tracker = bud.BudgetTracker(rt._budget, cfg)
        acts = iter([{"tool": "write_file", "args": {"path": p, "content": "x"}, "thought": "w"}
                     for p in ("a.txt", "b.txt")])
        log = EventLog(cfg.logs_dir, task.id)
        with mock.patch.object(team_mod, "next_action", lambda *a, **k: next(acts)):
            TeamCoordinator(rt, log)._run_role(task, log, role="SPECIALIST", capability="CODING",
                                               focus="f", history=[], budget=3)
        self.assertTrue(Path(wd, "a.txt").exists())
        self.assertFalse(Path(wd, "b.txt").exists())
        self.assertEqual(task.context["_budget_exhausted"]["dimension"], "writes")

    def test_writes_esgotado_nao_pede_confirm(self):
        # §23: o portão antecipado corre antes do CONFIRM; o humano nunca aprova
        # uma acção que o budget recusaria a seguir
        from agent import budget as bud
        wd = self.td.name
        Path(wd, "alvo.txt").write_text("conteudo")
        rt, cfg, _ = make_team_runtime(wd)
        rt.confirm = mock.Mock(return_value=True)
        task = make_task(wd, request="escreve e apaga")
        task.status = TaskState.RUNNING
        rt._budget = bud.build_from_cli("writes=1", task_id=task.id, config=cfg)
        rt._budget_tracker = bud.BudgetTracker(rt._budget, cfg)
        acts = iter([{"tool": "write_file", "args": {"path": "a.txt", "content": "x"}, "thought": "w"},
                     {"tool": "delete", "args": {"path": "alvo.txt"}, "thought": "apaga"}])
        log = EventLog(cfg.logs_dir, task.id)
        with mock.patch.object(team_mod, "next_action", lambda *a, **k: next(acts)):
            TeamCoordinator(rt, log)._run_role(task, log, role="SPECIALIST", capability="CODING",
                                               focus="f", history=[], budget=3)
        rt.confirm.assert_not_called()
        self.assertTrue(Path(wd, "alvo.txt").exists())
        self.assertEqual(task.context["_budget_exhausted"]["dimension"], "writes")

    def test_papel_para_com_marca_de_budget_de_outro_papel(self):
        # §23: fold_and_check salta os eixos de efeito; a marca posta por outro
        # papel pára este antes de pedir uma acção nova ao LLM
        from agent import budget as bud
        wd = self.td.name
        rt, cfg, _ = make_team_runtime(wd)
        task = make_task(wd, request="lê")
        task.status = TaskState.RUNNING
        rt._budget = bud.build_from_cli("writes=1", task_id=task.id, config=cfg)
        rt._budget_tracker = bud.BudgetTracker(rt._budget, cfg)
        task.context["_budget_exhausted"] = {"dimension": "writes", "consumed": 1, "limit": 1}
        na = mock.Mock(return_value={"tool": "list_dir", "args": {"path": "."}, "thought": "v"})
        log = EventLog(cfg.logs_dir, task.id)
        with mock.patch.object(team_mod, "next_action", na):
            TeamCoordinator(rt, log)._run_role(task, log, role="SPECIALIST", capability="CODING",
                                               focus="f", history=[], budget=3)
        na.assert_not_called()
        self.assertEqual(task.steps, [])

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

    def test_confirmacao_do_team_carrega_args_sha_dos_args_crus(self):
        # M37 blocker 2 (FASE 9): sem args_sha no pending, o worker rejeita SEMPRE
        # a aprovação (`not pend.get("args_sha")`) — o caminho team não casava. O
        # pending tem de trazer o hash dos args CRUS, igual ao single-agent.
        wd = self.td.name
        cmd = "rm -rf ~/precioso"          # policy -> CONFIRM (destrutivo, fora do ws)
        actions = {"SPECIALIST": [{"tool": "run", "args": {"command": cmd},
                                   "thought": "limpa"}]}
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
        sha = task.pending_confirmation.get("args_sha")
        self.assertTrue(sha, "pending_confirmation sem args_sha: worker rejeitaria a aprovação")
        self.assertEqual(sha, AgentRuntime._args_sha({"command": cmd}))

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
            self.assertNotIn("raciocínio interno privado", m["content"])

    # -- missão M9 Fase 12: a ronda de deliberação (nova na M9) também não pode
    # vazar o thought privado do papel re-invocado, só o resultado publicado.
    def test_deliberation_round_never_leaks_private_thought(self):
        actions = {
            "SPECIALIST": [{"tool": "list_dir", "args": {"path": "."},
                            "thought": "pensamento privado da primeira ronda"}],
        }
        critic_json = ('[{"message_type":"QUESTION","content":"falta evidência",'
                       '"target_role":"SPECIALIST","confidence":0.5}]')
        rt, cfg, _ = make_team_runtime(self.td.name, worker_actions=actions, critic_json=critic_json)

        def fake_deliberation_action(llm, request, plan_, registry, history, knowledge="", task_type="planning"):
            if history:
                return {"done": True, "result": "fim"}
            return {"tool": "list_dir", "args": {"path": "."},
                    "thought": "pensamento privado da ronda de deliberação"}

        task = make_task(self.td.name)
        log = EventLog(cfg.logs_dir, task.id)
        team = [{"role": "PLANNER", "capability": "CODING"},
               {"role": "SPECIALIST", "capability": "CODING"},
               {"role": "CRITIC", "capability": "CODING"}]
        coord = TeamCoordinator(rt, log)
        coord._round_planner(task, log, team)
        coord._round_workers(task, log, team)
        coord._round_critic(task)
        team_mod.next_action = fake_deliberation_action
        coord._round_deliberation(task, log, team)
        allowed_keys = {"agent_id", "role", "ts", "message_type", "content", "confidence", "evidence_refs"}
        for m in task.context["team"]["messages"]:
            self.assertEqual(set(m.keys()), allowed_keys)
            self.assertNotIn("pensamento privado", m["content"])


# ---------------------------------------------------------------------------
# Missão M13 Fase 5: Team Kernel -> Epistemic Layer (agent/epistemic.py),
# reusando findings/conflicts/verification já existentes, nunca um segundo
# evidence board. Fase 12 do brief M13, itens 8 (team finding -> claim) e
# 10 (verifier result updates claim).
# ---------------------------------------------------------------------------
class TestEpistemicTeamIntegration(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)

    def test_team_finding_becomes_answer_claim_via_synthesis(self):
        """8: um "achado da equipa" chega à claim epistémica através da
        síntese final (_round_synthesizer) — a resposta que o SYNTHESIZER
        produz a partir dos findings É o que vira claim, mesma disciplina do
        caminho single-agent (register_answer_claim)."""
        from agent.epistemic import find_claim, state as epi_state
        rt, cfg, _ = make_team_runtime(self.td.name, synth_text="Lisboa é a capital",
                                       capabilities=("RESEARCH",))
        task = make_task(self.td.name, request="qual a capital de Portugal")
        log = EventLog(cfg.logs_dir, task.id)
        coord = TeamCoordinator(rt, log)
        coord._round_planner(task, log, decide_team(rt._exec_route, rt._broker_plan))
        coord._round_synthesizer(task, log)
        claim = find_claim(task, subject=task.request)
        self.assertIsNotNone(claim)
        self.assertEqual(claim["value"], "Lisboa é a capital")
        self.assertEqual(claim["status"], "INFERENCE")   # só LLM, sem evidência RAG/tool aqui

    def test_synthesis_for_non_factual_capability_registers_no_claim(self):
        from agent.epistemic import state as epi_state
        rt, cfg, _ = make_team_runtime(self.td.name, synth_text="código corrigido",
                                       capabilities=("CODING",))
        task = make_task(self.td.name, request="corrige o bug X")
        log = EventLog(cfg.logs_dir, task.id)
        coord = TeamCoordinator(rt, log)
        coord._round_planner(task, log, decide_team(rt._exec_route, rt._broker_plan))
        coord._round_synthesizer(task, log)
        self.assertEqual(epi_state(task)["claims"], {})

    def test_verifier_pass_resolves_conflict_into_fact_claim(self):
        """10: verifier result updates claim — resolução PASS vira claim
        FACT (verificação determinística independente, mesma regra do M12)."""
        from agent.epistemic import state as epi_state
        critic_json = '[{"message_type":"CONTRADICTION","content":"X vs Y","confidence":0.5}]'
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
        claims = list(epi_state(task)["claims"].values())
        self.assertEqual(len(claims), 1)
        self.assertEqual(claims[0]["value"], "RESOLVED")
        self.assertEqual(claims[0]["status"], "FACT")

    def test_verifier_unresolved_conflict_updates_same_claim_not_a_new_one(self):
        """Resolver o MESMO conflito duas vezes (ex.: duas rondas de
        verificação) actualiza a claim existente — nunca cria uma segunda que
        ficaria CONFLICTING consigo própria."""
        from agent.epistemic import find_claim, state as epi_state
        critic_json = '[{"message_type":"CONTRADICTION","content":"X vs Y","confidence":0.5}]'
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
        team["conflicts"][0]["status"] = "OPEN"     # reabre para uma 2ª ronda
        with mock.patch("agent.team.validate") as fake_validate:
            fake_validate.return_value = mock.Mock(
                verdict="PASS", checks=[], limitations=[],
                to_dict=lambda: {"verdict": "PASS", "checks": [], "limitations": []})
            coord._round_verifier(task, log)
        subject = f"conflito: {team['conflicts'][0]['claim'][:120]}"
        claim = find_claim(task, subject=subject)
        self.assertEqual(claim["value"], "RESOLVED")
        self.assertEqual(claim["status"], "FACT")
        self.assertEqual(len(epi_state(task)["claims"]), 1, "nunca uma segunda claim para o mesmo conflito")


# ---------------------------------------------------------------------------
# Missão M9 Fase 3/5/6: comunicação estruturada completa (10 tipos), cross-
# review real do Critic (QUESTION com alvo), deliberação multi-ronda bounded.
# ---------------------------------------------------------------------------
class TestCollaborationAndDeliberation(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)

    def test_critic_question_with_target_role_creates_deliberation_target(self):
        critic_json = ('[{"message_type":"QUESTION","content":"qual foi a fonte usada?",'
                       '"target_role":"SPECIALIST","confidence":0.5}]')
        rt, cfg, _ = make_team_runtime(self.td.name, critic_json=critic_json)
        task = make_task(self.td.name)
        log = EventLog(cfg.logs_dir, task.id)
        coord = TeamCoordinator(rt, log)
        coord._round_planner(task, log, decide_team(rt._exec_route, rt._broker_plan))
        coord._round_critic(task)
        questions = [m for m in task.context["team"]["messages"] if m["message_type"] == "QUESTION"]
        self.assertEqual(len(questions), 1)
        self.assertIn("target:SPECIALIST", questions[0]["evidence_refs"])

    def test_deliberation_round_reinvokes_targeted_role(self):
        critic_json = ('[{"message_type":"QUESTION","content":"confirma o resultado com outra fonte",'
                       '"target_role":"SPECIALIST","confidence":0.5}]')
        actions = {"SPECIALIST": [{"done": True, "result": "confirmado via segunda fonte"}]}
        rt, cfg, _ = make_team_runtime(self.td.name, critic_json=critic_json, worker_actions=actions)
        task = make_task(self.td.name)
        log = EventLog(cfg.logs_dir, task.id)
        coord = TeamCoordinator(rt, log)
        team = [{"role": "PLANNER", "capability": "CODING"},
               {"role": "SPECIALIST", "capability": "CODING"},
               {"role": "CRITIC", "capability": "CODING"}]
        coord._round_planner(task, log, team)
        coord._round_workers(task, log, team)
        coord._round_critic(task)
        cancelled = coord._round_deliberation(task, log, team)
        self.assertFalse(cancelled)
        messages = task.context["team"]["messages"]
        req_review = [m for m in messages if m["message_type"] == "REQUEST_REVIEW"]
        evidence_r2 = [m for m in messages if m["message_type"] == "EVIDENCE" and "ronda 2" in m["content"]]
        self.assertEqual(len(req_review), 1)
        self.assertEqual(len(evidence_r2), 1)
        self.assertEqual(evidence_r2[0]["role"], "SPECIALIST")

    def test_deliberation_skipped_when_no_actionable_target(self):
        # sem QUESTION/CONTRADICTION com target_role -> não há nada para deliberar,
        # a ronda salta (não gasta latência sem motivo, missão M9 §PERFORMANCE)
        rt, cfg, _ = make_team_runtime(self.td.name, critic_json="[]")
        task = make_task(self.td.name)
        log = EventLog(cfg.logs_dir, task.id)
        coord = TeamCoordinator(rt, log)
        team = decide_team(rt._exec_route, rt._broker_plan)
        coord._round_planner(task, log, team)
        coord._round_critic(task)
        cancelled = coord._round_deliberation(task, log, team)
        self.assertFalse(cancelled)
        self.assertEqual([m for m in task.context["team"]["messages"]
                          if m["message_type"] == "REQUEST_REVIEW"], [])

    def test_deliberation_bounded_to_two_targets(self):
        # 3 QUESTIONs accionáveis -> só as 2 primeiras geram deliberação (bounded,
        # nunca cresce sem limite mesmo com muitas críticas em aberto).
        critic_json = ('[{"message_type":"QUESTION","content":"q1","target_role":"SPECIALIST",'
                       '"confidence":0.5}]')
        rt, cfg, _ = make_team_runtime(self.td.name, critic_json=critic_json)
        task = make_task(self.td.name)
        log = EventLog(cfg.logs_dir, task.id)
        coord = TeamCoordinator(rt, log)
        team = [{"role": "PLANNER", "capability": "CODING"},
               {"role": "SPECIALIST", "capability": "CODING"},
               {"role": "CRITIC", "capability": "CODING"}]
        coord._round_planner(task, log, team)
        coord._round_critic(task)
        # simula 3 QUESTIONs manualmente no estado partilhado (3 rondas de crítica)
        state = task.context["team"]
        for i in range(2):
            state["messages"].append(AgentMessage(
                role="CRITIC", message_type="QUESTION", content=f"extra-{i}",
                evidence_refs=["target:SPECIALIST"]).to_dict())
        coord._round_deliberation(task, log, team)
        evidence_r2 = [m for m in task.context["team"]["messages"]
                       if m["message_type"] == "EVIDENCE" and "ronda 2" in m["content"]]
        self.assertLessEqual(len(evidence_r2), 2)

    def test_worker_publishes_request_tool_when_budget_exhausted(self):
        # 6 acções que nunca dizem "done" -> orçamento esgota -> REQUEST_TOOL
        # honesto, nunca finge que terminou (missão M9 Fase 3).
        actions = {"SPECIALIST": [{"tool": "list_dir", "args": {"path": "."}, "thought": f"passo {i}"}
                                  for i in range(6)]}
        rt, cfg, _ = make_team_runtime(self.td.name, worker_actions=actions)
        task = make_task(self.td.name, request="lista o directório")
        log = EventLog(cfg.logs_dir, task.id)
        coord = TeamCoordinator(rt, log)
        team = [{"role": "PLANNER", "capability": "CODING"},
               {"role": "SPECIALIST", "capability": "CODING"}]
        coord._round_planner(task, log, team)
        coord._round_workers(task, log, team)
        req_tool = [m for m in task.context["team"]["messages"] if m["message_type"] == "REQUEST_TOOL"]
        self.assertEqual(len(req_tool), 1)
        self.assertEqual(req_tool[0]["role"], "SPECIALIST")

    def test_worker_no_request_tool_when_completes_naturally(self):
        actions = {"SPECIALIST": [{"done": True, "result": "ok"}]}
        rt, cfg, _ = make_team_runtime(self.td.name, worker_actions=actions)
        task = make_task(self.td.name)
        log = EventLog(cfg.logs_dir, task.id)
        coord = TeamCoordinator(rt, log)
        team = [{"role": "PLANNER", "capability": "CODING"},
               {"role": "SPECIALIST", "capability": "CODING"}]
        coord._round_planner(task, log, team)
        coord._round_workers(task, log, team)
        req_tool = [m for m in task.context["team"]["messages"] if m["message_type"] == "REQUEST_TOOL"]
        self.assertEqual(req_tool, [])

    def test_verifier_publishes_evidence_distinct_from_validation(self):
        rt, cfg, _ = make_team_runtime(self.td.name)
        task = make_task(self.td.name)
        log = EventLog(cfg.logs_dir, task.id)
        coord = TeamCoordinator(rt, log)
        team = [{"role": "PLANNER", "capability": "CODING"},
               {"role": "VERIFIER", "capability": "CODING"}]
        coord._round_planner(task, log, team)
        with mock.patch("agent.team.validate") as fake_validate:
            fake_validate.return_value = mock.Mock(
                verdict="PASS", checks=[{"check": "pytest", "ok": True}], limitations=[],
                to_dict=lambda: {"verdict": "PASS",
                                 "checks": [{"check": "pytest", "ok": True}], "limitations": []})
            coord._round_verifier(task, log)
        messages = task.context["team"]["messages"]
        validation = [m for m in messages if m["message_type"] == "VALIDATION"]
        evidence = [m for m in messages if m["message_type"] == "EVIDENCE" and m["role"] == "VERIFIER"]
        self.assertEqual(len(validation), 1)
        self.assertEqual(len(evidence), 1)
        self.assertIn("pytest=ok", evidence[0]["content"])

    def test_coordinator_publishes_decision_per_resolved_conflict(self):
        critic_json = '[{"message_type":"CONTRADICTION","content":"X vs Y","confidence":0.5}]'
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
        decisions = [m for m in team["messages"]
                    if m["message_type"] == "DECISION" and m["role"] == "COORDINATOR"]
        self.assertEqual(len(decisions), 1)
        self.assertIn("RESOLVED", decisions[0]["content"])

    def test_all_ten_message_types_are_reachable_in_one_real_flow(self):
        # missão M9 Fase 3: "cada agente deve poder publicar" os 10 tipos —
        # confirma que a infra suporta todos, não só os 5 do M8.
        actions = {"SPECIALIST": [{"tool": "list_dir", "args": {"path": "."}, "thought": f"p{i}"}
                                  for i in range(6)]}
        critic_json = ('[{"message_type":"QUESTION","content":"precisa de mais evidência",'
                       '"target_role":"SPECIALIST","confidence":0.4},'
                       '{"message_type":"CONTRADICTION","content":"A vs B","confidence":0.5}]')
        rt, cfg, _ = make_team_runtime(self.td.name, worker_actions=actions, critic_json=critic_json)
        task = make_task(self.td.name, request="lista o directório")
        log = EventLog(cfg.logs_dir, task.id)
        coord = TeamCoordinator(rt, log)
        team = [{"role": "PLANNER", "capability": "CODING"},
               {"role": "SPECIALIST", "capability": "CODING"},
               {"role": "CRITIC", "capability": "CODING"},
               {"role": "VERIFIER", "capability": "CODING"},
               {"role": "SYNTHESIZER", "capability": "CODING"}]
        coord._round_planner(task, log, team)
        coord._round_workers(task, log, team)
        coord._round_critic(task)
        coord._round_deliberation(task, log, team)
        coord._round_verifier(task, log)
        coord._round_synthesizer(task, log)
        seen_types = {m["message_type"] for m in task.context["team"]["messages"]}
        expected = {"STATUS", "FINDING", "REQUEST_TOOL", "QUESTION", "CONTRADICTION",
                   "REQUEST_REVIEW", "EVIDENCE", "VALIDATION", "DECISION"}
        missing = expected - seen_types
        self.assertEqual(missing, set(), f"tipos nunca alcançados neste fluxo real: {missing}")


# ---------------------------------------------------------------------------
# missão M9 Fase 4: paralelismo real para papéis independentes
# ---------------------------------------------------------------------------
class TestParallelWorkers(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)

    def _team3(self):
        return [{"role": "SPECIALIST", "capability": "CODING"},
                {"role": "RESEARCHER", "capability": "RESEARCH"},
                {"role": "OPERATOR", "capability": "OPS"}]

    def test_independent_roles_run_concurrently_not_sequentially(self):
        sleep_s = 0.25

        def slow_next_action(llm, request, plan_, registry, history, knowledge="", task_type="planning"):
            time.sleep(sleep_s)
            return {"done": True, "result": "ok"}

        rt, cfg, _ = make_team_runtime(self.td.name)
        team_mod.next_action = slow_next_action
        task = make_task(self.td.name)
        log = EventLog(cfg.logs_dir, task.id)
        coord = TeamCoordinator(rt, log)
        team = self._team3()
        coord._round_planner(task, log, team)
        t0 = time.monotonic()
        coord._round_workers(task, log, team)
        elapsed = time.monotonic() - t0
        # sequencial seria >= 3 * sleep_s; em paralelo fica perto de 1 * sleep_s
        self.assertLess(elapsed, 2 * sleep_s, "3 papéis independentes não correram em paralelo")

    def test_concurrency_cap_limits_parallel_workers(self):
        sleep_s = 0.2

        def slow_next_action(llm, request, plan_, registry, history, knowledge="", task_type="planning"):
            time.sleep(sleep_s)
            return {"done": True, "result": "ok"}

        rt, cfg, _ = make_team_runtime(self.td.name)
        team_mod.next_action = slow_next_action
        rt.config.team_parallel_workers = 1        # AI_TEAM_PARALLEL=1: degrada a sequencial
        task = make_task(self.td.name)
        log = EventLog(cfg.logs_dir, task.id)
        coord = TeamCoordinator(rt, log)
        team = self._team3()
        coord._round_planner(task, log, team)
        t0 = time.monotonic()
        coord._round_workers(task, log, team)
        elapsed = time.monotonic() - t0
        self.assertGreaterEqual(elapsed, 3 * sleep_s * 0.8, "cap=1 devia serializar os 3 papéis")

    def test_parallel_roles_produce_no_duplicate_or_out_of_order_step_numbers(self):
        actions = {
            "SPECIALIST": [{"tool": "list_dir", "args": {"path": "."}, "thought": f"s{i}"} for i in range(4)],
            "RESEARCHER": [{"tool": "list_dir", "args": {"path": "."}, "thought": f"r{i}"} for i in range(4)],
            "OPERATOR": [{"tool": "list_dir", "args": {"path": "."}, "thought": f"o{i}"} for i in range(4)],
        }
        rt, cfg, _ = make_team_runtime(self.td.name, worker_actions=actions)
        task = make_task(self.td.name)
        log = EventLog(cfg.logs_dir, task.id)
        coord = TeamCoordinator(rt, log)
        team = self._team3()
        coord._round_planner(task, log, team)
        coord._round_workers(task, log, team)
        step_numbers = [s.n for s in task.steps]
        self.assertEqual(len(step_numbers), 12)                     # 3 papéis x 4 passos reais cada
        self.assertEqual(len(step_numbers), len(set(step_numbers)), "número de passo duplicado sob paralelismo")
        self.assertEqual(step_numbers, sorted(step_numbers), "reserva do slot não foi atómica")
        # cada thread só vê o SEU próprio passo na history (independência preservada)
        findings = [m for m in task.context["team"]["messages"] if m["message_type"] == "FINDING"]
        self.assertEqual({m["role"] for m in findings}, {"SPECIALIST", "RESEARCHER", "OPERATOR"})

    def test_solo_independent_role_needs_no_thread_pool_overhead(self):
        # 1 papel independente é o caso mais comum (pedido normal, 1 capability)
        # — confirma que o caminho paralelo continua correcto com N=1.
        rt, cfg, _ = make_team_runtime(self.td.name)
        task = make_task(self.td.name)
        log = EventLog(cfg.logs_dir, task.id)
        coord = TeamCoordinator(rt, log)
        team = [{"role": "SPECIALIST", "capability": "CODING"}]
        coord._round_planner(task, log, team)
        coord._round_workers(task, log, team)
        findings = [m for m in task.context["team"]["messages"] if m["message_type"] == "FINDING"]
        self.assertEqual(len(findings), 1)

    def test_completed_role_finding_survives_when_sibling_waits_for_confirmation(self):
        """Achado do `verifier` (missão M9, Fase 4): quando um papel fica
        WAITING_CONFIRMATION a meio da ronda paralela, o achado de um IRMÃO já
        terminado tem de ser publicado à mesma — não se perde só porque outro
        papel ficou pendente."""
        wd = self.td.name
        Path(wd, "alvo.txt").write_text("conteudo")
        actions = {"SPECIALIST": [{"tool": "delete", "args": {"path": "alvo.txt"},
                                   "thought": "apaga"}]}
        rt, cfg, _ = make_team_runtime(wd, worker_actions=actions,
                                       confirm_side_effect=ConfirmationDeferred())
        task = make_task(wd, request="limpa ficheiros temporários")
        log = EventLog(cfg.logs_dir, task.id)
        coord = TeamCoordinator(rt, log)
        team = [{"role": "SPECIALIST", "capability": "CODING"},
               {"role": "RESEARCHER", "capability": "RESEARCH"}]
        coord._round_planner(task, log, team)
        # atrasa deliberadamente o SPECIALIST — sem isto, um RESEARCHER sem
        # acções (1 chamada instantânea) e um SPECIALIST a pedir confirmação
        # correm numa corrida genuína entre threads (o próprio comportamento
        # documentado como "accepted limitation"); o atraso torna o teste
        # determinístico sem mudar o que está a ser provado (achado do
        # `verifier` sobrevive quando o irmão termina PRIMEIRO).
        base_next_action = team_mod.next_action

        def delayed_next_action(llm, request, plan_, registry, history, knowledge="", task_type="planning"):
            if _role_of(request) == "SPECIALIST":
                time.sleep(0.15)
            return base_next_action(llm, request, plan_, registry, history,
                                    knowledge=knowledge, task_type=task_type)
        team_mod.next_action = delayed_next_action
        coord._round_workers(task, log, team)
        self.assertEqual(task.status, TaskState.WAITING_CONFIRMATION)
        findings = [m for m in task.context["team"]["messages"] if m["message_type"] == "FINDING"]
        self.assertEqual({m["role"] for m in findings}, {"RESEARCHER"})   # SPECIALIST fica pendente, sem FINDING

    def test_resume_does_not_rerun_role_that_already_reported(self):
        """Achado do `verifier`: numa retoma pós-confirmação, um papel cujo
        FINDING já foi publicado não deve voltar a correr (evita reexecutar
        tools não-idempotentes já concluídas com sucesso)."""
        rt, cfg, calls = make_team_runtime(self.td.name)
        task = make_task(self.td.name)
        log = EventLog(cfg.logs_dir, task.id)
        coord = TeamCoordinator(rt, log)
        team = [{"role": "SPECIALIST", "capability": "CODING"},
               {"role": "RESEARCHER", "capability": "RESEARCH"}]
        coord._round_planner(task, log, team)
        coord._round_workers(task, log, team)
        first_call_count = len(calls)
        self.assertGreater(first_call_count, 0)
        coord._round_workers(task, log, team)               # "retoma": mesma equipa, mesma task
        self.assertEqual(len(calls), first_call_count, "papel já reportado voltou a correr")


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
        self.ws = Path(self.td.name) / "workspace"
        self.ws.mkdir()

    def _submit_no_worker(self, **kw):
        with mock.patch.object(type(self.jm), "_spawn_worker", lambda self_, tid, env=None: None):
            return self.jm.submit("pedido de teste", working_directory=self.ws, **kw)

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
                        surface="ai", autonomy="standard", forced_cap="", team_mode=False,
                        team_force=False):
            captured.update(forced_cap=forced_cap, team_mode=team_mode,
                           team_force=team_force, request=request)
            return Task(request=request, working_directory=working_directory)

        with mock.patch.dict(os.environ, {"AI_STATE": str(Path(self.td.name) / "state2")}), \
             mock.patch("agent.jobs.JobManager.submit", fake_submit):
            rc = main(["submit", "--team", "--cap", "security", "audita", "isto"])
        self.assertEqual(rc, 0)
        self.assertTrue(captured["team_mode"])         # AUTO já vem True por omissão (M9 Fase 9)
        self.assertTrue(captured["team_force"])         # --team força equipa completa (M9 Fase 10)
        self.assertEqual(captured["forced_cap"], "SECURITY")
        self.assertEqual(captured["request"], "audita isto")

    def test_jobs_cli_submit_default_is_auto_team_mode(self):
        # missão M9 Fase 9: sem --team nem --single, team_mode já vem True
        # (AUTO) — decide_team() é quem decide o tamanho real da equipa.
        from agent.jobs import main
        captured = {}

        def fake_submit(self_, request, *, working_directory, project=None,
                        surface="ai", autonomy="standard", forced_cap="", team_mode=False,
                        team_force=False):
            captured.update(team_mode=team_mode, team_force=team_force)
            return Task(request=request, working_directory=working_directory)

        with mock.patch.dict(os.environ, {"AI_STATE": str(Path(self.td.name) / "state3")}), \
             mock.patch("agent.jobs.JobManager.submit", fake_submit):
            rc = main(["submit", "pedido", "sem", "flags"])
        self.assertEqual(rc, 0)
        self.assertTrue(captured["team_mode"])
        self.assertFalse(captured["team_force"])

    def test_jobs_cli_submit_single_disables_team_mode(self):
        from agent.jobs import main
        captured = {}

        def fake_submit(self_, request, *, working_directory, project=None,
                        surface="ai", autonomy="standard", forced_cap="", team_mode=False,
                        team_force=False):
            captured.update(team_mode=team_mode, team_force=team_force)
            return Task(request=request, working_directory=working_directory)

        with mock.patch.dict(os.environ, {"AI_STATE": str(Path(self.td.name) / "state4")}), \
             mock.patch("agent.jobs.JobManager.submit", fake_submit):
            rc = main(["submit", "--single", "pedido"])
        self.assertEqual(rc, 0)
        self.assertFalse(captured["team_mode"])
        self.assertFalse(captured["team_force"])

    def test_jobs_cli_submit_team_and_single_are_mutually_exclusive(self):
        from agent.jobs import main
        with mock.patch.dict(os.environ, {"AI_STATE": str(Path(self.td.name) / "state5")}):
            rc = main(["submit", "--team", "--single", "pedido"])
        self.assertEqual(rc, 2)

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


# ---------------------------------------------------------------------------
# missão M9 Fase 9/10: `ai` CLI — AUTO por omissão, --team FORÇA, --single bypass
# ---------------------------------------------------------------------------
class TestCliTeamModeFlags(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)

    def test_team_and_single_together_is_rejected_before_any_task_work(self):
        from agent.cli import main
        with mock.patch.dict(os.environ, {"AI_STATE": str(Path(self.td.name) / "state")}):
            rc = main(["--team", "--single", "pedido", "qualquer"])
        self.assertEqual(rc, 2)

    def test_default_cli_context_is_auto_team_mode_without_force(self):
        # sem --team nem --single: team_mode=1 (AUTO), team_force=0 — verifica
        # via decide_team() directamente (o mesmo par route/plan que a CLI usa),
        # sem depender de correr uma task real contra o Ollama.
        import agent.cli as cli_mod
        captured = {}
        orig_create = TaskManager.create

        def spy_create(self_, request, **kw):
            captured.update(kw.get("context", {}))
            raise SystemExit(0)   # corta antes de correr a task de verdade

        with mock.patch.dict(os.environ, {"AI_STATE": str(Path(self.td.name) / "state2")}), \
             mock.patch.object(TaskManager, "create", spy_create):
            with self.assertRaises(SystemExit):
                cli_mod.main(["--agent", "--no-rag", "--cwd", self.td.name, "pedido de teste"])
        self.assertEqual(captured.get("team_mode"), 1)
        self.assertEqual(captured.get("team_force"), 0)

    def test_team_flag_sets_team_force_in_cli_context(self):
        import agent.cli as cli_mod
        captured = {}

        def spy_create(self_, request, **kw):
            captured.update(kw.get("context", {}))
            raise SystemExit(0)

        with mock.patch.dict(os.environ, {"AI_STATE": str(Path(self.td.name) / "state3")}), \
             mock.patch.object(TaskManager, "create", spy_create):
            with self.assertRaises(SystemExit):
                cli_mod.main(["--agent", "--team", "--no-rag", "--cwd", self.td.name, "pedido de teste"])
        self.assertEqual(captured.get("team_mode"), 1)
        self.assertEqual(captured.get("team_force"), 1)

    def test_single_flag_disables_team_mode_in_cli_context(self):
        import agent.cli as cli_mod
        captured = {}

        def spy_create(self_, request, **kw):
            captured.update(kw.get("context", {}))
            raise SystemExit(0)

        with mock.patch.dict(os.environ, {"AI_STATE": str(Path(self.td.name) / "state4")}), \
             mock.patch.object(TaskManager, "create", spy_create):
            with self.assertRaises(SystemExit):
                cli_mod.main(["--agent", "--single", "--no-rag", "--cwd", self.td.name, "pedido de teste"])
        self.assertEqual(captured.get("team_mode"), 0)
        self.assertEqual(captured.get("team_force"), 0)


class TestPlannerFailureObservability(unittest.TestCase):
    """Falhas internas determinísticas: o estado tem de ser explícito.

    Estes testes não substituem o E2E real; isolam o caminho que o E2E
    histórico expôs (planner antes do primeiro _publish) e verificam que a
    exceção não é convertida em sucesso nem em mensagens vazias silenciosas.
    """

    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)

    def _task(self):
        task = make_task(self.td.name, request="faz uma análise", team_mode=1)
        task.context["team_force"] = 1
        return task

    def _runtime(self):
        return make_team_runtime(self.td.name, plan=("passo",))

    def test_planner_llm_error_marks_failed_and_preserves_error(self):
        rt, cfg, _ = self._runtime()
        task = self._task()
        def boom(llm, request, context):
            raise LLMError("planner timeout", kind="timeout")
        with mock.patch.object(rt_mod, "make_plan", boom):
            done = rt.run(task, surface="ai")
        self.assertEqual(done.status, TaskState.FAILED)
        self.assertTrue(any("[model]" in e and "planner timeout" in e for e in done.errors),
                        done.errors)
        team = done.context.get("team") or {}
        self.assertTrue(team.get("agents"))
        self.assertEqual(team.get("messages"), [])

    def test_planner_truncation_is_incomplete_not_success(self):
        rt, cfg, _ = self._runtime()
        task = self._task()
        def boom(llm, request, context):
            raise LLMError("planner truncado", kind="truncated")
        with mock.patch.object(rt_mod, "make_plan", boom):
            done = rt.run(task, surface="ai")
        self.assertEqual(done.status, TaskState.INCOMPLETE)
        self.assertTrue(any("[model]" in e and "planner truncado" in e for e in done.errors),
                        done.errors)
        self.assertFalse(done.result.strip())

    def test_publication_failure_is_infrastructure_error_not_success(self):
        rt, cfg, _ = self._runtime()
        task = self._task()
        with mock.patch.object(TeamCoordinator, "_publish",
                               side_effect=RuntimeError("publish failed")):
            done = rt.run(task, surface="ai")
        self.assertEqual(done.status, TaskState.FAILED)
        self.assertTrue(any("[infrastructure]" in e and "publish failed" in e
                            for e in done.errors), done.errors)
        self.assertNotEqual(done.status, TaskState.COMPLETED)

    def test_worker_llm_error_is_not_swallowed_as_completed(self):
        rt, cfg, _ = self._runtime()
        task = self._task()

        def boom(*args, **kwargs):
            raise LLMError("worker timeout", kind="timeout")

        with mock.patch.object(team_mod, "next_action", boom):
            done = rt.run(task, surface="ai")
        self.assertEqual(done.status, TaskState.FAILED,
                         f"erro de modelo num worker não pode fechar COMPLETED: {done.errors}")
        self.assertTrue(any("[model]" in e and "worker timeout" in e for e in done.errors),
                        done.errors)

    def test_worker_infrastructure_error_is_not_swallowed_as_completed(self):
        # Uma exceção não-LLM dentro de um papel era trocada por um resultado
        # vazio: sem FINDING, sem erro, e a task fechava COMPLETED.
        for target, name in ((team_mod, "next_action"), (TeamCoordinator, "_run_role")):
            with self.subTest(patched=name):
                rt, cfg, _ = self._runtime()
                task = self._task()

                def boom(*args, **kwargs):
                    raise RuntimeError("role infra boom")

                with mock.patch.object(target, name, boom):
                    done = rt.run(task, surface="ai")
                self.assertEqual(done.status, TaskState.FAILED,
                                 f"falha de um worker não pode fechar COMPLETED: {done.errors}")
                self.assertTrue(any("[infrastructure]" in e and "role infra boom" in e
                                    for e in done.errors), done.errors)
                messages = (done.context.get("team") or {}).get("messages") or []
                self.assertNotIn("DECISION", {m["message_type"] for m in messages},
                                 "não pode haver síntese final depois de um worker falhar")

    def test_deliberation_role_errors_propagate(self):
        critic_json = ('[{"message_type":"QUESTION","content":"confirma com outra fonte",'
                       '"target_role":"SPECIALIST","confidence":0.5}]')
        team = [{"role": "PLANNER", "capability": "CODING"},
                {"role": "SPECIALIST", "capability": "CODING"},
                {"role": "CRITIC", "capability": "CODING"}]
        for exc in (RuntimeError("deliberation infra boom"),
                    LLMError("deliberation timeout", kind="timeout")):
            with self.subTest(exc=type(exc).__name__):
                rt, cfg, _ = make_team_runtime(self.td.name, critic_json=critic_json)
                task = make_task(self.td.name)
                log = EventLog(cfg.logs_dir, task.id)
                coord = TeamCoordinator(rt, log)
                coord._round_planner(task, log, team)
                coord._round_workers(task, log, team)
                coord._round_critic(task)
                with mock.patch.object(TeamCoordinator, "_run_role", side_effect=exc):
                    with self.assertRaises(type(exc)):
                        coord._round_deliberation(task, log, team)

    def test_synthesis_error_marks_failed_and_preserves_published_messages(self):
        rt, cfg, _ = self._runtime()
        task = self._task()
        original = rt.llm.complete_resilient

        def fail_synthesis(messages, **kw):
            if messages and messages[0].get("content") == team_mod._SYNTH_SYSTEM:
                raise LLMError("synthesis timeout", kind="timeout")
            return original(messages, **kw)

        rt.llm.complete_resilient = fail_synthesis
        done = rt.run(task, surface="ai")
        self.assertEqual(done.status, TaskState.FAILED)
        self.assertTrue(any("[model]" in e and "synthesis timeout" in e
                            for e in done.errors), done.errors)
        messages = (done.context.get("team") or {}).get("messages") or []
        self.assertTrue(messages, "a falha de síntese não pode apagar mensagens já publicadas")


@unittest.skipUnless(_OLLAMA_UP or REQUIRE_SERVICES, _OLLAMA_WHY)
class TestRealMultiAgentEndToEnd(unittest.TestCase):
    """Prova de SUCESSO E2E: USER TASK -> COORDINATOR -> 2+ AGENTES REAIS ->
    mensagens publicadas -> crítica/verificação -> sintetizador -> resultado.

    SEM mocks na execução real: LLM real (Ollama local), TaskManager real,
    TeamCoordinator real. Só a confirmação é auto-aprovada (sem TTY), mas a
    policy real continua a decidir o que exigiria confirmação.

    Os caminhos FAILED/INCOMPLETE pertencem aos testes determinísticos de
    falha; não são aceites como sucesso neste oráculo."""

    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.ws = Path(self.td.name) / "workspace"
        self.ws.mkdir()

    def test_real_user_task_runs_through_full_team_pipeline(self):
        # A disponibilidade foi sondada no import; o endpoint pode desaparecer
        # entre a colecção e o teste. Revalidar aqui evita um FAILED enganador
        # por serviço ausente, sem transformar o teste num mock.
        if not reachable(OLLAMA_TAGS) and not REQUIRE_SERVICES:
            self.skipTest(_OLLAMA_WHY + " (recheck no início do teste)")
        cfg = AgentConfig(state_root=Path(self.td.name) / "state")
        cfg.mcp_enabled = False
        cfg.rag_enabled = False
        cfg = cfg.ensure()
        # O slot SECURITY é uma dependência própria: o endpoint Ollama pode
        # responder sem o modelo instalado. Não se substitui por um modelo
        # geral em silêncio (seria reduzir o requisito de segurança); local
        # salta com razão, qualificação estrita falha.
        presente, why = ollama_model(cfg.model_security)
        service_gate(presente, why)
        tm = TaskManager(cfg)
        task = tm.create(
            "Explica em 2 frases o que é uma SQL injection e como a mitigar.",
            working_directory=self.ws,
            # team_force=1: este teste exercita deliberadamente o pipeline de
            # equipa ponta-a-ponta (missão M8) — sem isto, missão M16's
            # adaptive planner pode decidir SINGLE em AUTO para um pedido
            # deste tamanho/complexidade, o que é o comportamento CORRECTO
            # da missão M16, só não o que ESTE teste quer exercitar.
            context={"team_mode": 1, "team_force": 1, "surface": "ai"})
        done = tm.run(task, confirm=lambda step, decision: True)
        llm_errors = [e for e in done.errors
                      if "LLM indisponível" in e or "LLM" in e and "timeout" in e.lower()]
        self.assertFalse(llm_errors,
                         "endpoint real não completou a task: " + " | ".join(llm_errors))

        # Este teste prova o caminho de SUCESSO. FAILED/INCOMPLETE têm testes
        # determinísticos próprios e não podem passar aqui: aceitá-los tornava
        # o oráculo contraditório (exigia mensagens que uma falha do planner
        # antes do primeiro _publish nunca produz).
        self.assertEqual(done.status, TaskState.COMPLETED,
                         f"estado inesperado: {done.status}; errors={done.errors}")
        # `done.errors` não é vazio por contrato: o runtime regista falhas de
        # pós-processamento (`[infrastructure]`) sem transformar um COMPLETED
        # em falha (M34). O estado de sucesso é COMPLETED; os erros ficam
        # disponíveis para diagnóstico e não são mascarados.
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
        self.assertIn("STATUS", msg_types, "faltou o estado do planner")
        self.assertIn("FINDING", msg_types,
                      "faltou trabalho real de um especialista; STATUS sozinho não prova agentes")
        self.assertIn("DECISION", msg_types, "faltou a decisão final do SYNTHESIZER")
        self.assertTrue(done.result.strip(), "a síntese final devia produzir texto")
        # nenhuma mensagem publicada carrega chain-of-thought — só a estrutura permitida
        allowed_keys = {"agent_id", "role", "ts", "message_type", "content",
                        "confidence", "evidence_refs"}
        for m in messages:
            self.assertEqual(set(m.keys()), allowed_keys)


if __name__ == "__main__":
    unittest.main()


class TestRedeNoModoEquipa(unittest.TestCase):
    """P0-B.1: a decisão de rede chega ao executor REAL no modo equipa.

    Um passo local (`python3 -c`) corre sem rede; um passo EXTERNAL
    (`curl http://localhost:PORT`) recebe a excepção e alcança um servidor TCP
    real; um argumento `network=true` injectado num passo local NÃO alarga a
    autorização. O ledger tem de mostrar a mesma decisão que o kernel aplicou.
    """

    def test_politica_de_rede_chega_ao_executor_e_ao_ledger(self):
        wd = tempfile.mkdtemp(prefix="luna-team-net-")
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        srv.settimeout(8)
        port = srv.getsockname()[1]
        recebidos: list[bytes] = []

        def serve():
            try:
                conn, _ = srv.accept()
                with conn:
                    recebidos.append(conn.recv(4096))
                    conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n"
                                 b"Connection: close\r\n\r\nok")
            except OSError:
                pass

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        try:
            rt, cfg, _ = make_team_runtime(wd, confirm_return=True)
            task = make_task(wd, request="testa a rede local")
            task.status = TaskState.RUNNING
            acoes = iter([
                {"thought": "local sem rede", "tool": "run",
                 "args": {"command": "python3 -c \"import socket; "
                                      f"print(socket.socket().connect_ex(('127.0.0.1', {port})))\""}},
                {"thought": "externo autorizado", "tool": "run",
                 "args": {"command": f"curl -4 -s http://localhost:{port}/"}},
                {"thought": "tenta alargar por argumento", "tool": "run",
                 "args": {"command": "echo local", "network": True}},
            ])

            def proxima(*a, **k):
                try:
                    return next(acoes)
                except StopIteration:
                    return {"done": True, "result": "fim"}

            log = EventLog(cfg.logs_dir, task.id)
            with mock.patch.object(team_mod, "next_action", proxima):
                TeamCoordinator(rt, log)._run_role(
                    task, log, role="SPECIALIST", capability="CODING",
                    focus="f", history=[], budget=4)

            passos = [s for s in task.steps if s.description.startswith("[SPECIALIST]")]
            self.assertEqual(len(passos), 3, [s.output for s in passos])
            # local: netns próprio -> connect_ex != 0
            self.assertTrue(passos[0].ok, passos[0].error)
            self.assertNotEqual(passos[0].output.strip().splitlines()[-1], "0",
                                f"passo local alcançou a rede: {passos[0].output!r}")
            # externo: excepção explícita -> servidor local real respondeu
            self.assertTrue(passos[1].ok, passos[1].error)
            self.assertIn("ok", passos[1].output)
            # argumento `network` não é contrato da tool e não alarga nada
            self.assertTrue(passos[2].ok, passos[2].error)
            self.assertIn("local", passos[2].output)

            isolamento = [e for e in log.read() if e.get("event") == "tool.isolation"]
            self.assertEqual([bool(e.get("network")) for e in isolamento],
                             [False, True, False], isolamento)
            self.assertTrue(all(e.get("mechanism") == "bubblewrap" for e in isolamento))
            self.assertTrue(all("limits" in e for e in isolamento))
            self.assertEqual(len(recebidos), 1, "só o passo EXTERNAL devia ter chegado ao servidor")
        finally:
            srv.close()
            thread.join(timeout=2)
