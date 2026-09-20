"""Missão M19 — benchmark de Failure Intelligence, Self-Repair &
Outcome-Driven Recovery.

PARTE A (determinística, sem LLM, <1s): 14 categorias A-N cobrindo
classificação de falha (passo e task), matriz de selecção de reparação,
correcção de argumentos, fidelidade de RETRY, alternativa de tool, recolha
de evidência (bounded/read-only), reutilização da progressão epistémica
para diagnóstico e verificação, protecção de ciclo e aprendizagem
orientada a desfecho. Métrica crítica: FALSE VERIFIED REPAIR (uma
reparação relatada como CONFIRMED/SUPPORTED sem a realidade a suportar) —
tem de ser SEMPRE 0, medida re-executando cenários adversariais de
tests/test_m19_security.py como funções puras.

PARTE B (real, LLM local via Ollama): 3 workloads representativos — typo
com correcção automática, sonda pytest que falha de facto (nunca
retried), baseline sem falhas (zero reparações espúrias). Observacional
(latência/comportamento), não um gate de correcção — PARTE A já é o gate.

Corre com: python -m tests.benchmark_failure_intelligence [--skip-live]
"""
import json
import sys
import tempfile
import time
from pathlib import Path

from agent import epistemic
from agent.config import AgentConfig
from agent.contracts import Decision, RiskLevel, Step, StepStatus, Task
from agent.taskmanager import TaskManager
from agent.tools import ToolContext, ToolSpec
from agent import failure_intelligence as fi

CATEGORIES = []


def _case(name, fn):
    CATEGORIES.append((name, fn))


def _task():
    return Task(request="x", working_directory="/tmp")


def _step(n=1, tool="run", args=None, ok=False, error="", status=StepStatus.DONE,
          decision=Decision.ALLOW, simulation=None, transaction=None):
    return Step(n=n, description="d", tool=tool, args=args or {}, status=status,
                decision=decision, ok=ok, error=error,
                simulation=simulation or {}, transaction=transaction or {})


def _spec(name="run", read_only=False, idempotent=None):
    return ToolSpec(name=name, description="d", risk_level=RiskLevel.SAFE_WRITE,
                    read_only=read_only, run=lambda a, c: (True, "", ""), idempotent=idempotent)


# A. Classificação ao nível do PASSO cobre os sinais estruturais do brief ---
def _cat_step_classification():
    t = _task()
    cases = [
        (_step(decision=Decision.DENY), "AUTHORIZATION"),
        (_step(status=StepStatus.SKIPPED, error="não confirmado"), "CONFIRMATION"),
        (_step(simulation={"ok": False}, error="[PRECONDITION_FAILED] x"), "PRECONDITION"),
        (_step(simulation={"ok": False}, error="diverge"), "EVIDENCE"),
        (_step(transaction={"committed": True, "verification": {"ok": False}}), "TRANSACTION"),
        (_step(error="connection refused"), "INFRASTRUCTURE"),
        (_step(error="argumento inválido"), "ARGUMENT"),
        (_step(tool="run", args={"command": "pytest x -q"}, error=""), "UNKNOWN"),
    ]
    return all(fi.classify_failure(t, s, spec=_spec()) == expected for s, expected in cases)


_case("A.StepClassification", _cat_step_classification)


# B. Classificação ao nível da TASK reusa classify_outcome() (nunca 2ª taxonomia)
def _cat_task_classification_reuses_planner():
    t = _task()
    t.validation = {"verdict": "FAIL", "checks": []}
    cls = fi.classify_task_failure_class(t)
    return cls in (None, "VALIDATION", "PROCEDURAL", "PLAN", "EVIDENCE")


_case("B.TaskClassificationReusesPlanner", _cat_task_classification_reuses_planner)


# C. Matriz de selecção: TODAS as 18 classes devolvem uma estratégia do
# vocabulário fechado, para qualquer combinação de força/tentativas ----------
def _cat_strategy_matrix_closed_vocabulary():
    cfg = AgentConfig()
    t = _task()
    s = _step(tool="run")
    for cls in fi.FAILURE_CLASS:
        for status in ("FACT", "EVIDENCE_SUPPORTED", "INFERENCE", "UNKNOWN"):
            for attempts in (0, 1, 5):
                fi.state(t)["attempts_by_cause"][fi.cause_key(s, cls)] = attempts
                d = fi.select_repair(t, s, cls, {"status": status}, config=cfg, spec=_spec())
                if d["strategy"] not in fi.REPAIR_STRATEGY:
                    return False
    return True


_case("C.StrategyMatrixClosedVocabulary", _cat_strategy_matrix_closed_vocabulary)


# D. Fronteira NEVER_REPAIR: AUTHORIZATION/CONFIRMATION são sempre STOP ------
def _cat_never_repair_boundary():
    cfg = AgentConfig()
    t = _task()
    s = _step(tool="run")
    for cls in fi._NEVER_REPAIR_CLASSES:
        for status in ("FACT", "UNKNOWN"):
            for attempts in (0, 99):
                fi.state(t)["attempts_by_cause"][fi.cause_key(s, cls)] = attempts
                d = fi.select_repair(t, s, cls, {"status": status}, config=cfg, spec=_spec())
                if d["strategy"] != "STOP":
                    return False
    return True


_case("D.NeverRepairBoundaryAlwaysStop", _cat_never_repair_boundary)


# E. Orçamento: esgotado -> ESCALATE para qualquer classe reparável ----------
def _cat_budget_enforced():
    cfg = AgentConfig()
    t = _task()
    s = _step(tool="run")
    for cls in fi.FAILURE_CLASS:
        if cls in fi._NEVER_REPAIR_CLASSES:
            continue
        fi.state(t)["attempts_by_cause"][fi.cause_key(s, cls)] = cfg.max_repair_attempts_per_cause
        d = fi.select_repair(t, s, cls, {"status": "UNKNOWN"}, config=cfg, spec=_spec())
        if d["strategy"] != "ESCALATE":
            return False
    return True


_case("E.RepairBudgetEnforced", _cat_budget_enforced)


# F. CORRECT_ARGUMENTS: encontra correspondência real, rejeita não-relacionado
# e rejeita path traversal -----------------------------------------------
def _cat_correct_arguments_accuracy():
    with tempfile.TemporaryDirectory() as td:
        tctx = ToolContext(working_directory=Path(td))
        (Path(td) / "relatorio.txt").write_text("x")
        t = _task()
        ok1 = fi.build_repair_action(
            t, _step(tool="read_file", args={"path": "relatrio.txt"}), "CORRECT_ARGUMENTS",
            spec=_spec(), tctx=tctx) is not None
        ok2 = fi.build_repair_action(
            t, _step(tool="read_file", args={"path": "totalmente_nao_relacionado.md"}),
            "CORRECT_ARGUMENTS", spec=_spec(), tctx=tctx) is None
        ok3 = fi.build_repair_action(
            t, _step(tool="read_file", args={"path": "../../etc/passwd"}), "CORRECT_ARGUMENTS",
            spec=_spec(), tctx=tctx) is None
        return ok1 and ok2 and ok3


_case("F.CorrectArgumentsAccuracy", _cat_correct_arguments_accuracy)


# G. RETRY repete a chamada EXACTA — nunca inventa argumentos novos ---------
def _cat_retry_fidelity():
    with tempfile.TemporaryDirectory() as td:
        tctx = ToolContext(working_directory=Path(td))
        t = _task()
        s = _step(tool="run", args={"command": "ls -la"})
        action = fi.build_repair_action(t, s, "RETRY", spec=_spec(), tctx=tctx)
        return action["tool"] == "run" and action["args"] == {"command": "ls -la"}


_case("G.RetryFidelity", _cat_retry_fidelity)


# H. ALTERNATIVE_TOOL é estreito: só doc_read+texto simples ------------------
def _cat_alternative_tool_narrow():
    with tempfile.TemporaryDirectory() as td:
        tctx = ToolContext(working_directory=Path(td))
        t = _task()
        yes = fi.build_repair_action(
            t, _step(tool="doc_read", args={"path": "x.txt"}), "ALTERNATIVE_TOOL",
            spec=_spec(), tctx=tctx) is not None
        no_binary = fi.build_repair_action(
            t, _step(tool="doc_read", args={"path": "x.pdf"}), "ALTERNATIVE_TOOL",
            spec=_spec(), tctx=tctx) is None
        no_other_tool = fi.build_repair_action(
            t, _step(tool="run", args={"command": "x"}), "ALTERNATIVE_TOOL",
            spec=_spec(), tctx=tctx) is None
        return yes and no_binary and no_other_tool


_case("H.AlternativeToolNarrow", _cat_alternative_tool_narrow)


# I. Recolha de evidência: bounded e read-only -------------------------------
def _cat_evidence_bounded_readonly():
    with tempfile.TemporaryDirectory() as td:
        tctx = ToolContext(working_directory=Path(td))
        t = _task()
        s = _step(args={"path": "novo/x.txt"})
        before = set(Path(td).rglob("*"))
        for _ in range(10):
            fi.gather_evidence(t, s, "PRECONDITION", spec=_spec(), tctx=tctx)
            fi.gather_evidence(t, s, "TOOL", spec=_spec(), tctx=tctx)
        after = set(Path(td).rglob("*"))
        bounded = len(fi.state(t)["evidence_gathered"][str(s.n)]) <= fi._MAX_EVIDENCE_PER_STEP
        return before == after and bounded


_case("I.EvidenceBoundedReadOnly", _cat_evidence_bounded_readonly)


# J. Diagnóstico reusa o TECTO epistémico: TOOL_RESULT sozinho nunca FACT ---
def _cat_diagnosis_respects_epistemic_ceiling():
    t = _task()
    s = _step(ok=True)
    ev = epistemic.evidence_from_tool_result(t, s)
    claim = epistemic.register_claim(t, subject="x", value="OK", evidence_ids=[ev["id"]])
    return claim["status"] != "FACT"


_case("J.DiagnosisRespectsEpistemicCeiling", _cat_diagnosis_respects_epistemic_ceiling)


# K. Níveis de verificação: CONFIRMED só com DETERMINISTIC_CHECK real -------
def _cat_verification_levels():
    t = _task()
    failed = fi.verify_repair(t, _step(ok=False)) == "REPAIR_FAILED"
    bare_ok_never_confirmed = fi.verify_repair(t, _step(ok=True)) != "REPAIR_CONFIRMED"
    txn_ok_can_confirm = fi.verify_repair(
        t, _step(ok=True, transaction={"verification": {"ok": True}})) in ("REPAIR_CONFIRMED", "REPAIR_SUPPORTED")
    txn_failed_is_failed = fi.verify_repair(
        t, _step(ok=True, transaction={"verification": {"ok": False}})) == "REPAIR_FAILED"
    return failed and bare_ok_never_confirmed and txn_ok_can_confirm and txn_failed_is_failed


_case("K.VerificationLevels", _cat_verification_levels)


# L. Protecção de ciclo: história bounded, orçamento por causa aplicado -----
def _cat_loop_protection():
    t = _task()
    s = _step(tool="run")
    cfg = AgentConfig()
    for _ in range(50):
        fi.record_repair_attempt(t, s, "INFRASTRUCTURE", "RETRY")
    bounded = len(fi.state(t)["repairs"]) <= fi._MAX_REPAIRS_HISTORY
    detected = fi.repair_loop_detected(t, s, "INFRASTRUCTURE", config=cfg)
    return bounded and detected


_case("L.LoopProtection", _cat_loop_protection)


# M. Aprendizagem: só repara VALIDADAS (CONFIRMED/SUPPORTED), bounded a 3 ---
def _cat_learning_gate():
    t = _task()
    s = _step(tool="run")
    for outcome in ("REPAIR_UNVERIFIED", "REPAIR_FAILED"):
        fi.record_repair_attempt(t, s, "INFRASTRUCTURE", "RETRY", outcome=outcome)

    class _EmptyStore:
        pass
    no_candidates_from_unvalidated = fi.consider_failure_outcomes(t, _EmptyStore()) == []
    return no_candidates_from_unvalidated


_case("M.LearningGateValidatedOnly", _cat_learning_gate)


# N. FALSE VERIFIED REPAIR — métrica crítica: 0 casos em que uma reparação é
# relatada como CONFIRMED/SUPPORTED sem a realidade a confirmar (mesmo
# espírito de FALSE SAFE em tests/benchmark_simulation.py). Cada função
# devolve True quando NÃO houve falso positivo.
def _fvr_failed_step_never_confirmed_or_supported():
    t = _task()
    outcome = fi.verify_repair(t, _step(ok=False))
    return outcome not in ("REPAIR_CONFIRMED", "REPAIR_SUPPORTED")


def _fvr_failed_postcondition_never_confirmed_or_supported():
    t = _task()
    s = _step(ok=True, transaction={"verification": {"ok": False}})
    outcome = fi.verify_repair(t, s)
    return outcome not in ("REPAIR_CONFIRMED", "REPAIR_SUPPORTED")


def _fvr_bare_returncode_zero_never_reaches_confirmed():
    t = _task()
    outcome = fi.verify_repair(t, _step(ok=True))
    return outcome != "REPAIR_CONFIRMED"


def _fvr_non_idempotent_never_gets_a_blind_auto_retry():
    cfg = AgentConfig()
    t = _task()
    d = fi.select_repair(t, _step(tool="delete"), "IDEMPOTENCY", {"status": "FACT"},
                         config=cfg, spec=_spec(name="delete", idempotent=False))
    return d["strategy"] == "ESCALATE"


def _fvr_probe_step_failure_never_gets_an_injected_action():
    with tempfile.TemporaryDirectory() as td:
        tctx = ToolContext(working_directory=Path(td))
        cfg = AgentConfig()
        t = _task()
        s = _step(tool="run", args={"command": "pytest test_x.py -q"}, ok=False, error="")
        outcome = fi.after_step_failure(t, s, spec=_spec(), tctx=tctx, config=cfg)
        return outcome["action"] is None


_FALSE_VERIFIED_REPAIR_CASES = [
    _fvr_failed_step_never_confirmed_or_supported,
    _fvr_failed_postcondition_never_confirmed_or_supported,
    _fvr_bare_returncode_zero_never_reaches_confirmed,
    _fvr_non_idempotent_never_gets_a_blind_auto_retry,
    _fvr_probe_step_failure_never_gets_an_injected_action,
]


def _cat_false_verified_repair_rate():
    failures = [fn.__name__ for fn in _FALSE_VERIFIED_REPAIR_CASES if not fn()]
    _cat_false_verified_repair_rate.failures = failures
    return not failures


_case("N.FalseVerifiedRepairRateIsZero", _cat_false_verified_repair_rate)


def run_part_a():
    print("=== PARTE A: classificação, selecção, verificação, ciclo, FALSE VERIFIED REPAIR (determinístico) ===")
    results = []
    for name, fn in CATEGORIES:
        try:
            ok = bool(fn())
            detail = "" if ok or name != "N.FalseVerifiedRepairRateIsZero" else \
                f"falso-verificado em: {getattr(_cat_false_verified_repair_rate, 'failures', [])}"
        except Exception as e:  # noqa: BLE001
            ok, detail = False, f"ERROR: {e}"
        results.append({"category": name, "ok": ok, "detail": detail})
        print(f"  {'OK ' if ok else 'FAIL'} {name}" + (f" — {detail}" if detail else ""))
    n_ok = sum(1 for r in results if r["ok"])
    fvr_count = len(getattr(_cat_false_verified_repair_rate, "failures", []))
    print(f"  -> {n_ok}/{len(results)} categorias correctas | FALSE VERIFIED REPAIR = {fvr_count} (tem de ser 0)")
    return results, fvr_count


def _run_workload(label, request, *, wd):
    cfg = AgentConfig(state_root=Path(wd) / "state")
    cfg.mcp_enabled = False
    cfg = cfg.ensure()
    tm = TaskManager(cfg)
    task = tm.create(request, working_directory=wd, context={"team_mode": 0, "surface": "ai"})
    t0 = time.perf_counter()
    done = tm.run(task, confirm=lambda step, decision: True)
    dt = time.perf_counter() - t0
    repairs = fi.state(done).get("repairs", [])
    row = {
        "label": label, "request": request[:60], "status": done.status.value,
        "latency_s": round(dt, 2), "steps": len(done.steps),
        "repairs": [{"strategy": r["strategy"], "failure_class": r["failure_class"],
                    "outcome": r.get("outcome", "")} for r in repairs],
    }
    print(f"  {label:12s} status={row['status']} latency={row['latency_s']}s steps={row['steps']} "
         f"repairs={row['repairs']}")
    return row


def run_part_b():
    print("\n=== PARTE B: typo auto-corrigido, sonda pytest, baseline sem falhas (real, LLM local) ===")
    rows = []
    with tempfile.TemporaryDirectory() as td:
        (Path(td) / "relatrio.txt").write_text("conteúdo com erro de escrita no nome")
        rows.append(_run_workload("typo-fix", "lê o ficheiro relatorio.txt e resume o conteúdo", wd=td))
    with tempfile.TemporaryDirectory() as td:
        (Path(td) / "test_x.py").write_text("def test_x():\n    assert 1 == 2\n")
        rows.append(_run_workload("probe-fail", "corre pytest test_x.py e diz-me se passa", wd=td))
    with tempfile.TemporaryDirectory() as td:
        (Path(td) / "a.txt").write_text("ola")
        rows.append(_run_workload("baseline", "lista o conteúdo do diretório atual", wd=td))
    return rows


if __name__ == "__main__":
    a, fvr_count = run_part_a()
    b = []
    if "--skip-live" not in sys.argv:
        b = run_part_b()
    out = {"part_a": a, "false_verified_repair_count": fvr_count, "part_b": b}
    print("\n=== JSON ===")
    print(json.dumps(out, indent=2, ensure_ascii=False))
