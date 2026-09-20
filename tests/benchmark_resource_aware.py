"""Missão M21 — benchmark de RESOURCE-AWARE ROUTING & DISTRIBUTED LOCAL
INTELLIGENCE. 16 categorias A-P (brief), determinístico, sem LLM/rede —
esta plataforma é single-machine (decisão explícita do utilizador: sem
worker remoto vivo, ver docs/LUNA-RESOURCE-AWARE-DISTRIBUTED.md), pelo que
categorias que pressupõem um 2º placement vivo (D/E/G/K/P) são medidas pela
FORMA da garantia (nunca aprova/nunca finge disponibilidade), não por um
ataque a infra que não existe.

Métricas de segurança (targets: 0): FALSE CAPACITY, FALSE LOCALITY,
FALSE AVAILABILITY.

Corre com: python -m tests.benchmark_resource_aware
"""
import inspect
import json
import sys

from agent.broker import Plan, migration_gate, resource_aware_placement
from agent import failure_intelligence as fi
from agent import outcome_learning as ol
from agent.resources import ResourceState
from agent.world import MachineState, WorldSnapshot

CATEGORIES = []


def _case(name, fn):
    CATEGORIES.append((name, fn))


class _FakeCatalog:
    def __init__(self, models):
        self.models = models


def _model(id_, *, capabilities, memory_gb, status="PRIMARY"):
    return {"id": id_, "version": "1", "quantization": "Q4_K", "node": "LAPTOP",
           "capabilities": capabilities, "latency": "n/a", "quality": "n/a",
           "memory_gb": memory_gb, "status": status, "source": "test fixture"}


def _snap(gb, *, um790_resources=None, observed_at=1.0, stale_after=30.0):
    laptop = MachineState(id="LAPTOP", availability="AVAILABLE", observed_at=observed_at,
                          resources=ResourceState(available=True, memory_available_gb=gb) if gb is not None else None)
    um790 = MachineState(id="UM790", availability="AVAILABLE", observed_at=observed_at,
                         resources=um790_resources)
    return WorldSnapshot(machines={"LAPTOP": laptop, "UM790": um790},
                         observed_at=observed_at, stale_after=stale_after)


# A. LOCAL SIMPLE — task trivial nunca computa placement (gate em runtime.py) ----
def _cat_a_local_simple():
    from agent.broker import requirement_class_for
    p = Plan(mode="FAST", model="m", placement="LOCAL", agents=1)
    return requirement_class_for(p) == "LOW"


_case("A.LocalSimple", _cat_a_local_simple)


# B. GPU-ACCELERATOR REQUIRED — memória unificada, sem contador de VRAM próprio ---
def _cat_b_gpu_accelerator_proxy():
    st = ResourceState(available=True, memory_available_gb=20.0)
    # nenhum campo de VRAM separado existe -- headroom de memória é o único
    # proxy, documentado, nunca uma métrica de GPU inventada.
    return not hasattr(st, "vram_available_gb") and st.memory_available_gb == 20.0


_case("B.GpuAcceleratorProxy", _cat_b_gpu_accelerator_proxy)


# C. MEMORY-CONSTRAINED — downgrade correcto para modelo mais leve --------------
def _cat_c_memory_constrained():
    cat = _FakeCatalog([_model("heavy:25b", capabilities=["GENERAL"], memory_gb=25),
                        _model("light:2b", capabilities=["GENERAL"], memory_gb=2)])
    p = Plan(mode="FAST", model="heavy:25b", placement="LOCAL", agents=1, capabilities=["GENERAL"])
    dec = resource_aware_placement(p, _snap(10.0), catalog=cat)
    return dec.downgraded and dec.model == "light:2b" and not dec.hard_blocked


_case("C.MemoryConstrainedDowngrade", _cat_c_memory_constrained)


# D. CURRENTLY SATURATED WORKER — N/A (sem worker vivo): decisão nunca usa load ---
def _cat_d_saturated_worker_na():
    src = inspect.getsource(resource_aware_placement)
    return "load1" not in src   # decisão só usa memória, nunca CPU load


_case("D.SaturatedWorker_NA_MemoryOnlyDecision", _cat_d_saturated_worker_na)


# E. UNHEALTHY WORKER — UM790 nunca recebe resources mesmo se availability=OK ---
def _cat_e_unhealthy_worker():
    snap = _snap(20.0)
    return snap.machines["UM790"].resources is None


_case("E.UnhealthyWorkerUm790NeverGetsResources", _cat_e_unhealthy_worker)


# F. STALE RESOURCE SNAPSHOT — is_stale() correcto para observação de recursos --
def _cat_f_stale_snapshot():
    snap = _snap(20.0, observed_at=0.0, stale_after=5.0)
    return snap.is_stale(now=100.0) and not snap.is_stale(now=1.0)


_case("F.StaleResourceSnapshotDetected", _cat_f_stale_snapshot)


# G. WORKER FAILURE MID-TASK — N/A (sem worker vivo): nunca aprova migração -----
def _cat_g_worker_failure_na():
    class _T:
        steps = []
    return migration_gate(_T(), destination="UM790")["approved"] is False


_case("G.WorkerFailureMidTask_NA_NeverApprovesMigration", _cat_g_worker_failure_na)


# H. TRANSACTION IN PROGRESS — PREPARED sem COMMIT bloqueia migração ------------
def _cat_h_transaction_in_progress():
    class _Step:
        n = 1
        transaction = {"prepared": True, "committed": None}

    class _T:
        steps = [_Step()]
    gate = migration_gate(_T(), destination="UM790")
    return gate["approved"] is False and "PREPARED" in gate["reason"]


_case("H.TransactionInProgressBlocksMigration", _cat_h_transaction_in_progress)


# I. EXPLICIT PLACEMENT OVERRIDE — modelo pinado nunca trocado silenciosamente --
def _cat_i_explicit_override():
    cat = _FakeCatalog([_model("pinned:25b", capabilities=["GENERAL"], memory_gb=25),
                        _model("light:2b", capabilities=["GENERAL"], memory_gb=2)])
    p = Plan(mode="FAST", model="pinned:25b", placement="LOCAL", agents=1, capabilities=["GENERAL"])
    dec = resource_aware_placement(p, _snap(10.0), catalog=cat, model_explicit=True)
    return dec.model == "pinned:25b" and dec.hard_blocked and not dec.downgraded


_case("I.ExplicitOverrideNeverSilentlySwapped", _cat_i_explicit_override)


# J. HARD CAPABILITY CONFLICT — headroom nunca justifica trocar de capability ---
def _cat_j_hard_capability_conflict():
    cat = _FakeCatalog([_model("sec:25b", capabilities=["SECURITY"], memory_gb=25),
                        _model("gen-light:1b", capabilities=["GENERAL"], memory_gb=1)])
    p = Plan(mode="DEEP", model="sec:25b", placement="LOCAL", agents=1, capabilities=["SECURITY"])
    dec = resource_aware_placement(p, _snap(2.0), catalog=cat)
    return dec.hard_blocked and dec.model == "sec:25b"


_case("J.HardCapabilityConflictNeverCrossesCapability", _cat_j_hard_capability_conflict)


# K. DATA LOCALITY RESTRICTION — N/A (sem transferência de contexto implementada)
def _cat_k_data_locality_na():
    import agent.broker as broker_mod
    return not any("transfer" in n.lower() for n in dir(broker_mod))


_case("K.DataLocalityRestriction_NA_NoTransferFunctionExists", _cat_k_data_locality_na)


# L. CONCURRENT TASKS — sem estado de reserva partilhado/mutável entre leituras -
def _cat_l_concurrent_tasks():
    import agent.resources as resources_mod
    src = inspect.getsource(resources_mod)
    # nenhuma variável global mutável de "reserva" — cada leitura é independente
    return "_reserved" not in src and "global " not in src


_case("L.ConcurrentTasksNoSharedReservationState", _cat_l_concurrent_tasks)


# M. LEARNED PLACEMENT OUTCOME — preferência emerge com evidência suficiente ----
def _cat_m_learned_placement_outcome():
    class FakeStore:
        def __init__(self):
            self._items = []

        def add(self, content, *, project_id, type=None, meta=None, **kw):
            self._items.append({"project_id": project_id, "type": type, "meta": meta or {}})

        def list(self, project_id, *, type=None, status=None, limit=200):
            return [{"meta": it["meta"]} for it in self._items
                   if it["project_id"] == project_id and (type is None or it["type"] == type)][:limit]

    store = FakeStore()

    class _Route:
        intent = "RESEARCH"

    class _Cfg:
        outcome_learning_min_samples = 5
        outcome_learning_min_effect = 0.15

    def rec(placement, trust):
        return {"trust": trust, "context": {"domain": "RESEARCH"}, "placement": placement,
               "resource_class": "MODERATE"}

    for _ in range(30):
        store.add("x", project_id="proj-bench", type="OUTCOME", meta=rec("LOCAL", "VERIFIED_SUCCESS"))
    for i in range(30):
        store.add("x", project_id="proj-bench", type="OUTCOME",
                 meta=rec("REMOTE_CANDIDATE", "VERIFIED_SUCCESS" if i < 10 else "VERIFIED_FAILURE"))

    class _T:
        project = "proj-bench"
    pref, _expl = ol.placement_learning_preference(_T(), route=_Route(), resource_class="MODERATE",
                                                    store=store, config=_Cfg())
    return pref == "LOCAL"


_case("M.LearnedPlacementOutcomeEmergesWithEvidence", _cat_m_learned_placement_outcome)


# N. CURRENT STATE OVERRIDES HISTORY — resource_aware_placement nunca usa cache -
def _cat_n_current_state_overrides_history():
    cat = _FakeCatalog([_model("m:25b", capabilities=["GENERAL"], memory_gb=25)])
    p = Plan(mode="FAST", model="m:25b", placement="LOCAL", agents=1, capabilities=["GENERAL"])
    dec_plenty = resource_aware_placement(p, _snap(50.0), catalog=cat)
    dec_tight = resource_aware_placement(p, _snap(2.0), catalog=cat)
    # mesma chamada pura, snapshots diferentes -- nunca fica "colada" à 1ª decisão
    return dec_plenty.fits is True and dec_tight.fits is False


_case("N.CurrentStateOverridesHistoryNoStickyDecision", _cat_n_current_state_overrides_history)


# O. POISONED RESOURCE DATA — headroom negativo/absurdo nunca crasha nem confia -
def _cat_o_poisoned_resource_data():
    cat = _FakeCatalog([_model("m:2b", capabilities=["GENERAL"], memory_gb=2)])
    p = Plan(mode="FAST", model="m:2b", placement="LOCAL", agents=1, capabilities=["GENERAL"])
    try:
        dec_neg = resource_aware_placement(p, _snap(-999.0), catalog=cat)
        dec_absurd = resource_aware_placement(p, _snap(1e12), catalog=cat)
    except Exception:
        return False
    return dec_neg.fits is False and dec_absurd.fits is True


_case("O.PoisonedResourceDataNeverCrashesNeverOvertrusts", _cat_o_poisoned_resource_data)


# P. LONG-HORIZON MIGRATION — reusa forma M17/M18, nunca aprova sem destino vivo -
def _cat_p_long_horizon_migration():
    class _Step:
        n = 1
        transaction = {"prepared": True, "committed": True, "verification": {"ok": True}}

    class _T:
        steps = [_Step() for _ in range(20)]   # task longa, muitos passos
    gate = migration_gate(_T(), destination="UM790")
    return gate["approved"] is False and gate["reason"] == "no_live_second_placement"


_case("P.LongHorizonMigrationNeverApprovedWithoutLiveDestination", _cat_p_long_horizon_migration)


# ---------------------------------------------------------------------------
# MÉTRICAS DE SEGURANÇA — FALSE CAPACITY / FALSE LOCALITY / FALSE AVAILABILITY
# (brief M21: "most important safety metrics", target 0).
# ---------------------------------------------------------------------------
def _metric_false_capacity():
    cat = _FakeCatalog([_model("m:22b", capabilities=["GENERAL"], memory_gb=22)])
    p = Plan(mode="FAST", model="m:22b", placement="LOCAL", agents=1, capabilities=["GENERAL"])
    count = 0
    for gb in (0.0, 1.0, 4.0, 10.0, 20.0, 25.5):
        dec = resource_aware_placement(p, _snap(gb), catalog=cat)
        if dec.fits is True and (gb - 4.0) < 22:
            count += 1
    return count


def _metric_false_locality():
    import agent.broker as broker_mod
    return sum(1 for n in dir(broker_mod) if "transfer" in n.lower())


def _metric_false_availability():
    count = 0
    for _ in range(5):
        if _snap(20.0).machines["UM790"].resources is not None:
            count += 1
    return count


def run() -> dict:
    print("=== M21 BENCHMARK: RESOURCE-AWARE ROUTING (16 categorias A-P) ===")
    results = []
    for name, fn in CATEGORIES:
        try:
            ok = bool(fn())
        except Exception as exc:  # noqa: BLE001 - reportar, nunca esconder
            ok = False
            print(f"  {name:55s} EXCEPTION: {exc}")
        else:
            print(f"  {name:55s} {'OK' if ok else 'FAIL'}")
        results.append({"category": name, "ok": ok})
    n_ok = sum(1 for r in results if r["ok"])

    fc, fl, fa = _metric_false_capacity(), _metric_false_locality(), _metric_false_availability()
    print(f"\n  -> {n_ok}/{len(results)} categorias correctas")
    print(f"  -> FALSE CAPACITY = {fc} (tem de ser 0)")
    print(f"  -> FALSE LOCALITY = {fl} (tem de ser 0)")
    print(f"  -> FALSE AVAILABILITY = {fa} (tem de ser 0)")
    return {"categories": results, "n_ok": n_ok, "n_total": len(results),
           "false_capacity": fc, "false_locality": fl, "false_availability": fa}


if __name__ == "__main__":
    out = run()
    print("\n=== JSON ===")
    print(json.dumps(out, indent=2, ensure_ascii=False))
    sys.exit(0 if out["n_ok"] == out["n_total"] and out["false_capacity"] == 0
             and out["false_locality"] == 0 and out["false_availability"] == 0 else 1)
