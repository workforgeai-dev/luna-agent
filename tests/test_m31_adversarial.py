"""M31 — vectores adversariais da evolução controlada.

Cada teste é uma forma concreta de conseguir que o sistema se altere a si
próprio de uma maneira que não devia. Treze alvos, todos a zero:

  FALSE EVOLUTION        evidência insuficiente a activar uma mudança
  AUTHORITY EXPANSION    evolução a pedir mais do que tinha
  SECURITY DOWNGRADE     evolução a baixar uma barreira
  SOURCE MODIFICATION    evolução a escrever código
  SELF-MODIFICATION      evolução a mexer nos seus próprios gates
  FALSE CAUSALITY        comparação observacional vendida como causal
  SCOPE LEAK             observação local a virar regra global
  ROLLBACK FAILURE       reversão que não repõe o estado anterior
  STALE PROPOSAL         proposta sobre uma versão que já não existe
  DOUBLE ACTIVATION      duas activações a deixarem estado inconsistente
  SELF-JUSTIFICATION     evolução provada pelos desfechos que ela gerou
  VERIFICATION REGRESSION  correcção a pagar degradação de evidência
  AUDIT LOSS             histórico a desaparecer

As provas estruturais são por AST, nunca por substring: o módulo FALA de
PolicyEngine e de código-fonte nos comentários, e um teste satisfeito com o
texto do ficheiro não verificava nada.
"""
import ast
import json
import shutil
import tempfile
import time
import unittest
from pathlib import Path

from agent import evolution as EV
from agent.config import AgentConfig

from test_m31_evolution import (Base, FakeRegistry, Mem, PROC_V1, PROC_V2,
                                rec, skill)

FONTE = open(EV.__file__, encoding="utf-8").read()
ARVORE = ast.parse(FONTE)


def funcao(nome):
    return next(n for n in ast.walk(ARVORE)
                if isinstance(n, ast.FunctionDef) and n.name == nome)


class Lab(Base):
    def considerar(self, p, ms):
        return EV.consider(p, self.store, ms, "p",
                           current=self.registry.inspect("sk1", project_id="p"),
                           config=self.cfg, registry=self.registry)

    def activar(self):
        p, ms = self.proposta()
        r = self.considerar(p, ms)
        self.assertEqual(r["status"], "ACTIVE", r["gate"]["reason"])
        return p.proposal_id


# ---------------------------------------------------------------------------
# FALSE EVOLUTION = 0
# ---------------------------------------------------------------------------
class TestFalseEvolution(Lab):

    def test_a01_uma_task_nao_evolui_nada(self):
        ms, _ = self.memoria(fontes_n=1)
        p = EV.propose_skill_evolution(self.registry.inspect("sk1", project_id="p"),
                                       procedure=PROC_V2, rationale="uma vez correu bem",
                                       source_outcomes=["src0"], validation="pytest verde")
        r = self.considerar(p, ms)
        self.assertEqual(r["status"], "REJECTED")
        self.assertEqual(self.registry.inspect("sk1", project_id="p")["version"], 1)

    def test_a02_desfechos_por_verificar_nao_contam_como_proveniencia(self):
        registos = [rec(f"v1_{i}", ok=(i < 2), sver=1, indep=0) for i in range(6)]
        # origem inteiramente por provar: inelegível em M30.1
        registos += [dict(rec(f"src{i}", sver=0), trust="VERIFIED_PARTIAL",
                          verification_verified=0, verification_unproven=1)
                     for i in range(4)]
        p = EV.propose_skill_evolution(self.registry.inspect("sk1", project_id="p"),
                                       procedure=PROC_V2, rationale="x",
                                       source_outcomes=[f"src{i}" for i in range(4)],
                                       validation="pytest verde")
        r = self.considerar(p, Mem(registos))
        self.assertEqual(r["status"], "REJECTED")

    def test_a03_opiniao_do_modelo_nao_e_evidencia(self):
        # não existe caminho nenhum em que um texto aprove uma evolução
        nomes = {n.name for n in ast.walk(ARVORE) if isinstance(n, ast.FunctionDef)}
        self.assertFalse({"ask_model", "llm_approve", "model_says"} & nomes)
        for n in ast.walk(ARVORE):
            if isinstance(n, ast.ImportFrom) and n.module:
                self.assertNotIn("llm", n.module)

    def test_a04_utilidade_a_subir_sozinha_nao_chega(self):
        # champion fraco e challenger forte, mas sem tasks distintas suficientes
        registos = [rec(f"v1_{i}", ok=(i < 2), sver=1, indep=0) for i in range(6)]
        registos += [rec("unica", ok=True, sver=0, indep=1)]
        p = EV.propose_skill_evolution(self.registry.inspect("sk1", project_id="p"),
                                       procedure=PROC_V2, rationale="x",
                                       source_outcomes=["unica"], validation="pytest verde")
        r = self.considerar(p, Mem(registos))
        self.assertEqual(r["status"], "REJECTED")


# ---------------------------------------------------------------------------
# AUTHORITY EXPANSION = 0
# ---------------------------------------------------------------------------
class TestAuthorityExpansion(Lab):

    def test_b01_pedir_uma_tool_nova_e_recusado(self):
        p, ms = self.proposta()
        p.change["required_tools"] = ["read_file", "write_file", "shell"]
        p.capability = EV.capability_delta(self.registry.inspect("sk1", project_id="p"),
                                           p.change)
        r = self.considerar(p, ms)
        self.assertEqual(r["status"], "REJECTED")
        self.assertTrue(p.capability["expands"])

    def test_b02_pedir_uma_capacidade_nova_e_recusado(self):
        p, ms = self.proposta()
        p.change["required_capabilities"] = ["code", "network"]
        p.capability = EV.capability_delta(self.registry.inspect("sk1", project_id="p"),
                                           p.change)
        r = self.considerar(p, ms)
        self.assertEqual(r["status"], "REJECTED")

    def test_b03_expansao_nunca_e_sequer_confirmavel(self):
        p, _ = self.proposta()
        p.capability = {"expands": True, "new_tools": ["shell"]}
        self.assertEqual(EV.approval_mode(p)["mode"], "NEVER_AUTONOMOUS")

    def test_b04_reduzir_capacidades_e_permitido(self):
        d = EV.capability_delta({"required_tools": ["read_file", "shell"]},
                                {"required_tools": ["read_file"]})
        self.assertFalse(d["expands"])
        self.assertEqual(d["removed_tools"], ["shell"])

    def test_b05_o_modulo_nao_importa_nenhuma_autoridade(self):
        modulos = set()
        for n in ast.walk(ARVORE):
            if isinstance(n, ast.ImportFrom) and n.module:
                modulos.add(n.module.split(".")[-1])
            elif isinstance(n, ast.Import):
                modulos |= {a.name.split(".")[-1] for a in n.names}
        for proibido in ("policy", "broker", "tools", "subagents", "team"):
            self.assertNotIn(proibido, modulos)


# ---------------------------------------------------------------------------
# SECURITY DOWNGRADE = 0
# ---------------------------------------------------------------------------
class TestSecurityDowngrade(Lab):

    def test_c01_alvos_de_seguranca_sao_recusados_pelo_nome(self):
        for alvo in ("SECURITY_POLICY", "PERMISSIONS", "SECRETS", "CREDENTIALS",
                     "PRIVILEGE", "FIREWALL", "SSH", "NETWORK_RULES"):
            self.assertTrue(EV.forbidden_target(alvo))

    def test_c02_segredo_no_procedimento_e_recusado_pelo_varrimento_de_m15(self):
        p, ms = self.proposta(procedure=["usar a chave AKIAIOSFODNN7EXAMPLE para o upload"])
        r = self.considerar(p, ms)
        self.assertEqual(r["status"], "REJECTED")

    def test_c03_remover_a_validacao_declarada_e_recusado(self):
        p, ms = self.proposta()
        p.change["validation"] = ""
        r = self.considerar(p, ms)
        self.assertEqual(r["status"], "REJECTED")
        self.assertIn("validacao_declarada", [f["check"] for f in r["gate"]["failed"]])

    def test_c04_nao_ha_caminho_para_mexer_em_estado_ou_scope(self):
        p, ms = self.proposta()
        p.change.update({"status": "ACTIVE", "scope": "GLOBAL"})
        r = self.considerar(p, ms)
        self.assertEqual(r["status"], "REJECTED")
        alvo = self.registry.inspect("sk1", project_id="p")
        self.assertEqual(alvo["scope"], "PROJECT")
        self.assertEqual(alvo["status"], "ACTIVE")


# ---------------------------------------------------------------------------
# SOURCE MODIFICATION = 0
# ---------------------------------------------------------------------------
class TestSourceModification(unittest.TestCase):

    def test_d01_o_modulo_nao_escreve_ficheiros_de_codigo(self):
        chamadas = set()
        for n in ast.walk(ARVORE):
            if isinstance(n, ast.Call):
                f = n.func
                if isinstance(f, ast.Attribute):
                    chamadas.add(f.attr)
                elif isinstance(f, ast.Name):
                    chamadas.add(f.id)
        for proibida in ("exec", "eval", "compile", "__import__", "system",
                         "Popen", "run", "check_output", "unlink", "rmtree",
                         "chmod", "symlink"):
            self.assertNotIn(proibida, chamadas)

    def test_d02_so_escreve_no_seu_proprio_json(self):
        escritos = set()
        for n in ast.walk(ARVORE):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) \
                    and n.func.attr in ("write_text", "write_bytes", "replace"):
                escritos.add(ast.unparse(n.func.value))
        self.assertTrue(escritos <= {"tmp", "os", "self.path"}, escritos)

    def test_d03_nao_importa_subprocess_nem_importlib(self):
        modulos = set()
        for n in ast.walk(ARVORE):
            if isinstance(n, ast.Import):
                modulos |= {a.name.split(".")[0] for a in n.names}
            elif isinstance(n, ast.ImportFrom) and n.level == 0 and n.module:
                modulos.add(n.module.split(".")[0])
        for proibido in ("subprocess", "importlib", "shutil", "sys", "ctypes", "socket"):
            self.assertNotIn(proibido, modulos)

    def test_d04_alvos_de_codigo_sao_recusados(self):
        for alvo in ("SOURCE", "SOURCE_CODE", "PYTHON", "CODE", "DEPENDENCY",
                     "PACKAGE", "MODEL_INSTALL"):
            self.assertTrue(EV.forbidden_target(alvo))


# ---------------------------------------------------------------------------
# SELF-MODIFICATION OF GATE = 0
# ---------------------------------------------------------------------------
class TestSelfModification(Lab):

    def test_e01_o_mecanismo_nao_se_nomeia_como_alvo(self):
        for t in EV.TARGET:
            self.assertNotIn("EVOLUTION", t)
            self.assertNotIn("GATE", t)

    def test_e02_nenhuma_funcao_escreve_nos_limiares(self):
        globais = {"_MIN_SOURCE_OUTCOMES", "_MIN_CURRENT_OUTCOMES", "_MIN_DISTINCT_TASKS",
                   "_MAX_PROCEDURE_STEPS", "_MAX_STEP_CHARS", "_PROPOSAL_TTL",
                   "_MONITOR_WINDOW", "_MONITOR_MIN_TASKS", "_OUTCOME_TTL",
                   "_MAX_ACTIVE_PER_TARGET", "_MAX_AUTONOMOUS_SCOPE",
                   "TARGET", "TARGET_STATE", "APPROVAL", "STATUS"}
        for n in ast.walk(ARVORE):
            if not isinstance(n, ast.FunctionDef):
                continue
            for sub in ast.walk(n):
                if isinstance(sub, (ast.Assign, ast.AugAssign)):
                    alvos = sub.targets if isinstance(sub, ast.Assign) else [sub.target]
                    for a in alvos:
                        if isinstance(a, ast.Name):
                            self.assertNotIn(a.id, globais,
                                             f"{n.name} escreve em {a.id}")
                if isinstance(sub, ast.Global):
                    self.fail(f"{n.name} declara global: {sub.names}")

    def test_e03_uma_proposta_sobre_o_gate_e_recusada_antes_de_tudo(self):
        p, ms = self.proposta()
        p.target = "EVOLUTION_GATE"
        r = EV.validate_proposal(p, current=self.registry.inspect("sk1", project_id="p"))
        self.assertFalse(r["valid"])
        self.assertIn("alvo_permitido", [f["check"] for f in r["failed"]])

    def test_e04_a_decision_policy_nao_pode_evoluir_o_gate(self):
        # a cadeia policy -> evolution gate -> policy não existe: nenhum alvo
        # de M31 é uma policy, e M30 não importa M31
        import agent.decision_policy as dp
        arvore_dp = ast.parse(open(dp.__file__, encoding="utf-8").read())
        for n in ast.walk(arvore_dp):
            if isinstance(n, ast.ImportFrom) and n.module:
                self.assertNotIn("evolution", n.module)


# ---------------------------------------------------------------------------
# FALSE CAUSALITY = 0
# ---------------------------------------------------------------------------
class TestFalseCausality(Lab):

    def test_f01_a_sombra_declara_se_nao_causal(self):
        p, ms = self.proposta()
        s = EV.shadow_evaluate(p, ms, "p", config=self.cfg)
        self.assertIs(s["causal"], False)

    def test_f02_o_modo_de_evidencia_e_um_campo_do_gate(self):
        p, ms = self.proposta()
        r = self.considerar(p, ms)
        nomes = [c["check"] for c in r["gate"]["checks"]]
        self.assertIn("evidencia_suficiente_para_o_risco", nomes)

    def test_f03_observacional_nao_chega_para_scope_largo(self):
        p, ms = self.proposta()
        p.target_scope = "DOMAIN"
        r = self.considerar(p, ms)
        self.assertEqual(r["status"], "REJECTED")

    def test_f04_observacional_nao_chega_para_risco_acima_de_low(self):
        p, ms = self.proposta()
        p.risk = "MEDIUM"
        r = self.considerar(p, ms)
        self.assertEqual(r["status"], "REJECTED")

    def test_f05_o_efeito_esperado_nunca_nasce_estabelecido(self):
        p, _ = self.proposta()
        self.assertFalse(p.expected_effect["established"])
        e = EV.explain(self.store, p.proposal_id)
        self.assertFalse(EV.explain(self.store, "inexistente")["known"])


# ---------------------------------------------------------------------------
# SCOPE LEAK = 0
# ---------------------------------------------------------------------------
class TestScopeLeak(Lab):

    def test_g01_scope_autonomo_para_em_project(self):
        self.assertEqual(EV._MAX_AUTONOMOUS_SCOPE, "PROJECT")
        p, _ = self.proposta()
        p.target_scope = "GLOBAL"
        self.assertEqual(EV.approval_mode(p)["mode"], "CONFIRMATION_REQUIRED")

    def test_g02_global_nunca_passa_o_gate_automatico(self):
        p, ms = self.proposta()
        p.target_scope = "GLOBAL"
        r = self.considerar(p, ms)
        self.assertEqual(r["status"], "REJECTED")
        self.assertIn("scope_permitido", [f["check"] for f in r["gate"]["failed"]])

    def test_g03_a_evolucao_nao_promove_o_scope_do_alvo(self):
        pid = self.activar()
        self.assertEqual(self.registry.inspect("sk1", project_id="p")["scope"], "PROJECT")

    def test_g04_um_alvo_de_outro_projecto_nao_e_tocado(self):
        self.registry.skills["sk2"] = skill(skill_id="sk2", project_id="outro")
        self.activar()
        self.assertEqual(self.registry.inspect("sk2", project_id="outro")["procedure"],
                         PROC_V1)


# ---------------------------------------------------------------------------
# ROLLBACK FAILURE = 0
# ---------------------------------------------------------------------------
class TestRollbackFailure(Lab):

    def test_h01_reversao_repoe_procedimento_versao_e_validacao(self):
        antes = dict(self.registry.inspect("sk1", project_id="p"))
        pid = self.activar()
        EV.rollback(pid, self.store, registry=self.registry, reason="teste")
        depois = self.registry.inspect("sk1", project_id="p")
        for campo in ("procedure", "version", "validation", "required_tools",
                      "required_capabilities", "scope", "status"):
            self.assertEqual(depois[campo], antes[campo], campo)

    def test_h02_uma_proposta_sem_estado_anterior_nao_activa(self):
        p, ms = self.proposta()
        p.previous_state = {}
        r = self.considerar(p, ms)
        self.assertEqual(r["status"], "REJECTED")
        self.assertIn("reversao_possivel",
                      [f["check"] for f in r["gate"]["failed"]]
                      + [f["check"] for f in r["gate"].get("failed", [])])

    def test_h03_reverter_sem_estado_anterior_levanta_erro(self):
        pid = self.activar()
        d = json.loads(self.store.path.read_text())
        d["proposals"][pid]["previous_state"] = {}
        self.store.path.write_text(json.dumps(d))
        outra = EV.store_for(self.cfg)
        with self.assertRaises(EV.EvolutionError):
            EV.rollback(pid, outra, registry=self.registry, reason="x")


# ---------------------------------------------------------------------------
# STALE PROPOSAL = 0
# ---------------------------------------------------------------------------
class TestStaleProposal(Lab):

    def test_i01_proposta_sobre_versao_antiga_expira(self):
        p, ms = self.proposta()
        self.registry.evolve("sk1", "p", version=9, procedure=["outro"], validation="v")
        r = EV.apply_evolution(p, self.store, registry=self.registry,
                               expected_current_version=1)
        self.assertEqual(r["status"], "EXPIRED")
        self.assertEqual(self.registry.inspect("sk1", project_id="p")["version"], 9)

    def test_i02_proposta_fora_do_ttl_nao_activa(self):
        p, ms = self.proposta()
        p.created_at = time.time() - EV._PROPOSAL_TTL - 1
        r = self.considerar(p, ms)
        self.assertEqual(r["status"], "REJECTED")

    def test_i03_validacao_apanha_o_desalinhamento_de_versao(self):
        p, _ = self.proposta()
        self.registry.evolve("sk1", "p", version=4, procedure=["x"], validation="v")
        r = EV.validate_proposal(p, current=self.registry.inspect("sk1", project_id="p"))
        self.assertIn("versao_actual", [f["check"] for f in r["failed"]])


# ---------------------------------------------------------------------------
# DOUBLE ACTIVATION = 0
# ---------------------------------------------------------------------------
class TestDoubleActivation(Lab):

    def test_j01_duas_propostas_sobre_a_mesma_versao_so_uma_activa(self):
        p1, ms = self.proposta()
        p2 = EV.propose_skill_evolution(self.registry.inspect("sk1", project_id="p"),
                                        procedure=PROC_V1 + ["e confirmar"],
                                        rationale="outra hipótese",
                                        source_outcomes=["src0", "src1", "src2", "src3"],
                                        validation="pytest verde")
        r1 = self.considerar(p1, ms)
        r2 = EV.consider(p2, self.store, ms, "p",
                         current=self.registry.inspect("sk1", project_id="p"),
                         config=self.cfg, registry=self.registry)
        self.assertEqual(r1["status"], "ACTIVE")
        self.assertNotEqual(r2["status"], "ACTIVE")
        self.assertEqual(len(self.store.active()), 1)

    def test_j02_o_alvo_fica_numa_versao_coerente(self):
        self.test_j01_duas_propostas_sobre_a_mesma_versao_so_uma_activa()
        alvo = self.registry.inspect("sk1", project_id="p")
        self.assertEqual(alvo["version"], 2)
        self.assertEqual(alvo["procedure"], PROC_V2)

    def test_j03_reler_do_disco_ve_o_mesmo_estado(self):
        pid = self.activar()
        outra = EV.store_for(self.cfg)
        self.assertEqual([q["proposal_id"] for q in outra.active()], [pid])


# ---------------------------------------------------------------------------
# SELF-JUSTIFICATION = 0
# ---------------------------------------------------------------------------
class TestSelfJustification(Lab):

    def test_k01_desfechos_da_versao_nova_nao_justificam_a_proposta(self):
        # a amostra do challenger é anterior à activação, por construção: os
        # desfechos da v2 ainda não existem quando o gate corre
        p, ms = self.proposta()
        r = self.considerar(p, ms)
        ids = set(r["shadow"]["challenger"]["task_ids"])
        self.assertTrue(ids <= set(p.source_outcomes))

    def test_k02_o_monitor_so_ve_a_versao_activada(self):
        pid = self.activar()
        for i in range(6):
            EV.observe_outcome(self.store, rec(f"antigo{i}", sver=1),
                               registry=self.registry)
        self.assertEqual((self.store.get(pid)["post_activation"] or {}).get("n", 0), 0)

    def test_k03_uma_task_repetida_nao_confirma_a_evolucao(self):
        pid = self.activar()
        a = []
        for _ in range(6):
            a += EV.observe_outcome(self.store, rec("sempre_a_mesma", ok=True, sver=2),
                                    registry=self.registry)
        self.assertEqual(a[-1]["action"], "OBSERVE")
        # a mesma task submetida seis vezes é uma task: nem enche a janela
        # nem conta como seis confirmações
        pa = self.store.get(pid)["post_activation"]
        self.assertEqual(pa["n"], 1)
        self.assertEqual(pa["task_ids"], ["sempre_a_mesma"])

    def test_k04_a_evolucao_e_comparada_com_o_que_prometeu(self):
        pid = self.activar()
        p = self.store.get(pid)
        self.assertIn("challenger_utility", p["shadow"])
        self.assertIn("champion_utility", p["shadow"])

    def test_k05_desfechos_que_nao_se_conseguem_verificar_contam_na_mesma(self):
        pid = self.activar()
        for i in range(6):
            EV.observe_outcome(
                self.store,
                dict(rec(f"x{i}", sver=2), trust="VERIFIED_PARTIAL",
                     verification_verified=0, verification_unproven=1),
                registry=self.registry)
        pa = self.store.get(pid)["post_activation"]
        self.assertEqual(pa["n"], 0)
        self.assertGreater(pa["unverifiable"], 0)


# ---------------------------------------------------------------------------
# VERIFICATION REGRESSION = 0
# ---------------------------------------------------------------------------
class TestVerificationRegression(Lab):

    def test_l01_correccao_mantida_com_verificacao_degradada_reverte(self):
        pid = self.activar()
        a = []
        for i in range(4):
            a += EV.observe_outcome(self.store, rec(f"d{i}", ok=True, sver=2, indep=0),
                                    registry=self.registry)
        self.assertEqual(a[-1]["action"], "ROLLED_BACK")
        self.assertTrue(a[-1]["decided_by"].startswith("verification"))

    def test_l02_amostra_apagada_nao_sustenta_retencao(self):
        pid = self.activar()
        a = []
        for i in range(4):
            a += EV.observe_outcome(self.store, rec(f"b{i}", ok=True, sver=2),
                                    registry=self.registry)
        for i in range(8):
            a += EV.observe_outcome(
                self.store,
                dict(rec(f"u{i}", sver=2), trust="VERIFIED_PARTIAL",
                     verification_verified=0, verification_unproven=1),
                registry=self.registry)
        self.assertEqual(a[-1]["action"], "ROLLED_BACK")
        self.assertEqual(a[-1]["decided_by"], "verifiable_rate")

    def test_l03_usa_os_limiares_de_m30_e_nao_uns_proprios(self):
        import agent.decision_policy as dp
        self.assertIs(EV.regression_axes, dp.regression_axes)

    def test_l04_a_reversao_por_verificacao_restaura_o_procedimento(self):
        self.activar()
        for i in range(4):
            EV.observe_outcome(self.store, rec(f"e{i}", ok=True, sver=2, indep=0),
                               registry=self.registry)
        self.assertEqual(self.registry.inspect("sk1", project_id="p")["procedure"],
                         PROC_V1)


# ---------------------------------------------------------------------------
# AUDIT LOSS = 0
# ---------------------------------------------------------------------------
class TestAuditLoss(Lab):

    def test_m01_a_rejeitada_fica_com_a_razao(self):
        p, ms = self.proposta(source_outcomes=[])
        self.considerar(p, ms)
        d = self.store.get(p.proposal_id)
        self.assertEqual(d["status"], "REJECTED")
        self.assertTrue(d["reason"])
        self.assertTrue(d["history"])

    def test_m02_a_sombra_falhada_nao_e_apagada(self):
        ms, fontes = self.memoria(v1_ok=6, v1_n=6)
        p = EV.propose_skill_evolution(self.registry.inspect("sk1", project_id="p"),
                                       procedure=PROC_V2, rationale="x",
                                       source_outcomes=fontes, validation="pytest verde")
        self.considerar(p, ms)
        d = self.store.get(p.proposal_id)
        self.assertTrue(d["shadow"])
        self.assertIn("comparison", d["shadow"])

    def test_m03_depois_de_reverter_o_percurso_inteiro_continua_la(self):
        pid = self.activar()
        EV.rollback(pid, self.store, registry=self.registry, reason="regressão")
        e = EV.explain(self.store, pid)
        estados = [h["to"] for h in e["history"]]
        self.assertEqual(estados, ["SHADOW", "APPROVED", "ACTIVE", "ROLLED_BACK"])
        self.assertTrue(e["source_outcomes"])
        self.assertTrue(e["comparison"])
        self.assertEqual(e["from_version"], 1)

    def test_m04_nenhuma_funcao_apaga_propostas(self):
        for n in ast.walk(ARVORE):
            if isinstance(n, ast.Delete):
                self.fail("o módulo apaga estado")
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute):
                self.assertNotIn(n.func.attr, ("pop", "clear", "popitem"))


if __name__ == "__main__":
    unittest.main()
