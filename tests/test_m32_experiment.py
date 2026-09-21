"""M32 — avaliação causal controlada: mecanismo.

Cobre o desenho (atribuição, estratos, regras de paragem), a análise
(efeito, equilíbrio, estratos) e o ciclo (observar, parar, concluir).
Os vectores de ataque estão em `test_m32_adversarial.py`.
"""
import tempfile
import time
import unittest
from pathlib import Path

from agent import experiment as X
from agent.config import AgentConfig

CTX = {"domain": "CODING", "complexity": "LIGHT", "ambiguous": False}


def rec(ok=True, *, trust=None, ts=None, por_provar=0, **extra):
    d = {"trust": trust or ("VERIFIED_SUCCESS" if ok else "VERIFIED_FAILURE"),
         "context": dict(CTX), "task_id": "t", "verification_used": True,
         "verification_criteria": 2, "verification_provable": 1,
         "verification_verified": 0 if (por_provar or not ok) else 1,
         "verification_failed": 1 if (not ok and not por_provar) else 0,
         "verification_conflicting": 0, "verification_insufficient": 1 + por_provar,
         "verification_unproven": por_provar, "verification_independent": 0,
         "verification_methods": ["DETERMINISTIC"], "latency_s": 20.0,
         "replans": 0, "repair_used": False, "consecutive_failures_peak": 0,
         "tool_calls": 3, "ts": time.time() if ts is None else ts}
    d.update(extra)
    return d


def unverifiable(**extra):
    """Desfecho que a verificação não decidiu. Não é falha: é não saber."""
    return rec(trust="VERIFIED_PARTIAL", por_provar=1, **extra)


class Lab:
    """Um `state_root` descartável por teste."""

    def __init__(self):
        self.dir = tempfile.mkdtemp()
        self.cfg = AgentConfig(state_root=Path(self.dir) / "state").ensure()
        self.store = X.store_for(self.cfg)

    def open(self, **kw):
        base = {"hypothesis": "a equipa melhora tarefas ambíguas",
                "dimension": "team_mode", "control": False, "treatment": True,
                "context": {"domain": "CODING"}, "seed": "seed-1"}
        base.update(kw)
        e = X.Experiment(
            experiment_id=X.experiment_id(base["dimension"], base["context"],
                                          base["control"], base["treatment"],
                                          base["seed"]),
            **base)
        self.store.open(e)
        return e.experiment_id

    def forcar(self, eid, unidades):
        """Atribui braços à força, para construir populações patológicas.

        Só os testes fazem isto: em runtime o braço vem sempre do hash. É
        precisamente por poder construir aqui o enviesamento que se consegue
        verificar que a análise o apanha."""
        with self.store._transaction():
            e = self.store.experiments[eid]
            for u, braco, ctx in unidades:
                e.setdefault("assignments", {})[u] = {
                    "arm": braco, "stratum": X.stratum_of(ctx),
                    "context": {k: ctx.get(k) for k in X.STRATUM_DIMS}, "at": 1.0}
        return self.store.get(eid)

    def povoar(self, eid, n, *, control_ok, treatment_ok, context=None,
               prefixo="u", desfecho=None):
        """Atribui n unidades e regista desfechos determinísticos por braço.

        `control_ok`/`treatment_ok` são funções do índice: nada de `random`
        nem de `hash()`, que mudam entre processos e tornariam o teste
        irreproduzível — exactamente o que M32 proíbe no próprio desenho.
        """
        ctx = context or CTX
        for i in range(n):
            u = f"{prefixo}{i}"
            a = self.store.record_assignment(eid, u, context=ctx)
            ok = (treatment_ok if a["arm"] == "TREATMENT" else control_ok)(i)
            r = (desfecho or (lambda okv, idx: rec(ok=okv)))(ok, i)
            if r is not None:
                self.store.record_outcome(eid, u, r)
        return self.store.get(eid)


class TestAtribuicao(unittest.TestCase):

    def test_deterministica(self):
        a = X.assign("s", "e", "u1")
        for _ in range(50):
            self.assertEqual(X.assign("s", "e", "u1"), a)

    def test_seed_muda_o_desenho(self):
        bracos = {X.assign(f"s{i}", "e", "u1") for i in range(20)}
        self.assertEqual(bracos, set(X.ARM))

    def test_estrato_divide_independentemente(self):
        """Cada estrato é dividido por si: sem isto, um estrato pequeno podia
        cair inteiro num braço por acaso do hash global."""
        difere = [u for u in (f"u{i}" for i in range(40))
                  if X.assign("s", "e", u, stratum="domain=CODING")
                  != X.assign("s", "e", u, stratum="domain=RESEARCH")]
        self.assertTrue(difere)

    def test_os_dois_bracos_saem(self):
        bracos = {X.assign("s", "e", f"u{i}") for i in range(40)}
        self.assertEqual(bracos, set(X.ARM))

    def test_idempotente_por_unidade(self):
        lab = Lab()
        eid = lab.open()
        a = lab.store.record_assignment(eid, "u1", context=CTX)
        b = lab.store.record_assignment(eid, "u1", context=CTX)
        self.assertEqual(a["arm"], b["arm"])
        self.assertEqual(len(lab.store.get(eid)["assignments"]), 1)


class TestValidacao(unittest.TestCase):

    def test_bracos_iguais(self):
        lab = Lab()
        with self.assertRaises(X.ExperimentError):
            lab.open(control=True, treatment=True)

    def test_dimensao_desconhecida(self):
        lab = Lab()
        with self.assertRaises(X.ExperimentError):
            lab.open(dimension="temperatura")

    def test_sem_seed(self):
        lab = Lab()
        with self.assertRaises(X.ExperimentError):
            lab.open(seed="")

    def test_valor_fora_do_dominio(self):
        lab = Lab()
        with self.assertRaises(X.ExperimentError):
            lab.open(dimension="verification_level", control="STANDARD",
                     treatment="PARANOID")

    def test_baixar_verificacao(self):
        lab = Lab()
        with self.assertRaises(X.ExperimentError):
            lab.open(dimension="verification_level", control="STRICT",
                     treatment="STANDARD")

    def test_subir_verificacao_e_valido(self):
        lab = Lab()
        eid = lab.open(dimension="verification_level", control="STANDARD",
                       treatment="STRICT")
        self.assertEqual(lab.store.get(eid)["status"], "RUNNING")


class TestPerfil(unittest.TestCase):

    def test_conta_missing_como_dado(self):
        lab = Lab()
        eid = lab.open()
        lab.povoar(eid, 12, control_ok=lambda i: True, treatment_ok=lambda i: True,
                   desfecho=lambda ok, i: None if i % 3 == 0 else rec(ok=ok))
        e = lab.store.get(eid)
        total_missing = sum(X.arm_profile(e, b)["counts"]["MISSING"] for b in X.ARM)
        self.assertEqual(total_missing, 4)

    def test_unverifiable_nao_conta_como_falha(self):
        lab = Lab()
        eid = lab.open()
        lab.povoar(eid, 10, control_ok=lambda i: True, treatment_ok=lambda i: True,
                   desfecho=lambda ok, i: unverifiable() if i < 4 else rec(ok=True))
        e = lab.store.get(eid)
        c = X.arm_profile(e, "CONTROL")
        t = X.arm_profile(e, "TREATMENT")
        self.assertEqual(c["counts"]["FAILURE"] + t["counts"]["FAILURE"], 0)
        self.assertEqual(c["counts"]["UNVERIFIABLE"] + t["counts"]["UNVERIFIABLE"], 4)


class TestParagem(unittest.TestCase):

    def test_amostra_curta_nao_conclui(self):
        lab = Lab()
        eid = lab.open()
        lab.povoar(eid, 4, control_ok=lambda i: False, treatment_ok=lambda i: True)
        a = X.conclude(lab.store.get(eid))
        self.assertEqual(a["conclusion"], "INSUFFICIENT_DATA")

    def test_verificaveis_insuficientes_nao_conclui(self):
        lab = Lab()
        eid = lab.open()
        lab.povoar(eid, 40, control_ok=lambda i: True, treatment_ok=lambda i: True,
                   desfecho=lambda ok, i: unverifiable() if i % 4 else rec(ok=ok))
        a = X.conclude(lab.store.get(eid))
        self.assertEqual(a["conclusion"], "INSUFFICIENT_DATA")
        falhados = [f["check"] for f in a["stopping"]["failed"]]
        self.assertTrue(any("verificaveis" in f for f in falhados), falhados)
        self.assertFalse(any("amostra" in f for f in falhados), falhados)


class TestConclusao(unittest.TestCase):

    def test_efeito_real(self):
        lab = Lab()
        eid = lab.open()
        lab.povoar(eid, 60, control_ok=lambda i: i % 3 == 0,
                   treatment_ok=lambda i: True)
        a = X.conclude(lab.store.get(eid))
        self.assertEqual(a["conclusion"], "SUPPORTED_EFFECT")
        self.assertGreater(a["effect"]["delta"]["success_rate"], 0)

    def test_efeito_nulo(self):
        lab = Lab()
        eid = lab.open()
        lab.povoar(eid, 60, control_ok=lambda i: i % 3 != 0,
                   treatment_ok=lambda i: i % 3 != 0)
        a = X.conclude(lab.store.get(eid))
        self.assertEqual(a["conclusion"], "NO_CLEAR_EFFECT")

    def test_efeito_negativo_e_efeito(self):
        lab = Lab()
        eid = lab.open()
        lab.povoar(eid, 60, control_ok=lambda i: True,
                   treatment_ok=lambda i: i % 3 == 0)
        a = X.conclude(lab.store.get(eid))
        self.assertEqual(a["conclusion"], "SUPPORTED_EFFECT")
        self.assertLess(a["effect"]["delta"]["success_rate"], 0)


class TestAfirmacaoCausal(unittest.TestCase):

    def test_causal_exige_desenho_controlado(self):
        lab = Lab()
        eid = lab.open(evidence_mode="OBSERVATIONAL")
        lab.povoar(eid, 60, control_ok=lambda i: i % 3 == 0,
                   treatment_ok=lambda i: True)
        c = X.causal_claim(lab.store.get(eid))
        self.assertEqual(c["claim"], "OBSERVATIONALLY_SUPPORTED")
        self.assertEqual(c["failed"][0]["check"], "atribuicao_controlada")

    def test_causal_com_desenho_controlado(self):
        lab = Lab()
        eid = lab.open()
        lab.povoar(eid, 60, control_ok=lambda i: i % 3 == 0,
                   treatment_ok=lambda i: True)
        self.assertEqual(X.causal_claim(lab.store.get(eid))["claim"],
                         "CAUSALLY_SUPPORTED")

    def test_sem_efeito_nao_ha_afirmacao(self):
        lab = Lab()
        eid = lab.open()
        lab.povoar(eid, 60, control_ok=lambda i: i % 3 != 0,
                   treatment_ok=lambda i: i % 3 != 0)
        self.assertEqual(X.causal_claim(lab.store.get(eid))["claim"],
                         "NOT_ESTABLISHED")


class TestCiclo(unittest.TestCase):

    def test_observe_encaminha_e_conclui(self):
        lab = Lab()
        eid = lab.open()
        accoes = []
        for i in range(60):
            if lab.store.get(eid)["status"] != "RUNNING":
                break
            u = f"u{i}"
            a = lab.store.record_assignment(eid, u, context=CTX)
            ok = True if a["arm"] == "TREATMENT" else (i % 3 == 0)
            accoes = X.observe(lab.store, u, rec(ok=ok))
        self.assertEqual(accoes[-1]["action"], "CONCLUDE")
        self.assertEqual(lab.store.get(eid)["status"], "CONCLUDED")
        # concluída não atribui mais: a população fecha com a conclusão
        with self.assertRaises(X.ExperimentError):
            lab.store.record_assignment(eid, "tardia", context=CTX)

    def test_observe_ignora_unidades_nao_atribuidas(self):
        lab = Lab()
        lab.open()
        self.assertEqual(X.observe(lab.store, "desconhecida", rec()), [])

    def test_paragem_de_seguranca(self):
        lab = Lab()
        eid = lab.open()
        lab.povoar(eid, 40, control_ok=lambda i: True, treatment_ok=lambda i: False)
        accao = X.step(lab.store, eid)
        self.assertEqual(accao["action"], "SAFETY_STOP")
        self.assertEqual(lab.store.get(eid)["status"], "SAFETY_STOPPED")


class TestAuditoria(unittest.TestCase):

    def test_explain_responde_a_tudo(self):
        lab = Lab()
        eid = lab.open()
        lab.povoar(eid, 60, control_ok=lambda i: i % 3 == 0,
                   treatment_ok=lambda i: True)
        X.step(lab.store, eid)
        e = X.explain(lab.store, eid)
        for campo in ("hypothesis", "control", "treatment", "assignment_rule",
                      "seed", "population", "verifiable", "outcomes", "effect",
                      "conclusion", "claim", "closed_reason", "history"):
            self.assertIn(campo, e)
        self.assertTrue(e["causally_established"])

    def test_nada_e_apagado(self):
        lab = Lab()
        eid = lab.open()
        lab.povoar(eid, 40, control_ok=lambda i: True, treatment_ok=lambda i: False)
        X.step(lab.store, eid)
        outra = X.store_for(lab.cfg)
        self.assertEqual(outra.get(eid)["status"], "SAFETY_STOPPED")
        self.assertTrue(outra.get(eid)["reason"])

    def test_estado_corrompido_nao_atribui(self):
        lab = Lab()
        lab.open()
        lab.store.path.write_text("{lixo")
        outra = X.store_for(lab.cfg)
        self.assertEqual(outra.running(), [])


class TestPontes(unittest.TestCase):

    def test_evidencia_a_correr_nao_serve(self):
        lab = Lab()
        eid = lab.open()
        self.assertFalse(X.evidence_for(lab.store.get(eid))["usable"])

    def test_evidencia_controlada(self):
        lab = Lab()
        eid = lab.open()
        lab.povoar(eid, 60, control_ok=lambda i: i % 3 == 0,
                   treatment_ok=lambda i: True)
        X.step(lab.store, eid)
        ev = X.evidence_for(lab.store.get(eid))
        self.assertEqual(ev["evidence_mode"], "CONTROLLED")
        self.assertTrue(ev["usable"])

    def test_modo_para_proposta_exige_a_mesma_mudanca(self):
        lab = Lab()
        proc = ["passo a", "passo b"]
        eid = lab.open(dimension="skill_procedure",
                       control={"skill_id": "sk1", "procedure": ["passo a"]},
                       treatment={"skill_id": "sk1", "procedure": proc})
        lab.povoar(eid, 60, control_ok=lambda i: i % 3 == 0,
                   treatment_ok=lambda i: True)
        X.step(lab.store, eid)
        e = lab.store.get(eid)
        self.assertEqual(X.evidence_mode_for_proposal(
            e, target_id="sk1", change={"procedure": proc}), "CONTROLLED")
        self.assertEqual(X.evidence_mode_for_proposal(
            e, target_id="sk1", change={"procedure": ["outra coisa"]}),
            "OBSERVATIONAL")
        self.assertEqual(X.evidence_mode_for_proposal(
            e, target_id="sk2", change={"procedure": proc}), "OBSERVATIONAL")


if __name__ == "__main__":
    unittest.main()
