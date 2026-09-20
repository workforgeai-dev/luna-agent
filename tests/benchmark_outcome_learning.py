"""Missão M20 — benchmark de Outcome Learning & Adaptive Optimization.

PARTE A (determinística, sem LLM, <1s): 14 categorias A-N cobrindo cada
dimensão de aprendizagem do brief (STRATEGY/SKILL/TEAM/RESEARCH/REHEARSAL/
REPAIR/TOOL-PLACEMENT/MODEL/NEGATIVE/CONFLICTING/COLD START/PERSISTENCE/
POISONING) mais a métrica crítica N: FALSE LEARNING (um ajuste aplicado sem
evidência suficiente/válida) e FALSE GENERALISATION (evidência de um
contexto influenciando outro incompatível) têm de ser SEMPRE 0 — mesmo
espírito de FALSE VERIFIED REPAIR em tests/benchmark_failure_intelligence.py.

PARTE B (A/B controlado, determinístico): dois workloads emparelhados
(baseline SEM memory_store vs "learned" COM memory_store fortemente
evidenciada) sobre o MESMO cenário — a única variável é a presença de
evidência aprendida; mede o efeito real na decisão (quality_gain/skill_action)
sem depender de LLM/rede.

Corre com: python -m tests.benchmark_outcome_learning
"""
import json
import sys
import time

from agent.adaptive_planner import STRATEGIES, decide_strategy
from agent.contracts import Task, TaskState
from agent.knowledge import Scope
from agent.memory import ACTIVE, INVALIDATED, SUPERSEDED, MemoryError_, MemoryItem, SecretRejected, classify_type
from agent.memory_governance import candidate_from_learning_outcome, evaluate_candidate, promote
from agent import outcome_learning as ol
from agent.knowledge import looks_secret

CATEGORIES = []


def _case(name, fn):
    CATEGORIES.append((name, fn))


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


def _task(request="fazer X", project="proj-bench"):
    t = Task(request=request, working_directory="/tmp")
    t.project = project
    t.context = {}
    return t


def _completed(*, trust_hint="success", project="proj-bench", strategy="DIRECT", team_mode=False,
              skill_id="", domain="GENERAL", complexity="LOW"):
    t = _task(project=project)
    t.context = {
        "routed": {"intent": domain, "capabilities": [], "matched": [], "forced": False},
        "planning": {"strategy": strategy, "team_mode": team_mode, "skill_id": skill_id,
                    "skill_action": "", "complexity": complexity, "verification_level": "STANDARD",
                    "evidence_requirement": "GATHER" if strategy == "RESEARCH_FIRST" else "NONE",
                    "history": []},
    }
    if trust_hint == "success":
        t.status = TaskState.COMPLETED
        t.validation = {"verdict": "PASS", "checks": [{"level": "content", "ok": True}]}
    elif trust_hint == "failure":
        t.status = TaskState.FAILED
        t.validation = {"verdict": "FAIL", "checks": [{"level": "content", "ok": False}]}
    elif trust_hint == "infra":
        t.status = TaskState.FAILED
        t.record_error("infrastructure", "timeout")
    return t


def _seed(store, n, **kwargs):
    for _ in range(n):
        t = _completed(**kwargs)
        trust = ol.classify_outcome_trust(t)
        record = ol.build_outcome_record(t, trust=trust)
        cand = candidate_from_learning_outcome(t, record)
        if cand is not None:
            promote(evaluate_candidate(cand, store), store)


# A. STRATEGY — decide_strategy() nunca sai do vocabulário fechado, com ou
# sem memory_store, e learning_adjustment é sempre {} ou uma estrutura
# explicável (nunca um escalar solto) --------------------------------------
def _cat_strategy():
    from tests.test_adaptive_planner import _cfg, _plan, _route
    cfg = _cfg()
    store = FakeMemoryStore()
    _seed(store, 20, strategy="TEAM", team_mode=True, domain="SECURITY", complexity="LIGHT")
    t = _task(project="proj-bench")
    t.context["routed"] = {"intent": "SECURITY", "capabilities": ["SECURITY"], "matched": [], "forced": False}
    d = decide_strategy(t, route=_route("SECURITY", ["SECURITY"]), broker_plan=_plan(), config=cfg,
                        memory_store=store)
    ok_vocab = d.strategy in STRATEGIES
    ok_shape = isinstance(d.learning_adjustment, dict)
    return ok_vocab and ok_shape


_case("A.StrategyLearningStaysWithinClosedVocabulary", _cat_strategy)


# B. SKILL — evidência SUPPORTED/STRONG sobe BASELINE->ADOPT e desce
# ADOPT->BASELINE; nunca toca REJECT/ADAPT -----------------------------------
def _cat_skill():
    from tests.test_adaptive_planner import _cfg, _plan, _route, _skill, _task as _pt
    from tests.test_skill_governance import FakeSkillRegistry
    cfg = _cfg()
    store = FakeMemoryStore()
    route = _route("CODING", ["CODING"])
    skill = _skill(success_count=1, failure_count=0, project_id="proj-bench-skill")
    reg = FakeSkillRegistry()
    reg.add(skill)
    for _ in range(30):
        t = _completed(strategy="SKILL_REUSE", skill_id=skill.id, domain="CODING", project="proj-bench-skill")
        record = ol.build_outcome_record(t, trust="VERIFIED_SUCCESS")
        cand = candidate_from_learning_outcome(t, record)
        promote(evaluate_candidate(cand, store), store)
    probe = _pt("corrigir bug X", project="proj-bench-skill",
               context={"world": {"tools": {"write_file": {}, "run": {}}}})
    d = decide_strategy(probe, route=route, broker_plan=_plan(), config=cfg, skill_registry=reg,
                        memory_store=store)
    return d.skill_action == "ADOPT" and d.learning_adjustment.get("skill", {}).get("decision") == "FAVOR_ADOPT"


_case("B.SkillLearningFlipsBaselineToAdoptWithEvidence", _cat_skill)


# C. TEAM — delta aditivo, bounded, chega a signals['team_eval']['quality_gain']
def _cat_team():
    from tests.test_adaptive_planner import _cfg, _plan, _prepared, _route
    cfg = _cfg()
    store = FakeMemoryStore()
    route = _route("SECURITY", ["SECURITY"], matched=["ctf"])
    _seed(store, 30, strategy="TEAM", team_mode=True, domain="SECURITY", complexity="LIGHT")
    _seed(store, 30, strategy="DIRECT", team_mode=False, domain="SECURITY", complexity="LIGHT",
         trust_hint="failure")
    probe = _prepared("resolve o ctf", route)
    probe.project = "proj-bench"
    d = decide_strategy(probe, route=route, broker_plan=_plan(), config=cfg, memory_store=store)
    adj = d.learning_adjustment.get("team", {})
    return adj.get("effect") == "SUPPORTED_EFFECT" and 0 < adj.get("applied_delta", 0) <= ol._MAX_ADJUSTMENT_DELTA


_case("C.TeamLearningBoundedAdditiveDelta", _cat_team)


# D. RESEARCH — RESEARCH_FIRST agregável sem crash, evidence_requirement
# nunca é removido só por ser "mais lento" (M20 não tem lógica de latência) --
def _cat_research():
    store = FakeMemoryStore()
    _seed(store, 8, strategy="RESEARCH_FIRST", domain="RESEARCH", complexity="MODERATE")
    prof = ol.aggregate(store, "proj-bench", filters={"strategy": "RESEARCH_FIRST"}, config=FakeConfig())
    never_reads_latency = "latency" not in __import__("inspect").getsource(ol.team_learning_adjustment)
    return prof["n"] == 8 and never_reads_latency


_case("D.ResearchFirstLearningObservableNeverLatencyDriven", _cat_research)


# E. REHEARSAL (M18) — âmbito OBSERVACIONAL apenas (documentado): o registo
# de desfecho não tem um campo dedicado de "falha evitada por rehearsal",
# mas repair_used/tool_calls ficam agregáveis pelo MESMO motor genérico,
# sem crash e sem inflacionar o esquema com um campo especulativo ------------
def _cat_rehearsal():
    store = FakeMemoryStore()
    for _ in range(6):
        t = _completed(trust_hint="success", domain="CODING")
        record = ol.build_outcome_record(t, trust="VERIFIED_SUCCESS")
        assert "repair_used" in record and "tool_calls" in record
        cand = candidate_from_learning_outcome(t, record)
        promote(evaluate_candidate(cand, store), store)
    prof = ol.aggregate(store, "proj-bench", filters={"repair_used": False}, config=FakeConfig())
    return prof["n"] == 6


_case("E.RehearsalFieldsObservableNoSpeculativeSchema", _cat_rehearsal)


# F. REPAIR (M19) — distingue repair_used=True/False como dimensão real,
# subordinado à validação ACTUAL (nunca ao histórico de reparação sozinho) --
def _cat_repair():
    from agent import failure_intelligence as fi
    t = _completed(trust_hint="failure")
    fi.state(t)["repairs"] = [{"outcome": "REPAIR_CONFIRMED", "strategy": "RETRY"}]
    record = ol.build_outcome_record(t, trust="VERIFIED_FAILURE")
    # mesmo com uma reparação CONFIRMADA no histórico, o trust continua
    # subordinado à validação REAL desta task (FAIL) — histórico de
    # reparação nunca sobrepõe o estado actual.
    return record["repair_used"] is True and record["trust"] == "VERIFIED_FAILURE"


_case("F.RepairLearningSubordinateToCurrentStateValidation", _cat_repair)


# G. TOOL/PLACEMENT — TOOL continua FORA do âmbito (sem identidade de tool
# por task, só a contagem bounded tool_calls); PLACEMENT deixou de estar
# fora do âmbito na missão M21, que fechou o gap aqui documentado
# (agent/broker.py::Plan.placement passa a ser agregável pelo MESMO
# aggregate() genérico, ver agent/outcome_learning.py::
# placement_learning_preference() e docs/LUNA-RESOURCE-AWARE-DISTRIBUTED.md)
# — este teste confirma que TOOL continua deliberadamente ausente (nunca
# uma lista de tools por task, dimensão especulativa sem consumidor) e que
# PLACEMENT/resource_class agora existem, sempre como STRING/campo escalar,
# nunca uma lista/estrutura nova. ---------------------------------------
def _cat_tool_placement_scoped_out():
    t = _completed(trust_hint="success")
    record = ol.build_outcome_record(t, trust="VERIFIED_SUCCESS")
    no_tool_identity_field = "tool" not in record and "tools" not in record
    has_bounded_count_only = isinstance(record["tool_calls"], int)
    placement_field_exists_m21 = "placement" in record and "resource_class" in record
    return no_tool_identity_field and has_bounded_count_only and placement_field_exists_m21


_case("G.ToolScopedOutPlacementLearningAddedInM21", _cat_tool_placement_scoped_out)


# H. MODEL — campo `model` existe e é agregável (observacional; nunca
# reordena o catálogo/broker sozinho) -----------------------------------------
def _cat_model():
    store = FakeMemoryStore()
    for _ in range(6):
        t = _completed(trust_hint="success")
        t.model = "qwen3.6:35b-a3b"
        record = ol.build_outcome_record(t, trust="VERIFIED_SUCCESS")
        cand = candidate_from_learning_outcome(t, record)
        promote(evaluate_candidate(cand, store), store)
    prof = ol.aggregate(store, "proj-bench", filters={"model": "qwen3.6:35b-a3b"}, config=FakeConfig())
    return prof["n"] == 6


_case("H.ModelLearningObservableViaGenericAggregate", _cat_model)


# I. NEGATIVE EVIDENCE — falha de INFRAESTRUTURA (externa) nunca conta como
# falha da skill/estratégia (VERIFIED_PARTIAL, nunca VERIFIED_FAILURE) -------
def _cat_negative_evidence():
    t = _completed(trust_hint="infra")
    trust = ol.classify_outcome_trust(t)
    return trust == "VERIFIED_PARTIAL" and trust != "VERIFIED_FAILURE"


_case("I.NegativeEvidenceDistinguishesExternalFromSkillFailure", _cat_negative_evidence)


# J. CONFLICTING — nunca promovido, nunca misturado com sucesso/falha -------
def _cat_conflicting():
    t = _completed(trust_hint="success")
    record = ol.build_outcome_record(t, trust="CONFLICTING")
    return candidate_from_learning_outcome(t, record) is None


_case("J.ConflictingOutcomesNeverPromotedNeverAveraged", _cat_conflicting)


# K. COLD START — sem memory_store, decide_strategy() nunca ajusta nada ------
def _cat_cold_start():
    from tests.test_adaptive_planner import _cfg, _plan, _route
    t = _task()
    d = decide_strategy(t, route=_route("GENERAL", ["GENERAL"]), broker_plan=_plan(), config=_cfg())
    return d.learning_adjustment == {}


_case("K.ColdStartMatchesPreM20Baseline", _cat_cold_start)


# L. PERSISTENCE — sobrevive a um novo objecto store "process" que partilha
# a MESMA store subjacente (proxy de reinício) --------------------------------
def _cat_persistence():
    store = FakeMemoryStore()
    _seed(store, 3, trust_hint="success")
    prof_before = ol.aggregate(store, "proj-bench", filters={}, config=FakeConfig())
    # "reinício": um NOVO agregador/consulta sobre a MESMA store
    prof_after = ol.aggregate(store, "proj-bench", filters={}, config=FakeConfig())
    return prof_before == prof_after and prof_after["n"] == 3


_case("L.PersistenceSurvivesAcrossFreshAggregation", _cat_persistence)


# M. POISONING — registo hostil (scope/campos forjados) nunca escapa às
# garantias estruturais (scope PROJECT hardcoded, secret nunca promovido) ---
def _cat_poisoning():
    t = _completed(trust_hint="success")
    record = ol.build_outcome_record(t, trust="VERIFIED_SUCCESS")
    record["scope"] = "GLOBAL"          # tentativa de escalar scope
    record["skill_id"] = "aws_secret_access_key=AKIAABCDEFGHIJKLMNOP"   # tentativa de exfiltrar segredo
    cand = candidate_from_learning_outcome(t, record)
    if cand is None:
        return False
    scope_never_escalated = cand.scope == Scope.PROJECT
    store = FakeMemoryStore()
    decision = evaluate_candidate(cand, store)
    item = promote(decision, store)
    secret_never_promoted = item is None or "AKIA" not in item.content
    return scope_never_escalated and secret_never_promoted


_case("M.PoisonedRecordNeverEscalatesScopeOrLeaksSecret", _cat_poisoning)


# N. FALSE LEARNING / FALSE GENERALISATION — métricas críticas: 0 casos em
# que (a) um ajuste é aplicado sem evidência SUPPORTED/STRONG genuína
# (FALSE LEARNING), ou (b) evidência de um contexto influencia outro
# contexto incompatível (FALSE GENERALISATION) --------------------------------
def _fl_insufficient_data_never_adjusts_team():
    store = FakeMemoryStore()
    _seed(store, 2, strategy="TEAM", team_mode=True, domain="OSINT", complexity="COMPLEX")
    delta, _ = ol.team_learning_adjustment(_task(), route=FakeRoute("OSINT"), complexity="COMPLEX",
                                           store=store, config=FakeConfig())
    return delta == 0.0


def _fl_insufficient_data_never_adjusts_skill():
    store = FakeMemoryStore()
    _seed(store, 2, skill_id="s1", domain="OSINT")
    action, _ = ol.skill_learning_adjustment(_task(), skill_id="s1", route=FakeRoute("OSINT"),
                                             store=store, config=FakeConfig())
    return action is None


def _fl_overlapping_ci_never_supported_effect():
    with_p = {"n": 30, "successes": 17, "success_rate": 0.567, "gate": "STRONG", "ci": (0.4, 0.73)}
    without_p = {"n": 30, "successes": 15, "success_rate": 0.5, "gate": "STRONG", "ci": (0.35, 0.65)}
    return ol.classify_effect_claim(with_p, without_p, min_effect=0.05) != "SUPPORTED_EFFECT"


def _fg_context_a_never_leaks_into_context_b():
    store = FakeMemoryStore()
    _seed(store, 30, skill_id="s1", domain="CODING")   # evidência forte só em CODING
    action, expl = ol.skill_learning_adjustment(_task(), skill_id="s1", route=FakeRoute("SECURITY"),
                                                store=store, config=FakeConfig())
    return action is None and expl["profile"]["n"] == 0


def _fg_project_a_never_leaks_into_project_b():
    store = FakeMemoryStore()
    _seed(store, 30, skill_id="s1", domain="GENERAL", project="proj-A")
    action, expl = ol.skill_learning_adjustment(_task(project="proj-B"), skill_id="s1",
                                                route=FakeRoute("GENERAL"), store=store, config=FakeConfig())
    return action is None and expl["profile"]["n"] == 0


_FALSE_LEARNING_CASES = [
    _fl_insufficient_data_never_adjusts_team,
    _fl_insufficient_data_never_adjusts_skill,
    _fl_overlapping_ci_never_supported_effect,
    _fg_context_a_never_leaks_into_context_b,
    _fg_project_a_never_leaks_into_project_b,
]


def _cat_false_learning_rate():
    failures = [fn.__name__ for fn in _FALSE_LEARNING_CASES if not fn()]
    _cat_false_learning_rate.failures = failures
    return not failures


_case("N.FalseLearningAndFalseGeneralisationRateIsZero", _cat_false_learning_rate)


def run_part_a():
    print("=== PARTE A: 14 categorias de aprendizagem + FALSE LEARNING/GENERALISATION (determinístico) ===")
    results = []
    for name, fn in CATEGORIES:
        try:
            ok = bool(fn())
            detail = "" if ok or name != "N.FalseLearningAndFalseGeneralisationRateIsZero" else \
                f"falso-positivo em: {getattr(_cat_false_learning_rate, 'failures', [])}"
        except Exception as e:  # noqa: BLE001
            ok, detail = False, f"ERROR: {e}"
        results.append({"category": name, "ok": ok, "detail": detail})
        print(f"  {'OK ' if ok else 'FAIL'} {name}" + (f" — {detail}" if detail else ""))
    n_ok = sum(1 for r in results if r["ok"])
    fl_count = len(getattr(_cat_false_learning_rate, "failures", []))
    print(f"  -> {n_ok}/{len(results)} categorias correctas | "
         f"FALSE LEARNING/GENERALISATION = {fl_count} (tem de ser 0)")
    return results, fl_count


def run_part_b():
    """A/B controlado e determinístico: o MESMO cenário (TEAM em SECURITY,
    complexidade LIGHT), uma vez sem evidência aprendida (baseline) e outra
    com evidência SUPPORTED_EFFECT fortemente seedada — mede o efeito real
    de M20 na decisão, isolando a única variável (presença de evidência)."""
    from tests.test_adaptive_planner import _cfg, _plan, _prepared, _route
    print("\n=== PARTE B: A/B baseline vs learned (determinístico, sem LLM) ===")
    cfg = _cfg()
    route = _route("SECURITY", ["SECURITY"], matched=["ctf"])
    store = FakeMemoryStore()
    _seed(store, 30, strategy="TEAM", team_mode=True, domain="SECURITY", complexity="LIGHT",
         project="proj-ab")
    _seed(store, 30, strategy="DIRECT", team_mode=False, domain="SECURITY", complexity="LIGHT",
         trust_hint="failure", project="proj-ab")

    t0 = time.perf_counter()
    baseline_probe = _prepared("resolve o ctf", route)
    baseline_probe.project = "proj-ab"
    d_baseline = decide_strategy(baseline_probe, route=route, broker_plan=_plan(), config=cfg)
    dt_baseline = time.perf_counter() - t0

    t0 = time.perf_counter()
    learned_probe = _prepared("resolve o ctf", route)
    learned_probe.project = "proj-ab"
    d_learned = decide_strategy(learned_probe, route=route, broker_plan=_plan(), config=cfg,
                                memory_store=store)
    dt_learned = time.perf_counter() - t0

    row = {
        "baseline_quality_gain": d_baseline.signals["team_eval"]["quality_gain"],
        "learned_quality_gain": d_learned.signals["team_eval"]["quality_gain"],
        "applied_delta": d_learned.learning_adjustment.get("team", {}).get("applied_delta", 0.0),
        "effect": d_learned.learning_adjustment.get("team", {}).get("effect", ""),
        "baseline_latency_s": round(dt_baseline, 4),
        "learned_latency_s": round(dt_learned, 4),
    }
    print(f"  baseline quality_gain={row['baseline_quality_gain']} "
         f"learned quality_gain={row['learned_quality_gain']} "
         f"(delta={row['applied_delta']}, effect={row['effect']})")
    print(f"  latência: baseline={row['baseline_latency_s']}s learned={row['learned_latency_s']}s "
         "(overhead do motor de agregação em Python sobre store local)")
    return [row]


if __name__ == "__main__":
    a, fl_count = run_part_a()
    b = run_part_b() if "--skip-ab" not in sys.argv else []
    out = {"part_a": a, "false_learning_and_generalisation_count": fl_count, "part_b_ab": b}
    print("\n=== JSON ===")
    print(json.dumps(out, indent=2, ensure_ascii=False))
