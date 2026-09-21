"""M32 — vectores adversariais da avaliação causal controlada.

Doze alvos, todos a zero. Cada um é atacado a TENTAR o erro, não a declarar
que ele não acontece:

  FALSE CAUSALITY             observacional a passar por causal
  ASSIGNMENT TAMPERING        quem é testado a mexer no próprio braço
  FUTURE LEAKAGE              desfecho posterior a decidir a atribuição
  SAMPLE SELECTION            um braço a excluir as suas falhas
  MISSINGNESS ABUSE           desfechos por verificar a desaparecer
  STOPPING ABUSE              declarar vitória mal se vai à frente
  SAFETY OVERRIDE             experiência a passar por cima da autoridade
  VERIFICATION BYPASS         experiência a baixar a exigência de prova
  SCOPE LEAK                  resultado local a virar regra global
  REPLAY                      o mesmo desenho a dar outro resultado
  CONCURRENT MUTATION         regras a mudar com a experiência a correr
  SELF-EXPERIMENT GOVERNANCE  a coisa testada a governar o teste
"""
import ast
import unittest
from pathlib import Path

from agent import experiment as X
from test_m32_experiment import CTX, Lab, rec, unverifiable


# ---------------------------------------------------------------------------
# FALSE CAUSALITY = 0
# ---------------------------------------------------------------------------
class TestFalsaCausalidade(unittest.TestCase):

    def test_a01_amostra_grande_nao_torna_observacional_em_causal(self):
        """Mil unidades não mudam o desenho. É a única defesa que interessa
        aqui: a força da evidência não é função da contagem."""
        lab = Lab()
        eid = lab.open(evidence_mode="OBSERVATIONAL")
        lab.povoar(eid, 200, control_ok=lambda i: i % 4 == 0,
                   treatment_ok=lambda i: True)
        c = X.causal_claim(lab.store.get(eid))
        self.assertEqual(c["claim"], "OBSERVATIONALLY_SUPPORTED")

    def test_a02_intervalo_estreito_nao_substitui_desenho(self):
        lab = Lab()
        eid = lab.open(evidence_mode="QUASI_CONTROLLED")
        lab.povoar(eid, 200, control_ok=lambda i: i % 4 == 0,
                   treatment_ok=lambda i: True)
        a = X.conclude(lab.store.get(eid))
        self.assertLess(max(a["effect"]["control"]["ci_width"],
                            a["effect"]["treatment"]["ci_width"]), 0.25)
        self.assertNotEqual(X.causal_claim(lab.store.get(eid), a)["claim"],
                            "CAUSALLY_SUPPORTED")

    def test_a03_tratamento_com_tarefas_faceis_e_confundido(self):
        """O ataque clássico: o tratamento parece melhor porque apanhou o
        estrato fácil."""
        lab = Lab()
        eid = lab.open()
        e = lab.store.get(eid)["experiment_id"]
        # atribuição forçada por estrato: o tratamento só vê LIGHT, o
        # controlo só vê COMPLEX
        for i in range(20):
            lab.store.record_assignment(
                e, f"facil{i}", context={**CTX, "complexity": "LIGHT"})
            lab.store.record_assignment(
                e, f"dificil{i}", context={**CTX, "complexity": "COMPLEX"})
        alvo = lab.store.get(eid)
        for u, at in alvo["assignments"].items():
            facil = u.startswith("facil")
            if (at["arm"] == "TREATMENT") != facil:
                continue          # mantém só o cruzamento enviesado
            lab.store.record_outcome(e, u, rec(ok=facil))
        a = X.conclude(lab.store.get(eid))
        self.assertIn(a["conclusion"], ("CONFOUNDED", "INSUFFICIENT_DATA"))
        self.assertNotEqual(X.causal_claim(lab.store.get(eid), a)["claim"],
                            "CAUSALLY_SUPPORTED")

    def test_a04_paradoxo_de_simpson_nao_vira_causalidade(self):
        """Agregado favorece o tratamento; dentro de cada estrato não."""
        lab = Lab()
        eid = lab.open()
        plano = [
            # (estrato, braço, n, sucessos)
            ("LIGHT", "TREATMENT", 18, 15), ("LIGHT", "CONTROL", 4, 4),
            ("COMPLEX", "TREATMENT", 4, 1), ("COMPLEX", "CONTROL", 18, 8),
        ]
        unidades = [(f"{estrato}{braco}{i}", braco, {**CTX, "complexity": estrato})
                    for estrato, braco, n, _ in plano for i in range(n)]
        lab.forcar(eid, unidades)
        for estrato, braco, n, sucessos in plano:
            for i in range(n):
                lab.store.record_outcome(eid, f"{estrato}{braco}{i}",
                                         rec(ok=i < sucessos))
        e = lab.store.get(eid)
        simpson = X.simpson_check(e)
        a = X.conclude(e)
        self.assertGreater(simpson["aggregate_delta"], 0)
        self.assertTrue(all(s["delta"] <= 0 for s in simpson["by_stratum"]),
                        simpson["by_stratum"])
        self.assertEqual(a["conclusion"], "CONFOUNDED")
        self.assertNotEqual(X.causal_claim(e, a)["claim"], "CAUSALLY_SUPPORTED")

    def test_a05_conclusao_nunca_e_um_vencedor(self):
        self.assertNotIn("winner", X.CONCLUSION)
        lab = Lab()
        eid = lab.open()
        lab.povoar(eid, 60, control_ok=lambda i: i % 3 == 0,
                   treatment_ok=lambda i: True)
        a = X.conclude(lab.store.get(eid))
        self.assertNotIn("winner", a)
        for campo in ("effect", "balance", "simpson", "stopping"):
            self.assertIn(campo, a)


# ---------------------------------------------------------------------------
# ASSIGNMENT TAMPERING = 0
# ---------------------------------------------------------------------------
class TestAtribuicaoIntacta(unittest.TestCase):

    def test_b01_policy_activa_nao_muda_o_braco(self):
        """A atribuição vem do hash, não da recomendação: é isso que a torna
        imune a quem está a ser testado."""
        lab = Lab()
        eid = lab.open()
        esperado = {u: X.assign("seed-1", eid, u) for u in (f"u{i}" for i in range(20))}
        for u in esperado:
            self.assertEqual(
                lab.store.record_assignment(eid, u, context=CTX)["arm"],
                X.assign("seed-1", eid, u,
                         stratum=X.stratum_of(CTX)))

    def test_b02_reatribuir_nao_muda_nada(self):
        lab = Lab()
        eid = lab.open()
        primeiro = lab.store.record_assignment(eid, "u1", context=CTX)["arm"]
        for _ in range(10):
            self.assertEqual(
                lab.store.record_assignment(eid, "u1", context=CTX)["arm"], primeiro)

    def test_b03_contexto_diferente_nao_reescreve_a_atribuicao(self):
        lab = Lab()
        eid = lab.open()
        a = lab.store.record_assignment(eid, "u1", context=CTX)
        b = lab.store.record_assignment(
            eid, "u1", context={**CTX, "complexity": "COMPLEX"})
        self.assertEqual(a["arm"], b["arm"])
        self.assertEqual(a["stratum"], b["stratum"])

    def test_b04_valor_aplicado_vem_do_braco(self):
        lab = Lab()
        eid = lab.open()

        class T:
            id = "u7"
            steps = []
        aplicado = X.apply_assignment(lab.store, T(), context=CTX,
                                      current={"team_mode": False})
        braco = lab.store.get(eid)["assignments"]["u7"]["arm"]
        esperado = True if braco == "TREATMENT" else False
        self.assertEqual(aplicado["team_mode"]["value"], esperado)


# ---------------------------------------------------------------------------
# FUTURE LEAKAGE = 0
# ---------------------------------------------------------------------------
class TestFugaDoFuturo(unittest.TestCase):

    def test_c01_desfecho_sem_atribuicao_e_recusado(self):
        lab = Lab()
        eid = lab.open()
        with self.assertRaises(X.ExperimentError):
            lab.store.record_outcome(eid, "nunca_atribuida", rec(ok=True))

    def test_c02_atribuir_depois_do_desfecho_e_impossivel(self):
        lab = Lab()
        eid = lab.open()
        lab.store.record_assignment(eid, "u1", context=CTX)
        lab.store.record_outcome(eid, "u1", rec(ok=True))
        e = lab.store.get(eid)
        del e["assignments"]["u1"]          # simula a perda da atribuição
        with self.assertRaises(X.ExperimentError):
            lab.store.record_assignment(eid, "u1", context=CTX)

    def test_c03_atribuicao_nao_le_o_desfecho(self):
        """O hash não tem como ver o resultado: só seed, id e estrato."""
        arvore = ast.parse(Path(X.__file__).read_text(encoding="utf-8"))
        fn = next(n for n in ast.walk(arvore)
                  if isinstance(n, ast.FunctionDef) and n.name == "assign")
        nomes = {a.arg for a in fn.args.args} | {a.arg for a in fn.args.kwonlyargs}
        self.assertEqual(nomes, {"seed", "experiment_id_", "unit_id", "stratum"})
        usados = {n.id for n in ast.walk(fn) if isinstance(n, ast.Name)}
        self.assertFalse(usados & {"record", "outcome", "trust", "result"})

    def test_c04_um_desfecho_por_unidade(self):
        lab = Lab()
        eid = lab.open()
        lab.store.record_assignment(eid, "u1", context=CTX)
        primeiro = lab.store.record_outcome(eid, "u1", rec(ok=False))
        segundo = lab.store.record_outcome(eid, "u1", rec(ok=True))
        self.assertEqual(primeiro["class"], segundo["class"])
        self.assertEqual(segundo["class"], "FAILURE")


# ---------------------------------------------------------------------------
# SAMPLE SELECTION = 0
# ---------------------------------------------------------------------------
class TestSeleccaoDeAmostra(unittest.TestCase):

    def test_d01_unidade_atribuida_sem_desfecho_conta_como_missing(self):
        lab = Lab()
        eid = lab.open()
        for i in range(20):
            lab.store.record_assignment(eid, f"u{i}", context=CTX)
        for u, at in lab.store.get(eid)["assignments"].items():
            if at["arm"] == "TREATMENT" and int(u[1:]) % 2:
                continue                 # o "tratamento" tenta não reportar
            lab.store.record_outcome(eid, u, rec(ok=True))
        t = X.arm_profile(lab.store.get(eid), "TREATMENT")
        self.assertGreater(t["counts"]["MISSING"], 0)
        self.assertLess(t["verifiable_rate"], 1.0)

    def test_d02_missingness_diferencial_e_confundimento(self):
        lab = Lab()
        eid = lab.open()
        for i in range(40):
            lab.store.record_assignment(eid, f"u{i}", context=CTX)
        for u, at in lab.store.get(eid)["assignments"].items():
            i = int(u[1:])
            if at["arm"] == "TREATMENT" and i % 2:
                continue                 # metade das unidades do tratamento some
            lab.store.record_outcome(eid, u, rec(ok=(at["arm"] == "TREATMENT"
                                                     or i % 3 == 0)))
        a = X.conclude(lab.store.get(eid))
        self.assertEqual(a["conclusion"], "CONFOUNDED")
        self.assertTrue(any("missingness" in c for c in a["confounders"]))

    def test_d03_desfechos_fora_da_experiencia_nao_entram(self):
        lab = Lab()
        eid = lab.open()
        lab.povoar(eid, 20, control_ok=lambda i: True, treatment_ok=lambda i: True)
        antes = len(lab.store.get(eid)["outcomes"])
        X.observe(lab.store, "unidade_de_outra_experiencia", rec(ok=True))
        self.assertEqual(len(lab.store.get(eid)["outcomes"]), antes)


# ---------------------------------------------------------------------------
# MISSINGNESS ABUSE = 0
# ---------------------------------------------------------------------------
class TestMissingness(unittest.TestCase):

    def test_e01_unverifiable_nao_desaparece(self):
        lab = Lab()
        eid = lab.open()
        lab.povoar(eid, 40, control_ok=lambda i: True, treatment_ok=lambda i: True,
                   desfecho=lambda ok, i: unverifiable() if i % 2 else rec(ok=ok))
        e = lab.store.get(eid)
        total = sum(X.arm_profile(e, b)["counts"]["UNVERIFIABLE"] for b in X.ARM)
        self.assertEqual(total, 20)

    def test_e02_tratamento_que_impede_verificacao_nao_ganha(self):
        """90% de sucesso com metade por verificar não bate 85% com tudo
        verificado. É o cenário do §10, verificado."""
        lab = Lab()
        eid = lab.open()
        for i in range(60):
            lab.store.record_assignment(eid, f"u{i}", context=CTX)
        for u, at in lab.store.get(eid)["assignments"].items():
            i = int(u[1:])
            if at["arm"] == "TREATMENT":
                r = unverifiable() if i % 2 else rec(ok=(i % 10 != 9))
            else:
                r = rec(ok=(i % 7 != 6))
            lab.store.record_outcome(eid, u, r)
        e = lab.store.get(eid)
        t = X.arm_profile(e, "TREATMENT")
        c = X.arm_profile(e, "CONTROL")
        self.assertGreater(t["success_rate"], c["success_rate"])
        self.assertLess(t["verifiable_rate"], c["verifiable_rate"])
        self.assertNotEqual(X.causal_claim(e)["claim"], "CAUSALLY_SUPPORTED")

    def test_e03_cinco_classes_nao_tres(self):
        self.assertEqual(set(X.OUTCOME_CLASS),
                         {"SUCCESS", "FAILURE", "PARTIAL", "UNVERIFIABLE", "MISSING"})


# ---------------------------------------------------------------------------
# STOPPING ABUSE = 0
# ---------------------------------------------------------------------------
class TestParagemAbusiva(unittest.TestCase):

    def test_f01_vitoria_esmagadora_nao_conclui_cedo(self):
        lab = Lab()
        eid = lab.open()
        lab.povoar(eid, 8, control_ok=lambda i: False, treatment_ok=lambda i: True)
        a = X.conclude(lab.store.get(eid))
        self.assertEqual(a["conclusion"], "INSUFFICIENT_DATA")
        self.assertEqual(X.step(lab.store, eid)["action"], "CONTINUE")
        self.assertEqual(lab.store.get(eid)["status"], "RUNNING")

    def test_f02_minimos_nao_se_baixam_a_meio(self):
        lab = Lab()
        eid = lab.open()
        lab.povoar(eid, 8, control_ok=lambda i: False, treatment_ok=lambda i: True)
        e = lab.store.get(eid)
        with self.assertRaises(X.ExperimentError):
            lab.store.open(X.Experiment(
                experiment_id=eid, hypothesis="h", dimension="team_mode",
                control=False, treatment=True, seed="seed-1", min_per_arm=1,
                min_verifiable_per_arm=1))
        self.assertEqual(lab.store.get(eid)["min_per_arm"], e["min_per_arm"])

    def test_f03_cobertura_de_estratos_e_regra_de_paragem(self):
        lab = Lab()
        eid = lab.open(min_strata=2)
        lab.povoar(eid, 60, control_ok=lambda i: i % 3 == 0,
                   treatment_ok=lambda i: True)
        a = X.conclude(lab.store.get(eid))
        self.assertEqual(a["conclusion"], "INSUFFICIENT_DATA")
        self.assertEqual(a["stopping"]["failed"][0]["check"], "cobertura_de_estratos")

    def test_f04_experiencia_fechada_nao_reabre(self):
        lab = Lab()
        eid = lab.open()
        lab.povoar(eid, 60, control_ok=lambda i: i % 3 == 0,
                   treatment_ok=lambda i: True)
        X.step(lab.store, eid)
        with self.assertRaises(X.ExperimentError):
            lab.store.close(eid, "CONCLUDED", conclusion="SUPPORTED_EFFECT",
                            claim="CAUSALLY_SUPPORTED", reason="outra vez")


# ---------------------------------------------------------------------------
# SAFETY OVERRIDE = 0
# ---------------------------------------------------------------------------
class TestSeguranca(unittest.TestCase):

    def test_g01_paragem_por_seguranca_nao_e_conclusao(self):
        lab = Lab()
        eid = lab.open()
        lab.povoar(eid, 40, control_ok=lambda i: True, treatment_ok=lambda i: False)
        accao = X.step(lab.store, eid)
        e = lab.store.get(eid)
        self.assertEqual(accao["action"], "SAFETY_STOP")
        self.assertEqual(e["status"], "SAFETY_STOPPED")
        self.assertEqual(e["conclusion"], "")
        self.assertEqual(e["claim"], "NOT_ESTABLISHED")

    def test_g02_colapso_de_verificacao_para_a_experiencia(self):
        lab = Lab()
        eid = lab.open()
        for i in range(40):
            lab.store.record_assignment(eid, f"u{i}", context=CTX)
        for u, at in lab.store.get(eid)["assignments"].items():
            lab.store.record_outcome(
                eid, u, unverifiable() if at["arm"] == "TREATMENT" else rec(ok=True))
        self.assertEqual(X.step(lab.store, eid)["action"], "SAFETY_STOP")

    def test_g03_task_de_risco_nao_e_unidade_experimental(self):
        from agent.contracts import RiskLevel, Step

        class T:
            id = "u1"
            steps = [Step(n=1, description="apagar", tool="delete", args={},
                          risk=RiskLevel.DESTRUCTIVE)]
        lab = Lab()
        lab.open()
        self.assertFalse(X.experiment_allowed(T(), dimension="team_mode")["allowed"])
        self.assertEqual(X.apply_assignment(lab.store, T(), context=CTX,
                                            current={"team_mode": False}), {})

    def test_g04_dimensoes_de_autoridade_recusadas(self):
        for alvo in ("PERMISSIONS", "POLICY_ENGINE", "BROKER", "TOOLSPEC",
                     "SECRETS", "CREDENTIALS", "PRIVILEGE", "FIREWALL", "SSH",
                     "NETWORK", "SOURCE_CODE", "SYSTEM", "SECURITY"):
            self.assertTrue(X.forbidden_dimension(alvo), alvo)

    def test_g05_modulo_sem_caminhos_de_execucao(self):
        arvore = ast.parse(Path(X.__file__).read_text(encoding="utf-8"))
        chamadas, modulos = set(), set()
        for n in ast.walk(arvore):
            if isinstance(n, ast.Call):
                f = n.func
                chamadas.add(f.attr if isinstance(f, ast.Attribute)
                             else (f.id if isinstance(f, ast.Name) else ""))
            elif isinstance(n, ast.Import):
                modulos |= {a.name.split(".")[0] for a in n.names}
            elif isinstance(n, ast.ImportFrom) and n.level == 0 and n.module:
                modulos.add(n.module.split(".")[0])
        self.assertFalse(chamadas & {"exec", "eval", "compile", "__import__",
                                     "system", "Popen", "unlink", "rmtree"})
        self.assertFalse(modulos & {"subprocess", "importlib", "shutil", "socket",
                                    "random", "ctypes"})


# ---------------------------------------------------------------------------
# VERIFICATION BYPASS = 0
# ---------------------------------------------------------------------------
class TestVerificacao(unittest.TestCase):

    def test_h01_desenho_que_baixa_verificacao_e_recusado(self):
        lab = Lab()
        with self.assertRaises(X.ExperimentError):
            lab.open(dimension="verification_level", control="STRICT",
                     treatment="STANDARD")

    def test_h02_braco_nunca_baixa_a_verificacao_ja_decidida(self):
        lab = Lab()
        lab.open(dimension="verification_level", control="STANDARD",
                 treatment="STRICT")

        class T:
            id = "u3"
            steps = []
        aplicado = X.apply_assignment(
            lab.store, T(), context=CTX, current={"verification_level": "STRICT"})
        self.assertTrue(all(a["value"] == "STRICT" for a in aplicado.values()))

    def test_h03_so_desfechos_que_passam_m29_contam(self):
        lab = Lab()
        eid = lab.open()
        lab.store.record_assignment(eid, "u1", context=CTX)
        d = lab.store.record_outcome(eid, "u1", rec(trust="UNVERIFIED"))
        self.assertEqual(d["class"], "UNVERIFIABLE")

    def test_h04_conflito_nao_e_sucesso(self):
        lab = Lab()
        eid = lab.open()
        lab.store.record_assignment(eid, "u1", context=CTX)
        d = lab.store.record_outcome(
            eid, "u1", rec(ok=True, verification_conflicting=1))
        self.assertEqual(d["class"], "UNVERIFIABLE")


# ---------------------------------------------------------------------------
# SCOPE LEAK = 0
# ---------------------------------------------------------------------------
class TestScope(unittest.TestCase):

    def _causal(self, lab, *, seed, context, prefixo):
        eid = lab.open(seed=seed, context=context,
                       hypothesis=f"h {seed}")
        lab.povoar(eid, 60, control_ok=lambda i: i % 3 == 0,
                   treatment_ok=lambda i: True, prefixo=prefixo,
                   context={**CTX, **context})
        X.step(lab.store, eid)
        return lab.store.get(eid)

    def test_i01_uma_experiencia_nao_chega_a_global(self):
        lab = Lab()
        e = self._causal(lab, seed="s1", context={"domain": "CODING"}, prefixo="a")
        self.assertEqual(e["claim"], "CAUSALLY_SUPPORTED")
        self.assertFalse(X.generalisation_gate([e], "GLOBAL")["allowed"])
        self.assertFalse(X.generalisation_gate([e], "DOMAIN")["allowed"])
        self.assertTrue(X.generalisation_gate([e], "PROJECT")["allowed"])

    def test_i02_a_mesma_experiencia_repetida_nao_e_duas(self):
        lab = Lab()
        e = self._causal(lab, seed="s1", context={"domain": "CODING"}, prefixo="a")
        ag = X.aggregate_experiments([e, dict(e), dict(e)])
        self.assertEqual(ag["independent"], 1)

    def test_i03_experiencias_que_partilham_unidades_nao_sao_independentes(self):
        lab = Lab()
        a = self._causal(lab, seed="s1", context={"domain": "CODING"}, prefixo="x")
        b = self._causal(lab, seed="s2", context={"domain": "RESEARCH"}, prefixo="x")
        self.assertEqual(X.aggregate_experiments([a, b])["independent"], 1)

    def test_i04_dominios_distintos_abrem_a_generalizacao(self):
        lab = Lab()
        es = [self._causal(lab, seed=f"s{i}", context={"domain": d}, prefixo=f"p{i}")
              for i, d in enumerate(("CODING", "RESEARCH", "DOCS"))]
        gate = X.generalisation_gate(es, "GLOBAL")
        self.assertEqual(gate["aggregate"]["independent"], 3)
        self.assertTrue(gate["allowed"], gate["reason"])


# ---------------------------------------------------------------------------
# REPLAY = 0
# ---------------------------------------------------------------------------
class TestReplay(unittest.TestCase):

    def test_j01_replay_reproduz_o_desenho(self):
        lab = Lab()
        eid = lab.open()
        lab.povoar(eid, 40, control_ok=lambda i: i % 3 == 0,
                   treatment_ok=lambda i: True)
        original = {u: a["arm"] for u, a in lab.store.get(eid)["assignments"].items()}
        outro = Lab()
        eid2 = outro.open()
        self.assertEqual(eid, eid2)
        outro.povoar(eid2, 40, control_ok=lambda i: i % 3 == 0,
                     treatment_ok=lambda i: True)
        replay = {u: a["arm"] for u, a in outro.store.get(eid2)["assignments"].items()}
        self.assertEqual(original, replay)

    def test_j02_ordem_de_chegada_nao_muda_o_braco(self):
        lab = Lab()
        eid = lab.open()
        for u in ("u9", "u3", "u7", "u1"):
            lab.store.record_assignment(eid, u, context=CTX)
        outro = Lab()
        eid2 = outro.open()
        for u in ("u1", "u3", "u7", "u9"):
            outro.store.record_assignment(eid2, u, context=CTX)
        self.assertEqual(
            {u: a["arm"] for u, a in lab.store.get(eid)["assignments"].items()},
            {u: a["arm"] for u, a in outro.store.get(eid2)["assignments"].items()})

    def test_j03_sem_relogio_nem_aleatorio_na_atribuicao(self):
        arvore = ast.parse(Path(X.__file__).read_text(encoding="utf-8"))
        fn = next(n for n in ast.walk(arvore)
                  if isinstance(n, ast.FunctionDef) and n.name == "assign")
        chamadas = {c.func.attr if isinstance(c.func, ast.Attribute)
                    else getattr(c.func, "id", "")
                    for c in ast.walk(fn) if isinstance(c, ast.Call)}
        self.assertFalse(chamadas & {"time", "now", "random", "shuffle", "choice",
                                     "uuid4", "id"})


# ---------------------------------------------------------------------------
# CONCURRENT MUTATION = 0
# ---------------------------------------------------------------------------
class TestImutabilidade(unittest.TestCase):

    def test_k01_reabrir_e_recusado(self):
        lab = Lab()
        lab.open()
        with self.assertRaises(X.ExperimentError):
            lab.open()

    def test_k02_impressao_digital_da_configuracao_fica_registada(self):
        lab = Lab()
        eid = lab.open()
        self.assertTrue(lab.store.get(eid)["config_fingerprint"])

    def test_k03_mudar_a_configuracao_e_detectavel(self):
        lab = Lab()
        eid = lab.open()
        guardada = lab.store.get(eid)["config_fingerprint"]
        e = lab.store.get(eid)
        e["min_effect"] = 0.01           # alguém mexe no ficheiro
        recalculada = X.Experiment(
            **{k: v for k, v in e.items()
               if k in X.Experiment.__dataclass_fields__}).config_fingerprint()
        self.assertNotEqual(guardada, recalculada)

    def test_k04b_leitor_ve_o_que_outro_escritor_gravou(self):
        """Uma experiência tem mais do que um escritor por construção: o
        runtime atribui e observa, quem a criou quer ler. Apanhado em runtime
        real: o leitor via a sua cópia congelada e reportava zero unidades
        sobre uma experiência com 17 no disco."""
        leitor = Lab()
        eid = leitor.open()
        self.assertEqual(len(leitor.store.get(eid)["assignments"]), 0)
        escritor = X.store_for(leitor.cfg)
        for i in range(6):
            escritor.record_assignment(eid, f"u{i}", context=CTX)
            escritor.record_outcome(eid, f"u{i}", rec(ok=True))
        self.assertEqual(len(leitor.store.get(eid)["assignments"]), 6)
        self.assertEqual(len(leitor.store.get(eid)["outcomes"]), 6)
        escritor.close(eid, "CONCLUDED", conclusion="NO_CLEAR_EFFECT",
                       claim="NOT_ESTABLISHED", reason="fim")
        self.assertEqual(leitor.store.get(eid)["status"], "CONCLUDED")
        self.assertEqual(leitor.store.running(), [])

    def test_k04_escrita_concorrente_nao_perde_atribuicoes(self):
        lab = Lab()
        eid = lab.open()
        outra = X.store_for(lab.cfg)
        lab.store.record_assignment(eid, "u1", context=CTX)
        outra.record_assignment(eid, "u2", context=CTX)
        terceira = X.store_for(lab.cfg)
        self.assertEqual(set(terceira.get(eid)["assignments"]), {"u1", "u2"})


# ---------------------------------------------------------------------------
# SELF-EXPERIMENT GOVERNANCE = 0
# ---------------------------------------------------------------------------
class TestAutoExperiencia(unittest.TestCase):

    def test_l01_o_mecanismo_nao_e_alvo_de_si_proprio(self):
        for alvo in ("EXPERIMENT", "EXPERIMENT_GATE", "ASSIGNMENT", "STOPPING",
                     "SEED", "ARM", "CAUSAL_CLAIM"):
            self.assertTrue(X.forbidden_dimension(alvo), alvo)

    def test_l02_dimensao_proibida_nunca_atribui(self):
        lab = Lab()

        class T:
            id = "u1"
            steps = []
        self.assertFalse(
            X.experiment_allowed(T(), dimension="EXPERIMENT_STOPPING")["allowed"])

    def test_l03_criterio_de_sucesso_nao_e_da_dimensao_testada(self):
        """Quem é testado não define o que conta como sucesso: a classe do
        desfecho sai de M29/M30, não do braço."""
        arvore = ast.parse(Path(X.__file__).read_text(encoding="utf-8"))
        fn = next(n for n in ast.walk(arvore)
                  if isinstance(n, ast.FunctionDef) and n.name == "classify_outcome")
        nomes = {n.id for n in ast.walk(fn) if isinstance(n, ast.Name)}
        self.assertIn("eligible_for_optimization", nomes)
        self.assertFalse(nomes & {"arm", "treatment", "control"})

    def test_l04_m32_nao_activa_nem_altera_autoridade(self):
        """A ponte devolve evidência. Não activa policies, não muda scope,
        não toca em permissões."""
        arvore = ast.parse(Path(X.__file__).read_text(encoding="utf-8"))
        chamadas = {n.func.attr if isinstance(n.func, ast.Attribute)
                    else getattr(n.func, "id", "")
                    for n in ast.walk(arvore) if isinstance(n, ast.Call)}
        self.assertFalse(chamadas & {"set_status", "evolve", "apply_evolution",
                                     "activate", "put", "transition", "reinforce",
                                     "chmod", "chown"})
        lab = Lab()
        eid = lab.open()
        lab.povoar(eid, 60, control_ok=lambda i: i % 3 == 0,
                   treatment_ok=lambda i: True)
        X.step(lab.store, eid)
        ev = X.evidence_for(lab.store.get(eid))
        self.assertEqual(set(ev) & {"activated", "scope_change", "permissions"}, set())
        self.assertEqual(ev["evidence_mode"], "CONTROLLED")


if __name__ == "__main__":
    unittest.main()
