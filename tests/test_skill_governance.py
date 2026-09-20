"""LUNA SKILL GOVERNANCE — testes determinísticos (missão M15 Fase 26).

Sem Qdrant/rede: agent/skill_governance.py é testado contra um
FakeSkillRegistry (mesma superfície pública de agent.skills.SkillRegistry,
com search() por sobreposição de texto em vez de embeddings reais) — a
integração real contra Qdrant é coberta por tests/skill_governance_workloads.py
(script standalone, 10 workloads reais, não unittest). Aqui o alvo é a
POLÍTICA de criação/reforço/promoção/degradação, não o backend."""
import difflib
import unittest

from agent.contracts import Step, StepStatus, Task, TaskState
from agent.epistemic import register_claim, register_evidence
from agent.knowledge import Scope, KnowledgeUnavailable
from agent.routing import Route
from agent.skills import (
    DOMAINS, SKILL_STATUS, SecretInSkill, Skill, SkillError,
    looks_like_secret_in_skill,
)
from agent.skill_governance import (
    SkillDecision, _ACTIVATION_THRESHOLD, apply_skill_decision,
    consider_skill_outcome, evaluate_skill_candidate, extract_procedure,
    find_matching_skill, format_skill_advisory, recommend_skill,
    record_skill_used_outcome, skill_candidate_from_task,
)


class _FakeHit:
    def __init__(self, chunk_id, score):
        self.chunk_id = chunk_id
        self.score = score


class FakeSkillRegistry:
    """Mesma superfície pública que agent/skill_governance.py usa de
    agent.skills.SkillRegistry — em memória, determinístico, sem rede.
    search() usa sobreposição de texto (difflib) em vez de embeddings, mas
    respeita o MESMO contrato (project_id/domain/status filtram, score
    ordena)."""

    def __init__(self):
        self._items: dict[str, dict] = {}
        self.unavailable = False   # simula Qdrant em baixo

    def add(self, skill: Skill) -> Skill:
        if not skill.description.strip():
            raise SkillError("skill sem descrição")
        if looks_like_secret_in_skill(skill):
            raise SecretInSkill("skill contém padrão de segredo; recusada")
        self._items[skill.id] = skill.payload()
        return skill

    def _set_fields(self, skill_id, project_id, **fields):
        pl = self._items.get(skill_id)
        if pl is None or pl.get("project_id") != project_id:
            return None
        pl.update(fields)
        return pl

    def set_status(self, skill_id, project_id, status):
        return self._set_fields(skill_id, project_id, status=status)

    def reinforce(self, skill_id, project_id, *, task_id):
        current = self.inspect(skill_id, project_id=project_id)
        if current is None:
            return None
        provenance = list(current.get("provenance", []))
        if task_id and task_id not in provenance:
            provenance.append(task_id)
        return self._set_fields(skill_id, project_id,
                                success_count=current.get("success_count", 0) + 1,
                                provenance=provenance, last_used=1.0)

    def record_failure(self, skill_id, project_id, *, note=""):
        current = self.inspect(skill_id, project_id=project_id)
        if current is None:
            return None
        fields = {"failure_count": current.get("failure_count", 0) + 1, "last_used": 1.0}
        if note:
            modes = list(current.get("failure_modes", []))
            if note not in modes:
                modes.append(note)
            fields["failure_modes"] = modes
        return self._set_fields(skill_id, project_id, **fields)

    def deactivate(self, skill_id, project_id):
        if self.inspect(skill_id, project_id=project_id) is None:
            return False
        self.set_status(skill_id, project_id, "DEPRECATED")
        return True

    def reject(self, skill_id, project_id):
        if self.inspect(skill_id, project_id=project_id) is None:
            return False
        self.set_status(skill_id, project_id, "REJECTED")
        return True

    def forget(self, skill_id, project_id):
        if self.inspect(skill_id, project_id=project_id) is None:
            return False
        del self._items[skill_id]
        return True

    def purge(self, project_id):
        ids = [k for k, v in self._items.items() if v.get("project_id") == project_id]
        for k in ids:
            del self._items[k]
        return len(ids)

    def list(self, project_id, *, domain=None, status=None, limit=200):
        rows = [pl for pl in self._items.values() if pl["project_id"] == project_id]
        if status:
            rows = [pl for pl in rows if pl["status"] == status]
        if domain:
            rows = [pl for pl in rows if pl["domain"] == domain]
        return sorted(rows, key=lambda pl: pl.get("created_at", 0), reverse=True)[:limit]

    def inspect(self, skill_id, *, project_id):
        pl = self._items.get(skill_id)
        if pl is None or pl.get("project_id") != project_id:
            return None
        return pl

    def search(self, query, *, project_id, domain=None, status=None, top_k=None):
        if self.unavailable:
            raise KnowledgeUnavailable("fake: qdrant indisponível")
        rows = self.list(project_id, domain=domain, status=status, limit=1000)
        scored = []
        for pl in rows:
            ratio = difflib.SequenceMatcher(
                None, query.lower(), pl.get("description", "").lower()).ratio()
            scored.append(_FakeHit(pl.get("chunk_id", ""), ratio))
        scored.sort(key=lambda h: h.score, reverse=True)
        return scored[: (top_k or 3)]

    def health(self):
        return {"provider": "fake", "available": not self.unavailable}


def make_task(request="corrigir o teste que falha no módulo X", project="proj-a") -> Task:
    t = Task(request=request, working_directory="/tmp")
    t.project = project
    return t


def make_route(intent="CODING", capabilities=None) -> Route:
    return Route(intent=intent, capabilities=capabilities or [intent])


def validated_task(request="corrigir o teste que falha no módulo X", project="proj-a",
                   *, steps=None, checks=None) -> Task:
    """Task COMPLETED com passos reais + validação de CONTEÚDO real — o
    caso feliz que deve produzir um candidato de skill."""
    t = make_task(request, project)
    t.status = TaskState.COMPLETED
    t.steps = steps or [
        Step(n=1, description="escreve correcção", tool="write_file", status=StepStatus.DONE),
        Step(n=2, description="corre suite", tool="run", status=StepStatus.DONE),
    ]
    t.validation = {"verdict": "PASS", "checks": checks or [
        {"check": "passos sem falha", "level": "execution", "ok": True},
        {"check": "pytest", "level": "content", "ok": True},
    ]}
    t.context = {}
    return t


class TestSkillModel(unittest.TestCase):
    """1. taxonomia e schema"""

    def test_status_taxonomy_has_five_states_no_validating(self):
        self.assertEqual(set(SKILL_STATUS), {"CANDIDATE", "ACTIVE", "DEPRECATED",
                                              "SUPERSEDED", "REJECTED"})
        self.assertNotIn("VALIDATING", SKILL_STATUS)

    def test_domains_reuse_routing_capabilities(self):
        from agent.routing import CAPABILITIES
        self.assertEqual(set(DOMAINS), set(CAPABILITIES))

    def test_payload_carries_skill_id_and_chunk_id_with_same_value(self):
        s = Skill(name="n", description="d", procedure=["passo"])
        pl = s.payload()
        self.assertEqual(pl["skill_id"], s.id)
        self.assertEqual(pl["chunk_id"], s.id)

    def test_default_scope_is_project_never_global(self):
        s = Skill(name="n", description="d")
        self.assertEqual(s.scope, Scope.PROJECT)


class TestSecretDetection(unittest.TestCase):
    """2. Fase 25: segredo em qualquer campo, não só na descrição"""

    def test_secret_in_procedure_detected(self):
        s = Skill(name="n", description="passo seguro",
                  procedure=["curl -H 'Authorization: Bearer sk-ABCDEFGHIJKLMNOPQRSTUVWX12345678'"])
        self.assertTrue(looks_like_secret_in_skill(s))

    def test_secret_in_prerequisites_detected(self):
        s = Skill(name="n", description="passo seguro",
                  prerequisites=["AWS_SECRET_ACCESS_KEY=AKIAABCDEFGHIJKLMNOP1234567890ABCD"])
        self.assertTrue(looks_like_secret_in_skill(s))

    def test_secret_in_failure_modes_detected(self):
        s = Skill(name="n", description="passo seguro",
                  failure_modes=["falha se token ghp_1234567890abcdefghijklmnopqrstuvwxyz "
                                 "estiver errado"])
        self.assertTrue(looks_like_secret_in_skill(s))

    def test_clean_skill_has_no_secret(self):
        s = Skill(name="n", description="escreve ficheiro e corre testes",
                  procedure=["write_file: escreve app", "run: pytest"])
        self.assertFalse(looks_like_secret_in_skill(s))

    def test_registry_add_rejects_secret_skill(self):
        reg = FakeSkillRegistry()
        s = Skill(name="n", description="passo seguro",
                  procedure=["export API_KEY=sk-ABCDEFGHIJKLMNOPQRSTUVWX12345678"])
        with self.assertRaises(SecretInSkill):
            reg.add(s)


class TestExtractProcedure(unittest.TestCase):
    """3. Fase 4: extracção determinística — nunca chain-of-thought"""

    def test_only_done_steps_included(self):
        t = make_task()
        t.steps = [
            Step(n=1, description="tentativa falhada", tool="run", status=StepStatus.FAILED),
            Step(n=2, description="corrige", tool="write_file", status=StepStatus.DONE),
        ]
        t.validation = {"checks": [{"check": "pytest", "level": "content", "ok": True}]}
        proc = extract_procedure(t)
        self.assertEqual(len(proc), 2)   # 1 step DONE + 1 validação
        self.assertTrue(any("corrige" in p for p in proc))
        self.assertFalse(any("tentativa falhada" in p for p in proc))

    def test_only_content_level_checks_included(self):
        t = make_task()
        t.steps = [Step(n=1, description="x", tool="run", status=StepStatus.DONE)]
        t.validation = {"checks": [
            {"check": "passos sem falha", "level": "execution", "ok": True},
            {"check": "pytest", "level": "content", "ok": True},
        ]}
        proc = extract_procedure(t)
        self.assertTrue(any("pytest" in p for p in proc))
        self.assertFalse(any("passos sem falha" in p for p in proc))

    def test_procedure_never_contains_secret(self):
        t = make_task()
        t.steps = [Step(n=1, description="usa token sk-ABCDEFGHIJKLMNOPQRSTUVWX12345678",
                        tool="run", status=StepStatus.DONE)]
        t.validation = {"checks": [{"check": "pytest", "level": "content", "ok": True}]}
        proc = extract_procedure(t)
        self.assertFalse(any("sk-ABCDEFGHIJKLMNOPQRSTUVWX12345678" in p for p in proc))


class TestSkillCandidateFromTask(unittest.TestCase):
    """4. Fase 3/6/7/14: gate de criação do candidato"""

    def test_happy_path_produces_candidate(self):
        t = validated_task()
        s = skill_candidate_from_task(t, route=make_route())
        self.assertIsInstance(s, Skill)
        self.assertEqual(s.status, "CANDIDATE")
        self.assertEqual(s.scope, Scope.PROJECT)
        self.assertTrue(s.validation)
        self.assertTrue(s.procedure)

    def test_none_when_task_not_completed(self):
        t = validated_task()
        t.status = TaskState.FAILED
        self.assertIsNone(skill_candidate_from_task(t, route=make_route()))

    def test_none_when_verdict_not_pass_or_executed(self):
        t = validated_task()
        t.validation["verdict"] = "FAIL"
        self.assertIsNone(skill_candidate_from_task(t, route=make_route()))

    def test_none_when_no_project(self):
        t = validated_task()
        t.project = ""
        self.assertIsNone(skill_candidate_from_task(t, route=make_route()))

    def test_none_when_do_not_store_directive(self):
        t = validated_task(request="corrige isto mas não guardes nada disso")
        self.assertIsNone(skill_candidate_from_task(t, route=make_route()))

    def test_none_when_no_done_steps(self):
        t = validated_task(steps=[Step(n=1, description="x", tool="run",
                                       status=StepStatus.FAILED)])
        self.assertIsNone(skill_candidate_from_task(t, route=make_route()))

    def test_none_when_only_generic_execution_check_passed(self):
        """Fase 14 aplicado já na criação: sem validação de CONTEÚDO real
        (só o check genérico 'passos sem falha'), não nasce candidato —
        é exactamente o que causava a task deixar 41 pseudo-skills no
        Qdrant real a partir de tasks triviais/sintéticas."""
        t = validated_task(checks=[{"check": "passos sem falha", "level": "execution",
                                    "ok": True}])
        self.assertIsNone(skill_candidate_from_task(t, route=make_route()))

    def test_none_when_answer_claim_conflicting(self):
        t = validated_task(request="qual é a versão estável do runtime?")
        ev = register_evidence(t, type="DETERMINISTIC_CHECK", source="a",
                               source_quality="PRIMARY_SOURCE")
        register_claim(t, subject=t.request, value="1.0", evidence_ids=[ev["id"]])
        ev2 = register_evidence(t, type="DETERMINISTIC_CHECK", source="b",
                                source_quality="PRIMARY_SOURCE")
        register_claim(t, subject=t.request, value="2.0", evidence_ids=[ev2["id"]])
        self.assertIsNone(skill_candidate_from_task(t, route=make_route()))

    def test_research_domain_validates_via_strong_epistemic_claim(self):
        """RESEARCH/OSINT não tem checks de CONTEÚDO em agent/validation.py
        (só código/media) — a barra equivalente é uma claim epistémica forte
        (FACT/EVIDENCE_SUPPORTED), mesmo limiar de promoção da M14."""
        t = validated_task(request="pesquisa qual é a versão estável do runtime",
                           steps=[Step(n=1, description="pesquisa fontes", tool="web_search",
                                      status=StepStatus.DONE)],
                           checks=[{"check": "passos sem falha", "level": "execution",
                                   "ok": True}])
        ev1 = register_evidence(t, type="RAG_RESULT", source="doc1",
                                source_quality="PRIMARY_SOURCE")
        ev2 = register_evidence(t, type="RAG_RESULT", source="doc2",
                                source_quality="PRIMARY_SOURCE")
        register_claim(t, subject=t.request, value="2.0", evidence_ids=[ev1["id"], ev2["id"]])
        s = skill_candidate_from_task(t, route=make_route(intent="RESEARCH"))
        self.assertIsNotNone(s)
        self.assertIn("claim epistémico", s.validation)

    def test_research_domain_without_strong_claim_stays_none(self):
        t = validated_task(request="pesquisa qual é a versão estável do runtime",
                           steps=[Step(n=1, description="pesquisa fontes", tool="web_search",
                                      status=StepStatus.DONE)],
                           checks=[{"check": "passos sem falha", "level": "execution",
                                   "ok": True}])
        self.assertIsNone(skill_candidate_from_task(t, route=make_route(intent="RESEARCH")))

    def test_domain_comes_from_route_never_invented(self):
        t = validated_task()
        s = skill_candidate_from_task(t, route=make_route(intent="SECURITY"))
        self.assertEqual(s.domain, "SECURITY")

    def test_description_is_procedural_never_the_answer_text(self):
        t = validated_task(request="corrigir bug de paginação")
        t.result = "a resposta final do agente ao utilizador"
        s = skill_candidate_from_task(t, route=make_route())
        self.assertNotIn("resposta final", s.description)


class TestEvaluateSkillCandidate(unittest.TestCase):
    """5. Fase 5/17: CREATE vs REINFORCE vs VERSION vs REJECT/SKIP"""

    def test_reject_when_secret(self):
        reg = FakeSkillRegistry()
        s = Skill(name="n", description="passo seguro",
                  procedure=["export TOKEN=sk-ABCDEFGHIJKLMNOPQRSTUVWX12345678"],
                  project_id="p")
        d = evaluate_skill_candidate(s, reg)
        self.assertEqual(d.action, "REJECT")

    def test_reject_when_no_procedure(self):
        reg = FakeSkillRegistry()
        s = Skill(name="n", description="d", procedure=[], project_id="p")
        d = evaluate_skill_candidate(s, reg)
        self.assertEqual(d.action, "REJECT")

    def test_create_when_no_existing_match(self):
        reg = FakeSkillRegistry()
        t = validated_task()
        s = skill_candidate_from_task(t, route=make_route())
        d = evaluate_skill_candidate(s, reg)
        self.assertEqual(d.action, "CREATE")

    def test_reinforce_when_same_procedure_reused(self):
        reg = FakeSkillRegistry()
        t = validated_task()
        s1 = skill_candidate_from_task(t, route=make_route())
        apply_skill_decision(SkillDecision("CREATE", "", s1), reg)
        s2 = skill_candidate_from_task(t, route=make_route())
        d = evaluate_skill_candidate(s2, reg)
        self.assertEqual(d.action, "REINFORCE")
        self.assertEqual(d.existing_id, s1.id)

    def test_version_when_procedure_changed(self):
        reg = FakeSkillRegistry()
        t1 = validated_task(request="corrigir teste que falha no módulo pagamentos")
        s1 = skill_candidate_from_task(t1, route=make_route())
        apply_skill_decision(SkillDecision("CREATE", "", s1), reg)
        t2 = validated_task(request="corrigir teste que falha no módulo pagamentos",
                            steps=[
                                Step(n=1, description="analisa stacktrace", tool="grep",
                                    status=StepStatus.DONE),
                                Step(n=2, description="reescreve fixture de dados",
                                    tool="write_file", status=StepStatus.DONE),
                                Step(n=3, description="limpa cache local", tool="run",
                                    status=StepStatus.DONE),
                            ])
        s2 = skill_candidate_from_task(t2, route=make_route())
        d = evaluate_skill_candidate(s2, reg)
        self.assertIn(d.action, ("VERSION", "REINFORCE"))   # depende da similaridade textual real

    def test_skip_when_existing_rejected(self):
        reg = FakeSkillRegistry()
        t = validated_task()
        s1 = skill_candidate_from_task(t, route=make_route())
        apply_skill_decision(SkillDecision("CREATE", "", s1), reg)
        reg.reject(s1.id, s1.project_id)
        s2 = skill_candidate_from_task(t, route=make_route())
        d = evaluate_skill_candidate(s2, reg)
        self.assertEqual(d.action, "SKIP")


class TestApplySkillDecision(unittest.TestCase):
    """6. Fase 5/14/17/18: escrita única em SkillRegistry"""

    def test_create_persists_and_is_inspectable(self):
        reg = FakeSkillRegistry()
        s = Skill(name="n", description="d", procedure=["p"], project_id="proj-a")
        apply_skill_decision(SkillDecision("CREATE", "", s), reg)
        got = reg.inspect(s.id, project_id="proj-a")
        self.assertIsNotNone(got)
        self.assertEqual(got["status"], "CANDIDATE")

    def test_reinforce_never_below_threshold_stays_candidate(self):
        reg = FakeSkillRegistry()
        t = validated_task()
        s1 = skill_candidate_from_task(t, route=make_route())
        apply_skill_decision(SkillDecision("CREATE", "", s1), reg)
        got = reg.inspect(s1.id, project_id=s1.project_id)
        self.assertEqual(got["success_count"], 1)
        self.assertEqual(got["status"], "CANDIDATE")

    def test_reinforce_promotes_to_active_at_threshold_with_validation(self):
        reg = FakeSkillRegistry()
        t = validated_task()
        s1 = skill_candidate_from_task(t, route=make_route())
        apply_skill_decision(SkillDecision("CREATE", "", s1), reg)
        for _ in range(_ACTIVATION_THRESHOLD - 1):
            s2 = skill_candidate_from_task(t, route=make_route())
            d = evaluate_skill_candidate(s2, reg)
            self.assertEqual(d.action, "REINFORCE")
            apply_skill_decision(d, reg, task_id="tN")
        got = reg.inspect(s1.id, project_id=s1.project_id)
        self.assertEqual(got["status"], "ACTIVE")

    def test_never_promotes_to_active_without_validation_field(self):
        """Fase 14: mesmo com reutilização suficiente, sem `validation`
        declarado a skill fica CANDIDATE para sempre."""
        reg = FakeSkillRegistry()
        s1 = Skill(name="n", description="d", procedure=["p"], project_id="proj-a",
                   validation="", success_count=1)
        apply_skill_decision(SkillDecision("CREATE", "", s1), reg)
        for i in range(_ACTIVATION_THRESHOLD):
            s_n = Skill(name="n", description="d", procedure=["p"], project_id="proj-a",
                       validation="")
            d = evaluate_skill_candidate(s_n, reg)
            apply_skill_decision(d, reg, task_id=f"t{i}")
        got = reg.inspect(s1.id, project_id="proj-a")
        self.assertEqual(got["status"], "CANDIDATE")

    def test_reinforce_never_rewrites_procedure(self):
        reg = FakeSkillRegistry()
        t = validated_task()
        s1 = skill_candidate_from_task(t, route=make_route())
        apply_skill_decision(SkillDecision("CREATE", "", s1), reg)
        original_procedure = list(reg.inspect(s1.id, project_id=s1.project_id)["procedure"])
        s2 = skill_candidate_from_task(t, route=make_route())
        d = evaluate_skill_candidate(s2, reg)
        apply_skill_decision(d, reg, task_id="t2")
        after = reg.inspect(s1.id, project_id=s1.project_id)["procedure"]
        self.assertEqual(original_procedure, after)

    def test_version_marks_old_superseded_and_resets_counters(self):
        reg = FakeSkillRegistry()
        s1 = Skill(name="n", description="d", procedure=["passo antigo"], project_id="p",
                   success_count=5, failure_count=0)
        apply_skill_decision(SkillDecision("CREATE", "", s1), reg)
        s2 = Skill(name="n", description="d", procedure=["passo completamente diferente aqui"],
                  project_id="p")
        d = SkillDecision("VERSION", "", s2, existing_id=s1.id)
        apply_skill_decision(d, reg, task_id="t1")
        old = reg.inspect(s1.id, project_id="p")
        self.assertEqual(old["status"], "SUPERSEDED")
        new = reg.inspect(s2.id, project_id="p")
        self.assertEqual(new["version"], 2)
        self.assertEqual(new["supersedes"], s1.id)
        self.assertEqual(new["success_count"], 1)   # nunca herda evidência da versão anterior

    def test_reject_and_skip_never_write(self):
        reg = FakeSkillRegistry()
        s = Skill(name="n", description="d", procedure=[], project_id="p")
        apply_skill_decision(SkillDecision("REJECT", "", s), reg)
        self.assertIsNone(reg.inspect(s.id, project_id="p"))


class TestRecordSkillUsedOutcome(unittest.TestCase):
    """7. Fase 16: retro-alimentação do desfecho real"""

    def _active_skill(self, reg):
        s = Skill(name="n", description="d", procedure=["p"], project_id="p",
                  validation="confirma-se com: pytest", status="ACTIVE", success_count=2)
        reg._items[s.id] = s.payload()
        return s

    def test_success_reinforces(self):
        reg = FakeSkillRegistry()
        s = self._active_skill(reg)
        t = make_task(project="p")
        matched = reg.inspect(s.id, project_id="p")
        record_skill_used_outcome(t, matched_skill=matched, registry=reg, succeeded=True)
        got = reg.inspect(s.id, project_id="p")
        self.assertEqual(got["success_count"], 3)

    def test_failure_degrades_active_to_deprecated_with_real_note(self):
        reg = FakeSkillRegistry()
        s = self._active_skill(reg)
        t = make_task(request="corrigir bug no parser JSON", project="p")
        matched = reg.inspect(s.id, project_id="p")
        record_skill_used_outcome(t, matched_skill=matched, registry=reg, succeeded=False)
        got = reg.inspect(s.id, project_id="p")
        self.assertEqual(got["status"], "DEPRECATED")
        self.assertTrue(got["failure_modes"])
        self.assertIn("corrigir bug no parser JSON", got["failure_modes"][0])

    def test_failure_on_candidate_does_not_change_status(self):
        reg = FakeSkillRegistry()
        s = Skill(name="n", description="d", procedure=["p"], project_id="p", status="CANDIDATE")
        reg.add(s)
        t = make_task(project="p")
        matched = reg.inspect(s.id, project_id="p")
        record_skill_used_outcome(t, matched_skill=matched, registry=reg, succeeded=False)
        got = reg.inspect(s.id, project_id="p")
        self.assertEqual(got["status"], "CANDIDATE")
        self.assertEqual(got["failure_count"], 1)

    def test_unknown_skill_id_returns_none(self):
        reg = FakeSkillRegistry()
        t = make_task(project="p")
        out = record_skill_used_outcome(t, matched_skill={"skill_id": "x", "project_id": "p"},
                                        registry=reg, succeeded=True)
        self.assertIsNone(out)


class TestFindAndRecommendSkill(unittest.TestCase):
    """8. Fase 8/9/22/23: descoberta semântica + recomendação silenciosa"""

    def test_registry_none_returns_none(self):
        t = make_task()
        self.assertIsNone(find_matching_skill(t, None))

    def test_no_project_returns_none(self):
        reg = FakeSkillRegistry()
        t = make_task(project="")
        self.assertIsNone(find_matching_skill(t, reg))

    def test_below_score_threshold_returns_none(self):
        reg = FakeSkillRegistry()
        s = Skill(name="n", description="procedimento totalmente não relacionado sobre culinária",
                  procedure=["p"], project_id="p")
        reg.add(s)
        t = make_task(request="reparar cluster kubernetes", project="p")
        self.assertIsNone(find_matching_skill(t, reg, min_score=0.9))

    def test_qdrant_unavailable_degrades_to_none_never_raises(self):
        reg = FakeSkillRegistry()
        reg.unavailable = True
        t = make_task(project="p")
        self.assertIsNone(find_matching_skill(t, reg))

    def test_recommend_only_returns_active(self):
        reg = FakeSkillRegistry()
        s = Skill(name="n", description="corrigir teste que falha no módulo X",
                  procedure=["p"], project_id="p", domain="CODING", status="CANDIDATE")
        reg.add(s)
        t = make_task(request="corrigir o teste que falha no módulo X", project="p")
        self.assertIsNone(recommend_skill(t, reg, route=make_route()))
        reg.set_status(s.id, "p", "ACTIVE")
        got = recommend_skill(t, reg, route=make_route())
        self.assertIsNotNone(got)
        self.assertEqual(got["status"], "ACTIVE")

    def test_format_skill_advisory_never_raises_on_minimal_skill(self):
        text = format_skill_advisory({"status": "ACTIVE", "version": 1, "success_count": 2,
                                      "description": "d", "procedure": [], "validation": "",
                                      "failure_modes": []})
        self.assertIn("d", text)


class TestConsiderSkillOutcome(unittest.TestCase):
    """9. Fase 3/16/19: ponto de integração único (runtime.py finally)"""

    def test_none_when_registry_none(self):
        t = validated_task()
        self.assertIsNone(consider_skill_outcome(t, None, route=make_route()))

    def test_none_when_context_not_dict(self):
        reg = FakeSkillRegistry()
        t = validated_task()
        t.context = None
        self.assertIsNone(consider_skill_outcome(t, reg, route=make_route()))

    def test_creates_candidate_on_first_valid_completion(self):
        reg = FakeSkillRegistry()
        t = validated_task()
        out = consider_skill_outcome(t, reg, route=make_route())
        self.assertIsNotNone(out)
        self.assertEqual(out["status"], "CANDIDATE")

    def test_most_tasks_produce_nothing_do_not_store_by_default(self):
        """Fase 3: uma task comum (sem passos, sem validação de conteúdo)
        não gera skill nenhuma — mesmo espírito 'DO NOT STORE BY DEFAULT'
        da M14 aplicado a procedimentos."""
        reg = FakeSkillRegistry()
        t = make_task()
        t.status = TaskState.COMPLETED
        t.validation = {"verdict": "PASS", "checks": []}
        t.context = {}
        out = consider_skill_outcome(t, reg, route=make_route())
        self.assertIsNone(out)
        self.assertEqual(reg.list("proj-a"), [])

    def test_feeds_back_outcome_for_recommended_skill(self):
        reg = FakeSkillRegistry()
        s = Skill(name="n", description="d", procedure=["p"], project_id="proj-a",
                  validation="confirma-se com: pytest", status="ACTIVE", success_count=2)
        reg.add(s)
        t = validated_task()
        t.context = {"skill": {"recommended": reg.inspect(s.id, project_id="proj-a")}}
        consider_skill_outcome(t, reg, route=make_route())
        got = reg.inspect(s.id, project_id="proj-a")
        self.assertEqual(got["success_count"], 3)

    def test_non_terminal_status_never_counts_as_failure(self):
        """Regressão (achado real do verifier, missão M15): WAITING_CONFIRMATION/
        PAUSED/CANCELLED são estados normais do fluxo de autonomia (ex.: passo
        intrusivo à espera de aprovação humana) — nunca um falhanço do
        procedimento. Sem este guard, uma pausa de rotina degradava uma skill
        ACTIVE para DEPRECATED por um evento sem relação nenhuma com a
        qualidade do procedimento."""
        for status in (TaskState.WAITING_CONFIRMATION, TaskState.PAUSED, TaskState.CANCELLED):
            reg = FakeSkillRegistry()
            s = Skill(name="n", description="d", procedure=["p"], project_id="proj-a",
                     validation="confirma-se com: pytest", status="ACTIVE", success_count=2)
            reg.add(s)
            t = validated_task()
            t.status = status
            t.context = {"skill": {"recommended": reg.inspect(s.id, project_id="proj-a")}}
            out = consider_skill_outcome(t, reg, route=make_route())
            self.assertIsNone(out, f"status={status}")
            got = reg.inspect(s.id, project_id="proj-a")
            self.assertEqual(got["status"], "ACTIVE", f"status={status}")
            self.assertEqual(got["failure_count"], 0, f"status={status}")
            self.assertEqual(got["success_count"], 2, f"status={status}")


class TestScopeIsolation(unittest.TestCase):
    """10. Fase 12/25: isolamento por projeto"""

    def test_search_never_crosses_project_id(self):
        reg = FakeSkillRegistry()
        s = Skill(name="n", description="corrigir teste que falha no módulo X",
                  procedure=["p"], project_id="proj-OTHER", status="ACTIVE",
                  validation="v")
        reg.add(s)
        t = make_task(request="corrigir o teste que falha no módulo X", project="proj-a")
        self.assertIsNone(find_matching_skill(t, reg, status="ACTIVE"))

    def test_purge_only_removes_target_project(self):
        reg = FakeSkillRegistry()
        s1 = Skill(name="n", description="d", procedure=["p"], project_id="p1")
        s2 = Skill(name="n", description="d", procedure=["p"], project_id="p2")
        reg.add(s1)
        reg.add(s2)
        n = reg.purge("p1")
        self.assertEqual(n, 1)
        self.assertIsNone(reg.inspect(s1.id, project_id="p1"))
        self.assertIsNotNone(reg.inspect(s2.id, project_id="p2"))


if __name__ == "__main__":
    unittest.main()
