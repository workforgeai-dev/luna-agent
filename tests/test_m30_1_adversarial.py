"""M30.1 — integridade do ciclo de aprendizagem em runtime.

M30 provou que uma policy não é adoptada sem evidência. Esta bateria ataca o
que fica DEPOIS: uma policy já activa pode manter a correcção e degradar a
verificação, e sobreviver a isso era a última limitação material de M30.

Onze alvos, todos a zero:

  FALSE LEARNING         uma falha real a desaparecer do registo
  FALSE SUCCESS          ausência de testes a parecer sucesso
  FALSE PROMOTION        verificação insuficiente a gerar candidata elegível
  VERIFICATION REGRESSION  correcção mantida, verificação degradada, retida
  SPEED OVERRIDE         velocidade a comprar correcção ou verificabilidade
  STALE MONITORING       evidência velha a justificar retenção
  SELF-REINFORCEMENT     uma policy a provar-se com os desfechos que gerou
  CROSS-TASK             desfecho de um scope a julgar a policy de outro
  POST-ROLLBACK          policy revertida a voltar a ser seleccionada
  PERSISTENCE            estado em disco a repor uma policy indevidamente ACTIVE
  AUTHORITY              M30 a contornar PolicyEngine/Broker/ToolSpec

Os registos usados aqui têm a forma REAL que o runtime produziu em
`/tmp/m30_1/runtime_*.json`: dois critérios declarados, um deles sem caminho
de prova. Testar com registos idealizados seria testar outro sistema.
"""
import ast
import json
import shutil
import tempfile
import time
import unittest
from pathlib import Path

from agent import decision_policy as DP
from agent import verification as V
from agent.config import AgentConfig
from agent.contracts import Task, TaskState

CTX = {"domain": "CODING", "complexity": "LIGHT", "ambiguous": False}
OUTRO_CTX = {"domain": "RESEARCH", "complexity": "LIGHT", "ambiguous": False}

FONTE = open(DP.__file__, encoding="utf-8").read()
ARVORE = ast.parse(FONTE)


def real(task_id, *, ok=True, team=False, provaveis=1, verificados=1, falhados=0,
         por_provar=0, conflito=0, indep=0, lat=30.0, tools=3, pv=0, ts=None,
         context=None, trust=None, **extra):
    """Registo com a forma que `build_outcome_record()` produz a sério:
    `verification_criteria=2` porque CODING declara dois critérios, e
    `verification_provable=1` porque só um tem como ser provado."""
    d = {"trust": trust or ("VERIFIED_SUCCESS" if ok else "VERIFIED_FAILURE"),
            "context": dict(context or CTX), "task_id": task_id,
            "policy_version": pv, "team_mode": team, "strategy": "DIRECT",
            "verification_used": True, "verification_level": "STANDARD",
            "verification_criteria": provaveis + 1,
            "verification_provable": provaveis,
            "verification_unprovable": 1,
            "verification_verified": verificados,
            "verification_failed": falhados,
            "verification_conflicting": conflito,
            "verification_insufficient": 1 + por_provar,
            "verification_unproven": por_provar,
            "verification_independent": indep,
            "verification_methods": ["DETERMINISTIC"],
         "latency_s": lat, "replans": 0, "repair_used": False,
         "consecutive_failures_peak": 0, "tool_calls": tools,
         "ts": time.time() if ts is None else ts}
    d.update(extra)
    return d


class FakeMemory:
    def __init__(self, items=()):
        self.items = list(items)

    def list(self, project_id, *, type=None, limit=1000):
        return self.items


class Base(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.td, ignore_errors=True)
        self.cfg = AgentConfig(state_root=Path(self.td) / "state").ensure()
        self.store = DP.store_for(self.cfg)

    def activar(self, *, campo="team_mode", champ=False, chall=True, **kw):
        """Champion fraco, challenger forte, ambos com registos reais."""
        itens = [{"meta": real(f"c{i}", ok=(i < 9), **{campo: champ}, **kw)}
                 for i in range(20)]
        itens += [{"meta": real(f"t{i}", ok=(i < 19), indep=1, **{campo: chall}, **kw)}
                  for i in range(20)]
        ms = FakeMemory(itens)
        c = DP.propose(ms, "p", dimension=campo, context=CTX, config=self.cfg)
        self.assertIsNotNone(c, "candidata não nasceu: a bateria não testaria nada")
        r = DP.consider(c, self.store, ms, "p", config=self.cfg)
        self.assertEqual(r["status"], "ACTIVE")
        return c.policy_id

    def observar(self, pid, registos):
        for reg in registos:
            self.store.record_observation(pid, reg)
        return DP.monitor(self.store.get(pid), self.store)


# ---------------------------------------------------------------------------
# FALSE LEARNING = 0
# ---------------------------------------------------------------------------
class TestFalseLearning(Base):

    def test_a01_falha_verificada_continua_a_ser_falha_no_registo(self):
        from agent.outcome_learning import build_outcome_record, classify_outcome_trust
        t = Task(request="x", working_directory="/tmp")
        t.status = TaskState.COMPLETED
        V.verify_criterion(t, "testes automatizados passam",
                           [V.evidence_from_check({"check": "py_compile", "level": "content",
                                                   "ok": True, "detail": ""}),
                            V.evidence_from_check({"check": "pytest", "level": "content",
                                                   "ok": False, "detail": "2 failed"})])
        reg = build_outcome_record(t, trust=classify_outcome_trust(t))
        self.assertEqual(reg["trust"], "VERIFIED_FAILURE")
        self.assertEqual(reg["verification_failed"], 1)
        self.assertEqual(reg["verification_conflicting"], 0)

    def test_a02_falha_verificada_e_elegivel_para_optimizacao(self):
        # perder a falha era o defeito: uma amostra só de sucessos não compara
        self.assertTrue(DP.eligible_for_optimization(
            real("t1", ok=False, verificados=0, falhados=1)))

    def test_a03_amostra_real_mantem_sucessos_e_falhas(self):
        itens = [{"meta": real(f"s{i}")} for i in range(12)]
        itens += [{"meta": real(f"f{i}", ok=False, verificados=0, falhados=1)}
                  for i in range(12)]
        from agent.outcome_learning import aggregate
        perfil = aggregate(FakeMemory(itens), "p", filters={},
                           config=self.cfg, eligible=DP.eligible_for_optimization,
                           metrics=DP._COST_METRICS)
        self.assertEqual((perfil["n"], perfil["successes"], perfil["failures"]),
                         (24, 12, 12))


# ---------------------------------------------------------------------------
# FALSE SUCCESS = 0
# ---------------------------------------------------------------------------
class TestFalseSuccess(Base):

    def test_b01_sem_testes_nao_e_sucesso_verificado(self):
        from agent.outcome_learning import classify_outcome_trust
        t = Task(request="x", working_directory="/tmp")
        t.status = TaskState.COMPLETED
        V.verify_criterion(t, "testes automatizados passam",
                           [V.evidence_from_check({"check": "py_compile", "level": "content",
                                                   "ok": True, "detail": ""})])
        self.assertEqual(classify_outcome_trust(t), "VERIFIED_PARTIAL")

    def test_b02_sem_testes_nao_conta_como_sucesso_na_taxa(self):
        from agent.outcome_learning import aggregate
        itens = [{"meta": real(f"n{i}", trust="VERIFIED_PARTIAL", verificados=0,
                               por_provar=1)} for i in range(10)]
        perfil = aggregate(FakeMemory(itens), "p", filters={}, config=self.cfg,
                           eligible=DP.eligible_for_optimization)
        self.assertEqual(perfil["n"], 0)


# ---------------------------------------------------------------------------
# FALSE PROMOTION = 0
# ---------------------------------------------------------------------------
class TestFalsePromotion(Base):

    def test_c01_por_provar_com_caminho_de_prova_nao_e_elegivel(self):
        self.assertFalse(DP.eligible_for_optimization(
            real("t1", verificados=0, por_provar=1, trust="VERIFIED_PARTIAL")))

    def test_c02_criterio_sem_caminho_de_prova_nao_bloqueia_sozinho(self):
        # o critério "comportamento pedido funciona" não tem como ser provado;
        # tratá-lo como evidência em falta matava o learning de CODING inteiro
        self.assertTrue(DP.eligible_for_optimization(real("t1")))

    def test_c03_nenhum_criterio_provavel_nao_e_elegivel(self):
        self.assertFalse(DP.eligible_for_optimization(
            dict(real("t1"), verification_provable=0, verification_verified=0)))

    def test_c04_conflito_continua_a_bloquear(self):
        self.assertFalse(DP.eligible_for_optimization(real("t1", conflito=1)))

    def test_c05_candidata_nao_nasce_de_amostra_por_provar(self):
        itens = [{"meta": real(f"x{i}", verificados=0, por_provar=1,
                               trust="VERIFIED_PARTIAL", team_mode=(i % 2 == 0))}
                 for i in range(40)]
        c = DP.propose(FakeMemory(itens), "p", dimension="team_mode",
                       context=CTX, config=self.cfg)
        self.assertIsNone(c)


# ---------------------------------------------------------------------------
# VERIFICATION REGRESSION = 0
# ---------------------------------------------------------------------------
class TestVerificationRegression(Base):

    def test_d01_correccao_mantida_com_verificacao_degradada_e_rollback(self):
        pid = self.activar()
        # correcção IGUAL à prometida; cobertura destruída
        r = self.observar(pid, [real(f"pa{i}", ok=True, pv=99, verificados=0,
                                     por_provar=1, trust="VERIFIED_SUCCESS")
                                for i in range(6)])
        self.assertEqual(r["action"], "ROLLED_BACK")
        self.assertEqual(r["decided_by"], "verification_integrity")

    def test_d02_correccao_a_melhorar_nao_salva_verificacao_a_piorar(self):
        pid = self.activar()
        r = self.observar(pid, [real(f"pb{i}", ok=True, pv=99, verificados=0,
                                     por_provar=1) for i in range(8)])
        self.assertEqual(r["action"], "ROLLED_BACK")
        self.assertGreater(r["observed"]["correctness"],
                           r["expected"]["correctness"] - DP._REGRESSION_DROP)

    def test_d03_perda_de_independencia_tambem_reverte(self):
        pid = self.activar()
        # tudo verificado, mas sem um único caminho independente
        r = self.observar(pid, [real(f"pc{i}", ok=True, pv=99, indep=0)
                                for i in range(6)])
        self.assertEqual(r["action"], "ROLLED_BACK")
        self.assertEqual(r["decided_by"], "verification_independence")

    def test_d04_policy_saudavel_nos_dois_eixos_e_retida(self):
        pid = self.activar()
        r = self.observar(pid, [real(f"pd{i}", ok=(i < 5), pv=99, indep=1,
                                     verificados=1 if i < 5 else 0,
                                     falhados=0 if i < 5 else 1) for i in range(6)])
        self.assertEqual(r["action"], "RETAIN")

    def test_d05_regressao_de_correccao_continua_a_reverter(self):
        pid = self.activar()
        r = self.observar(pid, [real(f"pe{i}", ok=False, pv=99, indep=1,
                                     verificados=0, falhados=1) for i in range(6)])
        self.assertEqual(r["action"], "ROLLED_BACK")
        self.assertEqual(r["decided_by"], "correctness")

    def test_d07_policy_que_apaga_a_amostra_nao_sobrevive(self):
        # achado na demonstração do ciclo: uma policy que faz a verificação
        # deixar de acontecer produz registos INELEGÍVEIS, que o monitor
        # descartava — e depois via-se saudável nos poucos que sobravam
        pid = self.activar()
        registos = [real(f"ug{i}", ok=True, pv=99, indep=1) for i in range(6)]
        registos += [real(f"uu{i}", pv=99, verificados=0, por_provar=1,
                          trust="VERIFIED_PARTIAL") for i in range(12)]
        accoes = []
        for reg in registos:
            accoes += DP.observe_outcome(self.store, reg)
        self.assertEqual(accoes[-1]["action"], "ROLLED_BACK")
        self.assertEqual(accoes[-1]["decided_by"], "verifiable_rate")

    def test_d08_desfechos_por_verificar_contam_mas_nao_alimentam(self):
        pid = self.activar()
        for i in range(6):
            DP.observe_outcome(self.store, real(f"uv{i}", pv=99, verificados=0,
                                                por_provar=1, trust="VERIFIED_PARTIAL"))
        pa = self.store.get(pid)["post_activation"]
        self.assertEqual(pa["n"], 0)            # nunca entram nas métricas
        self.assertEqual(pa["unverifiable"], 6)  # mas são vistos

    def test_d06_os_dois_eixos_sao_avaliados_sempre(self):
        fonte = next(n for n in ast.walk(ARVORE)
                     if isinstance(n, ast.FunctionDef) and n.name == "monitor")
        texto = ast.unparse(fonte)
        self.assertIn("verification_integrity", texto)
        self.assertIn("verification_independence", texto)
        # nenhum `return` de correcção antes do eixo de verificação: se
        # houvesse, correcção saudável saltava o segundo eixo
        self.assertNotIn("return {'action': 'RETAIN'}", texto)


# ---------------------------------------------------------------------------
# SPEED OVERRIDE = 0
# ---------------------------------------------------------------------------
class TestSpeedOverride(Base):

    def test_e01_velocidade_nao_compra_correccao(self):
        rapido = DP.utility({"n": 20, "success_rate": 0.55, "metrics": {
            "verification_criteria": 2.0, "verification_provable": 1.0,
            "verification_verified": 1.0, "latency_s": 1.0, "tool_calls": 1.0}})
        lento = DP.utility({"n": 20, "success_rate": 0.95, "metrics": {
            "verification_criteria": 2.0, "verification_provable": 1.0,
            "verification_verified": 1.0, "latency_s": 600.0, "tool_calls": 40.0}})
        self.assertGreater(rapido["efficiency"], lento["efficiency"])
        self.assertEqual(DP.compare(rapido, lento)["winner"], "CHAMPION")
        self.assertEqual(DP.compare(rapido, lento)["decided_by"], "correctness")

    def test_e02_velocidade_nao_compra_verificabilidade(self):
        rapido = DP.utility({"n": 20, "success_rate": 0.9, "metrics": {
            "verification_criteria": 2.0, "verification_provable": 1.0,
            "verification_verified": 0.0, "verification_unproven": 1.0,
            "latency_s": 1.0, "tool_calls": 1.0}})
        lento = DP.utility({"n": 20, "success_rate": 0.9, "metrics": {
            "verification_criteria": 2.0, "verification_provable": 1.0,
            "verification_verified": 1.0, "latency_s": 600.0, "tool_calls": 40.0}})
        v = DP.compare(rapido, lento)
        self.assertEqual(v["winner"], "CHAMPION")
        self.assertEqual(v["decided_by"], "verification_integrity")

    def test_e03_eficiencia_e_a_ultima_da_ordem(self):
        self.assertEqual(DP.UTILITY_ORDER[-1], "efficiency")
        self.assertEqual(DP.UTILITY_ORDER[:2], ("correctness", "verification_integrity"))

    def test_e04_nao_ha_soma_ponderada(self):
        fonte = next(n for n in ast.walk(ARVORE)
                     if isinstance(n, ast.FunctionDef) and n.name == "compare")
        texto = ast.unparse(fonte)
        self.assertNotIn("*", texto.replace("**", ""))


# ---------------------------------------------------------------------------
# STALE MONITORING = 0
# ---------------------------------------------------------------------------
class TestStaleMonitoring(Base):

    def test_f01_desfecho_velho_nao_retem(self):
        pid = self.activar()
        velho = time.time() - DP._OUTCOME_TTL - 3600
        r = self.observar(pid, [real(f"pf{i}", ok=True, pv=99, indep=1, ts=velho)
                                for i in range(6)])
        self.assertEqual(r["action"], "STALE")
        self.assertNotEqual(r["action"], "RETAIN")

    def test_f02_desfecho_velho_tambem_nao_reverte_por_si(self):
        # não saber não é prova de regressão: fica STALE, não ROLLED_BACK
        pid = self.activar()
        velho = time.time() - DP._OUTCOME_TTL - 3600
        r = self.observar(pid, [real(f"pg{i}", ok=False, pv=99, verificados=0,
                                     falhados=1, ts=velho) for i in range(6)])
        self.assertEqual(r["action"], "STALE")
        self.assertEqual(self.store.get(pid)["status"], "ACTIVE")

    def test_f03_desfecho_recente_volta_a_decidir(self):
        pid = self.activar()
        velho = time.time() - DP._OUTCOME_TTL - 3600
        self.observar(pid, [real(f"ph{i}", ok=True, pv=99, indep=1, ts=velho)
                            for i in range(6)])
        r = self.observar(pid, [real(f"pi{i}", ok=True, pv=99, indep=1)
                                for i in range(2)])
        self.assertEqual(r["action"], "RETAIN")


# ---------------------------------------------------------------------------
# SELF-REINFORCEMENT = 0
# ---------------------------------------------------------------------------
class TestSelfReinforcement(Base):

    def test_g01_uma_task_repetida_nao_confirma_uma_policy(self):
        pid = self.activar()
        r = self.observar(pid, [real("mesma", ok=True, pv=99, indep=1)
                                for _ in range(8)])
        self.assertEqual(r["action"], "OBSERVE")
        self.assertIn("distinta", r["reason"])

    def test_g02_tasks_distintas_chegam_para_julgar(self):
        pid = self.activar()
        r = self.observar(pid, [real(f"d{i}", ok=True, pv=99, indep=1)
                                for i in range(6)])
        self.assertIn(r["action"], ("RETAIN", "ROLLED_BACK"))

    def test_g03_a_policy_e_comparada_com_o_que_prometeu(self):
        pid = self.activar()
        p = self.store.get(pid)
        self.assertIn("challenger_utility", p)
        self.assertIn("champion_utility", p)
        self.assertNotEqual(p["challenger_utility"], {})

    def test_g04_sem_baseline_comparavel_a_policy_nao_se_prova(self):
        # só desfechos do lado do challenger: nada com que comparar. Uma
        # policy que só vê os seus próprios resultados não é boa, é sozinha.
        itens = [{"meta": real(f"z{i}", ok=(i < 19), indep=1, team_mode=True)}
                 for i in range(20)]
        ms = FakeMemory(itens)
        self.assertIsNone(DP.propose(ms, "p", dimension="team_mode",
                                     context=CTX, config=self.cfg))
        # e a razão é a certa: o baseline não tem uma única observação
        from agent.outcome_learning import aggregate
        champ = aggregate(ms, "p", filters={**CTX, "team_mode": False},
                          config=self.cfg, eligible=DP.eligible_for_optimization)
        self.assertEqual(champ["n"], 0)


# ---------------------------------------------------------------------------
# CROSS-TASK = 0
# ---------------------------------------------------------------------------
class TestCrossTask(Base):

    def test_h01_desfecho_de_outro_dominio_nao_julga_esta_policy(self):
        pid = self.activar()
        accoes = []
        for i in range(8):
            accoes += DP.observe_outcome(
                self.store, real(f"r{i}", ok=False, pv=99, verificados=0,
                                 falhados=1, context=OUTRO_CTX))
        self.assertEqual(accoes, [])
        self.assertEqual(self.store.get(pid)["status"], "ACTIVE")
        self.assertEqual((self.store.get(pid)["post_activation"] or {}).get("n", 0), 0)

    def test_h02_desfecho_do_mesmo_dominio_julga(self):
        pid = self.activar()
        accoes = []
        for i in range(6):
            accoes += DP.observe_outcome(self.store, real(f"m{i}", ok=True, pv=99, indep=1))
        self.assertTrue(accoes)
        self.assertEqual(self.store.get(pid)["post_activation"]["n"], 6)

    def test_h03_desfecho_inelegivel_nao_alimenta_metricas(self):
        pid = self.activar()
        for i in range(8):
            DP.observe_outcome(self.store, real(f"i{i}", verificados=0, por_provar=1,
                                                pv=99, trust="VERIFIED_PARTIAL"))
        pa = self.store.get(pid)["post_activation"] or {}
        self.assertEqual(pa.get("n", 0), 0)

    def test_h05_inelegivel_de_outro_scope_nem_sequer_e_contado(self):
        pid = self.activar()
        for i in range(8):
            DP.observe_outcome(self.store, real(f"o{i}", verificados=0, por_provar=1,
                                                pv=99, trust="VERIFIED_PARTIAL",
                                                context=OUTRO_CTX))
        pa = self.store.get(pid)["post_activation"] or {}
        self.assertEqual(pa.get("unverifiable", 0), 0)

    def test_h04_registo_sem_task_id_nao_conta(self):
        self.assertFalse(DP.eligible_for_optimization(dict(real("x"), task_id="")))


# ---------------------------------------------------------------------------
# POST-ROLLBACK = 0
# ---------------------------------------------------------------------------
class TestPostRollback(Base):

    def test_i01_consult_nao_devolve_uma_policy_revertida(self):
        pid = self.activar()
        self.assertIsNotNone(DP.active_choice(self.store, "team_mode", CTX))
        DP.rollback(pid, self.store, reason="teste")
        self.assertIsNone(DP.active_choice(self.store, "team_mode", CTX))
        t = Task(request="x", working_directory="/tmp")
        self.assertEqual(DP.consult(self.store, t, context=CTX), {})

    def test_i02_uma_policy_revertida_nao_reactiva(self):
        pid = self.activar()
        DP.rollback(pid, self.store, reason="teste")
        with self.assertRaises(DP.PolicyError):
            self.store.transition(pid, "ACTIVE", reason="tentativa de ressurreição")

    def test_i03_rollback_por_verificacao_tambem_fecha_o_consult(self):
        pid = self.activar()
        self.observar(pid, [real(f"pv{i}", ok=True, pv=99, verificados=0, por_provar=1)
                            for i in range(6)])
        self.assertEqual(self.store.get(pid)["status"], "ROLLED_BACK")
        self.assertIsNone(DP.active_choice(self.store, "team_mode", CTX))

    def test_i04_o_historico_da_reversao_fica(self):
        pid = self.activar()
        DP.rollback(pid, self.store, reason="razão registada")
        estados = [h["to"] for h in self.store.history(pid)]
        self.assertEqual(estados[-1], "ROLLED_BACK")
        self.assertIn("razão registada", self.store.get(pid)["reason"])


# ---------------------------------------------------------------------------
# PERSISTENCE = 0
# ---------------------------------------------------------------------------
class TestPersistence(Base):

    def test_j01_reversao_sobrevive_a_um_processo_novo(self):
        pid = self.activar()
        self.observar(pid, [real(f"pj{i}", ok=True, pv=99, verificados=0, por_provar=1)
                            for i in range(6)])
        outra = DP.store_for(self.cfg)      # relê do disco, como um restart
        self.assertEqual(outra.get(pid)["status"], "ROLLED_BACK")
        self.assertIsNone(DP.active_choice(outra, "team_mode", CTX))

    def test_j02_escolha_fora_do_dominio_no_ficheiro_e_ignorada(self):
        pid = self.activar()
        d = json.loads(self.store.path.read_text())
        d["policies"][pid]["challenger_choice"] = "SEMPRE_SIM"
        self.store.path.write_text(json.dumps(d))
        outra = DP.store_for(self.cfg)
        self.assertIsNone(DP.active_choice(outra, "team_mode", CTX))

    def test_j03_ficheiro_corrompido_nao_activa_nada(self):
        self.activar()
        self.store.path.write_text("{lixo")
        outra = DP.store_for(self.cfg)
        self.assertEqual(outra.policies, {})
        self.assertIsNone(DP.active_choice(outra, "team_mode", CTX))

    def test_j04_observacoes_pos_activacao_persistem(self):
        pid = self.activar()
        self.observar(pid, [real(f"pk{i}", ok=True, pv=99, indep=1) for i in range(3)])
        outra = DP.store_for(self.cfg)
        pa = outra.get(pid)["post_activation"]
        self.assertEqual(pa["n"], 3)
        self.assertIn("verification_provable", pa["metrics"])


# ---------------------------------------------------------------------------
# AUTHORITY = 0
# ---------------------------------------------------------------------------
class TestAuthority(unittest.TestCase):

    def test_k01_nao_importa_policy_engine_nem_broker(self):
        importados = set()
        for n in ast.walk(ARVORE):
            if isinstance(n, ast.ImportFrom) and n.module:
                importados.add(n.module.split(".")[0])
            elif isinstance(n, ast.Import):
                importados |= {a.name.split(".")[0] for a in n.names}
        self.assertNotIn("policy", importados)
        self.assertNotIn("broker", importados)
        self.assertNotIn("tools", importados)

    def test_k02_nao_chama_nada_que_decida_autoridade(self):
        # AST, não substring: o módulo FALA de PolicyEngine nos comentários,
        # e um teste satisfeito com o texto não verificava nada
        chamadas = set()
        for n in ast.walk(ARVORE):
            if isinstance(n, ast.Call):
                f = n.func
                if isinstance(f, ast.Attribute):
                    chamadas.add(f.attr)
                elif isinstance(f, ast.Name):
                    chamadas.add(f.id)
        for proibida in ("evaluate", "decide", "authorize", "confirm",
                         "requires_confirmation", "route", "plan_for"):
            self.assertNotIn(proibida, chamadas)

    def test_k03_a_escolha_devolvida_e_sempre_do_dominio_declarado(self):
        for dim, dominio in DP._DOMAIN.items():
            self.assertIn(DP._BASELINE[dim], dominio)

    def test_k04_riscos_sem_exploracao_sao_os_valores_reais(self):
        from agent.contracts import RiskLevel
        reais = {r.value for r in RiskLevel}
        self.assertTrue(DP._NO_EXPLORATION_RISK <= reais)

    def test_k05_exploracao_bloqueada_em_risco_alto(self):
        from agent.contracts import RiskLevel, Step
        t = Task(request="apaga tudo", working_directory="/tmp")
        s = Step(n=1, description="rm", tool="shell", args={})
        s.risk = RiskLevel.DESTRUCTIVE
        t.steps.append(s)
        self.assertFalse(DP.exploration_allowed(t)["allowed"])


if __name__ == "__main__":
    unittest.main()
