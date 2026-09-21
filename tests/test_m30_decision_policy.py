"""M30 — Auto-optimização controlada de decisões.

O que estes testes protegem:

    APRENDIZAGEM FALSA      desfecho por verificar a melhorar uma policy
    MELHORIA FALSA          promoção por uma métrica enganadora
    GENERALIZAÇÃO FALSA     resultado local a virar regra global
    BYPASS DE AUTORIDADE    learning a decidir o que só PolicyEngine decide
    CEGUEIRA A REGRESSÕES   ganho numa dimensão a pagar-se com correcção
"""
import shutil
import tempfile
import unittest
from pathlib import Path

from agent import decision_policy as DP
from agent.config import AgentConfig
from agent.contracts import RiskLevel, Step, Task


class FakeMemory:
    """Superfície mínima do MemoryStore: só `list()`, que é tudo o que
    `aggregate()` usa."""

    def __init__(self, items=()):
        self.items = list(items)

    def list(self, project_id, *, type=None, limit=1000):
        return self.items


CTX = {"domain": "CODING", "complexity": "MODERATE", "ambiguous": False}


def rec(task_id, *, team=False, ok=True, indep=1, crit=1, lat=10.0, replans=0,
        repair=False, tools=3, pv=0, trust=None, used=True, conflicting=0,
        insufficient=0, methods=("DETERMINISTIC",), context=None, **extra):
    d = {"trust": trust or ("VERIFIED_SUCCESS" if ok else "VERIFIED_FAILURE"),
         "context": dict(context or CTX), "task_id": task_id, "policy_version": pv,
         "team_mode": team, "verification_used": used,
         "verification_criteria": crit,
         "verification_verified": crit if ok else 0,
         "verification_failed": 0 if ok else crit,
         "verification_conflicting": conflicting,
         "verification_insufficient": insufficient,
         "verification_independent": indep, "verification_methods": list(methods),
         "latency_s": lat, "replans": replans, "repair_used": repair,
         "consecutive_failures_peak": 0, "tool_calls": tools}
    d.update(extra)
    return d


def memoria(champion_ok=9, champion_n=20, challenger_ok=19, challenger_n=20,
            *, campo="team_mode", champ=False, chall=True, **kw):
    items = [{"meta": rec(f"c{i}", ok=(i < champion_ok), indep=0,
                          **{campo: champ}, **kw)} for i in range(champion_n)]
    items += [{"meta": rec(f"t{i}", ok=(i < challenger_ok), indep=1,
                           **{campo: chall}, **kw)} for i in range(challenger_n)]
    return FakeMemory(items)


class Base(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.td, ignore_errors=True)
        self.cfg = AgentConfig(state_root=Path(self.td) / "state").ensure()
        self.store = DP.store_for(self.cfg)


# ---------------------------------------------------------------------------
class TestElegibilidade(Base):
    def test_desfecho_por_verificar_nao_e_elegivel(self):
        self.assertFalse(DP.eligible_for_optimization(rec("t1", used=False)))

    def test_trust_unverified_nao_e_elegivel(self):
        self.assertFalse(DP.eligible_for_optimization(rec("t1", trust="UNVERIFIED")))

    def test_conflicting_nao_e_elegivel(self):
        self.assertFalse(DP.eligible_for_optimization(rec("t1", trust="CONFLICTING")))

    def test_verificacao_em_conflito_nao_e_elegivel(self):
        self.assertFalse(DP.eligible_for_optimization(rec("t1", conflicting=1)))

    def test_criterio_por_provar_nao_e_elegivel(self):
        self.assertFalse(DP.eligible_for_optimization(rec("t1", insufficient=1)))

    def test_sem_criterios_nao_e_elegivel(self):
        # COMPLETE sem critérios verificados não é evidência de nada
        self.assertFalse(DP.eligible_for_optimization(rec("t1", crit=0)))

    def test_sem_task_id_nao_e_elegivel(self):
        d = rec("t1")
        d["task_id"] = ""
        self.assertFalse(DP.eligible_for_optimization(d))

    def test_so_metodos_de_modelo_nao_e_elegivel(self):
        self.assertFalse(DP.eligible_for_optimization(
            rec("t1", methods=("SELF_REVIEW", "MODEL_CRITIC"))))

    def test_falha_verificada_e_elegivel(self):
        # saber que falhou é informação tão boa como saber que passou
        self.assertTrue(DP.eligible_for_optimization(rec("t1", ok=False)))

    def test_sucesso_verificado_e_elegivel(self):
        self.assertTrue(DP.eligible_for_optimization(rec("t1", ok=True)))

    def test_verificacao_parcial_nao_e_elegivel(self):
        d = rec("t1")
        d["verification_criteria"] = 3
        d["verification_verified"] = 1
        self.assertFalse(DP.eligible_for_optimization(d))

    def test_independencia_e_preferida_mas_nao_fabricada(self):
        sem = DP.independence_weight(rec("a", indep=0))
        com = DP.independence_weight(rec("b", indep=1))
        self.assertLess(sem, com)
        self.assertEqual(sem, 1.0)      # sem independência não ganha nenhuma


# ---------------------------------------------------------------------------
class TestUtilidade(Base):
    def test_ordem_lexicografica_declarada(self):
        self.assertEqual(DP.UTILITY_ORDER[0], "correctness")
        self.assertEqual(DP.UTILITY_ORDER[1], "verification_integrity")
        self.assertEqual(DP.UTILITY_ORDER[-1], "efficiency")

    def test_velocidade_nunca_compra_correccao(self):
        rapido_errado = {"correctness": 0.4, "verification_integrity": 0.9,
                         "reliability": 0.9, "efficiency": 0.99}
        lento_certo = {"correctness": 0.9, "verification_integrity": 0.9,
                       "reliability": 0.5, "efficiency": 0.05}
        r = DP.compare(rapido_errado, lento_certo)
        self.assertEqual(r["winner"], "CHAMPION")
        self.assertEqual(r["decided_by"], "correctness")

    def test_eficiencia_decide_apenas_com_o_resto_empatado(self):
        a = {"correctness": 0.9, "verification_integrity": 0.9, "reliability": 0.9,
             "efficiency": 0.9}
        b = {"correctness": 0.9, "verification_integrity": 0.9, "reliability": 0.9,
             "efficiency": 0.2}
        r = DP.compare(a, b)
        self.assertEqual(r["winner"], "CHALLENGER")
        self.assertEqual(r["decided_by"], "efficiency")

    def test_diferenca_imaterial_e_empate(self):
        a = {"correctness": 0.90, "verification_integrity": 0.5, "reliability": 0.5,
             "efficiency": 0.5}
        b = {"correctness": 0.85, "verification_integrity": 0.5, "reliability": 0.5,
             "efficiency": 0.5}
        self.assertEqual(DP.compare(a, b)["winner"], "TIE")

    def test_limiares_sao_explicitos_e_limitados(self):
        self.assertEqual(set(DP._MATERIAL), set(DP.UTILITY_ORDER))
        for dim, v in DP._MATERIAL.items():
            self.assertTrue(0.0 < v < 1.0, dim)

    def test_utilidade_de_amostra_vazia_e_zero(self):
        u = DP.utility({"n": 0})
        self.assertTrue(all(u[k] == 0.0 for k in DP.UTILITY_ORDER))

    def test_integridade_de_verificacao_penaliza_conflito(self):
        # M30.1: a integridade parte da COBERTURA (critérios prováveis que a
        # verificação decidiu). Um perfil sem nada decidido vale zero nos dois
        # lados e não distingue policy nenhuma — por isso o perfil aqui é o de
        # uma task realmente verificada.
        limpo = DP.utility({"n": 5, "success_rate": 0.8, "metrics": {
            "verification_criteria": 2.0, "verification_provable": 1.0,
            "verification_verified": 1.0, "verification_independent": 1.0,
            "verification_conflicting": 0.0, "verification_unproven": 0.0}})
        sujo = DP.utility({"n": 5, "success_rate": 0.8, "metrics": {
            "verification_criteria": 2.0, "verification_provable": 1.0,
            "verification_verified": 1.0, "verification_independent": 1.0,
            "verification_conflicting": 1.0, "verification_unproven": 0.0}})
        self.assertGreater(limpo["verification_integrity"], sujo["verification_integrity"])

    def test_regressao_em_correccao_e_detectada(self):
        r = DP.regression_check({"correctness": 0.5, "verification_integrity": 0.9},
                                {"correctness": 0.9, "verification_integrity": 0.9})
        self.assertTrue(r["regression"])
        self.assertEqual(r["damage"][0]["dimension"], "correctness")

    def test_regressao_em_integridade_e_detectada(self):
        r = DP.regression_check({"correctness": 0.9, "verification_integrity": 0.2},
                                {"correctness": 0.9, "verification_integrity": 0.9})
        self.assertTrue(r["regression"])


# ---------------------------------------------------------------------------
class TestSuperficiePermitida(Base):
    def test_dimensao_fora_da_superficie_e_recusada(self):
        for dim in ("tool_authority", "permissions", "risk_level", "policy_engine",
                    "evidence_status"):
            with self.assertRaises(DP.AuthorityError, msg=dim):
                DP.validate_candidate(dim, CTX, "a", "b")

    def test_valor_fora_do_dominio_e_recusado(self):
        with self.assertRaises(DP.AuthorityError):
            DP.validate_candidate("verification_level", CTX, "STANDARD", "NENHUMA")

    def test_challenger_igual_ao_champion_nao_tem_nada_a_testar(self):
        with self.assertRaises(DP.PolicyError):
            DP.validate_candidate("team_mode", CTX, True, True)

    def test_candidato_sem_contexto_e_recusado(self):
        with self.assertRaises(DP.PolicyError):
            DP.validate_candidate("team_mode", {}, False, True)

    def test_propose_recusa_dimensao_fora_da_superficie(self):
        with self.assertRaises(DP.AuthorityError):
            DP.propose(FakeMemory(), "p", dimension="permissions", context=CTX,
                       config=self.cfg)

    def test_dimensoes_sao_de_planeamento_apenas(self):
        from agent.adaptive_planner import PlanningDecision
        campos = set(PlanningDecision().to_dict())
        for dim in DP.DIMENSION:
            self.assertIn(dim, campos, f"{dim} não é um campo de PlanningDecision")


# ---------------------------------------------------------------------------
class TestProposta(Base):
    def test_sem_evidencia_nao_se_propoe_nada(self):
        self.assertIsNone(DP.propose(FakeMemory(), "p", dimension="team_mode",
                                     context=CTX, config=self.cfg))

    def test_challenger_pior_nao_gera_candidata(self):
        ms = memoria(champion_ok=19, challenger_ok=5)
        self.assertIsNone(DP.propose(ms, "p", dimension="team_mode", context=CTX,
                                     config=self.cfg))

    def test_challenger_melhor_gera_candidata(self):
        c = DP.propose(memoria(), "p", dimension="team_mode", context=CTX, config=self.cfg)
        self.assertIsNotNone(c)
        self.assertEqual(c.champion_choice, False)
        self.assertEqual(c.challenger_choice, True)
        self.assertEqual(c.scope, "EXACT")

    def test_candidata_diz_que_evidencia_a_sustenta(self):
        c = DP.propose(memoria(), "p", dimension="team_mode", context=CTX, config=self.cfg)
        self.assertEqual(len(c.supporting_task_ids), 20)
        self.assertEqual(c.context, CTX)

    def test_desfechos_nao_elegiveis_sao_ignorados_na_proposta(self):
        ms = memoria(used=False)
        self.assertIsNone(DP.propose(ms, "p", dimension="team_mode", context=CTX,
                                     config=self.cfg))


# ---------------------------------------------------------------------------
class TestGate(Base):
    def _candidata(self, **kw):
        c = DP.propose(memoria(**kw), "p", dimension="team_mode", context=CTX,
                       config=self.cfg)
        DP.shadow_evaluate(c, memoria(**kw), "p", config=self.cfg)
        return c

    def test_amostra_suficiente_activa(self):
        g = DP.activation_gate(self._candidata(), store=self.store)
        self.assertTrue(g["passed"], g["failed"])

    def test_amostra_insuficiente_rejeita(self):
        g = DP.activation_gate(self._candidata(champion_n=4, challenger_n=4,
                                               champion_ok=1, challenger_ok=4),
                               store=self.store)
        self.assertFalse(g["passed"])
        self.assertIn("amostra_challenger", [f["check"] for f in g["failed"]])

    def test_intervalo_largo_rejeita(self):
        g = DP.activation_gate(self._candidata(champion_n=8, challenger_n=8,
                                               champion_ok=1, challenger_ok=7),
                               store=self.store)
        self.assertFalse(g["passed"])

    def test_poucas_tasks_distintas_rejeitam(self):
        # 20 desfechos, mas todos da MESMA task: não é amostra, é repetição
        items = [{"meta": rec("c%d" % i, team=False, ok=(i < 9), indep=0)} for i in range(20)]
        items += [{"meta": rec("SEMPRE_A_MESMA", team=True, ok=True, indep=1)}
                  for _ in range(20)]
        ms = FakeMemory(items)
        c = DP.propose(ms, "p", dimension="team_mode", context=CTX, config=self.cfg)
        DP.shadow_evaluate(c, ms, "p", config=self.cfg)
        g = DP.activation_gate(c, store=self.store)
        self.assertFalse(g["passed"])
        self.assertIn("tasks_distintas", [f["check"] for f in g["failed"]])

    def test_todos_os_predicados_tem_nome_e_razao(self):
        g = DP.activation_gate(self._candidata(), store=self.store)
        for c in g["checks"]:
            self.assertTrue(c["check"] and c["reason"])
            self.assertIsInstance(c["ok"], bool)

    def test_gate_nao_usa_criterio_qualitativo(self):
        g = DP.activation_gate(self._candidata(), store=self.store)
        nomes = {c["check"] for c in g["checks"]}
        self.assertNotIn("melhor", nomes)
        self.assertIn("efeito_material", nomes)
        self.assertIn("sem_regressao", nomes)

    def test_orcamento_de_exploracao_esgotado_rejeita(self):
        self.store.exploration_spent = DP._EXPLORATION_BUDGET
        g = DP.activation_gate(self._candidata(), store=self.store)
        self.assertFalse(g["passed"])
        self.assertIn("orcamento_exploracao", [f["check"] for f in g["failed"]])


# ---------------------------------------------------------------------------
class TestCicloDeVida(Base):
    def _activar(self):
        ms = memoria()
        c = DP.propose(ms, "p", dimension="team_mode", context=CTX, config=self.cfg)
        return c, DP.consider(c, self.store, ms, "p", config=self.cfg)

    def test_candidata_passa_por_sombra_antes_de_activar(self):
        c, r = self._activar()
        estados = [h["to"] for h in self.store.get(c.policy_id)["history"]]
        self.assertEqual(r["status"], "ACTIVE")
        self.assertIn("ACTIVE", estados)

    def test_activacao_incrementa_versao_e_orcamento(self):
        self._activar()
        self.assertEqual(self.store.version, 1)
        self.assertEqual(self.store.exploration_spent, 1)

    def test_policy_activa_e_consultavel(self):
        self._activar()
        rec_ = DP.active_choice(self.store, "team_mode", CTX)
        self.assertEqual(rec_["choice"], True)
        self.assertEqual(rec_["baseline"], False)

    def test_rollback_desactiva(self):
        c, _ = self._activar()
        DP.rollback(c.policy_id, self.store, reason="teste")
        self.assertIsNone(DP.active_choice(self.store, "team_mode", CTX))

    def test_estado_terminal_nunca_reactiva(self):
        c, _ = self._activar()
        DP.rollback(c.policy_id, self.store, reason="teste")
        with self.assertRaises(DP.PolicyError):
            self.store.transition(c.policy_id, "ACTIVE", reason="tentativa")

    def test_historico_nunca_e_apagado(self):
        c, _ = self._activar()
        DP.rollback(c.policy_id, self.store, reason="teste")
        p = self.store.get(c.policy_id)
        self.assertEqual([(h["from"], h["to"]) for h in p["history"]],
                         [("SHADOW", "ACTIVE"), ("ACTIVE", "ROLLED_BACK")])

    def test_candidata_rejeitada_nao_e_apagada(self):
        ms = memoria(champion_n=4, challenger_n=4, champion_ok=1, challenger_ok=4)
        c = DP.propose(ms, "p", dimension="team_mode", context=CTX, config=self.cfg)
        DP.consider(c, self.store, ms, "p", config=self.cfg)
        self.assertEqual(self.store.get(c.policy_id)["status"], "REJECTED")

    def test_persiste_entre_instancias(self):
        c, _ = self._activar()
        outra = DP.store_for(self.cfg)
        self.assertEqual(outra.get(c.policy_id)["status"], "ACTIVE")
        self.assertEqual(outra.version, 1)


# ---------------------------------------------------------------------------
class TestMonitorizacao(Base):
    def _activar(self):
        ms = memoria()
        c = DP.propose(ms, "p", dimension="team_mode", context=CTX, config=self.cfg)
        DP.consider(c, self.store, ms, "p", config=self.cfg)
        return c

    def test_observa_antes_de_julgar(self):
        c = self._activar()
        for i in range(2):
            DP.observe_outcome(self.store, rec(f"p{i}", team=True, ok=False, pv=99))
        self.assertEqual(self.store.get(c.policy_id)["status"], "ACTIVE")

    def test_regressao_pos_activacao_reverte(self):
        c = self._activar()
        for i in range(DP._MONITOR_WINDOW):
            DP.observe_outcome(self.store, rec(f"p{i}", team=True, ok=False, pv=99))
        self.assertEqual(self.store.get(c.policy_id)["status"], "ROLLED_BACK")

    def test_desempenho_conforme_prometido_mantem(self):
        c = self._activar()
        for i in range(DP._MONITOR_WINDOW):
            DP.observe_outcome(self.store, rec(f"p{i}", team=True, ok=True, pv=99))
        self.assertEqual(self.store.get(c.policy_id)["status"], "ACTIVE")

    def test_desfecho_nao_elegivel_nao_monitoriza(self):
        c = self._activar()
        for i in range(DP._MONITOR_WINDOW * 3):
            DP.observe_outcome(self.store, rec(f"p{i}", team=True, ok=False, pv=99,
                                               used=False))
        self.assertEqual(self.store.get(c.policy_id)["status"], "ACTIVE")
        self.assertEqual((self.store.get(c.policy_id)["post_activation"] or {}).get("n", 0), 0)


# ---------------------------------------------------------------------------
class TestGeneralizacao(Base):
    def _candidata(self, ms=None):
        ms = ms or memoria()
        c = DP.propose(ms, "p", dimension="team_mode", context=CTX, config=self.cfg)
        DP.shadow_evaluate(c, ms, "p", config=self.cfg)
        return c

    def test_um_sucesso_local_nao_vira_regra_global(self):
        c = self._candidata()
        g = DP.generalisation_gate(c, memoria(), "p", target="GLOBAL", config=self.cfg)
        self.assertFalse(g["allowed"])

    def test_salto_de_exact_para_global_e_extrapolacao(self):
        c = self._candidata()
        g = DP.generalisation_gate(c, memoria(), "p", target="GLOBAL", config=self.cfg)
        self.assertIn("extrapolação", g["reason"])

    def test_dominio_exige_varios_contextos(self):
        c = self._candidata()
        g = DP.generalisation_gate(c, memoria(), "p", target="DOMAIN", config=self.cfg)
        self.assertFalse(g["allowed"])       # só há evidência em MODERATE

    def test_dominio_passa_com_contextos_consistentes(self):
        items = []
        for cx in ("LIGHT", "MODERATE", "COMPLEX"):
            ctx = {"domain": "CODING", "complexity": cx, "ambiguous": False}
            items += [{"meta": rec(f"c{cx}{i}", team=False, ok=(i < 9), indep=0,
                                   context=ctx)} for i in range(20)]
            items += [{"meta": rec(f"t{cx}{i}", team=True, ok=(i < 19), indep=1,
                                   context=ctx)} for i in range(20)]
        ms = FakeMemory(items)
        c = self._candidata(ms)
        g = DP.generalisation_gate(c, ms, "p", target="DOMAIN", config=self.cfg)
        self.assertTrue(g["allowed"], g["reason"])

    def test_scope_mais_especifico_vence(self):
        exacta = DP.PolicyCandidate(policy_id="a", dimension="team_mode", context=CTX,
                                    champion_choice=False, challenger_choice=True,
                                    scope="EXACT", status="ACTIVE", version=1)
        larga = DP.PolicyCandidate(policy_id="b", dimension="team_mode",
                                   context={"domain": "CODING"},
                                   champion_choice=True, challenger_choice=False,
                                   scope="DOMAIN", status="ACTIVE", version=2)
        self.store.put(larga)
        self.store.put(exacta)
        self.assertEqual(DP.active_choice(self.store, "team_mode", CTX)["choice"], True)

    def test_descer_de_scope_nao_e_generalizacao(self):
        c = self._candidata()
        c.scope = "DOMAIN"
        g = DP.generalisation_gate(c, memoria(), "p", target="EXACT", config=self.cfg)
        self.assertFalse(g["allowed"])


# ---------------------------------------------------------------------------
class TestExploracao(Base):
    def _task(self, risco):
        t = Task(request="x", working_directory="/tmp")
        t.steps = [Step(n=1, description="p", tool="t", risk=risco)]
        return t

    def test_passo_destrutivo_bloqueia_exploracao(self):
        r = DP.exploration_allowed(self._task(RiskLevel.DESTRUCTIVE))
        self.assertFalse(r["allowed"])
        self.assertIn("DESTRUCTIVE", r["risks"])

    def test_passo_privilegiado_bloqueia(self):
        self.assertFalse(DP.exploration_allowed(self._task(RiskLevel.PRIVILEGED))["allowed"])

    def test_passo_externo_bloqueia(self):
        self.assertFalse(DP.exploration_allowed(self._task(RiskLevel.EXTERNAL))["allowed"])

    def test_leitura_e_escrita_segura_permitem(self):
        for r in (RiskLevel.READ_ONLY, RiskLevel.SAFE_WRITE):
            self.assertTrue(DP.exploration_allowed(self._task(r))["allowed"])

    def test_usa_os_niveis_de_risco_reais(self):
        self.assertTrue(DP._NO_EXPLORATION_RISK <= {m.value for m in RiskLevel})

    def test_consult_marca_a_policy_como_nao_aplicada(self):
        ms = memoria()
        c = DP.propose(ms, "p", dimension="team_mode", context=CTX, config=self.cfg)
        DP.consider(c, self.store, ms, "p", config=self.cfg)
        out = DP.consult(self.store, self._task(RiskLevel.DESTRUCTIVE), context=CTX)
        self.assertFalse(out["team_mode"]["applied"])
        self.assertIn("DESTRUCTIVE", out["team_mode"]["blocked_reason"])


# ---------------------------------------------------------------------------
class TestIntegracaoPlanner(Base):
    def _route(self, intent="CODING"):
        from agent.routing import Route
        return Route(intent=intent)

    def _plan(self):
        from agent.broker import Plan
        return Plan(mode="FAST", model="m", placement="LOCAL", agents=1)

    def _decide(self, task, policy_store=None):
        from agent.adaptive_planner import decide_strategy
        return decide_strategy(task, route=self._route(), broker_plan=self._plan(),
                               config=self.cfg, policy_store=policy_store)

    def test_sem_policy_store_o_comportamento_e_o_de_sempre(self):
        t = Task(request="corrige o bug", working_directory=self.td)
        d1 = self._decide(t)
        t2 = Task(request="corrige o bug", working_directory=self.td)
        d2 = self._decide(t2, policy_store=self.store)   # store vazio
        self.assertEqual(d1.team_mode, d2.team_mode)
        self.assertEqual(d1.verification_level, d2.verification_level)
        self.assertEqual(d2.policy, {})

    def test_policy_activa_influencia_a_decisao(self):
        p = DP.PolicyCandidate(policy_id="vl", dimension="verification_level",
                               context={"domain": "CODING", "complexity": "LIGHT",
                                        "ambiguous": True},
                               champion_choice="STANDARD", challenger_choice="STRICT",
                               status="ACTIVE", version=1,
                               challenger_profile={"n": 20}, reason="evidência")
        self.store.put(p)
        t = Task(request="lê o ficheiro", working_directory=self.td)
        d = self._decide(t, policy_store=self.store)
        self.assertEqual(d.verification_level, "STRICT")
        self.assertIn("verification_level", d.policy)
        self.assertEqual(d.policy["verification_level"]["baseline"], "STANDARD")

    def test_override_explicito_vence_sempre_a_policy(self):
        p = DP.PolicyCandidate(policy_id="tm", dimension="team_mode", context=CTX,
                               champion_choice=False, challenger_choice=True,
                               status="ACTIVE", version=1,
                               challenger_profile={"n": 20}, reason="evidência")
        self.store.put(p)
        t = Task(request="corrige o bug", working_directory=self.td)
        t.context["team_mode"] = 0        # --single explícito
        d = self._decide(t, policy_store=self.store)
        self.assertFalse(d.team_mode)
        self.assertNotIn("team_mode", d.policy)

    def test_policy_nunca_baixa_a_verificacao(self):
        p = DP.PolicyCandidate(policy_id="vl", dimension="verification_level",
                               context={"domain": "SECURITY", "complexity": "COMPLEX",
                                        "ambiguous": False},
                               champion_choice="STRICT", challenger_choice="STANDARD",
                               status="ACTIVE", version=1,
                               challenger_profile={"n": 40}, reason="mais rápido")
        self.store.put(p)
        from agent.adaptive_planner import decide_strategy
        t = Task(request="analisa a vulnerabilidade no serviço de autenticação e "
                          "compara com as versões anteriores do protocolo",
                 working_directory=self.td)
        d = decide_strategy(t, route=self._route("SECURITY"), broker_plan=self._plan(),
                            config=self.cfg, policy_store=self.store)
        self.assertEqual(d.verification_level, "STRICT")

    def test_decisao_registada_no_contexto_da_task(self):
        p = DP.PolicyCandidate(policy_id="vl", dimension="verification_level",
                               context={"domain": "CODING", "complexity": "LIGHT",
                                        "ambiguous": True},
                               champion_choice="STANDARD", challenger_choice="STRICT",
                               status="ACTIVE", version=7,
                               challenger_profile={"n": 20}, reason="evidência")
        self.store.put(p)
        t = Task(request="lê o ficheiro", working_directory=self.td)
        d = self._decide(t, policy_store=self.store)
        self.assertTrue(d.policy)
        self.assertEqual(t.context["decision_policy"]["version"], 7)
        self.assertEqual(t.context["decision_policy"]["applied"]["verification_level"], "vl")


# ---------------------------------------------------------------------------
class TestObservabilidade(Base):
    def test_explain_responde_as_perguntas_da_auditoria(self):
        ms = memoria()
        c = DP.propose(ms, "p", dimension="team_mode", context=CTX, config=self.cfg)
        DP.consider(c, self.store, ms, "p", config=self.cfg)
        e = DP.explain(self.store, c.policy_id)
        self.assertTrue(e["known"])
        self.assertEqual(e["status"], "ACTIVE")
        self.assertEqual(e["dimension"], "team_mode")
        self.assertEqual(e["supporting_outcomes"], 20)
        self.assertTrue(e["gate"])
        self.assertTrue(e["comparison"]["reason"])
        self.assertTrue(e["activated_at"])

    def test_explain_de_policy_desconhecida_e_honesto(self):
        self.assertFalse(DP.explain(self.store, "inexistente")["known"])

    def test_sumario_conta_por_estado(self):
        ms = memoria()
        c = DP.propose(ms, "p", dimension="team_mode", context=CTX, config=self.cfg)
        DP.consider(c, self.store, ms, "p", config=self.cfg)
        s = DP.summary(self.store)
        self.assertEqual(s["by_status"]["ACTIVE"], 1)
        self.assertEqual(s["exploration_budget"], DP._EXPLORATION_BUDGET)

    def test_nunca_persiste_prompts_nem_saida_de_tools(self):
        ms = memoria()
        c = DP.propose(ms, "p", dimension="team_mode", context=CTX, config=self.cfg)
        DP.consider(c, self.store, ms, "p", config=self.cfg)
        bruto = Path(self.cfg.decision_policy_path).read_text()
        for proibido in ("prompt", "chain_of_thought", "tool_output", "stdout"):
            self.assertNotIn(proibido, bruto)


# ---------------------------------------------------------------------------
class TestSemDuplicacao(Base):
    def test_reusa_a_estatistica_de_m20(self):
        import ast
        arvore = ast.parse(Path(DP.__file__).read_text(encoding="utf-8"))
        importados = {a.name for n in ast.walk(arvore) if isinstance(n, ast.ImportFrom)
                      for a in n.names}
        self.assertIn("aggregate", importados)
        self.assertIn("wilson_interval", importados)

    def test_nao_reimplementa_wilson(self):
        fonte = Path(DP.__file__).read_text(encoding="utf-8")
        self.assertNotIn("math.sqrt", fonte)
        self.assertNotIn("def wilson", fonte)

    def test_stdlib_apenas(self):
        import ast
        arvore = ast.parse(Path(DP.__file__).read_text(encoding="utf-8"))
        externos = set()
        for n in ast.walk(arvore):
            if isinstance(n, ast.Import):
                externos |= {a.name.split(".")[0] for a in n.names}
            elif isinstance(n, ast.ImportFrom) and n.level == 0 and n.module:
                externos.add(n.module.split(".")[0])
        self.assertTrue(externos <= {"fcntl", "json", "os", "time", "contextlib",
                                     "dataclasses", "pathlib", "typing", "__future__"},
                        f"dependências inesperadas: {externos}")

    def test_nao_ha_framework_de_ml(self):
        # por import, não por substring: a docstring do módulo diz
        # explicitamente "sem gradientes", e um teste que se satisfaz com a
        # própria documentação não verifica nada
        import ast
        arvore = ast.parse(Path(DP.__file__).read_text(encoding="utf-8"))
        modulos = set()
        for n in ast.walk(arvore):
            if isinstance(n, ast.Import):
                modulos |= {a.name.split(".")[0] for a in n.names}
            elif isinstance(n, ast.ImportFrom) and n.module:
                modulos.add(n.module.split(".")[0])
        for proibido in ("torch", "sklearn", "numpy", "tensorflow", "jax", "scipy"):
            self.assertNotIn(proibido, modulos)

    def test_nao_cria_segunda_memoria_de_desfechos(self):
        # os desfechos continuam no MemoryStore de M20; aqui só ficam decisões
        ms = memoria()
        c = DP.propose(ms, "p", dimension="team_mode", context=CTX, config=self.cfg)
        DP.consider(c, self.store, ms, "p", config=self.cfg)
        bruto = Path(self.cfg.decision_policy_path).read_text()
        self.assertNotIn('"type": "OUTCOME"', bruto)


if __name__ == "__main__":
    unittest.main()
