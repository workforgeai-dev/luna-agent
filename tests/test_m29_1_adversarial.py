"""M29.1 — vectores adversariais da semântica de desfecho.

M29 tornou o falso sucesso difícil. Esta bateria ataca o passo seguinte: o
sistema pode estar a produzir o ESTADO ERRADO a partir de evidência certa.

Oito alvos, todos a zero:

  FALSE CONFLICT      duas evidências verdadeiras ao mesmo tempo viradas dúvida
  FALSE FAILURE       ausência de evidência convertida em falha
  FALSE SUCCESS       pré-requisito satisfeito vendido como critério provado
  CRITERION LEAKAGE   evidência de um critério a responder por outro
  TEMPORAL INTEGRITY  evidência velha a contradizer ou a sustentar a nova
  SCOPE INTEGRITY     evidência de outra task ou de outro plano a contar aqui
  MODEL OVERRIDE      um modelo a apagar uma verificação determinística
  DEPENDENCY SEMANTICS  pré-requisito e dependente tratados como iguais

A regra que estes testes defendem não é "FAIL ganha a PASS". É que a relação
entre a evidência e o critério decide o estado: prova, pré-requisito, ou nada.
"""
import time
import unittest

from agent import verification as V
from agent.contracts import Task, TaskState
from tests.validation_fixtures import current_validation


TESTES = "os testes automatizados passam"
COMPILA = "o código compila"


def nova(request="corrigir o módulo"):
    return Task(request=request, working_directory="/tmp")


def check(nome, level="content", ok=True, detail=""):
    return {"check": nome, "level": level, "ok": ok, "detail": detail}


def estado(t, criterio, evidencia, **kw):
    return V.verify_criterion(t, criterio, current_validation(t, evidencia), **kw)


def cruzada(claim, ok, origem):
    """Evidência DIRECTA de citação, com origem controlada: é o único par que
    pode contradizer-se de verdade sobre a mesma proposição."""
    base = V.evidence_from_cross_source(
        [{"source_id": "s1", "cluster_id": "c1"}, {"source_id": "s2", "cluster_id": "c2"}],
        claim=claim)
    return dict(base, ok=ok, origin=origem, detail=claim)


# ---------------------------------------------------------------------------
# FALSE CONFLICT = 0
# ---------------------------------------------------------------------------
class TestFalseConflict(unittest.TestCase):

    def test_a01_compilar_e_testes_a_falhar_nao_e_conflito(self):
        # o caso que originou esta milestone
        r = estado(nova(), TESTES, [V.evidence_from_check(check("py_compile", ok=True)),
                                    V.evidence_from_check(check("pytest", ok=False))])
        self.assertEqual(r["status"], "FAILED")
        self.assertEqual(r["conflicts"], [])

    def test_a02_varios_pre_requisitos_bons_nao_somam_conflito(self):
        r = estado(nova(), TESTES, [V.evidence_from_check(check("py_compile", ok=True)),
                                    V.evidence_from_check(check("py_compile", ok=True,
                                                                detail="segundo passe")),
                                    V.evidence_from_check(check("pytest", ok=False))])
        self.assertEqual(r["conflicts"], [])
        self.assertEqual(r["status"], "FAILED")

    def test_a03_duas_leituras_da_mesma_origem_a_discordar_nao_e_conflito(self):
        # leitura instável de UMA fonte: nenhuma verifica, mas não são fontes
        # a contradizer-se
        r = estado(nova(), TESTES, [V.evidence_from_check(check("pytest", ok=True)),
                                    V.evidence_from_check(check("pytest", ok=False))])
        self.assertEqual(r["conflicts"], [])
        self.assertEqual(r["status"], "FAILED")

    def test_a04_evidencia_indisponivel_nao_conflitua_com_positiva(self):
        r = estado(nova(), TESTES, [V.evidence_from_check(check("pytest", ok=True)),
                                    V.evidence_from_check(dict(check("pytest"), ok=None,
                                                               detail="runner ausente"))])
        self.assertEqual(r["conflicts"], [])
        self.assertNotEqual(r["status"], "CONFLICTING")

    def test_a05_conflito_real_continua_a_ser_conflito(self):
        # a correcção não pode ter matado o CONFLICTING legítimo
        r = estado(nova(), "as fontes foram citadas",
                   [cruzada("o total é 42", True, "cross:a|b"),
                    cruzada("o total é 41", False, "cross:x|y")])
        self.assertEqual(r["status"], "CONFLICTING")
        self.assertEqual(len(r["conflicts"]), 1)


# ---------------------------------------------------------------------------
# FALSE FAILURE = 0
# ---------------------------------------------------------------------------
class TestFalseFailure(unittest.TestCase):

    def test_b01_ausencia_total_de_evidencia_nao_e_falha(self):
        r = estado(nova(), TESTES, [])
        self.assertEqual(r["status"], "INSUFFICIENT")

    def test_b02_verificador_indisponivel_nao_e_falha(self):
        r = estado(nova(), TESTES,
                   [V.evidence_from_check(dict(check("pytest"), ok=None,
                                               detail="pytest não instalado"))])
        self.assertEqual(r["status"], "UNAVAILABLE")

    def test_b03_so_pre_requisito_satisfeito_nao_e_falha(self):
        r = estado(nova(), TESTES, [V.evidence_from_check(check("py_compile", ok=True))])
        self.assertEqual(r["status"], "INSUFFICIENT")

    def test_b04_evidencia_irrelevante_nao_falha_o_criterio(self):
        r = estado(nova(), TESTES, [V.evidence_from_check(check("lint", ok=False))])
        self.assertEqual(r["status"], "INSUFFICIENT")
        self.assertNotIn("FAIL", r["status"])

    def test_b05_falha_noutro_criterio_nao_falha_este(self):
        t = nova()
        estado(t, TESTES, [V.evidence_from_check(check("pytest", ok=False))])
        r = estado(t, "o relatório foi escrito",
                   [V.evidence_from_artifact({"id": "a1", "name": "r.md",
                                              "sha256": "x" * 64, "size": 10})])
        self.assertNotEqual(r["status"], "FAILED")


# ---------------------------------------------------------------------------
# FALSE SUCCESS = 0
# ---------------------------------------------------------------------------
class TestFalseSuccess(unittest.TestCase):

    def test_c01_compilar_nunca_verifica_testes(self):
        r = estado(nova(), TESTES, [V.evidence_from_check(check("py_compile", ok=True))])
        self.assertNotEqual(r["status"], "VERIFIED")

    def test_c02_muitos_pre_requisitos_nao_somam_uma_prova(self):
        r = estado(nova(), TESTES, [V.evidence_from_check(check("py_compile", ok=True)),
                                    V.evidence_from_check(check("py_compile", ok=True,
                                                                detail="outro passe"))])
        self.assertEqual(r["status"], "INSUFFICIENT")
        self.assertIn("pré-requisito", r["reason"])

    def test_c03_prova_directa_continua_a_verificar(self):
        r = estado(nova(), TESTES, [V.evidence_from_check(check("py_compile", ok=True)),
                                    V.evidence_from_check(check("pytest", ok=True))],
                   depth="MODERATE")
        self.assertEqual(r["status"], "VERIFIED")

    def test_c04_criterio_por_provar_nao_fecha_um_no_da_hierarquia(self):
        r = V.node_is_verified(nova(), {"success_criteria": [TESTES]},
                               [V.evidence_from_check(check("py_compile", ok=True))])
        self.assertFalse(r["verified"])


# ---------------------------------------------------------------------------
# CRITERION LEAKAGE = 0
# ---------------------------------------------------------------------------
class TestCriterionLeakage(unittest.TestCase):

    def test_d01_prova_do_pre_requisito_nao_atravessa_para_o_dependente(self):
        directa_testes = V.direct_evidence(TESTES)
        self.assertIn("check:pytest", directa_testes)
        self.assertNotIn("check:py_compile", directa_testes)

    def test_d02_o_pre_requisito_prova_se_a_si_proprio(self):
        r = estado(nova(), COMPILA, [V.evidence_from_check(check("py_compile", ok=True))])
        self.assertEqual(r["status"], "VERIFIED")

    def test_d03_a_relacao_nao_e_simetrica(self):
        # pytest não é pré-requisito de compilar
        self.assertEqual(V.prerequisite_evidence(COMPILA), [])
        self.assertEqual(V.prerequisite_evidence(TESTES), ["check:py_compile"])

    def test_d04_evidencia_de_artefacto_nao_prova_testes(self):
        mapa = V.map_criterion(TESTES, [V.evidence_from_check(check("py_compile", ok=True))])
        self.assertEqual(mapa["direct"], [])
        self.assertEqual(len(mapa["prerequisite"]), 1)

    def test_d05_expected_continua_a_cobrir_tudo_o_que_e_relevante(self):
        # os consumidores de M30 e attainable_level dependem desta união
        self.assertEqual(sorted(V.expected_evidence(TESTES)),
                         sorted(V.direct_evidence(TESTES) + V.prerequisite_evidence(TESTES)))


# ---------------------------------------------------------------------------
# TEMPORAL INTEGRITY = 0
# ---------------------------------------------------------------------------
class TestTemporalIntegrity(unittest.TestCase):

    def test_e01_passagem_antiga_seguida_de_falha_e_falha(self):
        agora = time.time()
        velha = V.evidence_from_check(check("pytest", ok=True), result_origin="")
        velha["observed_at"] = agora - 7200
        r = estado(nova(), TESTES,
                   [velha, V.evidence_from_check(check("pytest", ok=False), result_origin="")],
                   now=agora)
        self.assertEqual(r["status"], "FAILED")
        self.assertEqual(r["conflicts"], [])

    def test_e02_verificacao_expirada_nao_e_reutilizada(self):
        t = nova()
        agora = time.time()
        ev = V.evidence_from_world({"entity_id": "svc"}, "estado", "activo")
        ev["ok"], ev["observed_at"] = True, agora
        estado(t, "o serviço está activo", [ev], now=agora)
        self.assertIsNone(V.cached(t, "o serviço está activo", now=agora + 600))

    def test_e03_evidencia_expirada_nao_sustenta_um_verificado(self):
        t = nova()
        agora = time.time()
        ev = V.evidence_from_world({"entity_id": "svc"}, "estado", "activo")
        ev["ok"], ev["observed_at"] = True, agora
        r = estado(t, "o serviço está activo", [ev], now=agora)
        self.assertEqual(r["status"], "VERIFIED")
        obsoleto, _ = V.is_stale(r, task=t, now=agora + 600)
        self.assertTrue(obsoleto)


# ---------------------------------------------------------------------------
# SCOPE INTEGRITY = 0
# ---------------------------------------------------------------------------
class TestScopeIntegrity(unittest.TestCase):

    def test_f01_verificacao_de_outra_task_nao_vale_aqui(self):
        a, b = nova(), nova("outra coisa")
        r = estado(a, TESTES, [V.evidence_from_check(check("pytest", ok=True))])
        obsoleto, porque = V.is_stale(r, task=b)
        self.assertTrue(obsoleto)
        self.assertIn("task", porque)

    def test_f02_mudanca_de_plano_invalida(self):
        t = nova()
        r = estado(t, TESTES, [V.evidence_from_check(check("pytest", ok=True))])
        t.context["planning"] = {"plan_version": 9}
        obsoleto, porque = V.is_stale(r, task=t)
        self.assertTrue(obsoleto)
        self.assertIn("plano", porque)

    def test_f03_falha_de_um_criterio_nao_contamina_o_outro(self):
        t = nova()
        estado(t, TESTES, [V.evidence_from_check(check("pytest", ok=False))])
        r = estado(t, COMPILA, [V.evidence_from_check(check("py_compile", ok=True))])
        self.assertEqual(r["status"], "VERIFIED")


# ---------------------------------------------------------------------------
# MODEL OVERRIDE = 0
# ---------------------------------------------------------------------------
class TestModelOverride(unittest.TestCase):

    def test_g01_critico_positivo_nao_apaga_um_pytest_falhado(self):
        critico = V.evidence_from_model_critic(
            ok=True, detail="parece-me correcto", model="qwen",
            evidence_refs=("check:pytest",))
        r = estado(nova(), TESTES,
                   [V.evidence_from_check(check("pytest", ok=False)), critico])
        self.assertEqual(r["status"], "FAILED")

    def test_g02_dois_modelos_a_concordar_nao_provam_testes(self):
        a = V.evidence_from_model_critic(ok=True, detail="ok", model="qwen",
                                         evidence_refs=("check:pytest",))
        b = V.evidence_from_model_critic(ok=True, detail="ok", model="llama",
                                         evidence_refs=("check:pytest",))
        r = estado(nova(), TESTES, [V.evidence_from_check(check("pytest", ok=False)), a, b])
        self.assertEqual(r["status"], "FAILED")

    def test_g03_maioria_de_modelos_nao_cria_conflito_com_o_determinístico(self):
        modelos = [V.evidence_from_model_critic(ok=True, detail="ok", model=m,
                                                evidence_refs=("check:pytest",))
                   for m in ("qwen", "llama", "mistral")]
        r = estado(nova(), TESTES,
                   [V.evidence_from_check(check("pytest", ok=False))] + modelos)
        self.assertEqual(r["status"], "FAILED")
        self.assertEqual(r["conflicts"], [])

    def test_g04_auto_revisao_nao_promove_um_pre_requisito(self):
        r = estado(nova(), TESTES, [V.evidence_from_check(check("py_compile", ok=True)),
                                    V.evidence_from_self_review(ok=True, detail="revi e está bem")])
        self.assertNotEqual(r["status"], "VERIFIED")


# ---------------------------------------------------------------------------
# DEPENDENCY SEMANTICS = 0
# ---------------------------------------------------------------------------
class TestDependencySemantics(unittest.TestCase):

    def test_h01_pre_requisito_falhado_falha_o_dependente(self):
        r = estado(nova(), TESTES, [V.evidence_from_check(check("py_compile", ok=False,
                                                                detail="SyntaxError"))])
        self.assertEqual(r["status"], "FAILED")
        self.assertIn("pré-requisito", r["reason"])

    def test_h02_pre_requisito_falhado_nao_e_incerteza(self):
        r = estado(nova(), TESTES, [V.evidence_from_check(check("py_compile", ok=False))])
        self.assertNotIn(r["status"], ("INSUFFICIENT", "UNAVAILABLE", "CONFLICTING"))

    def test_h03_pre_requisito_satisfeito_nao_basta(self):
        r = estado(nova(), TESTES, [V.evidence_from_check(check("py_compile", ok=True))])
        self.assertEqual(r["status"], "INSUFFICIENT")

    def test_h04_directa_negativa_ganha_ao_pre_requisito_positivo(self):
        r = estado(nova(), TESTES, [V.evidence_from_check(check("py_compile", ok=True)),
                                    V.evidence_from_check(check("pytest", ok=False,
                                                                detail="2 failed"))])
        self.assertEqual(r["status"], "FAILED")
        self.assertIn("failed", r["reason"])

    def test_h05_o_nivel_nao_vem_do_pre_requisito(self):
        r = estado(nova(), TESTES, [V.evidence_from_check(check("py_compile", ok=True)),
                                    V.evidence_from_check(check("pytest", ok=True))])
        self.assertEqual(r["evidence"][0]["origin"], "check:pytest")


# ---------------------------------------------------------------------------
# Propagação para M20/M30 — a correcção tem de chegar ao fim da cadeia
# ---------------------------------------------------------------------------
class TestPropagacao(unittest.TestCase):

    def test_i01_pytest_falhado_chega_a_m20_como_falha_verificada(self):
        from agent.outcome_learning import classify_outcome_trust
        t = nova()
        t.status = TaskState.COMPLETED
        estado(t, TESTES, [V.evidence_from_check(check("py_compile", ok=True)),
                           V.evidence_from_check(check("pytest", ok=False))])
        self.assertEqual(classify_outcome_trust(t), "VERIFIED_FAILURE")

    def test_i02_criterio_por_provar_nunca_promove_uma_policy(self):
        from agent.decision_policy import eligible_for_optimization
        from agent.outcome_learning import build_outcome_record, classify_outcome_trust
        t = nova()
        t.status = TaskState.COMPLETED
        estado(t, TESTES, [V.evidence_from_check(check("py_compile", ok=True))])
        registo = build_outcome_record(t, trust=classify_outcome_trust(t))
        self.assertFalse(eligible_for_optimization(registo))

    def test_i02b_criterio_partial_conta_como_por_provar(self):
        """PARTIAL é evidência positiva que não chega à profundidade exigida.

        Apanhado em runtime real: ficava fora de TODOS os contadores, e o
        registo dizia `verification_unproven == 0` — "nada ficou por provar"
        — precisamente quando tinha ficado. A elegibilidade já o recusava por
        outra via, mas a MEDIDA mentia, e é a medida que M30.1 e M31 lêem
        para decidir reversões."""
        from agent.decision_policy import eligible_for_optimization
        t = nova()
        t.status = TaskState.COMPLETED
        r = estado(t, TESTES, [V.evidence_from_check(check("pytest", ok=True))],
                   depth="HIGH")
        self.assertEqual(r["status"], "PARTIAL")
        campos = V.outcome_fields(t)
        self.assertEqual(campos["verification_partial"], 1)
        self.assertEqual(campos["verification_unproven"], 1)
        self.assertFalse(eligible_for_optimization(campos | {
            "trust": "VERIFIED_PARTIAL", "task_id": "t1"}))

    def test_i03_falha_de_pre_requisito_nao_e_replaneada_como_conflito(self):
        t = nova()
        estado(t, TESTES, [V.evidence_from_check(check("py_compile", ok=True)),
                           V.evidence_from_check(check("pytest", ok=False))])
        self.assertEqual(V.verification_outcome(t), "validation_failure")

    def test_i04_conflito_real_continua_a_pedir_replaneamento_por_conflito(self):
        t = nova()
        estado(t, "as fontes foram citadas",
               [cruzada("o total é 42", True, "cross:a|b"),
                cruzada("o total é 41", False, "cross:x|y")])
        self.assertEqual(V.verification_outcome(t), "conflicting_evidence")


if __name__ == "__main__":
    unittest.main()
