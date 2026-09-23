"""M36.3c — semântica e contabilidade de replaneamento.

Três conceitos que não se podem confundir:

    plan_version       epoch do plano executável; só avança com mudança material
    material replans   replans que mudaram o plano (estratégia OU hierarquia),
                       a população que `max_replans` consome
    rondas de revisão  self-review / deliberação: histórico, nunca orçamento

Sem LLM: make_plan/decide_strategy substituídos, AI_MEMORY/AI_RAG=0."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

from agent import execution_controller as execctl          # noqa: E402
from agent import hierarchy as H                            # noqa: E402
from agent import runtime as runtime_mod                    # noqa: E402
from agent import verification as V                         # noqa: E402
from agent.adaptive_planner import (PlanningDecision, material_replans,  # noqa: E402
                                    record_plan_version, replan)
from agent.config import AgentConfig                        # noqa: E402
from agent.contracts import Task                            # noqa: E402
from agent.executive import establish_goal                  # noqa: E402
from agent.logging import EventLog                          # noqa: E402
from agent.routing import route                             # noqa: E402


def _confirm_yes(step, decision):
    return True


def _prop(nid, obj, *, type="TASK", parent="", deps=(), crit=()):
    return {"id": nid, "type": type, "objective": obj, "parent": parent,
            "depends_on": list(deps), "success_criteria": list(crit), "entity_ref": ""}


ARVORE = [
    _prop("sg", "recolher e comparar várias fontes", type="SUBGOAL",
          crit=["as fontes foram comparadas"]),
    _prop("a", "obter a fonte primária do fornecedor", parent="sg"),
    _prop("b", "obter a fonte secundária do arquivo", parent="sg"),
    _prop("d", "obter a fonte terciária do registo", parent="sg"),
    _prop("e", "obter a fonte quaternária do histórico", parent="sg"),
    _prop("c", "comparar todas as fontes obtidas", parent="sg",
          deps=[{"kind": "REQUIRES_COMPLETION", "ref": x} for x in ("a", "b", "d", "e")]),
]

DIRECT = dict(strategy="DIRECT", complexity="LIGHT", team_mode=False)
TEAM = dict(strategy="TEAM", complexity="COMPLEX", team_mode=True)


def _planning():
    return {"strategy": "DIRECT", "complexity": "LIGHT", "skill_id": "", "skill_action": "",
            "team_mode": False, "evidence_requirement": "NONE", "plan_version": 1, "history": []}


class _Base(unittest.TestCase):
    def setUp(self):
        self.td = Path(tempfile.mkdtemp())
        os.environ["AI_STATE"] = str(self.td / "state")
        self.cfg = AgentConfig()
        self.cfg.rag_enabled = False
        self.cfg.max_replans = 3
        self.wd = self.td / "proj"; self.wd.mkdir()
        self._orig_plan = runtime_mod.make_plan
        runtime_mod.make_plan = lambda llm, req, ctx: ["plano novo"]
        self.rt = runtime_mod.AgentRuntime(self.cfg, _confirm_yes)
        self.task = Task(request="explica o projecto", working_directory=str(self.wd),
                         project="luna")
        r = route(self.task.request)
        self.rt._exec_route = r
        from agent.broker import decide
        self.rt._broker_plan = decide(r, general="m", security="m", text=self.task.request,
                                      surface="ai")
        establish_goal(self.task, r)
        self.task.context["planning"] = _planning()
        self.task.plan = ["plano antigo"]
        self.log = EventLog(self.cfg.logs_dir, self.task.id)

    def tearDown(self):
        runtime_mod.make_plan = self._orig_plan

    @property
    def pl(self):
        return self.task.context["planning"]

    def material(self):
        return len(material_replans(self.pl))

    def replans_emitidos(self):
        return [e for e in self.log.read() if e.get("event") == "execution.replan"]

    def strategy_replan(self, decision):
        with mock.patch("agent.adaptive_planner.decide_strategy",
                        return_value=PlanningDecision(**decision)):
            return self.rt._replan(self.task, self.log, trigger="stagnation", reason="teste")

    def hierarquia(self):
        H.build(self.task, [dict(p) for p in ARVORE], source="DETERMINISTIC", project_id="luna")

    def node_replan(self, failure_class="PRECONDITION", decision=DIRECT):
        with mock.patch("agent.adaptive_planner.decide_strategy",
                        return_value=PlanningDecision(**decision)):
            return self.rt._replan(self.task, self.log, trigger="repair", reason="falhou",
                                   failure_class=failure_class)


# 1 + adversarial: revisões nunca esgotam o orçamento
class TestRevisaoNaoEReplan(_Base):
    def test_tres_revisoes_nao_esgotam_max_replans(self):
        for _ in range(3):
            record_plan_version(self.task, trigger="self-review", reason="FAIL")
        self.assertIsNone(execctl.budget_exhausted(self.task, self.cfg))
        self.assertEqual(self.material(), 0)
        self.assertEqual(self.pl["plan_version"], 1)
        self.assertEqual(len(self.pl["history"]), 3)          # a história preserva-se

    def test_dez_revisoes_com_max_tres(self):
        for i in range(10):
            record_plan_version(self.task, trigger="self-review" if i % 2 else "team-deliberation",
                                reason="ronda")
        self.assertIsNone(execctl.budget_exhausted(self.task, self.cfg))
        self.assertEqual(execctl.checkpoint_summary(self.task)["replans"], 0)

    def test_replan_depois_de_revisao_sem_mudanca_nao_e_material(self):
        """O rótulo REPLAN da revisão não é uma estratégia: recomputar para a
        mesma estratégia real não pode parecer uma mudança material."""
        record_plan_version(self.task, trigger="self-review", reason="FAIL")
        record_plan_version(self.task, trigger="self-review", reason="FAIL outra vez")
        r = self.strategy_replan(DIRECT)
        self.assertFalse(r["material"])
        self.assertEqual(self.pl["plan_version"], 1)
        self.assertEqual(self.material(), 0)
        self.assertEqual(self.task.plan, ["plano antigo"])


# 2: replan de estratégia
class TestReplanEstrategia(_Base):
    def test_material_incrementa_epoch_e_contagem_uma_vez(self):
        execctl.state(self.task)["consecutive_failures"] = 3
        r = self.strategy_replan(TEAM)
        self.assertTrue(r["replanned"] and r["material"])
        self.assertEqual(self.pl["plan_version"], 2)
        self.assertEqual(self.material(), 1)
        self.assertEqual(execctl.state(self.task)["replans"], 1)
        self.assertEqual(execctl.state(self.task)["consecutive_failures"], 0)
        self.assertEqual(self.task.plan, ["plano novo"])
        ev = self.replans_emitidos()
        self.assertEqual(len(ev), 1)
        self.assertTrue(ev[0]["material"])
        entrada = material_replans(self.pl)[0]
        self.assertEqual(entrada["scope"], "STRATEGY")
        self.assertEqual(entrada["material_key"][0], "DIRECT")

    def test_previous_strategy_e_a_real_depois_de_revisao(self):
        record_plan_version(self.task, trigger="self-review", reason="FAIL")
        self.strategy_replan(TEAM)
        self.assertEqual(self.pl["previous_strategy"], "DIRECT")
        self.assertEqual(material_replans(self.pl)[0]["material_key"][0], "DIRECT")


# 3, 5, 6: replan de nó
class TestReplanNo(_Base):
    def setUp(self):
        super().setUp()
        self.hierarquia()

    def test_no_material_incrementa_epoch_e_contagem_uma_vez(self):
        execctl.state(self.task)["consecutive_failures"] = 3
        hv0 = H.state_if_any(self.task)["version"]
        r = self.node_replan()
        self.assertEqual(r["level"], "NODE")
        self.assertTrue(r["material"])
        self.assertEqual(self.pl["plan_version"], 2)
        self.assertEqual(self.material(), 1)
        self.assertEqual(execctl.state(self.task)["replans"], 1)
        self.assertEqual(execctl.state(self.task)["consecutive_failures"], 0)
        self.assertEqual(H.state_if_any(self.task)["version"], hv0 + 1)   # versão própria mantém-se
        entrada = material_replans(self.pl)[0]
        self.assertEqual(entrada["scope"], "NODE")
        self.assertEqual(entrada["hierarchy_version"], hv0 + 1)
        self.assertTrue(entrada["node_id"])
        self.assertNotIn("material_key", entrada)             # não é uma identidade de estratégia
        ev = self.replans_emitidos()
        self.assertEqual(len(ev), 1)
        self.assertTrue(ev[0]["material"])
        self.assertEqual(ev[0]["scope"], "NODE")

    def test_replans_de_no_repetidos_param_no_limite(self):
        hv0 = H.state_if_any(self.task)["version"]
        resultados = [self.node_replan() for _ in range(6)]
        self.assertEqual(self.material(), 3)
        self.assertEqual(self.pl["plan_version"], 4)
        self.assertEqual(H.state_if_any(self.task)["version"], hv0 + 3)
        self.assertEqual(execctl.budget_exhausted(self.task, self.cfg), "max_replans")
        for r in resultados[3:]:
            self.assertFalse(r["material"])
            self.assertEqual(r["budget_exhausted"], "max_replans")
        self.assertEqual(sum(1 for e in self.replans_emitidos() if e["material"]), 3)

    def test_verificacao_anterior_fica_stale_depois_de_replan_de_no(self):
        V.verify_criterion(self.task, "os testes automatizados passam",
                           [V.evidence_from_check({"check": "pytest", "level": "content",
                                                   "ok": True, "detail": ""})])
        self.assertIsNotNone(V.cached(self.task, "os testes automatizados passam"))
        self.node_replan()
        self.assertIsNone(V.cached(self.task, "os testes automatizados passam"))

    def test_revisao_nao_torna_a_verificacao_stale(self):
        """Uma revisão não muda o plano; a obsolescência depois dela é a
        invalidação explícita de _self_review quando há passos novos."""
        V.verify_criterion(self.task, "os testes automatizados passam",
                           [V.evidence_from_check({"check": "pytest", "level": "content",
                                                   "ok": True, "detail": ""})])
        record_plan_version(self.task, trigger="self-review", reason="FAIL")
        self.assertIsNotNone(V.cached(self.task, "os testes automatizados passam"))


# 4: revisões misturadas com replans materiais
class TestMisto(_Base):
    def test_so_os_materiais_consomem_orcamento(self):
        self.hierarquia()
        record_plan_version(self.task, trigger="self-review", reason="r1")
        self.node_replan()
        record_plan_version(self.task, trigger="team-deliberation", reason="r2")
        self.strategy_replan(DIRECT)                         # recomputação sem mudança
        record_plan_version(self.task, trigger="self-review", reason="r3")
        self.strategy_replan(TEAM)
        self.assertEqual(self.material(), 2)
        self.assertIsNone(execctl.budget_exhausted(self.task, self.cfg))
        self.assertEqual(self.pl["plan_version"], 3)
        self.assertEqual(execctl.checkpoint_summary(self.task)["replans"], 2)
        self.node_replan()
        self.assertEqual(self.material(), 3)
        self.assertEqual(execctl.budget_exhausted(self.task, self.cfg), "max_replans")
        self.assertEqual(self.pl["plan_version"], 4)


# 7: chaves de ciclo
class TestChavesDeCiclo(_Base):
    def test_revisoes_nao_entram_nas_chaves(self):
        for _ in range(3):
            record_plan_version(self.task, trigger="self-review", reason="FAIL")
        self.assertFalse(any("material_key" in h for h in self.pl["history"]))
        # A -> B depois de revisões: nenhum ciclo inventado
        r = self.strategy_replan(TEAM)
        self.assertTrue(r["material"])
        self.assertFalse(r["loop_detected"])

    def test_chaves_so_de_identidades_reais(self):
        record_plan_version(self.task, trigger="self-review", reason="FAIL")
        self.strategy_replan(TEAM)
        record_plan_version(self.task, trigger="self-review", reason="FAIL")
        r = self.strategy_replan(DIRECT)                     # B -> A: ciclo verdadeiro
        self.assertTrue(r["loop_detected"])
        for h in self.pl["history"]:
            if "material_key" in h:
                self.assertTrue(h["material_key"])
                self.assertNotEqual(h["material_key"][0], "REPLAN")

    def test_cada_evento_material_tem_identidade(self):
        self.hierarquia()
        self.node_replan()
        self.strategy_replan(TEAM)
        for h in material_replans(self.pl):
            self.assertTrue(h.get("material_key") or
                            (h.get("scope") and h.get("node_id") and h.get("hierarchy_version")))


# 8: SUBTREE/GOAL — hierarquia + estratégia num só evento
class TestSemDuplaContagem(_Base):
    def setUp(self):
        super().setUp()
        self.hierarquia()

    def test_subtree_com_estrategia_material_conta_uma_vez(self):
        r = self.node_replan(failure_class="PLAN", decision=TEAM)
        self.assertTrue(r["material"])
        self.assertEqual(self.material(), 1)
        self.assertEqual(self.pl["plan_version"], 2)
        entrada = material_replans(self.pl)[0]
        self.assertEqual(entrada["scope"], "SUBTREE")
        self.assertIn("material_key", entrada)
        self.assertEqual(len(self.replans_emitidos()), 1)

    def test_subtree_sem_mudanca_de_estrategia_continua_material(self):
        r = self.node_replan(failure_class="PLAN", decision=DIRECT)
        self.assertTrue(r["material"])
        self.assertFalse(r["replanned"])                     # sem estratégia nova, sem _plan()
        self.assertEqual(self.material(), 1)
        self.assertEqual(self.pl["plan_version"], 2)
        self.assertEqual(len(self.pl["history"]), 1)         # nem entrada não-material ao lado
        self.assertEqual(self.task.plan, ["plano antigo"])
        self.assertEqual(len(self.replans_emitidos()), 1)


# 9: resumo do controlador
class TestResumoControlador(_Base):
    def test_checkpoint_conta_so_materiais(self):
        record_plan_version(self.task, trigger="self-review", reason="FAIL")
        self.strategy_replan(DIRECT)
        self.strategy_replan(TEAM)
        s = execctl.checkpoint_summary(self.task)
        self.assertEqual(s["replans"], 1)
        self.assertEqual(s["plan_version"], 2)
        self.assertEqual(execctl.state(self.task)["replans"], s["replans"])


if __name__ == "__main__":
    unittest.main()
