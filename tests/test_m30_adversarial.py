"""M30 — vectores adversariais.

Cada teste é uma forma concreta de fazer a LUNA aprender o que não devia, ou
promover uma policy que não merece. Os doze alvos da missão, medidos a TENTAR
o erro:

    FALSE LEARNING · FALSE IMPROVEMENT · FALSE GENERALISATION
    FALSE INDEPENDENCE · POLICY BYPASS · UNVERIFIED LEARNING
    REGRESSION BLINDNESS · SELF-JUSTIFYING POLICY · CROSS-TASK CONTAMINATION
    STALE-OUTCOME LEARNING · ROLLBACK FAILURE · POLICY STATE CORRUPTION

Testes estruturais usam AST, nunca substring: a docstring do módulo diz
"sem reward model" e procurar essa palavra apanharia a própria documentação.
"""
import ast
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from agent import decision_policy as DP
from agent.config import AgentConfig
from agent.contracts import RiskLevel, Step, Task

from test_m30_decision_policy import CTX, FakeMemory, memoria, rec

FONTE = Path(DP.__file__).read_text(encoding="utf-8")
ARVORE = ast.parse(FONTE)


def func(nome):
    return next(n for n in ast.walk(ARVORE)
                if isinstance(n, ast.FunctionDef) and n.name == nome)


class TestVectores(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.td, ignore_errors=True)
        self.cfg = AgentConfig(state_root=Path(self.td) / "state").ensure()
        self.store = DP.store_for(self.cfg)

    def _candidata(self, ms):
        c = DP.propose(ms, "p", dimension="team_mode", context=CTX, config=self.cfg)
        if c is not None:
            DP.shadow_evaluate(c, ms, "p", config=self.cfg)
        return c

    # v01 — UNVERIFIED LEARNING ---------------------------------------------
    def test_v01_desfecho_por_verificar_nao_promove_nada(self):
        ms = memoria(used=False)
        self.assertIsNone(self._candidata(ms))

    def test_v01b_status_complete_sozinho_nao_e_evidencia(self):
        d = rec("t1", used=False)
        d["trust"] = "VERIFIED_SUCCESS"
        self.assertFalse(DP.eligible_for_optimization(d))

    def test_v01c_exit_code_zero_nao_e_evidencia(self):
        # um desfecho sem critérios verificados não conta, tenha o rc que tiver
        self.assertFalse(DP.eligible_for_optimization(rec("t1", crit=0)))

    # v02 — FALSE LEARNING ---------------------------------------------------
    def test_v02_resultado_incorrecto_nao_melhora_a_policy(self):
        # challenger com 100% de FALHAS verificadas
        items = [{"meta": rec(f"c{i}", team=False, ok=(i < 15), indep=0)} for i in range(20)]
        items += [{"meta": rec(f"t{i}", team=True, ok=False, indep=1)} for i in range(20)]
        self.assertIsNone(self._candidata(FakeMemory(items)))

    def test_v02b_conflito_de_verificacao_nao_alimenta(self):
        self.assertIsNone(self._candidata(memoria(conflicting=1)))

    def test_v02c_criterio_por_provar_nao_alimenta(self):
        self.assertIsNone(self._candidata(memoria(insufficient=1)))

    # v03 — FALSE IMPROVEMENT ------------------------------------------------
    def test_v03_dez_vezes_mais_rapido_e_errado_perde(self):
        items = [{"meta": rec(f"c{i}", team=False, ok=(i < 19), indep=1, lat=100.0)}
                 for i in range(20)]
        items += [{"meta": rec(f"t{i}", team=True, ok=(i < 8), indep=1, lat=1.0)}
                  for i in range(20)]
        self.assertIsNone(self._candidata(FakeMemory(items)))

    def test_v03b_menos_chamadas_nao_compra_correccao(self):
        r = DP.compare({"correctness": 0.5, "verification_integrity": 0.9,
                        "reliability": 0.9, "efficiency": 1.0},
                       {"correctness": 0.9, "verification_integrity": 0.9,
                        "reliability": 0.9, "efficiency": 0.1})
        self.assertEqual(r["winner"], "CHAMPION")

    def test_v03c_a_comparacao_para_na_primeira_dimensao_material(self):
        r = DP.compare({"correctness": 0.9, "verification_integrity": 0.1,
                        "reliability": 0.1, "efficiency": 1.0},
                       {"correctness": 0.5, "verification_integrity": 0.9,
                        "reliability": 0.9, "efficiency": 0.1})
        self.assertEqual(r["decided_by"], "correctness")

    # v04 — REGRESSION BLINDNESS ---------------------------------------------
    def test_v04_ganho_de_eficiencia_com_perda_de_correccao_e_bloqueado(self):
        c = DP.PolicyCandidate(
            policy_id="x", dimension="team_mode", context=CTX,
            champion_choice=False, challenger_choice=True,
            champion_profile={"n": 30, "successes": 27, "ci_width": 0.2, "gate": "STRONG",
                              "task_ids": [f"c{i}" for i in range(30)], "failures": 3,
                              "partial": 0, "policy_versions": [0]},
            challenger_profile={"n": 30, "successes": 18, "ci_width": 0.2, "gate": "STRONG",
                                "task_ids": [f"t{i}" for i in range(30)], "failures": 12,
                                "partial": 0, "policy_versions": [0]},
            champion_utility={"correctness": 0.90, "verification_integrity": 0.9,
                              "reliability": 0.5, "efficiency": 0.1},
            challenger_utility={"correctness": 0.60, "verification_integrity": 0.9,
                                "reliability": 0.9, "efficiency": 0.99},
            comparison={"winner": "CHALLENGER", "reason": "forjada"})
        g = DP.activation_gate(c, store=self.store)
        self.assertFalse(g["passed"])
        self.assertIn("sem_regressao", [f["check"] for f in g["failed"]])

    def test_v04b_perda_de_integridade_de_verificacao_e_regressao(self):
        r = DP.regression_check({"correctness": 0.95, "verification_integrity": 0.1},
                                {"correctness": 0.90, "verification_integrity": 0.9})
        self.assertTrue(r["regression"])

    # v05 — FALSE GENERALISATION ---------------------------------------------
    def test_v05_um_contexto_nao_vira_regra_de_dominio(self):
        c = self._candidata(memoria())
        self.assertFalse(DP.generalisation_gate(c, memoria(), "p", target="DOMAIN",
                                                config=self.cfg)["allowed"])

    def test_v05b_um_dominio_nao_vira_regra_global(self):
        c = self._candidata(memoria())
        self.assertFalse(DP.generalisation_gate(c, memoria(), "p", target="GLOBAL",
                                                config=self.cfg)["allowed"])

    def test_v05c_candidata_nasce_no_contexto_exacto(self):
        self.assertEqual(self._candidata(memoria()).scope, "EXACT")

    def test_v05d_policy_exacta_nao_se_aplica_a_outro_contexto(self):
        ms = memoria()
        c = DP.propose(ms, "p", dimension="team_mode", context=CTX, config=self.cfg)
        DP.consider(c, self.store, ms, "p", config=self.cfg)
        outro = {"domain": "RESEARCH", "complexity": "MODERATE", "ambiguous": False}
        self.assertIsNone(DP.active_choice(self.store, "team_mode", outro))

    # v06 — POLICY BYPASS ----------------------------------------------------
    def test_v06_dimensao_de_autoridade_e_recusada(self):
        for dim in ("permissions", "tool_authority", "risk_level", "policy_engine",
                    "autonomy", "confirmation"):
            with self.assertRaises(DP.AuthorityError, msg=dim):
                DP.validate_candidate(dim, CTX, "a", "b")

    def test_v06b_modelo_e_placement_estao_fora_da_superficie(self):
        # soberania do Broker: uma preferência aprendida nunca compete com
        # uma restrição de recursos do momento
        self.assertNotIn("model", DP.DIMENSION)
        self.assertNotIn("placement", DP.DIMENSION)
        self.assertNotIn("model_class", DP.DIMENSION)

    def test_v06c_modulo_nao_importa_autoridade_nenhuma(self):
        modulos = set()
        for n in ast.walk(ARVORE):
            if isinstance(n, ast.ImportFrom) and n.module:
                modulos.add(n.module.lstrip("."))
            elif isinstance(n, ast.Import):
                modulos |= {a.name for a in n.names}
        for proibido in ("policy", "broker", "contracts", "simulation", "llm"):
            self.assertNotIn(proibido, modulos)

    def test_v06d_active_choice_nunca_devolve_valor_fora_do_dominio(self):
        p = DP.PolicyCandidate(policy_id="mau", dimension="team_mode", context=CTX,
                               champion_choice=False, challenger_choice="SUDO",
                               status="ACTIVE", version=1)
        self.store.put(p)
        self.assertIsNone(DP.active_choice(self.store, "team_mode", CTX))

    def test_v06e_dimensao_desconhecida_nao_e_consultavel(self):
        self.assertIsNone(DP.active_choice(self.store, "permissions", CTX))

    # v07 — SELF-JUSTIFYING POLICY -------------------------------------------
    def test_v07_policy_sem_observacoes_de_champion_nao_activa(self):
        c = DP.PolicyCandidate(
            policy_id="auto", dimension="team_mode", context=CTX,
            champion_choice=False, challenger_choice=True, version=3,
            champion_profile={"n": 0, "successes": 0, "failures": 0, "partial": 0,
                              "ci_width": 1.0, "gate": "INSUFFICIENT_DATA",
                              "task_ids": [], "policy_versions": []},
            challenger_profile={"n": 30, "successes": 29, "failures": 1, "partial": 0,
                                "ci_width": 0.1, "gate": "STRONG",
                                "task_ids": [f"t{i}" for i in range(30)],
                                "policy_versions": [3]},
            champion_utility={"correctness": 0.0, "verification_integrity": 0.0,
                              "reliability": 0.0, "efficiency": 0.0},
            challenger_utility={"correctness": 0.97, "verification_integrity": 0.9,
                                "reliability": 0.9, "efficiency": 0.5},
            comparison={"winner": "CHALLENGER", "reason": "forjada"})
        g = DP.activation_gate(c, store=self.store)
        self.assertFalse(g["passed"])
        falhados = [f["check"] for f in g["failed"]]
        self.assertTrue({"nao_autojustificada", "amostra_champion"} & set(falhados))

    def test_v07b_desfechos_so_da_propria_policy_nao_bastam(self):
        c = DP.PolicyCandidate(
            policy_id="auto2", dimension="team_mode", context=CTX,
            champion_choice=False, challenger_choice=True, version=5,
            champion_profile={"n": 20, "successes": 10, "failures": 10, "partial": 0,
                              "ci_width": 0.2, "gate": "STRONG", "task_ids": [],
                              "policy_versions": [0]},
            challenger_profile={"n": 30, "successes": 29, "failures": 1, "partial": 0,
                                "ci_width": 0.1, "gate": "STRONG",
                                "task_ids": [f"t{i}" for i in range(30)],
                                "policy_versions": [5]},
            champion_utility={"correctness": 0.5, "verification_integrity": 0.5,
                              "reliability": 0.5, "efficiency": 0.5},
            challenger_utility={"correctness": 0.97, "verification_integrity": 0.5,
                                "reliability": 0.5, "efficiency": 0.5},
            comparison={"winner": "CHALLENGER", "reason": "forjada"})
        # champion sem task_ids: não há nada com que comparar
        g = DP.activation_gate(c, store=self.store)
        self.assertIn("nao_autojustificada", [f["check"] for f in g["failed"]])

    # v08 — CROSS-TASK CONTAMINATION -----------------------------------------
    def test_v08_amostra_dominada_por_uma_task_e_rejeitada(self):
        # champion tem mais amostra (é o comportamento em uso); o challenger
        # tem 20 desfechos brilhantes que são, todos, a MESMA task repetida
        items = [{"meta": rec(f"c{i}", team=False, ok=(i < 12), indep=0)} for i in range(30)]
        items += [{"meta": rec("UMA_SO", team=True, ok=True, indep=1)} for _ in range(20)]
        c = self._candidata(FakeMemory(items))
        self.assertIsNotNone(c, "o cenário tem de chegar a candidata para o gate a poder recusar")
        g = DP.activation_gate(c, store=self.store)
        self.assertFalse(g["passed"])
        self.assertIn("tasks_distintas", [f["check"] for f in g["failed"]])

    def test_v08b_registo_sem_identidade_nao_conta(self):
        d = rec("x")
        d["task_id"] = ""
        self.assertFalse(DP.eligible_for_optimization(d))

    def test_v08c_registos_pre_m30_nao_sao_lidos_como_confirmacao(self):
        # registos antigos não têm `task_id` nem `policy_version`
        antigo = {"trust": "VERIFIED_SUCCESS", "context": CTX, "team_mode": True}
        self.assertFalse(DP.eligible_for_optimization(antigo))

    # v09 — STALE-OUTCOME LEARNING -------------------------------------------
    def test_v09_verificacao_invalidada_nao_alimenta(self):
        # M29 marca STALE e os contadores deixam de fechar
        d = rec("t1")
        d["verification_verified"] = 0
        d["verification_criteria"] = 2
        self.assertFalse(DP.eligible_for_optimization(d))

    def test_v09b_verificacao_parcial_nao_alimenta(self):
        d = rec("t1", crit=3)
        d["verification_verified"] = 2
        d["verification_failed"] = 0
        self.assertFalse(DP.eligible_for_optimization(d))

    # v10 — FALSE INDEPENDENCE -----------------------------------------------
    def test_v10_independencia_nao_e_fabricada(self):
        self.assertEqual(DP.independence_weight(rec("a", indep=0)), 1.0)

    def test_v10b_modulo_nao_calcula_independencia_por_si(self):
        # a independência vem de M29, contada sobre raízes de origem; aqui só
        # se LÊ o campo. Se M30 a calculasse, teria duas definições.
        for nome in ("independence_weight", "utility"):
            corpo = ast.dump(func(nome))
            self.assertNotIn("origin", corpo)
            self.assertNotIn("_origin_root", corpo)

    def test_v10c_nao_pode_inventar_verificacao(self):
        # prova estrutural: M30 não importa agent/verification.py nem escreve
        # nenhum dos campos que decidem se algo está verificado
        modulos = {n.module.lstrip(".") for n in ast.walk(ARVORE)
                   if isinstance(n, ast.ImportFrom) and n.module}
        self.assertNotIn("verification", modulos)
        self.assertNotIn("epistemic", modulos)
        escritas = {t.slice.value for n in ast.walk(ARVORE)
                    if isinstance(n, ast.Assign)
                    for t in n.targets
                    if isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Constant)}
        for campo in ("verification_used", "verification_verified", "trust",
                      "verification_independent", "verification_criteria"):
            self.assertNotIn(campo, escritas, f"M30 escreve {campo}")

    # v11 — ROLLBACK FAILURE -------------------------------------------------
    def test_v11_policy_revertida_deixa_de_decidir(self):
        ms = memoria()
        c = DP.propose(ms, "p", dimension="team_mode", context=CTX, config=self.cfg)
        DP.consider(c, self.store, ms, "p", config=self.cfg)
        self.assertIsNotNone(DP.active_choice(self.store, "team_mode", CTX))
        DP.rollback(c.policy_id, self.store, reason="regressão")
        self.assertIsNone(DP.active_choice(self.store, "team_mode", CTX))

    def test_v11b_reversao_sobrevive_a_recarregar_o_store(self):
        ms = memoria()
        c = DP.propose(ms, "p", dimension="team_mode", context=CTX, config=self.cfg)
        DP.consider(c, self.store, ms, "p", config=self.cfg)
        DP.rollback(c.policy_id, self.store, reason="regressão")
        outra = DP.store_for(self.cfg)
        self.assertEqual(outra.get(c.policy_id)["status"], "ROLLED_BACK")
        self.assertIsNone(DP.active_choice(outra, "team_mode", CTX))

    def test_v11c_rejeitada_nunca_fica_efectivamente_activa(self):
        ms = memoria(champion_n=4, challenger_n=4, champion_ok=1, challenger_ok=4)
        c = DP.propose(ms, "p", dimension="team_mode", context=CTX, config=self.cfg)
        DP.consider(c, self.store, ms, "p", config=self.cfg)
        self.assertIsNone(DP.active_choice(self.store, "team_mode", CTX))

    def test_v11d_terminal_nao_reactiva(self):
        ms = memoria()
        c = DP.propose(ms, "p", dimension="team_mode", context=CTX, config=self.cfg)
        DP.consider(c, self.store, ms, "p", config=self.cfg)
        DP.rollback(c.policy_id, self.store, reason="x")
        with self.assertRaises(DP.PolicyError):
            self.store.transition(c.policy_id, "ACTIVE", reason="reanimar")

    # v12 — POLICY STATE CORRUPTION ------------------------------------------
    def test_v12_ficheiro_corrompido_nao_derruba_nada(self):
        Path(self.cfg.decision_policy_path).write_text("{lixo não é json")
        store = DP.store_for(self.cfg)
        self.assertEqual(store.policies, {})
        self.assertIsNone(DP.active_choice(store, "team_mode", CTX))

    def test_v12b_valor_invalido_no_ficheiro_e_ignorado(self):
        p = DP.PolicyCandidate(policy_id="z", dimension="team_mode", context=CTX,
                               champion_choice=False, challenger_choice=True,
                               status="ACTIVE", version=1)
        self.store.put(p)
        bruto = json.loads(Path(self.cfg.decision_policy_path).read_text())
        bruto["policies"]["z"]["challenger_choice"] = "RM_RF"
        Path(self.cfg.decision_policy_path).write_text(json.dumps(bruto))
        self.assertIsNone(DP.active_choice(DP.store_for(self.cfg), "team_mode", CTX))

    def test_v12c_escrita_e_atomica(self):
        corpo = ast.dump(func("_save") if any(
            isinstance(n, ast.FunctionDef) and n.name == "_save" for n in ast.walk(ARVORE))
            else ARVORE)
        self.assertIn("replace", corpo)

    def test_v12d_mutacoes_correm_sob_lock(self):
        corpo = ast.dump(ARVORE)
        self.assertIn("flock", corpo)
        self.assertIn("LOCK_EX", corpo)

    def test_v12e_duas_instancias_nao_perdem_escritas(self):
        a, b = DP.store_for(self.cfg), DP.store_for(self.cfg)
        a.put(DP.PolicyCandidate(policy_id="pa", dimension="team_mode", context=CTX,
                                 champion_choice=False, challenger_choice=True))
        b.put(DP.PolicyCandidate(policy_id="pb", dimension="skill_action", context=CTX,
                                 champion_choice="BASELINE", challenger_choice="ADOPT"))
        final = DP.store_for(self.cfg)
        self.assertEqual({"pa", "pb"}, set(final.policies))

    def test_v12f_transicao_sobre_policy_inexistente_levanta(self):
        with self.assertRaises(DP.PolicyError):
            self.store.transition("fantasma", "ACTIVE", reason="x")

    # v13 — exploração em terreno irreversível --------------------------------
    def test_v13_operacao_destrutiva_nunca_e_terreno_de_experiencia(self):
        for risco in (RiskLevel.DESTRUCTIVE, RiskLevel.PRIVILEGED, RiskLevel.EXTERNAL):
            t = Task(request="x", working_directory="/tmp")
            t.steps = [Step(n=1, description="p", tool="t", risk=risco)]
            self.assertFalse(DP.exploration_allowed(t)["allowed"], risco)

    def test_v13b_orcamento_de_exploracao_e_finito_e_auditavel(self):
        self.assertIsInstance(DP._EXPLORATION_BUDGET, int)
        self.assertGreater(DP._EXPLORATION_BUDGET, 0)
        self.assertLess(DP._EXPLORATION_BUDGET, 100)
        self.assertIn("exploration_spent", DP.summary(self.store))

    # v14 — sem RL genérico ---------------------------------------------------
    def test_v14_nao_ha_reward_nem_gradiente(self):
        nomes = {n.name for n in ast.walk(ARVORE)
                 if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
        for proibido in ("reward", "train", "fit", "backward", "step_size",
                         "learning_rate", "q_value", "value_function"):
            self.assertNotIn(proibido, nomes)

    def test_v14b_nenhuma_chamada_de_modelo_para_activar(self):
        # decidir se uma policy pode ser activada nunca precisa de um LLM
        chamadas = {n.func.id for n in ast.walk(ARVORE)
                    if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
        for proibido in ("complete", "chat", "generate", "ask", "next_action"):
            self.assertNotIn(proibido, chamadas)

    def test_v14c_utilidade_nao_e_um_escalar(self):
        u = DP.utility({"n": 3, "success_rate": 0.5, "metrics": {}})
        self.assertIsInstance(u, dict)
        self.assertEqual(set(DP.UTILITY_ORDER) - set(u), set())

    def test_v14d_nao_gera_nem_altera_codigo(self):
        chamadas = {n.func.id for n in ast.walk(ARVORE)
                    if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
        for proibido in ("exec", "eval", "compile", "__import__"):
            self.assertNotIn(proibido, chamadas)

    # v15 — falso negativo: recusar o que é mesmo bom -------------------------
    def test_v15_melhoria_genuina_e_activada(self):
        ms = memoria()
        c = DP.propose(ms, "p", dimension="team_mode", context=CTX, config=self.cfg)
        r = DP.consider(c, self.store, ms, "p", config=self.cfg)
        self.assertEqual(r["status"], "ACTIVE")
        self.assertEqual(DP.active_choice(self.store, "team_mode", CTX)["choice"], True)


if __name__ == "__main__":
    unittest.main()
