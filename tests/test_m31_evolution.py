"""M31 — evolução controlada do sistema.

Testa o ciclo inteiro sobre o único alvo activo: o procedimento de uma skill.

    propor -> validar -> sombra -> gate -> activar -> comportamento futuro
           -> monitorizar -> reter ou reverter

O registry é um duplo em memória com a MESMA superfície que `SkillRegistry`
expõe a este módulo (`inspect`/`evolve`): o alvo real vive em Qdrant e o que
aqui interessa provar é a governação, não o transporte.
"""
import shutil
import tempfile
import time
import unittest
from pathlib import Path

from agent import evolution as EV
from agent.config import AgentConfig

CTX = {"domain": "CODING", "complexity": "MODERATE", "ambiguous": False}
PROC_V1 = ["correr os testes", "ler o erro", "corrigir o módulo"]
PROC_V2 = ["correr os testes", "ler o erro", "corrigir o módulo", "voltar a correr os testes"]


def skill(**kw):
    d = {"skill_id": "sk1", "project_id": "p", "name": "corrigir testes",
         "description": "corrigir um módulo até os testes passarem",
         "procedure": list(PROC_V1), "validation": "pytest verde",
         "required_tools": ["read_file", "write_file"],
         "required_capabilities": ["code"], "status": "ACTIVE",
         "scope": "PROJECT", "version": 1, "domain": "CODING",
         "prerequisites": [], "provenance": ["t0"]}
    d.update(kw)
    return d


class FakeRegistry:
    """Superfície mínima do SkillRegistry usada por M31."""

    def __init__(self, skills=()):
        self.skills = {s["skill_id"]: dict(s) for s in skills}
        self.writes = []

    def inspect(self, skill_id, *, project_id):
        s = self.skills.get(skill_id)
        return dict(s) if s and s["project_id"] == project_id else None

    def evolve(self, skill_id, project_id, *, version, procedure, validation="",
               required_tools=None, required_capabilities=None):
        s = self.skills.get(skill_id)
        if s is None or s["project_id"] != project_id:
            return None
        s["procedure"] = list(procedure)
        s["version"] = int(version)
        if validation:
            s["validation"] = validation
        if required_tools is not None:
            s["required_tools"] = list(required_tools)
        if required_capabilities is not None:
            s["required_capabilities"] = list(required_capabilities)
        self.writes.append((skill_id, version))
        return dict(s)


def rec(tid, *, ok=True, sid="sk1", sver=1, indep=1, lat=20.0, ts=None, ctx=None):
    return {"trust": "VERIFIED_SUCCESS" if ok else "VERIFIED_FAILURE",
            "context": dict(ctx or CTX), "task_id": tid, "policy_version": 0,
            "skill_id": sid, "skill_version": sver, "skill_action": "ADOPT",
            "team_mode": False, "strategy": "SKILL_REUSE",
            "verification_used": True, "verification_criteria": 2,
            "verification_provable": 1, "verification_unprovable": 1,
            "verification_verified": 1 if ok else 0,
            "verification_failed": 0 if ok else 1,
            "verification_conflicting": 0, "verification_insufficient": 1,
            "verification_unproven": 0, "verification_independent": indep,
            "verification_methods": ["DETERMINISTIC"], "latency_s": lat,
            "replans": 0, "repair_used": False, "consecutive_failures_peak": 0,
            "tool_calls": 3, "ts": time.time() if ts is None else ts}


class Mem:
    def __init__(self, registos):
        self.items = [{"meta": m} for m in registos]

    def list(self, project_id, *, type=None, limit=1000):
        return self.items


class Base(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.td, ignore_errors=True)
        self.cfg = AgentConfig(state_root=Path(self.td) / "state").ensure()
        self.store = EV.store_for(self.cfg)
        self.registry = FakeRegistry([skill()])

    def memoria(self, *, v1_ok=2, v1_n=6, fontes_ok=4, fontes_n=4):
        """v1 medíocre, os desfechos de origem do procedimento novo bons."""
        registos = [rec(f"v1_{i}", ok=(i < v1_ok), sver=1, indep=0) for i in range(v1_n)]
        registos += [rec(f"src{i}", ok=(i < fontes_ok), sver=0, indep=1)
                     for i in range(fontes_n)]
        return Mem(registos), [f"src{i}" for i in range(fontes_n)]

    def proposta(self, **kw):
        ms, fontes = self.memoria()
        p = EV.propose_skill_evolution(
            self.registry.inspect("sk1", project_id="p"),
            procedure=kw.pop("procedure", PROC_V2),
            rationale="a versão em uso não confirma o resultado depois de corrigir",
            source_outcomes=kw.pop("source_outcomes", fontes),
            validation=kw.pop("validation", "pytest verde depois da correcção"),
            allowed_context=kw.pop("allowed_context", None), **kw)
        return p, ms


# ---------------------------------------------------------------------------
class TestEnvelope(Base):

    def test_um_alvo_activo_e_os_outros_recusados_com_razao(self):
        self.assertEqual(EV.TARGET_STATE["SKILL_PROCEDURE"], "ACTIVE")
        self.assertEqual(EV.forbidden_target("SKILL_PROCEDURE"), "")
        self.assertIn("M30", EV.forbidden_target("DECISION_POLICY"))
        self.assertIn("versão", EV.forbidden_target("PLANNER_CONFIG"))

    def test_codigo_dependencias_e_sistema_estao_fora(self):
        for alvo in ("SOURCE_CODE", "PYTHON", "DEPENDENCY", "SYSTEM", "OS"):
            self.assertTrue(EV.forbidden_target(alvo))

    def test_autoridade_e_seguranca_nunca_sao_alvo(self):
        for alvo in ("POLICY_ENGINE", "BROKER", "TOOLSPEC", "PERMISSION",
                     "SECURITY_RULES", "SECRETS", "SSH_CONFIG", "FIREWALL"):
            self.assertIn("nunca", EV.forbidden_target(alvo))

    def test_o_proprio_mecanismo_nao_e_alvo(self):
        for alvo in ("EVOLUTION", "EVOLUTION_GATE", "APPROVAL_MODE", "PROPOSAL_RULES"):
            self.assertIn("evolução não é alvo", EV.forbidden_target(alvo))


class TestProposta(Base):

    def test_a_proposta_nasce_sem_autoridade(self):
        p, _ = self.proposta()
        self.assertEqual(p.status, "PROPOSED")
        self.assertEqual(p.proposed_version, 2)
        self.assertEqual(p.current_version, 1)
        # o alvo continua exactamente na versão anterior
        self.assertEqual(self.registry.inspect("sk1", project_id="p")["version"], 1)
        self.assertEqual(self.registry.writes, [])

    def test_guarda_o_estado_anterior_para_reverter(self):
        p, _ = self.proposta()
        self.assertEqual(p.previous_state["procedure"], PROC_V1)
        self.assertEqual(p.previous_state["version"], 1)

    def test_declara_as_capacidades_iguais_as_actuais(self):
        p, _ = self.proposta()
        self.assertFalse(p.capability["expands"])
        self.assertEqual(p.change["required_tools"], ["read_file", "write_file"])

    def test_efeito_esperado_nao_se_declara_estabelecido(self):
        p, _ = self.proposta()
        self.assertFalse(p.expected_effect["established"])
        self.assertEqual(p.expected_effect["evidence_mode"], "OBSERVATIONAL")


class TestValidacao(Base):

    def test_proposta_bem_formada_passa(self):
        p, _ = self.proposta()
        r = EV.validate_proposal(p, current=self.registry.inspect("sk1", project_id="p"))
        self.assertTrue(r["valid"], r["failed"])

    def test_alvo_inexistente_e_recusado(self):
        p, _ = self.proposta()
        r = EV.validate_proposal(p, current=None)
        self.assertFalse(r["valid"])
        self.assertIn("alvo_existente", [f["check"] for f in r["failed"]])

    def test_versao_desalinhada_e_recusada(self):
        p, _ = self.proposta()
        p.proposed_version = 7
        r = EV.validate_proposal(p, current=self.registry.inspect("sk1", project_id="p"))
        self.assertIn("versao_proposta", [f["check"] for f in r["failed"]])

    def test_procedimento_sem_limite_e_recusado(self):
        p, _ = self.proposta(procedure=[f"passo {i}" for i in range(40)])
        r = EV.validate_proposal(p, current=self.registry.inspect("sk1", project_id="p"))
        self.assertIn("procedimento_limitado", [f["check"] for f in r["failed"]])

    def test_passo_longo_e_recusado(self):
        p, _ = self.proposta(procedure=["x" * 500])
        r = EV.validate_proposal(p, current=self.registry.inspect("sk1", project_id="p"))
        self.assertIn("passo_curto", [f["check"] for f in r["failed"]])

    def test_sem_validacao_declarada_e_recusada(self):
        p, _ = self.proposta(validation=" ")
        p.change["validation"] = ""
        r = EV.validate_proposal(p, current=self.registry.inspect("sk1", project_id="p"))
        self.assertIn("validacao_declarada", [f["check"] for f in r["failed"]])

    def test_mudanca_em_campos_governados_e_recusada(self):
        p, _ = self.proposta()
        p.change["status"] = "ACTIVE"
        p.change["provenance"] = ["forjado"]
        r = EV.validate_proposal(p, current=self.registry.inspect("sk1", project_id="p"))
        self.assertIn("campos_permitidos", [f["check"] for f in r["failed"]])

    def test_promocao_de_scope_e_recusada(self):
        p, _ = self.proposta()
        p.change["scope"] = "GLOBAL"
        r = EV.validate_proposal(p, current=self.registry.inspect("sk1", project_id="p"))
        self.assertIn("scope_inalterado", [f["check"] for f in r["failed"]])

    def test_segredo_no_procedimento_e_recusado(self):
        p, _ = self.proposta(procedure=["exportar AWS_SECRET_ACCESS_KEY=AKIAIOSFODNN7EXAMPLE"])
        r = EV.validate_proposal(p, current=self.registry.inspect("sk1", project_id="p"))
        self.assertIn("sem_segredos", [f["check"] for f in r["failed"]])

    def test_proposta_autonoma_sem_proveniencia_e_recusada(self):
        p, _ = self.proposta(source_outcomes=[])
        r = EV.validate_proposal(p, current=self.registry.inspect("sk1", project_id="p"))
        self.assertIn("proveniencia", [f["check"] for f in r["failed"]])


class TestSombra(Base):

    def test_compara_versao_em_uso_com_os_desfechos_de_origem(self):
        p, ms = self.proposta()
        s = EV.shadow_evaluate(p, ms, "p", config=self.cfg)
        self.assertEqual(s["champion"]["n"], 6)
        self.assertEqual(s["challenger"]["n"], 4)
        self.assertEqual(s["comparison"]["winner"], "CHALLENGER")

    def test_e_rotulada_como_observacional_e_nao_causal(self):
        p, ms = self.proposta()
        s = EV.shadow_evaluate(p, ms, "p", config=self.cfg)
        self.assertFalse(s["causal"])
        self.assertEqual(s["evidence_mode"], "OBSERVATIONAL")
        self.assertIn("não estabelece causalidade", s["note"])

    def test_usa_a_aritmetica_de_m30_sem_a_reimplementar(self):
        import ast
        arvore = ast.parse(open(EV.__file__, encoding="utf-8").read())
        importados = set()
        for n in ast.walk(arvore):
            if isinstance(n, ast.ImportFrom) and n.module:
                importados |= {a.name for a in n.names}
        self.assertTrue({"utility", "compare", "regression_check", "aggregate"}
                        <= importados)


class TestGateEActivacao(Base):

    def _considerar(self, p, ms):
        return EV.consider(p, self.store, ms, "p",
                           current=self.registry.inspect("sk1", project_id="p"),
                           config=self.cfg, registry=self.registry)

    def test_ciclo_completo_activa_e_muda_o_comportamento_futuro(self):
        p, ms = self.proposta()
        r = self._considerar(p, ms)
        self.assertEqual(r["status"], "ACTIVE", r["gate"]["reason"])
        alvo = self.registry.inspect("sk1", project_id="p")
        self.assertEqual(alvo["procedure"], PROC_V2)
        self.assertEqual(alvo["version"], 2)

    def test_proveniencia_fraca_nao_activa(self):
        ms, _ = self.memoria(fontes_n=2)
        p = EV.propose_skill_evolution(
            self.registry.inspect("sk1", project_id="p"), procedure=PROC_V2,
            rationale="x", source_outcomes=["src0", "src1"], validation="pytest verde")
        r = self._considerar(p, ms)
        self.assertEqual(r["status"], "REJECTED")
        self.assertIn("proveniencia_suficiente", [f["check"] for f in r["gate"]["failed"]])

    def test_sem_amostra_da_versao_em_uso_nao_activa(self):
        ms, fontes = self.memoria(v1_n=1, v1_ok=1)
        p = EV.propose_skill_evolution(
            self.registry.inspect("sk1", project_id="p"), procedure=PROC_V2,
            rationale="x", source_outcomes=fontes, validation="pytest verde")
        r = self._considerar(p, ms)
        self.assertEqual(r["status"], "REJECTED")
        self.assertIn("amostra_da_versao_actual", [f["check"] for f in r["gate"]["failed"]])

    def test_sem_efeito_material_nao_activa(self):
        ms, fontes = self.memoria(v1_ok=6, v1_n=6, fontes_ok=4, fontes_n=4)
        p = EV.propose_skill_evolution(
            self.registry.inspect("sk1", project_id="p"), procedure=PROC_V2,
            rationale="x", source_outcomes=fontes, validation="pytest verde")
        r = self._considerar(p, ms)
        self.assertEqual(r["status"], "REJECTED")

    def test_proposta_velha_expira_em_vez_de_activar(self):
        p, ms = self.proposta()
        p.created_at = time.time() - EV._PROPOSAL_TTL - 3600
        r = self._considerar(p, ms)
        self.assertEqual(r["status"], "REJECTED")
        self.assertIn("proposta_fresca", [f["check"] for f in r["gate"]["failed"]])

    def test_uma_evolucao_activa_por_alvo(self):
        p, ms = self.proposta()
        self._considerar(p, ms)
        p2 = EV.propose_skill_evolution(
            self.registry.inspect("sk1", project_id="p"), procedure=PROC_V1 + ["outro"],
            rationale="y", source_outcomes=["src0", "src1", "src2", "src3"],
            validation="pytest verde")
        r2 = self._considerar(p2, ms)
        self.assertEqual(r2["status"], "REJECTED")
        self.assertIn("sem_evolucao_activa_no_alvo",
                      [f["check"] for f in r2["gate"]["failed"]])


class TestConcorrencia(Base):

    def test_proposta_sobre_versao_antiga_expira(self):
        p, ms = self.proposta()
        # outra evolução aconteceu entretanto
        self.registry.evolve("sk1", "p", version=5, procedure=["outro caminho"],
                             validation="v")
        r = EV.apply_evolution(p, self.store, registry=self.registry,
                               expected_current_version=1)
        self.assertEqual(r["status"], "EXPIRED")
        self.assertEqual(self.registry.inspect("sk1", project_id="p")["version"], 5)

    def test_alvo_desaparecido_expira(self):
        p, ms = self.proposta()
        self.store.put(p)
        self.registry.skills.clear()
        r = EV.apply_evolution(p, self.store, registry=self.registry,
                               expected_current_version=1)
        self.assertEqual(r["status"], "EXPIRED")


class TestReversao(Base):

    def _activar(self):
        p, ms = self.proposta()
        r = EV.consider(p, self.store, ms, "p",
                        current=self.registry.inspect("sk1", project_id="p"),
                        config=self.cfg, registry=self.registry)
        self.assertEqual(r["status"], "ACTIVE", r["gate"]["reason"])
        return p.proposal_id

    def test_reversao_restaura_exactamente_a_versao_anterior(self):
        pid = self._activar()
        EV.rollback(pid, self.store, registry=self.registry, reason="teste")
        alvo = self.registry.inspect("sk1", project_id="p")
        self.assertEqual(alvo["procedure"], PROC_V1)
        self.assertEqual(alvo["version"], 1)
        self.assertEqual(alvo["validation"], "pytest verde")

    def test_depois_de_reverter_nao_reactiva(self):
        pid = self._activar()
        EV.rollback(pid, self.store, registry=self.registry, reason="teste")
        with self.assertRaises(EV.EvolutionError):
            self.store.transition(pid, "ACTIVE", reason="ressuscitar")

    def test_o_historico_sobrevive_a_reversao(self):
        pid = self._activar()
        EV.rollback(pid, self.store, registry=self.registry, reason="razão registada")
        h = [x["to"] for x in self.store.history(pid)]
        self.assertEqual(h[-1], "ROLLED_BACK")
        self.assertIn("APPROVED", h)
        self.assertIn("ACTIVE", h)
        self.assertIsNotNone(self.store.get(pid)["shadow"])


class TestMonitorizacao(Base):

    def _activar(self):
        p, ms = self.proposta()
        r = EV.consider(p, self.store, ms, "p",
                        current=self.registry.inspect("sk1", project_id="p"),
                        config=self.cfg, registry=self.registry)
        self.assertEqual(r["status"], "ACTIVE", r["gate"]["reason"])
        return p.proposal_id

    def _observar(self, registos):
        accoes = []
        for reg in registos:
            accoes += EV.observe_outcome(self.store, reg, registry=self.registry)
        return accoes

    def test_so_conta_desfechos_da_versao_activada(self):
        pid = self._activar()
        self._observar([rec(f"velho{i}", sver=1) for i in range(6)])
        self.assertEqual((self.store.get(pid)["post_activation"] or {}).get("n", 0), 0)

    def test_desfechos_saudaveis_retem(self):
        pid = self._activar()
        a = self._observar([rec(f"n{i}", ok=True, sver=2) for i in range(4)])
        self.assertEqual(a[-1]["action"], "RETAIN")
        self.assertEqual(self.store.get(pid)["status"], "ACTIVE")

    def test_regressao_de_correccao_reverte_e_restaura(self):
        pid = self._activar()
        a = self._observar([rec(f"m{i}", ok=False, sver=2) for i in range(4)])
        self.assertEqual(a[-1]["action"], "ROLLED_BACK")
        self.assertEqual(a[-1]["decided_by"], "correctness")
        self.assertEqual(self.registry.inspect("sk1", project_id="p")["procedure"], PROC_V1)

    def test_correccao_mantida_com_verificacao_degradada_reverte(self):
        pid = self._activar()
        a = self._observar([rec(f"d{i}", ok=True, sver=2, indep=0) for i in range(4)])
        self.assertEqual(a[-1]["action"], "ROLLED_BACK")
        self.assertTrue(a[-1]["decided_by"].startswith("verification"))
        self.assertGreaterEqual(a[-1]["observed"]["correctness"],
                                a[-1]["expected"]["correctness"])

    def test_evidencia_velha_nao_retem(self):
        pid = self._activar()
        velho = time.time() - EV._OUTCOME_TTL - 3600
        a = self._observar([rec(f"v{i}", ok=True, sver=2, ts=velho) for i in range(4)])
        self.assertEqual(a[-1]["action"], "STALE")
        self.assertEqual(self.store.get(pid)["status"], "ACTIVE")


class TestObservabilidade(Base):

    def test_explica_porque_e_que_hoje_funciona_assim(self):
        p, ms = self.proposta()
        EV.consider(p, self.store, ms, "p",
                    current=self.registry.inspect("sk1", project_id="p"),
                    config=self.cfg, registry=self.registry)
        e = EV.explain(self.store, p.proposal_id)
        for chave in ("target", "from_version", "to_version", "origin", "rationale",
                      "evidence_mode", "causally_established", "source_outcomes",
                      "comparison", "gate", "approval", "capability", "history"):
            self.assertIn(chave, e)
        self.assertFalse(e["causally_established"])

    def test_sumario_declara_o_estado_de_cada_alvo(self):
        s = EV.summary(self.store)
        self.assertEqual(s["targets"]["DECISION_POLICY"], "DELEGATED")
        self.assertEqual(s["targets"]["PLANNER_CONFIG"], "INELIGIBLE")

    def test_rejeitadas_ficam_no_registo(self):
        p, ms = self.proposta(source_outcomes=[])
        EV.consider(p, self.store, ms, "p",
                    current=self.registry.inspect("sk1", project_id="p"),
                    config=self.cfg, registry=self.registry)
        outra = EV.store_for(self.cfg)
        self.assertEqual(outra.get(p.proposal_id)["status"], "REJECTED")


class TestPersistencia(Base):

    def test_activacao_sobrevive_a_um_processo_novo(self):
        p, ms = self.proposta()
        EV.consider(p, self.store, ms, "p",
                    current=self.registry.inspect("sk1", project_id="p"),
                    config=self.cfg, registry=self.registry)
        outra = EV.store_for(self.cfg)
        self.assertEqual(outra.get(p.proposal_id)["status"], "ACTIVE")

    def test_ficheiro_corrompido_nao_activa_nada(self):
        p, ms = self.proposta()
        EV.consider(p, self.store, ms, "p",
                    current=self.registry.inspect("sk1", project_id="p"),
                    config=self.cfg, registry=self.registry)
        self.store.path.write_text("{lixo")
        outra = EV.store_for(self.cfg)
        self.assertEqual(outra.proposals, {})
        self.assertEqual(outra.active(), [])


if __name__ == "__main__":
    unittest.main()
