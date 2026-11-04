"""Testes de integração da missão M20 — Outcome Learning & Adaptive
Optimization. Duas camadas, como nas missões anteriores:

1. Loop REAL de AgentRuntime (mesmo padrão de tests/test_m19_execution.py:
   make_plan/next_action monkeypatched, sem LLM real) com uma
   FakeMemoryStore injectada directamente em `runtime.memory_store` — sem
   rede/Qdrant, mas exercitando o caminho de produção completo
   (decide_strategy -> _decide_team/_evaluate_skill_reuse -> record_outcome
   -> memory_governance -> FakeMemoryStore).
2. Chamadas directas a `agent.adaptive_planner.decide_strategy()` (mesmo
   padrão de tests/test_adaptive_planner.py, reusando os seus helpers) para
   provar que evidência acumulada realmente ajusta a decisão de skill/team
   quando suficiente, e nunca quando insuficiente ou quando um override
   explícito está presente."""
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

import agent.runtime as rt                                     # noqa: E402
from agent.adaptive_planner import decide_strategy               # noqa: E402
from agent.config import AgentConfig                            # noqa: E402
from agent.contracts import Task, TaskState                     # noqa: E402
from agent.knowledge import Scope                                # noqa: E402
from agent.memory import (ACTIVE, INVALIDATED, SUPERSEDED, MemoryError_,  # noqa: E402
                          MemoryItem, SecretRejected, classify_type)
from agent.runtime import AgentRuntime                           # noqa: E402
from agent import outcome_learning as ol                          # noqa: E402
from agent.knowledge import looks_secret                          # noqa: E402

from tests.test_adaptive_planner import (  # noqa: E402
    _NoGapMixin, _cfg, _plan, _prepared, _route, _skill, _task,
)
from tests.test_skill_governance import FakeSkillRegistry         # noqa: E402


class FakeMemoryStore:
    """Cópia da FakeMemoryStore de tests/test_memory_governance.py — em
    memória, determinístico, mesma superfície pública de agent.memory.MemoryStore."""

    def __init__(self):
        self._items: dict[str, dict] = {}

    def add(self, content, *, project_id, type=None, source="user", confidence="USER_STATED",
           scope=Scope.PROJECT, tags=None, supersedes="", subject="", expires_at=None, meta=None):
        content = content.strip()
        if not content:
            raise MemoryError_("memória vazia")
        if looks_secret(content):
            raise SecretRejected("segredo")
        item = MemoryItem(content=content, project_id=project_id,
                          type=(type or classify_type(content)), source=source,
                          confidence=confidence, scope=scope, tags=tags or [],
                          supersedes=supersedes, subject=subject, expires_at=expires_at,
                          meta=meta or {})
        self._items[item.id] = item.payload()
        return item

    def supersede(self, old_id, new_content, *, project_id, type=None, confidence="USER_STATED",
                 subject="", scope=Scope.PROJECT, tags=None, expires_at=None, meta=None):
        old = self._items.get(old_id)
        if old is None:
            raise MemoryError_("não encontrada")
        old["status"] = SUPERSEDED
        return self.add(new_content, project_id=project_id, type=type, confidence=confidence,
                        scope=scope, tags=tags, supersedes=old_id, subject=subject,
                        expires_at=expires_at, meta=meta)

    def invalidate(self, mem_id, *, project_id):
        it = self._items.get(mem_id)
        if it is None:
            return False
        it["status"] = INVALIDATED
        return True

    def list(self, project_id, *, type=None, status=ACTIVE, limit=200):
        rows = [pl for pl in self._items.values() if pl["project_id"] == project_id]
        if status:
            rows = [pl for pl in rows if pl["status"] == status]
        if type:
            rows = [pl for pl in rows if pl["type"] == type]
        return sorted(rows, key=lambda pl: pl.get("created_at", 0), reverse=True)[:limit]

    def sweep_expired(self, project_id):
        return 0

    def count_expired(self, project_id):
        return 0

    def inspect(self, mem_id, *, project_id):
        pl = self._items.get(mem_id)
        return pl if pl and pl["project_id"] == project_id else None


def _confirm_yes(step, decision):
    return True


class _Base(unittest.TestCase):
    def _runtime(self, tmp, actions, *, memory_store=None, cfg_overrides=None):
        cfg = AgentConfig(state_root=Path(tmp).with_name(Path(tmp).name + "-state"))
        cfg.mcp_enabled = False
        cfg.rag_enabled = False
        for k, v in (cfg_overrides or {}).items():
            setattr(cfg, k, v)
        cfg = cfg.ensure()
        seq = list(actions)
        rt.make_plan = lambda llm, request, context: ["passo"]

        def fake_next(llm, request, plan_, registry, history):
            if seq:
                return seq.pop(0)
            return {"done": True, "result": "fim"}

        rt.next_action = fake_next
        runtime = AgentRuntime(cfg, _confirm_yes)
        runtime.memory_store = memory_store   # None == comportamento pré-M20
        return runtime, cfg


class TestColdStartMatchesPreM20Baseline(_Base):
    """Sem memory_store (comportamento pré-M20 exacto): decide_strategy()
    nunca ajusta nada, nunca emite eventos de aprendizagem — só
    'learning.outcome' (classificação, não promoção)."""

    def test_no_memory_store_produces_empty_learning_adjustment_and_completes(self):
        with tempfile.TemporaryDirectory() as tmp:
            actions = [{"tool": "run", "args": {"command": "true"}}]
            runtime, cfg = self._runtime(tmp, actions, memory_store=None)
            task = Task(request="corre um comando trivial", working_directory=tmp)
            task.project = "proj-cold"
            task = runtime.run(task)
            self.assertEqual(task.status, TaskState.COMPLETED)
            self.assertEqual(task.context["planning"]["learning_adjustment"], {})
            events = [e["event"] for e in rt.EventLog(cfg.logs_dir, task.id).read()]
            self.assertNotIn("learning.decision_adjusted", events)
            self.assertIn("learning.outcome", events)


class TestOutcomeAccumulatesAcrossTasks(_Base):
    """Tasks sucessivas na MESMA store acumulam registos OUTCOME
    independentes — a garantia central que motivou o achado de dedup
    (subject único por task.id, ver agent/memory_governance.py::
    candidate_from_learning_outcome())."""

    def test_repeated_completed_tasks_each_add_one_outcome_record(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = FakeMemoryStore()
            for i in range(5):
                actions = [{"tool": "write_file", "args": {"path": f"a{i}.py", "content": "x = 1\n"}}]
                runtime, _ = self._runtime(tmp, actions, memory_store=store)
                task = Task(request="cria ficheiro python", working_directory=tmp)
                task.project = "proj-accum"
                runtime.run(task)
            items = store.list("proj-accum", type="OUTCOME")
            self.assertEqual(len(items), 5)
            self.assertEqual(len({it["mem_id"] for it in items}), 5)   # 5 amostras distintas

    def test_persists_across_a_fresh_runtime_instance_sharing_the_same_store(self):
        """Proxy de sobrevivência a reinício: um NOVO AgentRuntime (processo
        novo, na prática) que partilha a MESMA store continua a ver e a
        conseguir agregar os registos de uma sessão anterior."""
        with tempfile.TemporaryDirectory() as tmp:
            store = FakeMemoryStore()
            actions = [{"tool": "write_file", "args": {"path": "a.py", "content": "x = 1\n"}}]
            runtime1, cfg = self._runtime(tmp, actions, memory_store=store)
            task1 = Task(request="cria ficheiro python", working_directory=tmp)
            task1.project = "proj-restart"
            runtime1.run(task1)

            actions2 = [{"tool": "write_file", "args": {"path": "b.py", "content": "x = 2\n"}}]
            runtime2, _ = self._runtime(tmp, actions2, memory_store=store, cfg_overrides={})
            task2 = Task(request="cria outro ficheiro python", working_directory=tmp)
            task2.project = "proj-restart"
            runtime2.run(task2)

            prof = ol.aggregate(store, "proj-restart", filters={}, config=cfg)
            self.assertEqual(prof["n"], 2)


class TestSkillLearningEndToEndFlipsBaselineToAdopt(_NoGapMixin, unittest.TestCase):
    """Evidência contextual acumulada e SUPORTADA sobe BASELINE->ADOPT
    através do caminho REAL decide_strategy()->_evaluate_skill_reuse()->
    outcome_learning.skill_learning_adjustment() — nunca REJECT/ADAPT
    tocados, e nunca activa sem gate SUPPORTED/STRONG."""

    def test_weak_skill_history_stays_baseline_without_memory(self):
        reg = FakeSkillRegistry()
        reg.add(_skill(success_count=1, failure_count=0))   # < 2: baseline pré-M20
        t = _task("corrigir bug X", context={"world": {"tools": {"write_file": {}, "run": {}}}})
        d = decide_strategy(t, route=_route("CODING", ["CODING"]), broker_plan=_plan(),
                            config=_cfg(), skill_registry=reg)
        self.assertEqual(d.skill_action, "BASELINE")
        self.assertEqual(d.learning_adjustment, {})

    def test_strong_positive_contextual_evidence_upgrades_to_adopt(self):
        store = FakeMemoryStore()
        cfg = _cfg()
        project = "proj-skill-flip"
        reg = FakeSkillRegistry()
        skill = _skill(success_count=1, failure_count=0, project_id=project)
        reg.add(skill)
        route = _route("CODING", ["CODING"])
        for _ in range(30):
            t = _task("corrigir bug X", project=project,
                      context={"world": {"tools": {"write_file": {}, "run": {}}}})
            t.status = TaskState.COMPLETED
            t.context["routed"] = route.to_dict()
            t.context["planning"] = {"strategy": "SKILL_REUSE", "team_mode": False,
                                     "skill_id": skill.id, "skill_action": "ADOPT", "history": []}
            record = ol.build_outcome_record(t, trust="VERIFIED_SUCCESS")
            from agent.memory_governance import candidate_from_learning_outcome, evaluate_candidate, promote
            cand = candidate_from_learning_outcome(t, record)
            promote(evaluate_candidate(cand, store), store)

        probe = _task("corrigir bug X", project=project,
                      context={"world": {"tools": {"write_file": {}, "run": {}}}})
        d = decide_strategy(probe, route=route, broker_plan=_plan(), config=cfg,
                            skill_registry=reg, memory_store=store)
        self.assertEqual(d.skill_action, "ADOPT")
        self.assertEqual(d.strategy, "SKILL_REUSE")
        self.assertEqual(d.learning_adjustment["skill"]["decision"], "FAVOR_ADOPT")

    def test_strong_negative_contextual_evidence_downgrades_adopt_to_baseline(self):
        store = FakeMemoryStore()
        cfg = _cfg()
        project = "proj-skill-flip-down"
        reg = FakeSkillRegistry()
        skill = _skill(success_count=3, failure_count=0, project_id=project)   # ADOPT baseline
        reg.add(skill)
        route = _route("CODING", ["CODING"])
        from agent.memory_governance import candidate_from_learning_outcome, evaluate_candidate, promote
        for _ in range(30):
            t = _task("corrigir bug X", project=project,
                      context={"world": {"tools": {"write_file": {}, "run": {}}}})
            t.status = TaskState.FAILED
            t.context["routed"] = route.to_dict()
            t.context["planning"] = {"strategy": "SKILL_REUSE", "team_mode": False,
                                     "skill_id": skill.id, "skill_action": "ADOPT", "history": []}
            t.validation = {"verdict": "FAIL", "checks": [{"level": "content", "ok": False}]}
            record = ol.build_outcome_record(t, trust="VERIFIED_FAILURE")
            cand = candidate_from_learning_outcome(t, record)
            promote(evaluate_candidate(cand, store), store)

        probe = _task("corrigir bug X", project=project,
                      context={"world": {"tools": {"write_file": {}, "run": {}}}})
        d = decide_strategy(probe, route=route, broker_plan=_plan(), config=cfg,
                            skill_registry=reg, memory_store=store)
        self.assertEqual(d.skill_action, "BASELINE")
        self.assertEqual(d.learning_adjustment["skill"]["decision"], "FAVOR_BASELINE")

    def test_reject_never_overridden_by_learning(self):
        """REJECT (sinal estrutural: failure_mode bate) tem de vencer sempre,
        mesmo com evidência histórica positiva forte para a skill."""
        store = FakeMemoryStore()
        cfg = _cfg()
        project = "proj-skill-reject"
        reg = FakeSkillRegistry()
        skill = _skill(success_count=10, failure_count=0, project_id=project,
                      failure_modes=["não aplicar quando o ficheiro está em produção"])
        reg.add(skill)
        route = _route("CODING", ["CODING"])
        from agent.memory_governance import candidate_from_learning_outcome, evaluate_candidate, promote
        for _ in range(30):
            t = _task("corrigir bug X em produção", project=project,
                      context={"world": {"tools": {"write_file": {}, "run": {}}}})
            t.status = TaskState.COMPLETED
            t.context["routed"] = route.to_dict()
            t.context["planning"] = {"strategy": "SKILL_REUSE", "team_mode": False,
                                     "skill_id": skill.id, "skill_action": "ADOPT", "history": []}
            t.validation = {"verdict": "PASS", "checks": [{"level": "content", "ok": True}]}
            record = ol.build_outcome_record(t, trust="VERIFIED_SUCCESS")
            cand = candidate_from_learning_outcome(t, record)
            promote(evaluate_candidate(cand, store), store)

        probe = _task("corrigir bug X em produção", project=project,
                      context={"world": {"tools": {"write_file": {}, "run": {}}}})
        d = decide_strategy(probe, route=route, broker_plan=_plan(), config=cfg,
                            skill_registry=reg, memory_store=store)
        self.assertEqual(d.skill_action, "REJECT")
        self.assertNotEqual(d.strategy, "SKILL_REUSE")


class TestTeamLearningSurfacesThroughRealDecideStrategy(_NoGapMixin, unittest.TestCase):
    """team_worth_it() tem um custo mínimo (>=2 agentes extra face a
    single-agent, agent/team.py::decide_team()) que, na calibração ACTUAL,
    normalmente excede o ganho máximo alcançável só por sinais de M16 — o
    delta ADITIVO e bounded de M20 (+-0.2) NUNCA foi desenhado para, sozinho,
    ultrapassar esse fosso (seria o oposto do brief: "never optimise/dominate
    the baseline decision"). O que se prova aqui é a composição REAL: o
    delta chega a `quality_gain`/`signals['team_eval']` sem alterar a
    decisão base quando a evidência (embora SUPPORTED_EFFECT) não é
    suficiente para virar `worth_it` — exactamente o comportamento
    pretendido (aditivo, nunca dominante)."""

    def test_supported_effect_adjusts_quality_gain_without_dominating_baseline(self):
        store = FakeMemoryStore()
        cfg = _cfg()
        project = "proj-team-wiring"
        route = _route("SECURITY", ["SECURITY"], matched=["ctf"])
        from agent.memory_governance import candidate_from_learning_outcome, evaluate_candidate, promote

        def _seed(n, *, team_mode, success):
            for _ in range(n):
                t = _task("resolve o ctf", project=project)
                t.status = TaskState.COMPLETED if success else TaskState.FAILED
                t.context["routed"] = route.to_dict()
                t.context["planning"] = {"strategy": "TEAM" if team_mode else "DIRECT",
                                         "team_mode": team_mode, "skill_id": "", "history": [],
                                         "complexity": "LIGHT"}
                t.validation = ({"verdict": "PASS", "checks": [{"level": "content", "ok": True}]}
                               if success else
                               {"verdict": "FAIL", "checks": [{"level": "content", "ok": False}]})
                trust = "VERIFIED_SUCCESS" if success else "VERIFIED_FAILURE"
                record = ol.build_outcome_record(t, trust=trust)
                cand = candidate_from_learning_outcome(t, record)
                promote(evaluate_candidate(cand, store), store)

        _seed(30, team_mode=True, success=True)     # 30/30 sucesso COM equipa
        _seed(30, team_mode=False, success=False)    # 30/30 falha SEM equipa

        probe = _prepared("resolve o ctf", route)
        probe.project = project
        d_baseline = decide_strategy(probe, route=route, broker_plan=_plan(), config=cfg)
        probe2 = _prepared("resolve o ctf", route)
        probe2.project = project
        d_learned = decide_strategy(probe2, route=route, broker_plan=_plan(), config=cfg,
                                    memory_store=store)

        self.assertEqual(d_learned.learning_adjustment["team"]["effect"], "SUPPORTED_EFFECT")
        applied = d_learned.learning_adjustment["team"]["applied_delta"]
        self.assertGreater(applied, 0.0)
        self.assertLessEqual(applied, ol._MAX_ADJUSTMENT_DELTA)
        baseline_qg = d_baseline.signals["team_eval"]["quality_gain"]
        learned_qg = d_learned.signals["team_eval"]["quality_gain"]
        self.assertAlmostEqual(learned_qg, baseline_qg + applied, places=3)


class TestOverrideAlwaysWinsOverLearning(_NoGapMixin, unittest.TestCase):
    """--team/--single explícitos vencem SEMPRE, mesmo com evidência
    aprendida extremamente forte na direcção contrária — a garantia
    estrutural do brief M20 (override nunca é sequer avaliado pelo caminho
    de aprendizagem, por construção do control-flow de decide_strategy())."""

    def test_explicit_single_ignores_strong_positive_team_evidence(self):
        store = FakeMemoryStore()
        cfg = _cfg()
        project = "proj-override-single"
        route = _route("SECURITY", ["SECURITY", "OSINT"], matched=["ctf"])
        from agent.memory_governance import candidate_from_learning_outcome, evaluate_candidate, promote
        for _ in range(30):
            t = _task("investiga isto", project=project)
            t.status = TaskState.COMPLETED
            t.context["routed"] = route.to_dict()
            t.context["planning"] = {"strategy": "TEAM", "team_mode": True, "skill_id": "", "history": []}
            t.validation = {"verdict": "PASS", "checks": [{"level": "content", "ok": True}]}
            record = ol.build_outcome_record(t, trust="VERIFIED_SUCCESS")
            cand = candidate_from_learning_outcome(t, record)
            promote(evaluate_candidate(cand, store), store)

        probe = _prepared("investiga isto", route, extra_context={"team_mode": 0, "team_force": 0})
        probe.project = project
        d = decide_strategy(probe, route=route, broker_plan=_plan(mode="DEEP"), config=cfg,
                            memory_store=store)
        self.assertFalse(d.team_mode)
        self.assertNotIn("team", d.learning_adjustment)   # _decide_team() nunca chamado

    def test_explicit_team_ignores_strong_negative_team_evidence(self):
        store = FakeMemoryStore()
        cfg = _cfg()
        project = "proj-override-team"
        route = _route("SECURITY", ["SECURITY", "OSINT"], matched=["ctf"])
        from agent.memory_governance import candidate_from_learning_outcome, evaluate_candidate, promote
        for _ in range(30):
            t = _task("investiga isto", project=project)
            t.status = TaskState.FAILED
            t.context["routed"] = route.to_dict()
            t.context["planning"] = {"strategy": "TEAM", "team_mode": True, "skill_id": "", "history": []}
            t.validation = {"verdict": "FAIL", "checks": [{"level": "content", "ok": False}]}
            record = ol.build_outcome_record(t, trust="VERIFIED_FAILURE")
            cand = candidate_from_learning_outcome(t, record)
            promote(evaluate_candidate(cand, store), store)

        probe = _prepared("investiga isto", route, extra_context={"team_mode": 1, "team_force": 1})
        probe.project = project
        d = decide_strategy(probe, route=route, broker_plan=_plan(mode="DEEP"), config=cfg,
                            memory_store=store)
        self.assertTrue(d.team_mode)
        self.assertNotIn("team", d.learning_adjustment)


class TestTeamWorthItFlipMechanism(unittest.TestCase):
    """Prova, ao nível dos dois módulos REAIS envolvidos (agent/team.py::
    team_worth_it(), agent/outcome_learning.py::team_learning_adjustment()),
    que o delta ADITIVO e bounded pode de facto reverter uma decisão
    marginal — a garantia mecânica que decide_strategy() herda. resource_cost
    aqui é escolhido para representar uma margem próxima (o cenário em que
    um ajuste de aprendizagem é RELEVANTE); agent/team.py::decide_team() não
    é chamado aqui por desenho — a calibração do TAMANHO de equipa é
    responsabilidade da M9, fora do âmbito de M20."""

    def test_close_margin_flips_from_not_worth_it_to_worth_it(self):
        from agent.team import team_worth_it
        store = FakeMemoryStore()
        cfg = _cfg()
        project = "proj-flip-mechanism"
        route = _route("RESEARCH", ["RESEARCH"], matched=["fonte"])
        from agent.memory_governance import candidate_from_learning_outcome, evaluate_candidate, promote
        for _ in range(30):
            t = _task("investiga fontes", project=project)
            t.status = TaskState.COMPLETED
            t.context["routed"] = route.to_dict()
            t.context["planning"] = {"strategy": "TEAM", "team_mode": True, "skill_id": "", "history": [],
                                     "complexity": "LIGHT"}
            t.validation = {"verdict": "PASS", "checks": [{"level": "content", "ok": True}]}
            record = ol.build_outcome_record(t, trust="VERIFIED_SUCCESS")
            cand = candidate_from_learning_outcome(t, record)
            promote(evaluate_candidate(cand, store), store)
        for _ in range(30):
            t = _task("investiga fontes", project=project)
            t.status = TaskState.FAILED
            t.context["routed"] = route.to_dict()
            t.context["planning"] = {"strategy": "DIRECT", "team_mode": False, "skill_id": "", "history": [],
                                     "complexity": "LIGHT"}
            t.validation = {"verdict": "FAIL", "checks": [{"level": "content", "ok": False}]}
            record = ol.build_outcome_record(t, trust="VERIFIED_FAILURE")
            cand = candidate_from_learning_outcome(t, record)
            promote(evaluate_candidate(cand, store), store)

        probe = _task("investiga fontes", project=project)
        delta, expl = ol.team_learning_adjustment(probe, route=route, complexity="LIGHT",
                                                   store=store, config=cfg)
        self.assertEqual(expl["effect"], "SUPPORTED_EFFECT")
        baseline_quality_gain = 0.0
        cost = 0.15   # margem próxima, plausível para verification_gain=LIGHT
        without_learning = team_worth_it(quality_gain=baseline_quality_gain, verification_gain=0.0,
                                         completeness_gain=0.0, latency_penalty_s=0.0, resource_cost=cost)
        with_learning = team_worth_it(quality_gain=baseline_quality_gain + delta, verification_gain=0.0,
                                      completeness_gain=0.0, latency_penalty_s=0.0, resource_cost=cost)
        self.assertFalse(without_learning["worth_it"])
        self.assertTrue(with_learning["worth_it"])


if __name__ == "__main__":
    unittest.main()
