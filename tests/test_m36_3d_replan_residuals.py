"""M36.3d — os três residuais semânticos de M36.3c.

1. resume com `max_replans` esgotado: o orçamento persistido vale, nada muda
   no plano e nada conclui por causa do resume.
2. registos de outcome com semântica explícita de `replans`: legados
   (revisões incluídas) preservados, nunca somados aos novos (só materiais).
3. `hierarchical_replans` sobrevive à substituição de `planning` por um
   replan de estratégia material, sem dupla contagem.

Sem LLM: make_plan/next_action/decide_strategy substituídos."""
import copy
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

from agent import evolution as EV                            # noqa: E402
from agent import hierarchy as H                             # noqa: E402
from agent import execution_controller as execctl            # noqa: E402
from agent import outcome_learning as ol                     # noqa: E402
from agent import runtime as runtime_mod                     # noqa: E402
from agent.adaptive_planner import (PlanningDecision, material_replans,  # noqa: E402
                                    record_plan_version, record_structural_replan)
from agent.config import AgentConfig                         # noqa: E402
from agent.contracts import TaskState                        # noqa: E402
from agent.taskmanager import TaskManager                    # noqa: E402
from tests.test_m36_3c_replan import DIRECT, TEAM, _Base, _planning  # noqa: E402
from tests.test_outcome_learning import (FakeConfig, FakeMemoryStore,  # noqa: E402
                                         make_completed_task)


def _confirm_yes(step, decision):
    return True


# 1: resume com orçamento esgotado
class TestResumeComOrcamentoEsgotado(unittest.TestCase):
    def setUp(self):
        self.td = Path(tempfile.mkdtemp())
        os.environ["AI_STATE"] = str(self.td / "state")
        self.cfg = AgentConfig()
        self.cfg.rag_enabled = False
        self.cfg.max_replans = 3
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

    def test_resume_preserva_orcamento_esgotado_sem_mudanca_nem_conclusao(self):
        t = self.tm.create("cria e depois pausa", working_directory=str(self.wd), project="alpha")
        self._script([{"tool": "write_file", "args": {"path": "saida.txt", "content": "x"}},
                      {"tool": "write_file", "args": {"path": "outro.txt", "content": "y"}}])
        calls = {"n": 0}

        def ctrl(tid):
            calls["n"] += 1
            return "pause" if calls["n"] >= 2 else None
        t = runtime_mod.AgentRuntime(self.cfg, _confirm_yes, control=ctrl).run(t)
        self.assertEqual(t.status, TaskState.PAUSED)

        # orçamento consumido antes da pausa, persistido
        t = self.tm.get(t.id)
        for i in range(self.cfg.max_replans):
            record_structural_replan(t, trigger="repair", reason="antes da pausa", scope="NODE",
                                     node_id=f"n{i}", hierarchy_version=i + 2)
        self.tm.store.save(t)
        self.assertEqual(execctl.budget_exhausted(t, self.cfg), "max_replans")
        pl0 = copy.deepcopy(t.context["planning"])
        plano0 = list(t.plan)

        (self.wd / "saida.txt").unlink()          # estado obsoleto: o resume quer replanear
        falha = {"tool": "read_file", "args": {"path": "nope.txt"}}
        self._script([falha] * 6)
        with mock.patch("agent.adaptive_planner.decide_strategy",
                        side_effect=AssertionError("resume recomputou a estratégia")):
            t2 = self.tm.resume(t.id, _confirm_yes)

        pl = t2.context["planning"]
        # nenhuma mudança de plano
        self.assertEqual(pl["plan_version"], pl0["plan_version"])
        self.assertEqual(pl["strategy"], pl0["strategy"])
        self.assertEqual(pl["history"], pl0["history"])
        self.assertEqual(t2.plan, plano0)
        # nenhum replan material novo
        self.assertEqual(len(material_replans(pl)), self.cfg.max_replans)
        evs = self.tm.events(t.id)
        replans = [e for e in evs if e["event"] == "execution.replan"]
        recusa = [e for e in replans if e.get("trigger") == "resume"]
        self.assertEqual(len(recusa), 1)
        self.assertFalse(recusa[0]["material"])
        self.assertFalse(recusa[0]["replanned"])
        self.assertEqual(recusa[0]["budget_exhausted"], "max_replans")
        self.assertIn("saida.txt", recusa[0]["reason"])      # razão do resume não descartada
        self.assertFalse(any(e["material"] for e in replans))
        # nenhuma conclusão falsa: a estagnação seguinte termina FAILED
        self.assertEqual(t2.status, TaskState.FAILED)
        escalada = [e for e in evs if e["event"] == "execution.escalated"]
        self.assertEqual(escalada[-1]["budget_exhausted"], "max_replans")
        self.assertNotIn("task.completed", [e["event"] for e in evs])
        # o orçamento persistido depois do resume continua esgotado, sem reset
        t3 = self.tm.get(t.id)
        self.assertEqual(len(material_replans(t3.context["planning"])), self.cfg.max_replans)
        self.assertEqual(t3.context["planning"]["plan_version"], pl0["plan_version"])
        self.assertEqual(execctl.budget_exhausted(t3, self.cfg), "max_replans")

    def test_execucao_fresca_de_estado_esgotado_persistido(self):
        """Sem pausa nem `tm.resume`: um `run()` novo sobre uma task cujo
        `planning` persistido já esgotou o orçamento. Mesma política: nada de
        decide_strategy() do zero, nada de mudança material, nada concluído."""
        t = self.tm.create("cria o ficheiro pedido", working_directory=str(self.wd),
                           project="alpha")
        t.context["planning"] = _planning()
        for i in range(self.cfg.max_replans):
            record_structural_replan(t, trigger="repair", reason="execução anterior",
                                     scope="NODE", node_id=f"n{i}", hierarchy_version=i + 2)
        self.tm.store.save(t)
        pl0 = copy.deepcopy(self.tm.get(t.id).context["planning"])
        self.assertEqual(pl0["plan_version"], 1 + self.cfg.max_replans)

        self._script([{"tool": "read_file", "args": {"path": "nope.txt"}}] * 6)
        with mock.patch("agent.adaptive_planner.decide_strategy",
                        side_effect=AssertionError("estratégia recomputada")):
            t2 = runtime_mod.AgentRuntime(self.cfg, _confirm_yes).run(self.tm.get(t.id))

        pl = t2.context["planning"]
        self.assertEqual(pl["plan_version"], pl0["plan_version"])
        self.assertEqual(pl["history"], pl0["history"])
        self.assertEqual(pl["strategy"], pl0["strategy"])
        self.assertEqual(len(material_replans(pl)), self.cfg.max_replans)
        evs = self.tm.events(t.id)
        replans = [e for e in evs if e["event"] == "execution.replan"]
        self.assertTrue(replans)
        self.assertFalse(any(e["material"] or e["replanned"] for e in replans))
        self.assertTrue(all(e["budget_exhausted"] == "max_replans" for e in replans))
        self.assertEqual(t2.status, TaskState.FAILED)
        self.assertNotIn("task.completed", [e["event"] for e in evs])
        t3 = self.tm.get(t.id)
        self.assertEqual(t3.context["planning"]["plan_version"], pl0["plan_version"])
        self.assertEqual(execctl.budget_exhausted(t3, self.cfg), "max_replans")


# 2: semântica explícita de `replans` nos registos de outcome
def _legado(task_id, replans, ok=True):
    """Registo gravado antes de M36.3c: sem `replans_semantics`."""
    return {"task_id": task_id, "trust": "VERIFIED_SUCCESS" if ok else "VERIFIED_FAILURE",
            "replans": replans, "strategy": "DIRECT", "context": {"domain": "GENERAL"}}


class TestSemanticaReplansOutcome(unittest.TestCase):
    def _store_com(self, *metas):
        store = FakeMemoryStore()
        for i, m in enumerate(metas):
            store.add(f"Desfecho {i}.", project_id="proj-a", type="OUTCOME", meta=m)
        return store

    def test_registo_novo_marca_semantica_e_conta_so_materiais(self):
        t = make_completed_task()
        t.context["planning"]["history"] = [
            {"version": 1, "trigger": "self-review", "material": False},
            {"version": 1, "trigger": "stagnation", "material": True},
            {"version": 2, "trigger": "team-deliberation", "material": False},
        ]
        rec = ol.build_outcome_record(t, trust="VERIFIED_SUCCESS")
        self.assertEqual(rec["replans"], 1)
        self.assertEqual(rec["replans_semantics"], ol.REPLANS_SEMANTICS)
        store = FakeMemoryStore()
        ol.record_outcome(t, store)
        meta = store.list("proj-a", type="OUTCOME")[0]["meta"]
        self.assertEqual(meta["replans_semantics"], "material")

    def test_registo_sem_chave_e_legado(self):
        self.assertEqual(ol.replans_semantics(_legado("x", 3)), ol.LEGACY_REPLANS_SEMANTICS)
        self.assertEqual(ol.replans_semantics({}), ol.LEGACY_REPLANS_SEMANTICS)

    def test_so_legados_nao_produzem_media_e_ficam_contados(self):
        store = self._store_com(_legado("a", 4), _legado("b", 6, ok=False))
        prof = ol.aggregate(store, "proj-a", filters={}, config=FakeConfig(),
                            metrics=("replans",))
        self.assertEqual(prof["n"], 2)                      # contam para a taxa
        self.assertEqual(prof["successes"], 1)
        self.assertNotIn("replans", prof["metrics"])
        self.assertEqual(prof["incompatible_metrics"], {"replans": 2})
        # legados preservados, nunca reescritos
        for it in store.list("proj-a", type="OUTCOME"):
            self.assertNotIn("replans_semantics", it["meta"])
            self.assertIn(it["meta"]["replans"], (4, 6))

    def test_mistura_legado_e_actual_so_media_os_actuais(self):
        actual = {**_legado("c", 1), "replans_semantics": ol.REPLANS_SEMANTICS}
        actual2 = {**_legado("d", 0), "replans_semantics": ol.REPLANS_SEMANTICS}
        store = self._store_com(_legado("a", 10), actual, actual2)
        prof = ol.aggregate(store, "proj-a", filters={}, config=FakeConfig(),
                            metrics=("replans", "repair_used"))
        self.assertEqual(prof["n"], 3)
        self.assertEqual(prof["metrics"]["replans"], 0.5)   # (1 + 0) / 2, nunca (10+1+0)/3
        self.assertEqual(prof["incompatible_metrics"], {"replans": 1})

    def test_so_actuais_sem_incompatibilidades(self):
        store = self._store_com({**_legado("c", 2), "replans_semantics": "material"})
        prof = ol.aggregate(store, "proj-a", filters={}, config=FakeConfig(),
                            metrics=("replans",))
        self.assertEqual(prof["metrics"]["replans"], 2.0)
        self.assertEqual(prof["incompatible_metrics"], {})

    def test_acumulador_pos_activacao_legado_preservado_e_separado(self):
        cfg = AgentConfig(state_root=Path(tempfile.mkdtemp()) / "s").ensure()
        store = EV.EvolutionStore(cfg.evolution_path)
        store.put(EV.EvolutionProposal(proposal_id="p", target="SKILL_PROCEDURE",
                                       target_id="sk"))
        store.transition("p", "ACTIVE", reason="activa")
        store.record_observation("p", {"task_id": "t0", "trust": "VERIFIED_SUCCESS"},
                                 eligible=True)
        # acumulador gravado antes do marcador: soma com revisões incluídas
        with store._transaction():
            store.proposals["p"]["post_activation"]["metrics"]["replans"] = {"sum": 9.0, "n": 3}
        # um registo legado nunca soma
        store.record_observation("p", _legado("t1", 7), eligible=True)
        self.assertEqual(store.get("p")["post_activation"]["metrics"]["replans"],
                         {"sum": 9.0, "n": 3})
        # o primeiro registo actual separa o legado e começa a soma nova
        store.record_observation("p", {**_legado("t2", 1), "replans_semantics": "material"},
                                 eligible=True)
        store.record_observation("p", {**_legado("t3", 0), "replans_semantics": "material"},
                                 eligible=True)
        pa = store.get("p")["post_activation"]
        self.assertEqual(pa["metrics"]["replans_legacy"], {"sum": 9.0, "n": 3})
        self.assertEqual(pa["metrics"]["replans"], {"sum": 1.0, "n": 2})
        self.assertEqual(pa["replans_semantics"], "material")


# 3 + regressão: hierarquia observável e sem dupla contagem
class TestHierarquiaObservavel(_Base):
    def setUp(self):
        super().setUp()
        self.hierarquia()

    def eventos_materiais(self):
        return [e for e in self.replans_emitidos() if e["material"]]

    def test_observacao_hierarquica_sobrevive_a_estrategia_material(self):
        r = self.node_replan(failure_class="PLAN", decision=TEAM)   # SUBTREE + estratégia
        self.assertTrue(r["replanned"])
        self.assertEqual(self.pl["strategy"], "TEAM")             # planning substituído
        self.assertEqual([h["level"] for h in self.pl["hierarchical_replans"]], ["SUBTREE"])
        self.assertEqual(self.material(), 1)
        self.assertEqual(self.pl["plan_version"], 2)
        self.assertEqual(execctl.checkpoint_summary(self.task)["replans"], 1)
        self.assertEqual(len(self.eventos_materiais()), 1)

    def test_no_depois_subtree_com_estrategia_acumulam_sem_dupla_contagem(self):
        self.node_replan()                                         # NODE
        self.node_replan(failure_class="PLAN", decision=TEAM)      # SUBTREE + estratégia
        self.assertEqual([h["level"] for h in self.pl["hierarchical_replans"]],
                         ["NODE", "SUBTREE"])
        self.assertEqual(self.material(), 2)
        self.assertEqual(self.pl["plan_version"], 3)
        self.assertEqual(execctl.state(self.task)["replans"], 2)
        self.assertEqual(len(self.eventos_materiais()), 2)

    def test_replan_de_no_seguido_do_caminho_normal_e_um_so_evento(self):
        self.node_replan()                                         # NODE, material
        record_plan_version(self.task, trigger="self-review", reason="FAIL")
        r = self.strategy_replan(DIRECT)                           # caminho normal, sem mudança
        self.assertFalse(r["material"])
        self.assertEqual(self.material(), 1)
        self.assertEqual(self.pl["plan_version"], 2)
        self.assertEqual(len(self.pl["hierarchical_replans"]), 1)
        self.assertEqual(len(self.eventos_materiais()), 1)
        self.assertEqual(execctl.state(self.task)["replans"], 1)
        self.assertEqual(execctl.checkpoint_summary(self.task)["replans"], 1)
        self.assertEqual(ol.build_outcome_record(self.task, trust="VERIFIED_SUCCESS")["replans"], 1)

    def test_replan_de_no_e_exactamente_um(self):
        """Prova do caminho NODE: uma entrada material, um incremento de
        epoch, um evento material, uma observação hierárquica, um espelho."""
        v0 = self.pl["plan_version"]
        hv0 = H.state(self.task)["version"]
        r = self.node_replan()
        self.assertTrue(r["material"])
        self.assertEqual(r["level"], "NODE")
        self.assertEqual(self.material(), 1)
        self.assertEqual(len(self.pl["history"]), 1)
        self.assertEqual(self.pl["history"][0]["scope"], "NODE")
        self.assertEqual(self.pl["plan_version"], v0 + 1)
        self.assertEqual(H.state(self.task)["version"], hv0 + 1)
        self.assertEqual(len(self.pl["hierarchical_replans"]), 1)
        self.assertEqual(len(self.eventos_materiais()), 1)
        hier_evs = [e for e in self.log.read() if e.get("event") == "hierarchy.replanned"]
        self.assertEqual(len(hier_evs), 1)
        self.assertEqual(execctl.state(self.task)["replans"], 1)
        self.assertEqual(execctl.checkpoint_summary(self.task)["replans"], 1)
        self.assertEqual(ol.build_outcome_record(self.task, trust="VERIFIED_SUCCESS")["replans"], 1)

    def test_no_seguido_de_estrategia_material_directa(self):
        self.node_replan()                                         # NODE
        r = self.strategy_replan(TEAM)                             # estratégia, sem failure_class
        self.assertTrue(r["replanned"])
        self.assertEqual(self.pl["strategy"], "TEAM")
        self.assertEqual([h["level"] for h in self.pl["hierarchical_replans"]], ["NODE"])
        self.assertEqual(self.material(), 2)
        self.assertEqual(self.pl["plan_version"], 3)
        self.assertEqual(len(self.eventos_materiais()), 2)
        self.assertEqual(execctl.state(self.task)["replans"], 2)
        self.assertEqual(execctl.checkpoint_summary(self.task)["replans"], 2)

    def test_checkpoint_preserva_observacao_e_contabilidade(self):
        self.node_replan()                                         # NODE
        self.node_replan(failure_class="PLAN", decision=TEAM)      # SUBTREE + estratégia
        self.rt.store.save(self.task)
        t = self.rt.store.load(self.task.id)
        pl = t.context["planning"]
        self.assertEqual(pl, self.pl)
        self.assertEqual([h["level"] for h in pl["hierarchical_replans"]], ["NODE", "SUBTREE"])
        self.assertEqual(len(material_replans(pl)), 2)
        self.assertEqual(pl["plan_version"], 3)
        self.assertEqual(execctl.checkpoint_summary(t), execctl.checkpoint_summary(self.task))

        # depois de recarregado: o próximo NODE conta uma vez, e o seguinte é recusado
        self.task = t
        r = self.node_replan()
        self.assertTrue(r["material"])
        self.assertEqual(self.material(), 3)
        self.assertEqual(self.pl["plan_version"], 4)
        self.assertEqual(len(self.pl["hierarchical_replans"]), 3)
        antes = copy.deepcopy(self.pl)
        hv = H.state(self.task)["version"]
        r = self.node_replan()
        self.assertEqual(r["budget_exhausted"], "max_replans")
        self.assertEqual(self.pl, antes)
        self.assertEqual(H.state(self.task)["version"], hv)
        self.assertEqual(len(self.eventos_materiais()), 3)

    def test_resume_hierarquico_sem_mudanca_e_com_mudanca(self):
        self.node_replan()                                         # NODE
        self.rt.store.save(self.task)
        self.task = self.rt.store.load(self.task.id)
        with mock.patch("agent.adaptive_planner.decide_strategy",
                        return_value=PlanningDecision(**DIRECT)):
            r = self.rt._replan(self.task, self.log, trigger="resume", reason="retoma")
        self.assertFalse(r["material"])
        self.assertEqual(self.pl["plan_version"], 2)
        self.assertEqual(self.material(), 1)
        self.assertEqual(len(self.pl["hierarchical_replans"]), 1)
        with mock.patch("agent.adaptive_planner.decide_strategy",
                        return_value=PlanningDecision(**TEAM)):
            r = self.rt._replan(self.task, self.log, trigger="resume", reason="retoma")
        self.assertTrue(r["material"])
        self.assertEqual(self.pl["plan_version"], 3)
        self.assertEqual(self.material(), 2)
        self.assertEqual([h["level"] for h in self.pl["hierarchical_replans"]], ["NODE"])
        self.assertEqual(len(self.eventos_materiais()), 2)
        t = self.rt.store.load(self.task.id)
        self.assertEqual(t.context["planning"]["hierarchical_replans"],
                         self.pl["hierarchical_replans"])
        self.assertEqual(len(material_replans(t.context["planning"])), 2)


if __name__ == "__main__":
    unittest.main()
