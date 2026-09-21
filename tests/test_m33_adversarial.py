"""M33 — vectores adversariais da integração de evidência causal.

Treze alvos, todos a zero. Cada um é atacado a TENTAR o erro, não a declarar
que ele não acontece:

  FALSE CAUSAL UPGRADE    evidência fraca a subir de categoria
  FALSE ACTIVATION        evidência forte a salvar um gate que falha
  FALSE EVOLUTION         o mesmo, do lado de M31
  SCOPE LEAK              resultado local a virar regra larga
  VERSION LEAK            evidência de uma versão a provar outra
  STALE EVIDENCE          evidência velha a decidir hoje
  EXPERIMENT REPLAY       a mesma experiência contada duas vezes
  NEGATIVE EVIDENCE LOSS  o que correu mal a desaparecer
  NO_EFFECT_OVERCLAIM     "sem efeito claro" lido como apoio ou refutação
  CONFOUNDED_OVERCLAIM    desenho falhado a manter o crédito de controlado
  MODEL_AUTHORITY         saída de modelo a produzir uma afirmação causal
  AUTHORITY BYPASS        evidência a activar, escrever ou permitir
  HISTORY LOSS            o que foi rejeitado a ficar sem rasto
"""
import ast
import unittest
from pathlib import Path

from agent import causal_evidence as CE
from agent import decision_policy as DP
from agent import evolution as EV
from agent import experiment as X

from tests.test_m32_experiment import Lab
from tests.test_m33_causal_evidence import (HIPOTESE, a_favor, contra, evid,
                                            experiencia, nulo)


def julgar(evidencias, **kw):
    base = {"target_id": "p1", "context": {"domain": "CODING"},
            "hypothesis": HIPOTESE, "scope": "EXACT"}
    base.update(kw)
    return CE.causal_claim_for("DECISION_POLICY", evidencias, **base)


# ---------------------------------------------------------------------------
# FALSE CAUSAL UPGRADE = 0
# ---------------------------------------------------------------------------
class TestFalsaPromocaoCausal(unittest.TestCase):

    def test_a01_amostra_enorme_nao_promove_sombra(self):
        """O ataque mais barato: mais dados. Uma sombra com 10 000 desfechos
        continua a ser uma comparação observacional — o que lhe falta não é
        tamanho, é atribuição."""
        sombra = {"comparison": {"winner": "CHALLENGER", "reason": "correctness"},
                  "challenger": {"n": 10000, "success_rate": 0.99},
                  "champion": {"n": 10000, "success_rate": 0.05},
                  "evaluated_at": 1.0}
        ev = CE.evidence_from_shadow(sombra, target="DECISION_POLICY",
                                     target_id="p1", dimension="team_mode")
        self.assertEqual(CE.strength_of(ev), "OBSERVATIONAL")
        self.assertNotEqual(julgar([ev], now=2.0)["claim"], "CAUSALLY_SUPPORTED")

    def test_a02_declarar_o_modo_no_objecto_nao_o_torna_verdadeiro(self):
        """Escrever `evidence_mode = "CONTROLLED"` num objecto de evidência
        derivado de uma sombra não inventa a atribuição que nunca houve: o
        `claim` continua a ser o que M32 produziu."""
        sombra = {"comparison": {"winner": "CHALLENGER", "reason": "x"},
                  "challenger": {"n": 50, "success_rate": 0.9},
                  "champion": {"n": 50, "success_rate": 0.3},
                  "evaluated_at": 1.0}
        ev = CE.evidence_from_shadow(sombra, target="DECISION_POLICY",
                                     target_id="p1", dimension="team_mode")
        ev.evidence_mode = "CONTROLLED"
        self.assertNotEqual(ev.claim, "CAUSALLY_SUPPORTED")
        self.assertNotEqual(julgar([ev], now=2.0)["claim"], "CAUSALLY_SUPPORTED")

    def test_a03_muitas_evidencias_fracas_nao_fazem_uma_forte(self):
        lab = Lab()
        fracas = []
        for i in range(6):
            e = a_favor(lab, seed=f"fraca-{i}", evidence_mode="OBSERVATIONAL")
            fracas.append(evid(e))
        v = julgar(fracas)
        self.assertEqual(v["claim"], "OBSERVATIONALLY_SUPPORTED")
        self.assertNotEqual(v["strength"], "CAUSALLY_SUPPORTED")

    def test_a04_experiencia_controlada_sem_efeito_nao_sustenta_nada(self):
        v = julgar([evid(nulo(Lab()))])
        self.assertEqual(CE.gate_input(v)["supported_mode"], "OBSERVATIONAL")


# ---------------------------------------------------------------------------
# FALSE ACTIVATION = 0
# ---------------------------------------------------------------------------
class TestFalsaActivacao(unittest.TestCase):

    def candidata(self, **kw):
        c = DP.PolicyCandidate(
            policy_id=DP.policy_id("team_mode", {"domain": "CODING"}, True),
            dimension="team_mode", context={"domain": "CODING"},
            champion_choice=False, challenger_choice=True, **kw)
        c.champion_profile = {"n": 2, "successes": 1}
        c.challenger_profile = {"n": 2, "successes": 2}
        return c

    def forte(self):
        return {"stance": "FOR", "claim": "CAUSALLY_SUPPORTED",
                "strength": "CAUSALLY_SUPPORTED",
                "required_strength": "OBSERVATIONAL", "supported_mode": "CONTROLLED",
                "sufficient": True, "reason": "experiência controlada a favor"}

    def test_b01_evidencia_causal_nao_repara_amostra_curta(self):
        c = self.candidata()
        g = DP.activation_gate(c, evidence=self.forte())
        falhados = {f["check"] for f in g["failed"]}
        self.assertFalse(g["passed"])
        self.assertIn("amostra_champion", falhados)

    def test_b02_a_evidencia_so_acrescenta_verificacoes(self):
        """A defesa estrutural: os predicados de M33 são ANEXADOS. Nenhum
        predicado anterior muda de resultado por haver evidência."""
        c = self.candidata()
        sem = {ch["check"]: ch["ok"] for ch in DP.activation_gate(c)["checks"]}
        com = {ch["check"]: ch["ok"]
               for ch in DP.activation_gate(c, evidence=self.forte())["checks"]}
        for nome, valor in sem.items():
            self.assertEqual(com[nome], valor, nome)
        self.assertTrue(set(com) > set(sem))

    def test_b03_evidencia_contra_reprova_um_gate_que_passaria(self):
        c = self.candidata()
        contra_forte = {**self.forte(), "stance": "AGAINST",
                        "reason": "tratamento pior no braço atribuído"}
        g = DP.activation_gate(c, evidence=contra_forte)
        self.assertIn("sem_evidencia_causal_contraria", [f["check"] for f in g["failed"]])

    def test_b04_m33_nao_tem_funcao_que_active(self):
        publico = {n for n in dir(CE) if not n.startswith("_")}
        self.assertFalse(publico & {"activate", "consider", "apply", "transition",
                                    "put", "promote", "enable"})


# ---------------------------------------------------------------------------
# FALSE EVOLUTION = 0
# ---------------------------------------------------------------------------
class TestFalsaEvolucao(unittest.TestCase):

    def proposta(self, **kw):
        base = {"proposal_id": "sk1->v2", "target": "SKILL_PROCEDURE",
                "target_id": "sk1", "current_version": 1, "proposed_version": 2}
        base.update(kw)
        return EV.EvolutionProposal(**base)

    def test_c01_declarar_controlado_sem_evidencia_e_recusado(self):
        g = EV.activation_gate(self.proposta(evidence_mode="CONTROLLED"), current=None)
        self.assertIn("evidencia_declarada_suportada", [f["check"] for f in g["failed"]])

    def test_c02_declarar_controlado_com_experiencia_sem_efeito_e_recusado(self):
        v = julgar([evid(nulo(Lab()))])
        g = EV.activation_gate(self.proposta(evidence_mode="CONTROLLED"),
                               current=None, evidence=CE.gate_input(v))
        self.assertIn("evidencia_declarada_suportada", [f["check"] for f in g["failed"]])

    def test_c03_risco_alto_com_evidencia_observacional_nao_evolui(self):
        """§9: o par risco alto + evidência observacional não tem caminho."""
        p = self.proposta(risk="DESTRUCTIVE", evidence_mode="OBSERVATIONAL")
        g = EV.activation_gate(p, current=None)
        self.assertIn("evidencia_suficiente_para_o_risco",
                      [f["check"] for f in g["failed"]])
        self.assertEqual(CE.required_strength(risk="DESTRUCTIVE"),
                         "CAUSALLY_SUPPORTED")

    def test_c04_evidencia_a_favor_nao_dispensa_a_sombra(self):
        v = julgar([evid(a_favor(Lab()))])
        g = EV.activation_gate(self.proposta(), current=None,
                               evidence=CE.gate_input(v))
        self.assertFalse(g["passed"])
        self.assertIn("efeito_material", [f["check"] for f in g["failed"]])


# ---------------------------------------------------------------------------
# SCOPE LEAK = 0
# ---------------------------------------------------------------------------
class TestFugaDeScope(unittest.TestCase):

    def test_d01_evidencia_de_um_projecto_nao_prova_uma_regra_global(self):
        v = julgar([evid(a_favor(Lab()))], scope="GLOBAL")
        self.assertNotEqual(v["claim"], "CAUSALLY_SUPPORTED")

    def test_d02_repetir_o_mesmo_contexto_nao_generaliza(self):
        lab = Lab()
        evs = []
        for i in range(4):
            ev = evid(a_favor(lab, seed=f"rep-{i}"))
            ev.scope = "GLOBAL"          # a evidência declara-se larga
            evs.append(ev)
        v = julgar(evs, scope="GLOBAL")
        self.assertEqual(v["claim"], "OBSERVATIONALLY_SUPPORTED")
        self.assertFalse(v["generalisation"]["allowed"])

    def test_d03_hipotese_vizinha_nao_herda_a_evidencia(self):
        """Evidência de que `team_mode=True` ajuda não sustenta um candidato
        que propõe `team_mode=False` na mesma dimensão e contexto."""
        v = julgar([evid(a_favor(Lab()))],
                   hypothesis={"dimension": "team_mode",
                               "control": True, "treatment": False})
        self.assertEqual(v["rejected"][0]["why"], "INAPPLICABLE")
        self.assertEqual(v["claim"], "NOT_ESTABLISHED")

    def test_d04_contexto_diferente_e_rejeitado_com_razao(self):
        v = julgar([evid(a_favor(Lab()))], context={"domain": "RESEARCH"})
        self.assertTrue(v["rejected"])
        self.assertEqual(v["claim"], "NOT_ESTABLISHED")


# ---------------------------------------------------------------------------
# VERSION LEAK = 0
# ---------------------------------------------------------------------------
class TestFugaDeVersao(unittest.TestCase):

    def test_e01_evidencia_da_versao_anterior_nao_prova_a_nova(self):
        ev = evid(a_favor(Lab()), target_version=1)
        v = julgar([ev], target_version=2)
        self.assertEqual(v["rejected"][0]["why"], "INAPPLICABLE")
        self.assertIn("versão", v["rejected"][0]["reason"])

    def test_e02_configuracao_alterada_depois_invalida(self):
        lab = Lab()
        e = a_favor(lab)
        ev = evid(e)
        v = CE.causal_claim_for(
            "DECISION_POLICY", [ev], target_id="p1", context={"domain": "CODING"},
            hypothesis=HIPOTESE, experiments={e["experiment_id"]:
                                              {**e, "min_effect": 0.01}})
        self.assertEqual(v["rejected"][0]["why"], "INVALID")
        self.assertNotEqual(v["claim"], "CAUSALLY_SUPPORTED")

    def test_e03_impressao_do_desenho_cobre_todos_os_campos_de_config(self):
        lab = Lab()
        e = a_favor(lab)
        base = CE.config_fingerprint(e)
        for campo in X.Experiment.CONFIG_FIELDS:
            mudado = {**e, campo: "OUTRO-VALOR-QUALQUER"}
            self.assertNotEqual(CE.config_fingerprint(mudado), base, campo)


# ---------------------------------------------------------------------------
# STALE EVIDENCE = 0
# ---------------------------------------------------------------------------
class TestEvidenciaVelha(unittest.TestCase):

    def test_f01_evidencia_expirada_nao_decide(self):
        ev = evid(a_favor(Lab()))
        v = julgar([ev], now=ev.concluded_at + CE._EVIDENCE_TTL + 1)
        self.assertEqual(v["rejected"][0]["why"], "INVALID")
        self.assertEqual(v["claim"], "NOT_ESTABLISHED")

    def test_f02_o_ttl_e_o_de_m32_e_nao_um_novo(self):
        self.assertIs(CE._EVIDENCE_TTL, X._EXPERIMENT_TTL)

    def test_f03_evidencia_sem_instante_de_conclusao_nao_vale(self):
        ev = evid(a_favor(Lab()))
        ev.concluded_at, ev.created_at = 0.0, 0.0
        self.assertFalse(CE.usable(ev)["usable"])


# ---------------------------------------------------------------------------
# EXPERIMENT REPLAY = 0
# ---------------------------------------------------------------------------
class TestReplay(unittest.TestCase):

    def test_g01_a_mesma_experiencia_duas_vezes_conta_uma(self):
        lab = Lab()
        e = a_favor(lab)
        v = julgar([evid(e), evid(e)])
        self.assertEqual(v["independent"], 1)

    def test_g02_clone_com_seed_nova_mas_unidades_iguais_nao_conta_duas(self):
        lab = Lab()
        a = evid(a_favor(lab, seed="orig"))
        b = evid(a_favor(lab, seed="clone"))
        b.source_roots = list(a.source_roots)
        v = julgar([a, b])
        self.assertEqual(v["independent"], 1)
        self.assertIn("NOT_INDEPENDENT", [r["why"] for r in v["rejected"]])

    def test_g03_replay_nao_desbloqueia_generalizacao(self):
        """Correr a mesma experiência cinco vezes com nomes diferentes não
        produz cinco contextos: continua a ser uma."""
        lab = Lab()
        a = evid(a_favor(lab, seed="orig"))
        a.scope = "GLOBAL"
        copias = []
        for i in range(5):
            c = evid(a_favor(lab, seed=f"copia-{i}"))
            c.scope, c.seed = "GLOBAL", a.seed
            c.source_roots = list(a.source_roots)
            copias.append(c)
        v = julgar([a] + copias, scope="GLOBAL")
        self.assertEqual(v["independent"], 1)
        self.assertNotEqual(v["claim"], "CAUSALLY_SUPPORTED")


# ---------------------------------------------------------------------------
# NEGATIVE EVIDENCE LOSS = 0
# ---------------------------------------------------------------------------
class TestPerdaDeEvidenciaNegativa(unittest.TestCase):

    def test_h01_evidencia_contra_aparece_como_contra(self):
        v = julgar([evid(contra(Lab()))])
        self.assertEqual(len(v["against"]), 1)
        self.assertEqual(v["stance"], "AGAINST")

    def test_h02_apoio_ao_lado_nao_apaga_o_contra(self):
        lab = Lab()
        v = julgar([evid(a_favor(lab, seed="boa")),
                    evid(contra(lab, seed="ma"))])
        self.assertEqual(v["stance"], "AGAINST")
        self.assertEqual(len(v["for"]), 1)
        self.assertEqual(len(v["against"]), 1)

    def test_h03_paragem_de_seguranca_conta_contra(self):
        lab = Lab()
        e = experiencia(lab, control=lambda i: True, treatment=lambda i: i % 3 == 0)
        v = julgar([evid(e)])
        self.assertEqual(v["stance"], "AGAINST")

    def test_h04_o_contra_bloqueia_a_activacao_em_m30_e_em_m31(self):
        v = julgar([evid(contra(Lab()))])
        g = CE.gate_input(v)
        c = DP.PolicyCandidate(
            policy_id="x", dimension="team_mode", context={"domain": "CODING"},
            champion_choice=False, challenger_choice=True)
        p = EV.EvolutionProposal(proposal_id="y", target="SKILL_PROCEDURE",
                                 target_id="sk1")
        self.assertIn("sem_evidencia_causal_contraria",
                      [f["check"] for f in DP.activation_gate(c, evidence=g)["failed"]])
        self.assertIn("sem_evidencia_causal_contraria",
                      [f["check"] for f in EV.activation_gate(
                          p, current=None, evidence=g)["failed"]])


# ---------------------------------------------------------------------------
# NO_EFFECT_OVERCLAIM = 0
# ---------------------------------------------------------------------------
class TestSemEfeitoNaoEConclusao(unittest.TestCase):

    def test_i01_sem_efeito_nao_e_apoio(self):
        v = julgar([evid(nulo(Lab()))])
        self.assertEqual(v["for"], [])

    def test_i02_sem_efeito_nao_e_refutacao(self):
        v = julgar([evid(nulo(Lab()))])
        self.assertEqual(v["against"], [])
        self.assertEqual(v["stance"], "INCONCLUSIVE")

    def test_i03_sem_efeito_nao_bloqueia_o_gate(self):
        """§11: inconclusivo não é falha do sistema. Um resultado nulo não
        pode passar a funcionar como veto permanente."""
        v = julgar([evid(nulo(Lab()))])
        g = CE.gate_input(v)
        c = DP.PolicyCandidate(
            policy_id="x", dimension="team_mode", context={"domain": "CODING"},
            champion_choice=False, challenger_choice=True)
        nomes = [f["check"] for f in DP.activation_gate(c, evidence=g)["failed"]]
        self.assertNotIn("sem_evidencia_causal_contraria", nomes)

    def test_i04_os_tres_estados_sao_distintos(self):
        lab = Lab()
        estados = {evid(a_favor(lab, seed="s1")).stance,
                   evid(contra(lab, seed="s2")).stance,
                   evid(nulo(lab, seed="s3")).stance}
        self.assertEqual(estados, {"FOR", "AGAINST", "INCONCLUSIVE"})


# ---------------------------------------------------------------------------
# CONFOUNDED_OVERCLAIM = 0
# ---------------------------------------------------------------------------
class TestConfundidoNaoEControlado(unittest.TestCase):

    def test_j01_confundido_perde_a_forca_de_controlado(self):
        ev = evid(a_favor(Lab()))
        ev.classification, ev.claim = "CONFOUNDED", "NOT_ESTABLISHED"
        self.assertEqual(CE.strength_of(ev), "OBSERVATIONAL")

    def test_j02_confundido_e_inconclusivo_e_nao_contra(self):
        lab = Lab()
        e = {**a_favor(lab), "conclusion": "CONFOUNDED"}
        ev = CE.evidence_from_experiment(e, target="DECISION_POLICY", target_id="p1")
        self.assertEqual(ev.stance, "INCONCLUSIVE")

    def test_j03_confundido_nunca_chega_a_causal_no_veredicto(self):
        ev = evid(a_favor(Lab()))
        ev.classification = "CONFOUNDED"
        self.assertNotEqual(julgar([ev])["claim"], "CAUSALLY_SUPPORTED")


# ---------------------------------------------------------------------------
# MODEL_AUTHORITY = 0
# ---------------------------------------------------------------------------
class TestSemAutoridadeDeModelo(unittest.TestCase):

    def fonte(self):
        return Path(CE.__file__).read_text(encoding="utf-8")

    def test_k01_m33_nao_importa_nada_de_modelo(self):
        arvore = ast.parse(self.fonte())
        modulos = set()
        for n in ast.walk(arvore):
            if isinstance(n, ast.ImportFrom):
                modulos.add(n.module or "")
            elif isinstance(n, ast.Import):
                modulos |= {a.name for a in n.names}
        self.assertFalse(modulos & {"llm", ".llm", "agent.llm", "openai",
                                    "anthropic", "random"})

    def test_k02_m33_nao_chama_nada_que_gere_texto(self):
        arvore = ast.parse(self.fonte())
        chamadas = {n.func.attr if isinstance(n.func, ast.Attribute)
                    else getattr(n.func, "id", "")
                    for n in ast.walk(arvore) if isinstance(n, ast.Call)}
        self.assertFalse(chamadas & {"complete", "chat", "generate", "ask",
                                     "invoke", "predict", "random", "choice",
                                     "shuffle"})

    def test_k03_veredicto_e_reproduzivel(self):
        lab = Lab()
        evs = [evid(a_favor(lab, seed="r1")), evid(nulo(lab, seed="r2"))]
        primeiro = julgar(evs, now=1000.0)
        for _ in range(20):
            self.assertEqual(julgar(list(reversed(evs)), now=1000.0)["claim"],
                             primeiro["claim"])

    def test_k04_pre_condicao_em_falta_da_nao_estabelecido(self):
        """§18: faltando pré-condição, o resultado é NOT_ESTABLISHED. Nunca
        'provavelmente causal'."""
        v = julgar([evid(a_favor(Lab()))], target_version=99)
        self.assertEqual(v["claim"], "NOT_ESTABLISHED")
        self.assertIn(v["claim"], X.CLAIM)


# ---------------------------------------------------------------------------
# AUTHORITY BYPASS = 0
# ---------------------------------------------------------------------------
class TestSemDesvioDeAutoridade(unittest.TestCase):

    def test_l01_m33_nao_importa_os_donos_da_autoridade(self):
        arvore = ast.parse(Path(CE.__file__).read_text(encoding="utf-8"))
        nomes = set()
        for n in ast.walk(arvore):
            if isinstance(n, ast.ImportFrom):
                nomes.add(n.module or "")
                nomes |= {a.name for a in n.names}
            elif isinstance(n, ast.Import):
                nomes |= {a.name for a in n.names}
        self.assertFalse(nomes & {"policy", ".policy", "broker", ".broker",
                                  "PolicyEngine", "Broker", "ToolSpec"})

    def test_l02_m33_nao_escreve_em_lado_nenhum(self):
        arvore = ast.parse(Path(CE.__file__).read_text(encoding="utf-8"))
        chamadas = {n.func.attr if isinstance(n.func, ast.Attribute)
                    else getattr(n.func, "id", "")
                    for n in ast.walk(arvore) if isinstance(n, ast.Call)}
        self.assertFalse(chamadas & {"put", "transition", "open", "close",
                                     "record_outcome", "record_assignment",
                                     "write_text", "evolve", "apply_evolution",
                                     "chmod", "chown", "unlink"})

    def test_l03_a_saida_nao_contem_nada_accionavel(self):
        v = julgar([evid(a_favor(Lab()))])
        g = CE.gate_input(v)
        self.assertEqual(set(g) & {"activate", "allow", "permissions",
                                   "scope_change", "authorised"}, set())

    def test_l04_m33_nao_altera_m32(self):
        """§19: M32 não é reimplementado nem tocado. A análise vem de lá."""
        arvore = ast.parse(Path(CE.__file__).read_text(encoding="utf-8"))
        definidas = {n.name for n in ast.walk(arvore)
                     if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
        self.assertFalse(definidas & {"assign", "effect", "conclude", "balance",
                                      "simpson_check", "can_conclude",
                                      "safety_check", "arm_profile",
                                      "classify_outcome", "causal_claim"})

    def test_l05_a_experiencia_continua_a_ser_lida_de_m32(self):
        fonte = Path(CE.__file__).read_text(encoding="utf-8")
        for chamada in ("X.effect(", "X.evidence_for(", "X.independent_experiments("):
            self.assertIn(chamada, fonte)


# ---------------------------------------------------------------------------
# HISTORY LOSS = 0
# ---------------------------------------------------------------------------
class TestSemPerdaDeHistorico(unittest.TestCase):

    def test_m01_evidencia_rejeitada_fica_no_veredicto_com_razao(self):
        v = julgar([evid(a_favor(Lab()))], target_id="outro")
        self.assertTrue(v["rejected"])
        self.assertTrue(all(r.get("reason") for r in v["rejected"]))
        self.assertEqual(v["considered"], 1)

    def test_m02_as_duas_proveniencias_sobrevivem_lado_a_lado(self):
        lab = Lab()
        sombra = {"comparison": {"winner": "CHALLENGER", "reason": "x"},
                  "challenger": {"n": 9, "success_rate": 0.9},
                  "champion": {"n": 9, "success_rate": 0.4},
                  "evaluated_at": 1.0}
        r = CE.collect(lab.store, target="DECISION_POLICY", target_id="p1",
                       dimension="team_mode", context={"domain": "CODING"},
                       hypothesis=HIPOTESE, shadow=sombra)
        a_favor(lab)      # experiência controlada chega DEPOIS
        r2 = CE.collect(lab.store, target="DECISION_POLICY", target_id="p1",
                        dimension="team_mode", context={"domain": "CODING"},
                        hypothesis=HIPOTESE, shadow=sombra)
        self.assertEqual(sorted(r["bundle"]["by_provenance"]), ["SHADOW"])
        self.assertEqual(sorted(r2["bundle"]["by_provenance"]),
                         ["EXPERIMENT", "SHADOW"])

    def test_m03_activacao_recusada_nao_escreve_historico_parcial(self):
        """A unicidade atómica levanta a excepção ANTES de escrever. Uma
        segunda activação recusada não deixa o registo com uma transição que
        nunca aconteceu."""
        lab = Lab()
        store = EV.EvolutionStore(lab.cfg.evolution_path)
        for i in (1, 2):
            store.put(EV.EvolutionProposal(proposal_id=f"p:{i}",
                                           target="SKILL_PROCEDURE",
                                           target_id="sk1"))
        store.transition("p:1", "ACTIVE", reason="primeira")
        antes = list(store.history("p:2"))
        with self.assertRaises(EV.EvolutionError):
            store.transition("p:2", "ACTIVE", reason="segunda")
        recarregado = EV.EvolutionStore(lab.cfg.evolution_path)
        self.assertEqual(recarregado.history("p:2"), antes)
        self.assertEqual(recarregado.get("p:2")["status"], "PROPOSED")

    def test_m04_experiencia_alterada_e_detectada_e_nao_absorvida(self):
        """§13: uma experiência concluída é imutável. M33 não a corrige nem
        recalcula em silêncio — recusa-a e diz porquê."""
        lab = Lab()
        e = a_favor(lab)
        ev = evid(e)
        adulterada = {**e, "conclusion": "SUPPORTED_EFFECT",
                      "claim": "CAUSALLY_SUPPORTED", "closed_at": 99.0}
        r = CE.usable(ev, experiment=adulterada)
        self.assertFalse(r["usable"])
        self.assertIn("experiencia_intacta", [f["check"] for f in r["failed"]])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
