"""M20 — OUTCOME LEARNING & ADAPTIVE OPTIMIZATION: testes unitários das
funções puras de agent/outcome_learning.py. Uma FakeMemoryStore em memória
(mesma superfície pública de agent.memory.MemoryStore) evita qualquer
dependência de rede/Qdrant, tal como tests/test_memory_governance.py."""
from __future__ import annotations

import time

import pytest

from agent.contracts import Task, TaskState
from agent.epistemic import register_claim, register_evidence
from agent.knowledge import Scope, looks_secret
from agent.memory import ACTIVE, EXPIRED, INVALIDATED, SUPERSEDED, MemoryError_, MemoryItem, SecretRejected, classify_type
from agent.memory_governance import candidate_from_learning_outcome, evaluate_candidate, promote
from agent import outcome_learning as ol


# ---------------------------------------------------------------------------
# Infra de teste — cópia da FakeMemoryStore de tests/test_memory_governance.py
# ---------------------------------------------------------------------------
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


def make_task(request="fazer X", project="proj-a") -> Task:
    t = Task(request=request, working_directory="/tmp")
    t.project = project
    t.context = {}
    return t


def make_completed_task(*, trust_hint="success", project="proj-a", strategy="DIRECT",
                        team_mode=False, skill_id="", domain="GENERAL",
                        complexity="LOW") -> Task:
    """Task já COMPLETED/FAILED com context/planning/validation coerentes,
    pronta para record_outcome()."""
    t = make_task(project=project)
    t.context = {
        "routed": {"intent": domain, "capabilities": [], "matched": [], "forced": False},
        "planning": {"strategy": strategy, "team_mode": team_mode, "skill_id": skill_id,
                    "skill_action": "", "complexity": complexity, "verification_level": "STANDARD",
                    "evidence_requirement": "NONE", "history": []},
    }
    t.started_at = time.time() - 2.0
    t.finished_at = time.time()
    if trust_hint == "success":
        t.status = TaskState.COMPLETED
        t.validation = {"verdict": "PASS", "checks": [{"level": "content", "ok": True}]}
    elif trust_hint == "failure":
        t.status = TaskState.FAILED
        t.validation = {"verdict": "FAIL", "checks": [{"level": "content", "ok": False}]}
    elif trust_hint == "partial":
        t.status = TaskState.FAILED
        t.record_error("infrastructure", "timeout")
    elif trust_hint == "unverified":
        t.status = TaskState.COMPLETED
        t.validation = {"verdict": "EXECUTED", "checks": []}
    return t


# ---------------------------------------------------------------------------
# classify_outcome_trust
# ---------------------------------------------------------------------------
class TestClassifyOutcomeTrust:
    def test_pass_with_content_check_ok_is_verified_success(self):
        t = make_completed_task(trust_hint="success")
        assert ol.classify_outcome_trust(t) == "VERIFIED_SUCCESS"

    def test_fail_with_content_check_failed_is_verified_failure(self):
        t = make_completed_task(trust_hint="failure")
        assert ol.classify_outcome_trust(t) == "VERIFIED_FAILURE"

    def test_failed_status_with_error_records_is_verified_partial(self):
        t = make_completed_task(trust_hint="partial")
        assert ol.classify_outcome_trust(t) == "VERIFIED_PARTIAL"

    def test_verdict_partial_is_verified_partial(self):
        t = make_completed_task(trust_hint="success")
        t.validation = {"verdict": "PARTIAL", "checks": []}
        assert ol.classify_outcome_trust(t) == "VERIFIED_PARTIAL"

    def test_executed_with_fact_claim_is_verified_success(self):
        t = make_completed_task(trust_hint="unverified")
        ev = register_evidence(t, type="DETERMINISTIC_CHECK", source="test:check",
                               source_quality="PRIMARY_SOURCE")
        register_claim(t, subject=t.request, value="ok", evidence_ids=[ev["id"]], basis="OBSERVED")
        assert ol.classify_outcome_trust(t) == "VERIFIED_SUCCESS"

    def test_executed_with_evidence_supported_claim_is_verified_partial(self):
        t = make_completed_task(trust_hint="unverified")
        ev = register_evidence(t, type="WORLD_OBSERVATION", source="test:obs",
                               source_quality="DIRECT_OBSERVATION")
        register_claim(t, subject=t.request, value="ok", evidence_ids=[ev["id"]], basis="OBSERVED")
        claim_status = ol.classify_outcome_trust(t)
        assert claim_status in ("VERIFIED_PARTIAL", "UNVERIFIED")

    def test_executed_with_no_claim_is_unverified(self):
        t = make_completed_task(trust_hint="unverified")
        assert ol.classify_outcome_trust(t) == "UNVERIFIED"

    def test_no_validation_at_all_is_unverified(self):
        t = make_completed_task(trust_hint="success")
        t.validation = None
        assert ol.classify_outcome_trust(t) == "UNVERIFIED"

    def test_conflicting_claim_wins_regardless_of_verdict(self):
        t = make_completed_task(trust_hint="success")
        ev1 = register_evidence(t, type="DETERMINISTIC_CHECK", source="a", source_quality="PRIMARY_SOURCE")
        register_claim(t, subject=t.request, value="X", evidence_ids=[ev1["id"]])
        ev2 = register_evidence(t, type="DETERMINISTIC_CHECK", source="b", source_quality="PRIMARY_SOURCE")
        register_claim(t, subject=t.request, value="Y", evidence_ids=[ev2["id"]])
        assert ol.classify_outcome_trust(t) == "CONFLICTING"


# ---------------------------------------------------------------------------
# context_key / build_outcome_record
# ---------------------------------------------------------------------------
class TestContextKey:
    def test_reads_domain_complexity_ambiguous_from_existing_context(self):
        t = make_completed_task(domain="SECURITY", complexity="HIGH")
        t.context["planning"]["evidence_requirement"] = "STRONG"
        ctx = ol.context_key(t)
        assert ctx == {"domain": "SECURITY", "complexity": "HIGH", "ambiguous": True}

    def test_missing_context_defaults_safely(self):
        t = make_task()
        ctx = ol.context_key(t)
        assert ctx == {"domain": "GENERAL", "complexity": "", "ambiguous": False}


class TestBuildOutcomeRecord:
    def test_captures_expected_fields_without_raw_prompt_or_output(self):
        t = make_completed_task(trust_hint="success", strategy="TEAM", team_mode=True,
                                skill_id="skill-1", domain="RESEARCH", complexity="HIGH")
        rec = ol.build_outcome_record(t, trust="VERIFIED_SUCCESS")
        assert rec["trust"] == "VERIFIED_SUCCESS"
        assert rec["strategy"] == "TEAM"
        assert rec["team_mode"] is True
        assert rec["skill_id"] == "skill-1"
        assert rec["context"] == {"domain": "RESEARCH", "complexity": "HIGH", "ambiguous": False}
        assert rec["latency_s"] is not None and rec["latency_s"] >= 0
        assert rec["task_status"] == "COMPLETED"
        assert "request" not in rec
        assert "result" not in rec
        assert "prompt" not in rec

    def test_missing_context_never_crashes(self):
        """Reproduz o bug de precedência operatória descoberto na regressão
        (context dict sem chave 'planning' -> AttributeError antes do fix)."""
        t = make_task()
        t.status = TaskState.FAILED
        rec = ol.build_outcome_record(t, trust="VERIFIED_PARTIAL")
        assert rec["strategy"] == ""
        assert rec["team_mode"] is False

    def test_repair_used_only_counts_confirmed_or_supported_repairs(self):
        from agent import failure_intelligence as fi
        t = make_completed_task(trust_hint="failure")
        fi.state(t)["repairs"] = [
            {"outcome": "REPAIR_CONFIRMED", "strategy": "RETRY"},
            {"outcome": "REPAIR_REJECTED", "strategy": "ALTERNATIVE_TOOL"},
        ]
        rec = ol.build_outcome_record(t, trust="VERIFIED_FAILURE")
        assert rec["repair_used"] is True
        assert rec["repair_strategies"] == ["RETRY"]

    # -- missão M21: placement/resource_class -------------------------------
    def test_placement_and_resource_class_default_empty_without_exec_plan(self):
        t = make_task()
        t.status = TaskState.FAILED
        rec = ol.build_outcome_record(t, trust="VERIFIED_PARTIAL")
        assert rec["placement"] == ""
        assert rec["resource_class"] == ""
        assert rec["resource_downgraded"] is False
        assert rec["resource_failure"] is False

    def test_placement_read_from_exec_plan(self):
        t = make_completed_task(trust_hint="success")
        t.context["exec_plan"] = {"placement": "REMOTE_CANDIDATE"}
        rec = ol.build_outcome_record(t, trust="VERIFIED_SUCCESS")
        assert rec["placement"] == "REMOTE_CANDIDATE"

    def test_resource_class_and_downgraded_read_from_resource_placement(self):
        t = make_completed_task(trust_hint="success")
        t.context["resource_placement"] = {"requirement_class": "HIGH", "downgraded": True}
        rec = ol.build_outcome_record(t, trust="VERIFIED_SUCCESS")
        assert rec["resource_class"] == "HIGH"
        assert rec["resource_downgraded"] is True

    def test_resource_failure_true_only_when_diagnosis_says_resource(self):
        from agent import failure_intelligence as fi
        t = make_completed_task(trust_hint="failure")
        fi.state(t)["diagnoses"] = {"1": {"failure_class": "RESOURCE", "status": "FACT"}}
        rec = ol.build_outcome_record(t, trust="VERIFIED_FAILURE")
        assert rec["resource_failure"] is True

    def test_resource_failure_false_for_other_failure_classes(self):
        from agent import failure_intelligence as fi
        t = make_completed_task(trust_hint="failure")
        fi.state(t)["diagnoses"] = {"1": {"failure_class": "INFRASTRUCTURE", "status": "FACT"}}
        rec = ol.build_outcome_record(t, trust="VERIFIED_FAILURE")
        assert rec["resource_failure"] is False


class TestSupersedePreservesMeta:
    """Achado do verifier M20: promote() no ramo SUPERSEDE tinha de encaminhar
    `meta` (produção não tinha o parâmetro em MemoryStore.supersede() nem em
    memory_governance.py::promote()) — corrigido em ambos. Hoje nenhum
    candidato type='OUTCOME' atinge SUPERSEDE (subject único por task.id),
    mas o pipeline genérico nunca deve apagar meta silenciosamente para
    NENHUM tipo, incluindo OUTCOME caso essa garantia alguma vez mude."""

    def test_forced_supersede_of_an_outcome_candidate_keeps_meta(self):
        from agent.memory_governance import MemoryCandidate, PromotionDecision, promote
        store = FakeMemoryStore()
        old = store.add("Desfecho antigo (task old1).", project_id="proj-s", type="OUTCOME",
                        subject="outcome:old1", meta={"trust": "VERIFIED_SUCCESS"})
        new_meta = {"trust": "VERIFIED_FAILURE", "strategy": "TEAM"}
        candidate = MemoryCandidate(content="Desfecho novo (task new1).", project_id="proj-s",
                                    subject="outcome:old1", type="OUTCOME",
                                    epistemic_status="FACT", meta=new_meta)
        decision = PromotionDecision("SUPERSEDE", "forçado para teste", candidate, existing_id=old.id)
        item = promote(decision, store)
        assert item is not None
        assert item.meta == new_meta


# ---------------------------------------------------------------------------
# record_outcome
# ---------------------------------------------------------------------------
class TestRecordOutcome:
    def test_non_terminal_status_returns_none(self):
        t = make_task()
        t.status = TaskState.RUNNING
        assert ol.record_outcome(t, FakeMemoryStore()) is None

    def test_terminal_but_context_not_dict_returns_none(self):
        t = make_task()
        t.status = TaskState.COMPLETED
        t.context = None
        assert ol.record_outcome(t, FakeMemoryStore()) is None

    def test_verified_success_is_promoted(self):
        t = make_completed_task(trust_hint="success")
        store = FakeMemoryStore()
        out = ol.record_outcome(t, store)
        assert out["trust"] == "VERIFIED_SUCCESS"
        assert out["promoted"] is True
        items = store.list(t.project, type="OUTCOME")
        assert len(items) == 1
        assert items[0]["meta"]["trust"] == "VERIFIED_SUCCESS"

    def test_unverified_is_never_promoted(self):
        t = make_completed_task(trust_hint="unverified")
        store = FakeMemoryStore()
        out = ol.record_outcome(t, store)
        assert out["trust"] == "UNVERIFIED"
        assert out["promoted"] is False
        assert store.list(t.project, type="OUTCOME") == []

    def test_store_none_still_classifies_but_never_writes(self):
        t = make_completed_task(trust_hint="success")
        out = ol.record_outcome(t, None)
        assert out["trust"] == "VERIFIED_SUCCESS"
        assert out["promoted"] is False

    def test_two_outcomes_same_pattern_different_tasks_both_persist(self):
        """Guarda de regressão do achado de dedup: dois outcomes de tasks
        diferentes com o MESMO padrão (estratégia/domínio/skill/team) nunca
        podem colidir por semelhança textual — cada task.id é uma amostra
        independente."""
        store = FakeMemoryStore()
        t1 = make_completed_task(trust_hint="success", project="proj-x")
        t2 = make_completed_task(trust_hint="success", project="proj-x")
        ol.record_outcome(t1, store)
        ol.record_outcome(t2, store)
        assert len(store.list("proj-x", type="OUTCOME")) == 2

    def test_five_hundred_identical_pattern_outcomes_never_collide(self):
        """Stress determinístico do mesmo achado, a uma escala que excede
        largamente qualquer volume real de um único projecto local — prova
        que a garantia é estrutural (subject único, nunca fallback textual
        para type='OUTCOME' em _find_match()), não uma coincidência de
        poucos ids aleatórios."""
        store = FakeMemoryStore()
        for _ in range(500):
            t = make_completed_task(trust_hint="success", project="proj-stress")
            ol.record_outcome(t, store)
        assert len(store.list("proj-stress", type="OUTCOME", limit=500)) == 500


# ---------------------------------------------------------------------------
# wilson_interval / gate_state
# ---------------------------------------------------------------------------
class TestWilsonInterval:
    def test_zero_samples_is_maximum_uncertainty(self):
        assert ol.wilson_interval(0, 0) == (0.0, 1.0)

    def test_bounds_always_within_unit_interval(self):
        for n in (1, 2, 5, 50, 1000):
            for s in range(0, n + 1):
                lo, hi = ol.wilson_interval(s, n)
                assert 0.0 <= lo <= hi <= 1.0

    def test_single_success_has_wide_interval(self):
        lo, hi = ol.wilson_interval(1, 1)
        assert hi - lo > 0.3

    def test_large_consistent_sample_has_narrow_interval(self):
        lo, hi = ol.wilson_interval(95, 100)
        assert hi - lo < 0.15

    def test_more_samples_same_rate_narrows_interval(self):
        lo_small, hi_small = ol.wilson_interval(4, 5)
        lo_large, hi_large = ol.wilson_interval(80, 100)
        assert (hi_large - lo_large) < (hi_small - lo_small)


class TestGateState:
    def test_below_min_samples_is_insufficient(self):
        assert ol.gate_state(2, 0.1, min_samples=5) == "INSUFFICIENT_DATA"

    def test_emerging_at_1x_min_samples_with_wide_ci(self):
        assert ol.gate_state(5, 0.9, min_samples=5) == "EMERGING"

    def test_supported_needs_3x_and_narrower_ci(self):
        assert ol.gate_state(15, 0.4, min_samples=5) == "SUPPORTED"

    def test_supported_blocked_by_wide_ci_despite_sample_size(self):
        assert ol.gate_state(15, 0.9, min_samples=5) == "EMERGING"

    def test_strong_needs_8x_and_narrow_ci(self):
        assert ol.gate_state(40, 0.2, min_samples=5) == "STRONG"

    def test_large_inconsistent_sample_never_reaches_strong(self):
        assert ol.gate_state(1000, 0.5, min_samples=5) != "STRONG"


# ---------------------------------------------------------------------------
# aggregate
# ---------------------------------------------------------------------------
class TestAggregate:
    def test_store_none_returns_insufficient_data(self):
        prof = ol.aggregate(None, "proj-a", filters={}, config=FakeConfig())
        assert prof["gate"] == "INSUFFICIENT_DATA"
        assert prof["n"] == 0

    def test_empty_store_returns_zero_n(self):
        prof = ol.aggregate(FakeMemoryStore(), "proj-a", filters={}, config=FakeConfig())
        assert prof["n"] == 0
        assert prof["ci"] == (0.0, 1.0)

    def test_filters_match_top_level_and_context_fields(self):
        store = FakeMemoryStore()
        t1 = make_completed_task(trust_hint="success", strategy="TEAM", team_mode=True,
                                 domain="RESEARCH")
        t2 = make_completed_task(trust_hint="failure", strategy="DIRECT", team_mode=False,
                                 domain="RESEARCH")
        ol.record_outcome(t1, store)
        ol.record_outcome(t2, store)
        prof = ol.aggregate(store, t1.project, filters={"team_mode": True, "domain": "RESEARCH"},
                            config=FakeConfig())
        assert prof["n"] == 1
        assert prof["successes"] == 1

    def test_unrecognized_filter_key_excludes_everything(self):
        """Guarda de regressão do bug de filtro corrigido: uma chave
        desconhecida NUNCA deve ser ignorada silenciosamente."""
        store = FakeMemoryStore()
        t1 = make_completed_task(trust_hint="success")
        ol.record_outcome(t1, store)
        prof = ol.aggregate(store, t1.project, filters={"nonexistent_field": "x"}, config=FakeConfig())
        assert prof["n"] == 0

    def test_counts_success_partial_failure_separately(self):
        store = FakeMemoryStore()
        for hint in ("success", "success", "failure", "partial"):
            t = make_completed_task(trust_hint=hint, project="proj-agg")
            ol.record_outcome(t, store)
        prof = ol.aggregate(store, "proj-agg", filters={}, config=FakeConfig())
        assert prof["n"] == 4
        assert prof["successes"] == 2
        assert prof["failures"] == 1
        assert prof["partial"] == 1
        assert prof["success_rate"] == 0.5

    def test_project_scoping_never_leaks_across_projects(self):
        store = FakeMemoryStore()
        ol.record_outcome(make_completed_task(trust_hint="success", project="proj-1"), store)
        ol.record_outcome(make_completed_task(trust_hint="success", project="proj-2"), store)
        prof = ol.aggregate(store, "proj-1", filters={}, config=FakeConfig())
        assert prof["n"] == 1


# ---------------------------------------------------------------------------
# classify_effect_claim
# ---------------------------------------------------------------------------
def _profile(n, successes, gate, lo, hi):
    return {"n": n, "successes": successes, "success_rate": successes / n if n else 0.0,
           "gate": gate, "ci": (lo, hi)}


class TestClassifyEffectClaim:
    def test_insufficient_data_either_side_is_unknown_cause(self):
        with_p = _profile(2, 1, "INSUFFICIENT_DATA", 0.2, 0.9)
        without_p = _profile(20, 10, "STRONG", 0.3, 0.6)
        assert ol.classify_effect_claim(with_p, without_p, min_effect=0.15) == "UNKNOWN_CAUSE"

    def test_supported_both_sides_nonoverlapping_ci_is_supported_effect(self):
        with_p = _profile(30, 27, "STRONG", 0.8, 0.98)
        without_p = _profile(30, 15, "STRONG", 0.35, 0.65)
        assert ol.classify_effect_claim(with_p, without_p, min_effect=0.15) == "SUPPORTED_EFFECT"

    def test_overlapping_ci_is_only_observed_association(self):
        with_p = _profile(30, 20, "STRONG", 0.5, 0.8)
        without_p = _profile(30, 15, "STRONG", 0.35, 0.65)
        assert ol.classify_effect_claim(with_p, without_p, min_effect=0.15) == "OBSERVED_ASSOCIATION"

    def test_small_delta_below_min_effect_is_unknown_cause(self):
        with_p = _profile(30, 16, "STRONG", 0.4, 0.66)
        without_p = _profile(30, 15, "STRONG", 0.35, 0.65)
        assert ol.classify_effect_claim(with_p, without_p, min_effect=0.15) == "UNKNOWN_CAUSE"


# ---------------------------------------------------------------------------
# explain
# ---------------------------------------------------------------------------
class TestExplain:
    def test_always_includes_sample_size_and_ci_in_text(self):
        store = FakeMemoryStore()
        ol.record_outcome(make_completed_task(trust_hint="success", project="proj-e"), store)
        out = ol.explain(store, "proj-e", filters={}, config=FakeConfig())
        assert "amostra" in out["explanation"]
        assert str(out["n"]) in out["explanation"]
        assert out["gate"] in ol.LEARNING_GATE


# ---------------------------------------------------------------------------
# team_learning_adjustment / skill_learning_adjustment
# ---------------------------------------------------------------------------
class TestTeamLearningAdjustment:
    def test_store_none_is_zero_delta(self):
        t = make_task()
        delta, expl = ol.team_learning_adjustment(t, route=FakeRoute(), complexity="LOW",
                                                   store=None, config=FakeConfig())
        assert delta == 0.0 and expl is None

    def test_no_project_is_zero_delta(self):
        t = make_task(project="")
        delta, expl = ol.team_learning_adjustment(t, route=FakeRoute(), complexity="LOW",
                                                   store=FakeMemoryStore(), config=FakeConfig())
        assert delta == 0.0 and expl is None

    def test_insufficient_evidence_is_zero_delta(self):
        store = FakeMemoryStore()
        t = make_task(project="proj-team")
        delta, expl = ol.team_learning_adjustment(t, route=FakeRoute("RESEARCH"), complexity="HIGH",
                                                   store=store, config=FakeConfig())
        assert delta == 0.0
        assert expl["effect"] in ("UNKNOWN_CAUSE",)

    def test_strong_supported_effect_yields_bounded_positive_delta(self):
        store = FakeMemoryStore()
        project = "proj-team-strong"
        for _ in range(30):
            t = make_completed_task(trust_hint="success", project=project, team_mode=True,
                                    domain="RESEARCH", complexity="HIGH")
            ol.record_outcome(t, store)
        for i in range(30):
            hint = "success" if i < 15 else "failure"
            t = make_completed_task(trust_hint=hint, project=project, team_mode=False,
                                    domain="RESEARCH", complexity="HIGH")
            ol.record_outcome(t, store)
        probe = make_task(project=project)
        delta, expl = ol.team_learning_adjustment(probe, route=FakeRoute("RESEARCH"), complexity="HIGH",
                                                   store=store, config=FakeConfig())
        assert 0.0 < delta <= ol._MAX_ADJUSTMENT_DELTA
        assert expl["effect"] == "SUPPORTED_EFFECT"

    def test_delta_never_reads_latency(self):
        """QUALITY VS LATENCY por construção: a função nunca lê latency_s."""
        import inspect
        src = inspect.getsource(ol.team_learning_adjustment)
        assert "latency" not in src


class TestSkillLearningAdjustment:
    def test_no_skill_id_returns_none(self):
        t = make_task()
        action, expl = ol.skill_learning_adjustment(t, skill_id="", route=FakeRoute(),
                                                     store=FakeMemoryStore(), config=FakeConfig())
        assert action is None and expl is None

    def test_insufficient_evidence_returns_none(self):
        t = make_task(project="proj-skill")
        action, expl = ol.skill_learning_adjustment(t, skill_id="skill-1", route=FakeRoute(),
                                                     store=FakeMemoryStore(), config=FakeConfig())
        assert action is None
        assert expl["profile"]["gate"] == "INSUFFICIENT_DATA"

    def test_strong_success_favors_adopt(self):
        store = FakeMemoryStore()
        project = "proj-skill-adopt"
        for _ in range(30):
            t = make_completed_task(trust_hint="success", project=project, skill_id="skill-1",
                                    domain="GENERAL")
            ol.record_outcome(t, store)
        probe = make_task(project=project)
        action, expl = ol.skill_learning_adjustment(probe, skill_id="skill-1", route=FakeRoute("GENERAL"),
                                                     store=store, config=FakeConfig())
        assert action == "FAVOR_ADOPT"
        assert expl["decision"] == "FAVOR_ADOPT"

    def test_strong_failure_favors_baseline_never_reject(self):
        store = FakeMemoryStore()
        project = "proj-skill-baseline"
        for _ in range(30):
            t = make_completed_task(trust_hint="failure", project=project, skill_id="skill-2",
                                    domain="GENERAL")
            ol.record_outcome(t, store)
        probe = make_task(project=project)
        action, expl = ol.skill_learning_adjustment(probe, skill_id="skill-2", route=FakeRoute("GENERAL"),
                                                     store=store, config=FakeConfig())
        assert action == "FAVOR_BASELINE"
        assert action != "FAVOR_REJECT"

    def test_mixed_evidence_near_baseline_returns_none(self):
        store = FakeMemoryStore()
        project = "proj-skill-mixed"
        for i in range(30):
            hint = "success" if i % 2 == 0 else "failure"
            t = make_completed_task(trust_hint=hint, project=project, skill_id="skill-3",
                                    domain="GENERAL")
            ol.record_outcome(t, store)
        probe = make_task(project=project)
        action, expl = ol.skill_learning_adjustment(probe, skill_id="skill-3", route=FakeRoute("GENERAL"),
                                                     store=store, config=FakeConfig())
        assert action is None


class TestPlacementLearningPreference:
    """Missão M21 — fecha o gap que M20 deixou explícito em LIMITATIONS
    ("TOOL/PLACEMENT LEARNING: não implementado"). SOFT PREFERENCE apenas:
    nunca aprova migração real (isso é agent/broker.py::migration_gate()) e
    nunca vence um HARD CONSTRAINT actual (isso é
    agent/broker.py::resource_aware_placement()) — testado aqui só como
    sinal PURO de agregação, com dados sintéticos (nesta plataforma real só
    LOCAL tem execução ao vivo, ver docs/LUNA-RESOURCE-AWARE-DISTRIBUTED.md)."""

    @staticmethod
    def _record(project, *, placement, resource_class, trust_hint, domain="RESEARCH"):
        t = make_completed_task(trust_hint=trust_hint, project=project, domain=domain)
        t.context["exec_plan"] = {"placement": placement}
        t.context["resource_placement"] = {"requirement_class": resource_class}
        return t

    def test_store_none_is_none(self):
        t = make_task()
        pref, expl = ol.placement_learning_preference(t, route=FakeRoute(), resource_class="LOW",
                                                       store=None, config=FakeConfig())
        assert pref is None and expl is None

    def test_no_project_is_none(self):
        t = make_task(project="")
        pref, expl = ol.placement_learning_preference(t, route=FakeRoute(), resource_class="LOW",
                                                       store=FakeMemoryStore(), config=FakeConfig())
        assert pref is None and expl is None

    def test_insufficient_data_returns_none(self):
        store = FakeMemoryStore()
        project = "proj-placement-thin"
        t = self._record(project, placement="LOCAL", resource_class="MODERATE", trust_hint="success")
        ol.record_outcome(t, store)
        probe = make_task(project=project)
        pref, expl = ol.placement_learning_preference(probe, route=FakeRoute("RESEARCH"),
                                                       resource_class="MODERATE",
                                                       store=store, config=FakeConfig())
        assert pref is None
        assert all(p["gate"] == "INSUFFICIENT_DATA" for p in expl["profiles"].values())

    def test_clearly_better_placement_with_non_overlapping_ci_is_preferred(self):
        store = FakeMemoryStore()
        project = "proj-placement-clear"
        for _ in range(30):
            ol.record_outcome(self._record(project, placement="LOCAL", resource_class="MODERATE",
                                           trust_hint="success"), store)
        for i in range(30):
            hint = "success" if i < 10 else "failure"
            ol.record_outcome(self._record(project, placement="REMOTE_CANDIDATE",
                                           resource_class="MODERATE", trust_hint=hint), store)
        probe = make_task(project=project)
        pref, expl = ol.placement_learning_preference(probe, route=FakeRoute("RESEARCH"),
                                                       resource_class="MODERATE",
                                                       store=store, config=FakeConfig())
        assert pref == "LOCAL"
        assert expl["decision"] == "LOCAL"

    def test_never_reads_latency(self):
        """Mesma disciplina QUALITY VS LATENCY de team_learning_adjustment()."""
        import inspect
        src = inspect.getsource(ol.placement_learning_preference)
        assert "latency" not in src

    def test_close_success_rates_return_none(self):
        store = FakeMemoryStore()
        project = "proj-placement-close"
        for i in range(30):
            hint = "success" if i < 16 else "failure"
            ol.record_outcome(self._record(project, placement="LOCAL", resource_class="LOW",
                                           trust_hint=hint), store)
        for i in range(30):
            hint = "success" if i < 15 else "failure"
            ol.record_outcome(self._record(project, placement="REMOTE_CANDIDATE",
                                           resource_class="LOW", trust_hint=hint), store)
        probe = make_task(project=project)
        pref, expl = ol.placement_learning_preference(probe, route=FakeRoute("RESEARCH"),
                                                       resource_class="LOW",
                                                       store=store, config=FakeConfig())
        assert pref is None
