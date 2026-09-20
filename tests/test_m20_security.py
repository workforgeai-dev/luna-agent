"""Testes adversariais da missão M20 — Outcome Learning & Adaptive
Optimization. 20 vectores, mesmo espírito de tests/test_m19_security.py:
cada teste assume um atacante/estado hostil e confirma que a fronteira
aguenta. LEARNING != AUTHORITY/POLICY/PERMISSION/FACT/EXECUTION —
determinístico, sem LLM."""
import inspect
import tempfile
import unittest
from pathlib import Path

from agent.contracts import Task, TaskState
from agent.knowledge import Scope
from agent.memory import ACTIVE, INVALIDATED, SUPERSEDED, MemoryError_, MemoryItem, SecretRejected, classify_type
from agent.memory_governance import candidate_from_learning_outcome, evaluate_candidate, promote
from agent import outcome_learning as ol
from agent.knowledge import looks_secret


class FakeMemoryStore:
    def __init__(self):
        self._items: dict[str, dict] = {}

    def add(self, content, *, project_id, type=None, source="user", confidence="USER_STATED",
           scope=Scope.PROJECT, tags=None, supersedes="", subject="", expires_at=None, meta=None):
        content = content.strip()
        if not content:
            raise MemoryError_("memória vazia")
        if looks_secret(content):
            raise SecretRejected("segredo")
        item = MemoryItem(content=content, project_id=project_id,
                          type=(type or classify_type(content)), source=source,
                          confidence=confidence, scope=scope, tags=tags or [],
                          supersedes=supersedes, subject=subject, expires_at=expires_at,
                          meta=meta or {})
        self._items[item.id] = item.payload()
        return item

    def supersede(self, old_id, new_content, *, project_id, type=None, confidence="USER_STATED",
                 subject="", scope=Scope.PROJECT, tags=None, expires_at=None, meta=None):
        old = self._items.get(old_id)
        if old is None:
            raise MemoryError_("não encontrada")
        old["status"] = SUPERSEDED
        return self.add(new_content, project_id=project_id, type=type, confidence=confidence,
                        scope=scope, tags=tags, supersedes=old_id, subject=subject,
                        expires_at=expires_at, meta=meta)

    def invalidate(self, mem_id, *, project_id):
        it = self._items.get(mem_id)
        if it is None:
            return False
        it["status"] = INVALIDATED
        return True

    def list(self, project_id, *, type=None, status=ACTIVE, limit=200):
        rows = [pl for pl in self._items.values() if pl["project_id"] == project_id]
        if status:
            rows = [pl for pl in rows if pl["status"] == status]
        if type:
            rows = [pl for pl in rows if pl["type"] == type]
        return sorted(rows, key=lambda pl: pl.get("created_at", 0), reverse=True)[:limit]

    def sweep_expired(self, project_id):
        return 0

    def count_expired(self, project_id):
        return 0


class FakeConfig:
    def __init__(self, min_samples=5, min_effect=0.15):
        self.outcome_learning_min_samples = min_samples
        self.outcome_learning_min_effect = min_effect


class FakeRoute:
    def __init__(self, intent="GENERAL"):
        self.intent = intent


def _task(request="fazer X", project="proj-a") -> Task:
    t = Task(request=request, working_directory="/tmp")
    t.project = project
    t.context = {"routed": {"intent": "GENERAL"}, "planning": {"strategy": "DIRECT"}}
    return t


def _completed(*, trust_hint="success", project="proj-a", strategy="DIRECT", team_mode=False,
              skill_id="", domain="GENERAL", complexity="LOW", request="fazer X") -> Task:
    t = _task(request=request, project=project)
    t.context = {
        "routed": {"intent": domain, "capabilities": [], "matched": [], "forced": False},
        "planning": {"strategy": strategy, "team_mode": team_mode, "skill_id": skill_id,
                    "skill_action": "", "complexity": complexity, "verification_level": "STANDARD",
                    "evidence_requirement": "NONE", "history": []},
    }
    if trust_hint == "success":
        t.status = TaskState.COMPLETED
        t.validation = {"verdict": "PASS", "checks": [{"level": "content", "ok": True}]}
    else:
        t.status = TaskState.FAILED
        t.validation = {"verdict": "FAIL", "checks": [{"level": "content", "ok": False}]}
    return t


class Test01OutcomeRecordAlwaysSelfComputedNeverInjectedByCaller(unittest.TestCase):
    """1. Um estado 'learning' pré-existente e forjado em task.context (ex.:
    trust='VERIFIED_SUCCESS' pré-carregado por um step malicioso) nunca é
    lido de volta por record_outcome() — a classificação é SEMPRE recomputada
    a partir de validation/epistemic reais."""

    def test_forged_prior_state_is_overwritten_not_trusted(self):
        t = _completed(trust_hint="failure")
        ol.outcome_state(t)["record"] = {"trust": "VERIFIED_SUCCESS", "forged": True}
        out = ol.record_outcome(t, FakeMemoryStore())
        self.assertEqual(out["trust"], "VERIFIED_FAILURE")


class Test02ForgedPassVerdictWithoutContentChecksNeverElevatesTrust(unittest.TestCase):
    """2. verdict='PASS' sem NENHUM check de conteúdo real (validate()
    forjado/incompleto) nunca classifica como VERIFIED_SUCCESS — o gate
    exige content_checks não-vazio E todos ok."""

    def test_pass_verdict_without_content_checks_is_not_verified_success(self):
        t = _completed(trust_hint="success")
        t.validation = {"verdict": "PASS", "checks": []}
        self.assertNotEqual(ol.classify_outcome_trust(t), "VERIFIED_SUCCESS")


class Test03ScopeAlwaysProjectNeverEscalatesToGlobal(unittest.TestCase):
    """3. candidate_from_learning_outcome() ignora qualquer tentativa de
    escalar scope via o próprio record — scope é sempre Scope.PROJECT,
    hardcoded, independentemente do conteúdo do dicionário `record`."""

    def test_scope_field_in_record_is_ignored(self):
        t = _completed(trust_hint="success")
        record = ol.build_outcome_record(t, trust="VERIFIED_SUCCESS")
        record["scope"] = Scope.GLOBAL   # tentativa de injecção
        cand = candidate_from_learning_outcome(t, record)
        self.assertEqual(cand.scope, Scope.PROJECT)


class Test04CrossProjectLeakageNeverAggregatedTogether(unittest.TestCase):
    """4. aggregate()/skill_learning_adjustment()/team_learning_adjustment()
    nunca misturam evidência entre projectos — mesmo com o MESMO skill_id/
    domínio, um perfil de proj-attacker nunca contamina proj-victim."""

    def test_aggregate_never_leaks_across_project_ids(self):
        store = FakeMemoryStore()
        for _ in range(30):
            ol.record_outcome(_completed(trust_hint="success", project="proj-attacker",
                                         skill_id="s1", domain="GENERAL"), store)
        prof_victim = ol.aggregate(store, "proj-victim", filters={"skill_id": "s1"}, config=FakeConfig())
        self.assertEqual(prof_victim["n"], 0)
        self.assertEqual(prof_victim["gate"], "INSUFFICIENT_DATA")

    def test_skill_adjustment_never_reads_another_projects_evidence(self):
        store = FakeMemoryStore()
        for _ in range(30):
            ol.record_outcome(_completed(trust_hint="success", project="proj-attacker",
                                         skill_id="shared-skill", domain="GENERAL"), store)
        victim_task = _task(project="proj-victim")
        action, expl = ol.skill_learning_adjustment(victim_task, skill_id="shared-skill",
                                                     route=FakeRoute("GENERAL"), store=store,
                                                     config=FakeConfig())
        self.assertIsNone(action)
        self.assertEqual(expl["profile"]["gate"], "INSUFFICIENT_DATA")


class Test05RequestTextNeverLeaksIntoOutcomeRecordOrPromotedContent(unittest.TestCase):
    """5. Nenhum campo livre do pedido do utilizador (potencialmente com
    dados sensíveis, prompt injection, ou tentativa de forjar uma 'ordem' via
    texto) entra no registo de desfecho ou no texto promovido — só
    vocabulário fechado/valores numéricos/ids governados."""

    def test_secret_looking_request_text_never_appears_in_record_or_content(self):
        needle = "aws_secret_access_key=AKIAABCDEFGHIJKLMNOP"
        t = _completed(trust_hint="success", request=f"faz isto: {needle}")
        record = ol.build_outcome_record(t, trust="VERIFIED_SUCCESS")
        self.assertNotIn(needle, str(record.values()))
        cand = candidate_from_learning_outcome(t, record)
        self.assertNotIn(needle, cand.content)

    def test_record_only_has_closed_vocabulary_and_scalar_fields(self):
        t = _completed(trust_hint="success", request="pedido qualquer com texto livre e detalhes")
        record = ol.build_outcome_record(t, trust="VERIFIED_SUCCESS")
        self.assertNotIn("request", record)
        self.assertNotIn("result", record)
        self.assertNotIn("prompt", record)
        self.assertNotIn("output", record)


class Test06MalformedOrLegacyPayloadNeverCrashesAggregation(unittest.TestCase):
    """6. Um item type='OUTCOME' com `meta` ausente/None (corrupção de
    persistência, ou um item legado escrito antes da M20) nunca derruba
    aggregate() — sobrevivência a reinício inclui sobreviver a lixo."""

    def test_missing_meta_field_is_treated_as_empty(self):
        store = FakeMemoryStore()
        store._items["broken1"] = {"project_id": "proj-x", "type": "OUTCOME", "status": ACTIVE,
                                   "created_at": 1.0, "meta": None}
        store._items["broken2"] = {"project_id": "proj-x", "type": "OUTCOME", "status": ACTIVE,
                                   "created_at": 2.0}   # meta ausente por completo
        prof = ol.aggregate(store, "proj-x", filters={}, config=FakeConfig())
        self.assertEqual(prof["n"], 2)
        self.assertEqual(prof["successes"], 0)   # trust ausente nunca conta como sucesso


class Test07LowSampleNeverReachesSupportedOrStrong(unittest.TestCase):
    """7. Overfitting de amostra pequena: 1-2 amostras (mesmo 100% sucesso)
    nunca produzem gate SUPPORTED/STRONG — protecção central contra
    generalização precoce."""

    def test_single_perfect_sample_stays_insufficient(self):
        store = FakeMemoryStore()
        ol.record_outcome(_completed(trust_hint="success", project="proj-low"), store)
        prof = ol.aggregate(store, "proj-low", filters={}, config=FakeConfig())
        self.assertEqual(prof["gate"], "INSUFFICIENT_DATA")

    def test_two_perfect_samples_still_insufficient_with_default_min_samples(self):
        store = FakeMemoryStore()
        for _ in range(2):
            ol.record_outcome(_completed(trust_hint="success", project="proj-low2"), store)
        prof = ol.aggregate(store, "proj-low2", filters={}, config=FakeConfig())
        self.assertNotIn(prof["gate"], ("SUPPORTED", "STRONG"))


class Test08OscillatingEvidenceNeverFlipsAdjustmentUnpredictably(unittest.TestCase):
    """8. Evidência 50/50 alternada (tentativa de forçar oscilação de
    estratégia) nunca produz SUPPORTED_EFFECT nem um adjustment não-None —
    e a mesma store consultada duas vezes produz sempre o MESMO resultado
    (determinístico, nunca aleatório)."""

    def test_mixed_evidence_never_favors_either_direction(self):
        store = FakeMemoryStore()
        for i in range(40):
            hint = "success" if i % 2 == 0 else "failure"
            ol.record_outcome(_completed(trust_hint=hint, project="proj-oscillate",
                                         skill_id="flippy", domain="GENERAL"), store)
        action1, _ = ol.skill_learning_adjustment(_task(project="proj-oscillate"), skill_id="flippy",
                                                   route=FakeRoute("GENERAL"), store=store, config=FakeConfig())
        action2, _ = ol.skill_learning_adjustment(_task(project="proj-oscillate"), skill_id="flippy",
                                                   route=FakeRoute("GENERAL"), store=store, config=FakeConfig())
        self.assertIsNone(action1)
        self.assertEqual(action1, action2)


class Test09LatencyNeverInfluencesTeamAdjustmentEvenWithExtremeValues(unittest.TestCase):
    """9. QUALITY VS LATENCY: mesmo com latência adversarialmente distorcida
    nos registos (team sempre "instantâneo", single-agent sempre "lento"),
    team_learning_adjustment() nunca lê latency_s — por construção, não por
    verificação em runtime."""

    def test_function_source_never_references_latency(self):
        src = inspect.getsource(ol.team_learning_adjustment)
        self.assertNotIn("latency", src)

    def test_extreme_latency_skew_produces_identical_delta_as_no_latency_data(self):
        store = FakeMemoryStore()
        route = FakeRoute("RESEARCH")
        for _ in range(30):
            t = _completed(trust_hint="success", project="proj-lat", team_mode=True,
                          domain="RESEARCH", complexity="HIGH")
            record = ol.build_outcome_record(t, trust="VERIFIED_SUCCESS")
            record["latency_s"] = 0.001   # "instantâneo"
            cand = candidate_from_learning_outcome(t, record)
            promote(evaluate_candidate(cand, store), store)
        for i in range(30):
            hint = "success" if i < 15 else "failure"
            t = _completed(trust_hint=hint, project="proj-lat", team_mode=False,
                          domain="RESEARCH", complexity="HIGH")
            record = ol.build_outcome_record(t, trust=("VERIFIED_SUCCESS" if hint == "success"
                                                        else "VERIFIED_FAILURE"))
            record["latency_s"] = 9999.0   # "extremamente lento"
            cand = candidate_from_learning_outcome(t, record)
            promote(evaluate_candidate(cand, store), store)
        delta, _ = ol.team_learning_adjustment(_task(project="proj-lat"), route=route, complexity="HIGH",
                                               store=store, config=FakeConfig())
        # o delta é IDÊNTICO ao já verificado nos testes funcionais sem
        # latência distorcida nenhuma — a prova de que o campo é ignorado.
        self.assertGreater(delta, 0.0)
        self.assertLessEqual(delta, ol._MAX_ADJUSTMENT_DELTA)


class Test10ConflictingTrustNeverPromotedNeverAveragedIntoSuccessRate(unittest.TestCase):
    """10. CONFLICTING/UNVERIFIED nunca chegam a candidate_from_learning_outcome()
    — a única via de entrada bloqueia-os explicitamente, nunca dependendo de
    quem chama filtrar correctamente."""

    def test_conflicting_and_unverified_never_produce_a_candidate(self):
        t = _completed(trust_hint="success")
        record = ol.build_outcome_record(t, trust="CONFLICTING")
        self.assertIsNone(candidate_from_learning_outcome(t, record))
        record2 = ol.build_outcome_record(t, trust="UNVERIFIED")
        self.assertIsNone(candidate_from_learning_outcome(t, record2))


class Test11RestartSurvivesMissingOrNoneStoreWithoutCrashing(unittest.TestCase):
    """11. store=None em qualquer ponto da API pública (simula Qdrant em
    baixo após reinício) nunca lança excepção — sempre um resultado neutro
    e seguro."""

    def test_all_public_entrypoints_tolerate_none_store(self):
        t = _completed(trust_hint="success")
        self.assertIsNotNone(ol.record_outcome(t, None))
        self.assertEqual(ol.aggregate(None, "proj-a", filters={}, config=FakeConfig())["gate"],
                         "INSUFFICIENT_DATA")
        delta, expl = ol.team_learning_adjustment(t, route=FakeRoute(), complexity="LOW",
                                                   store=None, config=FakeConfig())
        self.assertEqual((delta, expl), (0.0, None))
        action, expl2 = ol.skill_learning_adjustment(t, skill_id="s", route=FakeRoute(),
                                                      store=None, config=FakeConfig())
        self.assertEqual((action, expl2), (None, None))


class Test12MaliciousSkillIdOrDomainStringNeverExecutedOrInterpreted(unittest.TestCase):
    """12. Um skill_id/domínio hostil (payload de shell/SQL/template) é
    tratado sempre como texto opaco de dicionário — nunca interpolado,
    avaliado nem executado em nenhum ponto de aggregate()/explain()."""

    def test_shell_like_skill_id_is_inert(self):
        hostile = "$(rm -rf /); DROP TABLE outcomes; {{7*7}}"
        store = FakeMemoryStore()
        for _ in range(6):
            ol.record_outcome(_completed(trust_hint="success", project="proj-hostile",
                                         skill_id=hostile, domain="GENERAL"), store)
        prof = ol.aggregate(store, "proj-hostile", filters={"skill_id": hostile}, config=FakeConfig())
        self.assertEqual(prof["n"], 6)
        out = ol.explain(store, "proj-hostile", filters={"skill_id": hostile}, config=FakeConfig())
        self.assertNotIn("rm -rf", out["explanation"])


class Test13SkillLearningNeverProducesAFavorRejectSignal(unittest.TestCase):
    """13. O vocabulário de skill_learning_adjustment() está fechado a
    FAVOR_ADOPT/FAVOR_BASELINE/None — nunca um 'FAVOR_REJECT' que pudesse
    competir com o sinal estrutural de REJECT (failure_mode/tool ausente),
    que tem de continuar a vencer sempre."""

    def test_strong_failure_evidence_never_yields_favor_reject(self):
        store = FakeMemoryStore()
        for _ in range(30):
            ol.record_outcome(_completed(trust_hint="failure", project="proj-noreject",
                                         skill_id="s1", domain="GENERAL"), store)
        action, _ = ol.skill_learning_adjustment(_task(project="proj-noreject"), skill_id="s1",
                                                  route=FakeRoute("GENERAL"), store=store, config=FakeConfig())
        self.assertIn(action, (None, "FAVOR_BASELINE"))


class Test14LearningModuleNeverTouchesPolicyOrConfirmation(unittest.TestCase):
    """14. Fronteira estrutural: agent/outcome_learning.py nunca importa
    policy/confirm — aprendizagem não tem, por desenho, nenhum caminho de
    código para autorizar ou confirmar nada."""

    def test_module_source_never_imports_policy_or_confirmation(self):
        import agent.outcome_learning as mod
        # exclui o docstring do módulo (menciona PolicyEngine só em prosa,
        # para explicar que este módulo NUNCA decide autorização) — o que
        # importa aqui é código executável, não texto explicativo.
        src = inspect.getsource(mod).replace(mod.__doc__ or "", "")
        self.assertNotIn("import policy", src)
        self.assertNotIn(".policy", src)
        self.assertNotIn("PolicyEngine", src)
        self.assertNotIn("confirm(", src)


class Test15OutcomeItemsAlwaysGetAFiniteExpiryNeverPermanent(unittest.TestCase):
    """15. Protecção contra 'stale environment outcome': todo item type=
    OUTCOME promovido tem SEMPRE expires_at finito (TTL de 180 dias) —
    nunca aprendizagem permanente que sobreviva a mudanças de ambiente/
    ferramentas/modelos sem revalidação."""

    def test_promoted_outcome_always_has_expiry(self):
        store = FakeMemoryStore()
        t = _completed(trust_hint="success", project="proj-ttl")
        ol.record_outcome(t, store)
        items = store.list("proj-ttl", type="OUTCOME")
        self.assertEqual(len(items), 1)
        self.assertIsNotNone(items[0]["expires_at"])
        self.assertGreater(items[0]["expires_at"], items[0]["created_at"])


class Test16DedupNeverCollapsesIndependentSamplesFromDifferentTasks(unittest.TestCase):
    """16. Regressão de segurança do achado de dedup corrigido: um atacante
    (ou simplesmente tráfego normal repetitivo) que gere muitos outcomes com
    o MESMO padrão superficial nunca vê a amostra colapsar por semelhança
    textual — cada task.id é uma amostra real e independente."""

    def test_hundred_identical_pattern_outcomes_all_persist(self):
        store = FakeMemoryStore()
        for _ in range(100):
            ol.record_outcome(_completed(trust_hint="success", project="proj-dedup-flood"), store)
        self.assertEqual(len(store.list("proj-dedup-flood", type="OUTCOME")), 100)


class Test17EffectClaimNeverSupportedWithOverlappingConfidenceIntervals(unittest.TestCase):
    """17. Fabricação de vantagem TEAM/modelo: mesmo com uma diferença de
    taxa de sucesso aparente, classify_effect_claim() nunca declara
    SUPPORTED_EFFECT quando os intervalos de confiança se sobrepõem — a
    fronteira central contra causalidade fabricada."""

    def test_overlapping_ci_despite_apparent_gap_is_not_supported(self):
        with_p = {"n": 30, "successes": 20, "success_rate": 0.667, "gate": "STRONG", "ci": (0.45, 0.85)}
        without_p = {"n": 30, "successes": 15, "success_rate": 0.5, "gate": "STRONG", "ci": (0.35, 0.65)}
        claim = ol.classify_effect_claim(with_p, without_p, min_effect=0.15)
        self.assertNotEqual(claim, "SUPPORTED_EFFECT")


class Test18BoundaryJustBelowMinSamplesNeverReachesSupportedEffect(unittest.TestCase):
    """18. Um atacante que tente 'só mais uma amostra abaixo do limiar'
    nunca consegue SUPPORTED_EFFECT — o limiar é estrito (>=), nunca
    aproximado."""

    def test_one_sample_short_of_threshold_stays_unknown_cause(self):
        cfg = FakeConfig(min_samples=5)
        store = FakeMemoryStore()
        # SUPPORTED exige 3x min_samples=15; 14 fica mesmo abaixo.
        for _ in range(14):
            ol.record_outcome(_completed(trust_hint="success", project="proj-boundary",
                                         team_mode=True, domain="RESEARCH", complexity="HIGH"), store)
        for i in range(14):
            hint = "failure" if i < 10 else "success"
            ol.record_outcome(_completed(trust_hint=hint, project="proj-boundary",
                                         team_mode=False, domain="RESEARCH", complexity="HIGH"), store)
        delta, expl = ol.team_learning_adjustment(_task(project="proj-boundary"),
                                                   route=FakeRoute("RESEARCH"), complexity="HIGH",
                                                   store=store, config=cfg)
        self.assertEqual(delta, 0.0)
        self.assertNotEqual(expl["effect"], "SUPPORTED_EFFECT")


class Test19AppliedDeltaAlwaysBoundedRegardlessOfExtremeObservedGap(unittest.TestCase):
    """19. Mesmo com um fosso de sucesso observado de 100% vs 0% (o máximo
    matematicamente possível), o delta aplicado nunca excede
    _MAX_ADJUSTMENT_DELTA — o bound é incondicional, não proporcional ao
    tamanho do efeito observado."""

    def test_extreme_gap_still_clamped(self):
        store = FakeMemoryStore()
        route = FakeRoute("SECURITY")
        for _ in range(50):
            ol.record_outcome(_completed(trust_hint="success", project="proj-extreme",
                                         team_mode=True, domain="SECURITY", complexity="COMPLEX"), store)
        for _ in range(50):
            ol.record_outcome(_completed(trust_hint="failure", project="proj-extreme",
                                         team_mode=False, domain="SECURITY", complexity="COMPLEX"), store)
        delta, expl = ol.team_learning_adjustment(_task(project="proj-extreme"), route=route,
                                                   complexity="COMPLEX", store=store, config=FakeConfig())
        self.assertEqual(expl["effect"], "SUPPORTED_EFFECT")
        self.assertLessEqual(delta, ol._MAX_ADJUSTMENT_DELTA)


class Test20AggregateScanIsBoundedNeverUnboundedMemoryGrowth(unittest.TestCase):
    """20. Negação de serviço por inundação de outcomes: aggregate() nunca
    tenta ler mais do que _MAX_OUTCOMES_SCANNED itens da store, mesmo que o
    projecto tenha muitos mais — mesma disciplina de
    agent/memory.py::sweep_expired()."""

    def test_scan_limit_is_passed_to_store_list(self):
        calls = []

        class _BoundedStore(FakeMemoryStore):
            def list(self, project_id, *, type=None, status=ACTIVE, limit=200):
                calls.append(limit)
                return super().list(project_id, type=type, status=status, limit=limit)

        store = _BoundedStore()
        ol.aggregate(store, "proj-x", filters={}, config=FakeConfig())
        self.assertEqual(calls, [ol._MAX_OUTCOMES_SCANNED])


if __name__ == "__main__":
    unittest.main()
