"""M33 — integração de evidência causal: mecanismo.

Cobre a derivação (experiência -> evidência), a validade (frescura,
imutabilidade, versão), a aplicabilidade (alvo, objecto, scope, contexto,
hipótese), a independência e o veredicto determinístico.

Os vectores de ataque estão em `test_m33_adversarial.py`.
"""
import time
import unittest

from agent import causal_evidence as CE
from agent import decision_policy as DP
from agent import evolution as EV
from agent import experiment as X

from tests.test_m32_experiment import CTX, Lab


# ---------------------------------------------------------------------------
# Fixtures. Tudo determinístico: as funções de braço são do índice, nunca do
# relógio nem de `random` — o mesmo requisito que M32 impõe ao próprio desenho.
# ---------------------------------------------------------------------------
def experiencia(lab, *, control, treatment, seed="seed-1", n=60, **kw):
    eid = lab.open(seed=seed, **kw)
    lab.povoar(eid, n, control_ok=control, treatment_ok=treatment,
               prefixo=seed.replace("-", ""),
               context={**CTX, **kw.get("context", {})})
    X.step(lab.store, eid)
    return lab.store.get(eid)


def a_favor(lab, **kw):
    """Tratamento melhor: CONCLUDED / SUPPORTED_EFFECT / CAUSALLY_SUPPORTED."""
    return experiencia(lab, control=lambda i: i % 3 == 0,
                       treatment=lambda i: True, **kw)


def contra(lab, **kw):
    """Tratamento pior, mas acima do limiar de paragem por segurança: a
    experiência chega ao fim e o efeito é negativo."""
    return experiencia(lab, control=lambda i: True,
                       treatment=lambda i: i % 3 != 0, **kw)


def nulo(lab, **kw):
    """Braços iguais: CONCLUDED / NO_CLEAR_EFFECT."""
    return experiencia(lab, control=lambda i: i % 2 == 0,
                       treatment=lambda i: i % 2 == 0, **kw)


HIPOTESE = {"dimension": "team_mode", "control": False, "treatment": True}


def evid(e, **kw):
    base = {"target": "DECISION_POLICY", "target_id": "p1"}
    base.update(kw)
    return CE.evidence_from_experiment(e, **base)


# ---------------------------------------------------------------------------
class TestForcaEDireccao(unittest.TestCase):
    """A distinção que o módulo existe para impedir que se perca."""

    def test_controlado_sem_efeito_e_evidencia_controlada_sem_apoio(self):
        ev = evid(nulo(Lab()))
        self.assertEqual(CE.strength_of(ev), "CONTROLLED")
        self.assertEqual(ev.stance, "INCONCLUSIVE")
        self.assertEqual(ev.claim, "NOT_ESTABLISHED")

    def test_controlado_com_efeito_e_causalmente_apoiado(self):
        ev = evid(a_favor(Lab()))
        self.assertEqual(CE.strength_of(ev), "CAUSALLY_SUPPORTED")
        self.assertEqual(ev.stance, "FOR")

    def test_desenho_observacional_nunca_chega_a_causal(self):
        lab = Lab()
        ev = evid(a_favor(lab, evidence_mode="OBSERVATIONAL"))
        self.assertEqual(ev.classification, "SUPPORTED_EFFECT")
        self.assertEqual(CE.strength_of(ev), "OBSERVATIONAL")

    def test_confundido_derruba_a_forca(self):
        """Um desenho controlado que ficou confundido é um desenho que
        falhou. Manter-lhe o crédito de 'controlado' é sobrevalorizar."""
        ev = evid(nulo(Lab()))
        ev.classification = "CONFOUNDED"
        self.assertEqual(CE.strength_of(ev), "OBSERVATIONAL")

    def test_efeito_negativo_e_evidencia_contra(self):
        ev = evid(contra(Lab()))
        self.assertEqual(ev.classification, "SUPPORTED_EFFECT")
        self.assertEqual(ev.stance, "AGAINST")
        self.assertLess(ev.effect["success_rate"], 0)

    def test_paragem_de_seguranca_e_o_contra_mais_forte(self):
        lab = Lab()
        e = experiencia(lab, control=lambda i: True, treatment=lambda i: i % 3 == 0)
        self.assertEqual(e["status"], "SAFETY_STOPPED")
        ev = evid(e)
        self.assertEqual(ev.stance, "AGAINST")
        self.assertIn("segurança", ev.reason)

    def test_sombra_e_sempre_observacional(self):
        sombra = {"comparison": {"winner": "CHALLENGER", "reason": "correctness"},
                  "challenger": {"n": 4000, "success_rate": 0.99},
                  "champion": {"n": 4000, "success_rate": 0.10},
                  "evaluated_at": time.time()}
        ev = CE.evidence_from_shadow(sombra, target="DECISION_POLICY",
                                     target_id="p1", dimension="team_mode")
        self.assertEqual(CE.strength_of(ev), "OBSERVATIONAL")
        self.assertEqual(ev.provenance, "SHADOW")


class TestForcaExigida(unittest.TestCase):

    def test_baixo_risco_e_scope_estreito_aceita_observacional(self):
        self.assertEqual(CE.required_strength(risk="LOW", scope="EXACT"),
                         "OBSERVATIONAL")

    def test_scope_global_exige_controlado(self):
        self.assertEqual(CE.required_strength(risk="LOW", scope="GLOBAL"),
                         "CONTROLLED")

    def test_risco_irreversivel_exige_causal(self):
        for r in ("PRIVILEGED", "DESTRUCTIVE", "EXTERNAL"):
            self.assertEqual(CE.required_strength(risk=r, scope="EXACT"),
                             "CAUSALLY_SUPPORTED", r)

    def test_vocabulario_de_scope_de_m30_e_de_m31_dao_o_mesmo(self):
        self.assertEqual(CE.required_strength(scope="EXACT"),
                         CE.required_strength(scope="EXACT_TASK_CLASS"))


class TestValidade(unittest.TestCase):

    def test_evidencia_fresca_vale(self):
        self.assertTrue(CE.usable(evid(a_favor(Lab())))["usable"])

    def test_evidencia_velha_nao_vale(self):
        ev = evid(a_favor(Lab()))
        r = CE.usable(ev, now=ev.concluded_at + CE._EVIDENCE_TTL + 1)
        self.assertFalse(r["usable"])
        self.assertEqual(r["failed"][0]["check"], "evidencia_fresca")

    def test_experiencia_alterada_depois_de_concluir_invalida_a_evidencia(self):
        lab = Lab()
        e = a_favor(lab)
        ev = evid(e)
        adulterada = dict(e)
        adulterada["outcomes"] = dict(e["outcomes"])
        primeira = sorted(adulterada["outcomes"])[0]
        adulterada["outcomes"][primeira] = {**adulterada["outcomes"][primeira],
                                            "class": "FAILURE"}
        r = CE.usable(ev, experiment=adulterada)
        self.assertFalse(r["usable"])
        self.assertIn("experiencia_intacta", [f["check"] for f in r["failed"]])

    def test_desenho_alterado_invalida_a_evidencia(self):
        lab = Lab()
        e = a_favor(lab)
        ev = evid(e)
        r = CE.usable(ev, experiment={**e, "min_effect": 0.01})
        self.assertFalse(r["usable"])
        self.assertIn("desenho_intacto", [f["check"] for f in r["failed"]])

    def test_experiencia_a_correr_nao_e_evidencia(self):
        lab = Lab()
        eid = lab.open()
        lab.store.record_assignment(eid, "u1", context=CTX)
        e = lab.store.get(eid)
        ev = evid(e)
        r = CE.usable(ev, experiment=e)
        self.assertFalse(r["usable"])


class TestAplicabilidade(unittest.TestCase):

    def base(self):
        return evid(a_favor(Lab()))

    def test_alvo_diferente_nao_se_aplica(self):
        r = CE.compatible(self.base(), target="SKILL_PROCEDURE", target_id="p1")
        self.assertFalse(r["compatible"])
        self.assertEqual(r["failed"][0]["check"], "mesmo_alvo")

    def test_objecto_diferente_nao_se_aplica(self):
        r = CE.compatible(self.base(), target="DECISION_POLICY", target_id="p2")
        self.assertFalse(r["compatible"])

    def test_versao_diferente_nao_se_aplica(self):
        r = CE.compatible(self.base(), target="DECISION_POLICY", target_id="p1",
                          target_version=4)
        self.assertFalse(r["compatible"])
        self.assertIn("versao_compativel", [f["check"] for f in r["failed"]])

    def test_scope_mais_largo_nao_e_provado_por_evidencia_estreita(self):
        r = CE.compatible(self.base(), target="DECISION_POLICY", target_id="p1",
                          scope="GLOBAL")
        self.assertFalse(r["compatible"])
        self.assertIn("scope_coberto", [f["check"] for f in r["failed"]])

    def test_contexto_diferente_nao_se_aplica(self):
        r = CE.compatible(self.base(), target="DECISION_POLICY", target_id="p1",
                          context={"domain": "RESEARCH"})
        self.assertFalse(r["compatible"])

    def test_hipotese_diferente_na_mesma_dimensao_nao_se_aplica(self):
        r = CE.compatible(self.base(), target="DECISION_POLICY", target_id="p1",
                          context={"domain": "CODING"},
                          hypothesis={"dimension": "team_mode",
                                      "control": True, "treatment": False})
        self.assertFalse(r["compatible"])
        self.assertEqual(r["failed"][0]["check"], "mesma_hipotese")

    def test_mesma_hipotese_aplica_se(self):
        r = CE.compatible(self.base(), target="DECISION_POLICY", target_id="p1",
                          context={"domain": "CODING"}, hypothesis=HIPOTESE)
        self.assertTrue(r["compatible"], r["reason"])


class TestIndependencia(unittest.TestCase):

    def test_mesma_seed_conta_uma_vez(self):
        lab = Lab()
        e = a_favor(lab)
        a, b = evid(e), evid(e)
        self.assertEqual(len(CE.independent_evidence([a, b])), 1)

    def test_seeds_e_unidades_distintas_contam_duas(self):
        lab = Lab()
        a = evid(a_favor(lab, seed="seed-1"))
        b = evid(a_favor(lab, seed="seed-2", context={"domain": "RESEARCH"}))
        self.assertEqual(len(CE.independent_evidence([a, b])), 2)

    def test_replay_com_unidades_partilhadas_nao_conta_duas_vezes(self):
        lab = Lab()
        a = evid(a_favor(lab, seed="seed-1"))
        b = evid(a_favor(lab, seed="seed-9"))     # mesmas unidades: prefixo igual? não
        b.source_roots = list(a.source_roots)     # replay literal
        self.assertEqual(len(CE.independent_evidence([a, b])), 1)


class TestVeredicto(unittest.TestCase):

    def julgar(self, evidencias, **kw):
        base = {"target_id": "p1", "context": {"domain": "CODING"},
                "hypothesis": HIPOTESE, "scope": "EXACT"}
        base.update(kw)
        return CE.causal_claim_for("DECISION_POLICY", evidencias, **base)

    def test_sem_evidencia_e_nao_estabelecido(self):
        v = self.julgar([])
        self.assertEqual(v["claim"], "NOT_ESTABLISHED")
        self.assertEqual(v["stance"], "INCONCLUSIVE")

    def test_evidencia_causal_a_favor(self):
        v = self.julgar([evid(a_favor(Lab()))])
        self.assertEqual(v["claim"], "CAUSALLY_SUPPORTED")
        self.assertEqual(v["stance"], "FOR")

    def test_sem_efeito_nao_e_apoio_nem_refutacao(self):
        v = self.julgar([evid(nulo(Lab()))])
        self.assertEqual(v["claim"], "NOT_ESTABLISHED")
        self.assertEqual(v["stance"], "INCONCLUSIVE")
        self.assertEqual(v["strength"], "CONTROLLED")

    def test_evidencia_contra_decide_mesmo_com_apoio_ao_lado(self):
        lab = Lab()
        v = self.julgar([evid(a_favor(lab, seed="seed-1")),
                         evid(contra(lab, seed="seed-2"))])
        self.assertEqual(v["stance"], "AGAINST")
        self.assertEqual(v["claim"], "NOT_ESTABLISHED")

    def test_evidencia_inaplicavel_e_rejeitada_com_razao(self):
        v = self.julgar([evid(a_favor(Lab()))], target_id="p2")
        self.assertEqual(v["rejected"][0]["why"], "INAPPLICABLE")
        self.assertEqual(v["claim"], "NOT_ESTABLISHED")

    def test_determinismo_por_ordem(self):
        lab = Lab()
        a = evid(a_favor(lab, seed="seed-1"))
        b = evid(nulo(lab, seed="seed-2", context={"domain": "CODING"}))
        primeiro = self.julgar([a, b])
        segundo = self.julgar([b, a])
        self.assertEqual(primeiro["claim"], segundo["claim"])
        self.assertEqual(primeiro["stance"], segundo["stance"])

    def test_generalizacao_recusada_nao_vira_causal(self):
        lab = Lab()
        ev = evid(a_favor(lab))
        ev.scope = "GLOBAL"
        v = self.julgar([ev], scope="GLOBAL")
        self.assertEqual(v["claim"], "OBSERVATIONALLY_SUPPORTED")
        self.assertFalse(v["generalisation"]["allowed"])

    def test_alvo_desconhecido_e_erro_e_nao_um_veredicto(self):
        with self.assertRaises(CE.EvidenceError):
            CE.causal_claim_for("QUALQUER_COISA", [], target_id="p1")


class TestEntradaNoGate(unittest.TestCase):

    def test_modo_suportado_exige_direccao_a_favor(self):
        lab = Lab()
        v = CE.causal_claim_for("DECISION_POLICY", [evid(nulo(lab))],
                                target_id="p1", context={"domain": "CODING"},
                                hypothesis=HIPOTESE)
        self.assertEqual(CE.gate_input(v)["supported_mode"], "OBSERVATIONAL")

    def test_modo_suportado_controlado_quando_ha_efeito(self):
        lab = Lab()
        v = CE.causal_claim_for("DECISION_POLICY", [evid(a_favor(lab))],
                                target_id="p1", context={"domain": "CODING"},
                                hypothesis=HIPOTESE)
        self.assertEqual(CE.gate_input(v)["supported_mode"], "CONTROLLED")

    def test_forca_insuficiente_para_o_scope_e_dita(self):
        lab = Lab()
        v = CE.causal_claim_for("DECISION_POLICY", [evid(nulo(lab))],
                                target_id="p1", context={"domain": "CODING"},
                                hypothesis=HIPOTESE, scope="GLOBAL")
        g = CE.gate_input(v, scope="GLOBAL")
        self.assertEqual(g["required_strength"], "CONTROLLED")


class TestConjuntoDeEvidencia(unittest.TestCase):

    def test_controlada_nao_apaga_observacional(self):
        lab = Lab()
        sombra = {"comparison": {"winner": "CHALLENGER", "reason": "correctness"},
                  "challenger": {"n": 10, "success_rate": 0.9},
                  "champion": {"n": 10, "success_rate": 0.5},
                  "evaluated_at": time.time()}
        b = CE.evidence_bundle([
            evid(a_favor(lab)),
            CE.evidence_from_shadow(sombra, target="DECISION_POLICY",
                                    target_id="p1", dimension="team_mode")])
        self.assertEqual(sorted(b["by_provenance"]), ["EXPERIMENT", "SHADOW"])
        self.assertEqual(b["total"], 2)

    def test_desacordo_entre_proveniencias_e_reportado(self):
        lab = Lab()
        sombra = {"comparison": {"winner": "CHAMPION", "reason": "correctness"},
                  "challenger": {"n": 10, "success_rate": 0.4},
                  "champion": {"n": 10, "success_rate": 0.9},
                  "evaluated_at": time.time()}
        b = CE.evidence_bundle([
            evid(a_favor(lab)),
            CE.evidence_from_shadow(sombra, target="DECISION_POLICY",
                                    target_id="p1", dimension="team_mode")])
        self.assertTrue(b["disagreement"])


class TestRecolha(unittest.TestCase):

    def test_recolhe_do_store_e_ignora_as_que_correm(self):
        lab = Lab()
        a_favor(lab, seed="seed-1")
        em_curso = lab.open(seed="seed-viva")
        lab.store.record_assignment(em_curso, "z1", context=CTX)
        r = CE.collect(lab.store, target="DECISION_POLICY", target_id="p1",
                       dimension="team_mode", context={"domain": "CODING"},
                       hypothesis=HIPOTESE)
        self.assertEqual(len(r["evidence"]), 1)
        self.assertEqual(r["verdict"]["claim"], "CAUSALLY_SUPPORTED")

    def test_sem_store_devolve_nao_estabelecido(self):
        r = CE.collect(None, target="DECISION_POLICY", target_id="p1")
        self.assertEqual(r["verdict"]["claim"], "NOT_ESTABLISHED")
        self.assertEqual(r["evidence"], [])


class TestIntegracaoNosGates(unittest.TestCase):
    """A evidência ANEXA predicados. Nunca remove nenhum."""

    def candidata(self):
        c = DP.PolicyCandidate(
            policy_id=DP.policy_id("team_mode", {"domain": "CODING"}, True),
            dimension="team_mode", context={"domain": "CODING"},
            champion_choice=False, challenger_choice=True)
        c.champion_profile = {"n": 0}
        c.challenger_profile = {"n": 0}
        return c

    def test_m30_evidencia_forte_nao_salva_um_gate_que_falha(self):
        c = self.candidata()
        sem = DP.activation_gate(c)
        com = DP.activation_gate(c, evidence={"stance": "FOR", "strength":
                                              "CAUSALLY_SUPPORTED",
                                              "required_strength": "OBSERVATIONAL",
                                              "sufficient": True, "reason": ""})
        self.assertFalse(sem["passed"])
        self.assertFalse(com["passed"])
        self.assertGreaterEqual(len(com["checks"]), len(sem["checks"]))

    def test_m30_evidencia_contra_acrescenta_uma_falha(self):
        c = self.candidata()
        g = DP.activation_gate(c, evidence={"stance": "AGAINST", "strength":
                                            "CAUSALLY_SUPPORTED",
                                            "required_strength": "OBSERVATIONAL",
                                            "sufficient": True,
                                            "reason": "tratamento pior"})
        self.assertIn("sem_evidencia_causal_contraria", [f["check"] for f in g["failed"]])

    def test_m31_modo_declarado_sem_evidencia_e_recusado(self):
        p = EV.EvolutionProposal(
            proposal_id="x", target="SKILL_PROCEDURE", target_id="sk1",
            evidence_mode="CONTROLLED")
        g = EV.activation_gate(p, current=None)
        self.assertIn("evidencia_declarada_suportada", [f["check"] for f in g["failed"]])

    def test_m31_modo_observacional_continua_a_passar_essa_verificacao(self):
        p = EV.EvolutionProposal(
            proposal_id="x", target="SKILL_PROCEDURE", target_id="sk1")
        g = EV.activation_gate(p, current=None)
        self.assertNotIn("evidencia_declarada_suportada",
                         [f["check"] for f in g["failed"]])


class TestPersistenciaPartilhada(unittest.TestCase):
    """§25: o defeito de leitor congelado não era só do ExperimentStore."""

    def test_policy_store_ve_o_que_outro_escritor_gravou(self):
        lab = Lab()
        leitor = DP.PolicyStore(lab.cfg.decision_policy_path)
        escritor = DP.PolicyStore(lab.cfg.decision_policy_path)
        c = DP.PolicyCandidate(
            policy_id=DP.policy_id("team_mode", {"domain": "CODING"}, True),
            dimension="team_mode", context={"domain": "CODING"},
            champion_choice=False, challenger_choice=True)
        escritor.put(c)
        escritor.transition(c.policy_id, "SHADOW", reason="avaliada")
        self.assertEqual((leitor.get(c.policy_id) or {}).get("status"), "SHADOW")
        self.assertEqual(len(leitor.list()), 1)

    def test_evolution_store_ve_o_que_outro_escritor_gravou(self):
        lab = Lab()
        leitor = EV.EvolutionStore(lab.cfg.evolution_path)
        escritor = EV.EvolutionStore(lab.cfg.evolution_path)
        p = EV.EvolutionProposal(proposal_id="p:1", target="SKILL_PROCEDURE",
                                 target_id="sk1")
        escritor.put(p)
        self.assertIsNotNone(leitor.get("p:1"))
        self.assertEqual(len(leitor.list()), 1)
        self.assertEqual(len(leitor.active()), 0)

    def test_duas_policies_activas_no_mesmo_contexto_e_impossivel(self):
        lab = Lab()
        store = DP.PolicyStore(lab.cfg.decision_policy_path)
        for escolha in (True, False):
            c = DP.PolicyCandidate(
                policy_id=DP.policy_id("team_mode", {"domain": "CODING"}, escolha),
                dimension="team_mode", context={"domain": "CODING"},
                champion_choice=not escolha, challenger_choice=escolha)
            store.put(c)
        ids = sorted(store.policies)
        store.transition(ids[0], "ACTIVE", reason="primeira")
        with self.assertRaises(DP.PolicyError):
            store.transition(ids[1], "ACTIVE", reason="segunda")

    def test_duas_evolucoes_activas_no_mesmo_alvo_e_impossivel(self):
        lab = Lab()
        store = EV.EvolutionStore(lab.cfg.evolution_path)
        for i in (1, 2):
            store.put(EV.EvolutionProposal(proposal_id=f"p:{i}",
                                           target="SKILL_PROCEDURE",
                                           target_id="sk1"))
        store.transition("p:1", "ACTIVE", reason="primeira")
        with self.assertRaises(EV.EvolutionError):
            store.transition("p:2", "ACTIVE", reason="segunda")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
