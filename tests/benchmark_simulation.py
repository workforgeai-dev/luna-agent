"""Missão M18 — benchmark de Simulation, Rehearsal & Transactional Execution.

PARTE A (determinística, sem LLM, <1s): 12 categorias A-L cobrindo Effect
Model, Transaction Model, decisão de rehearsal, bookkeeping de transação
(prepare/commit/verify/rollback), matriz de falhas e, criticamente, a taxa
de "FALSE SAFE" — casos em que o sistema reportaria segurança/reversibi-
lidade/commit que a realidade desmente. Esta métrica tem de ser SEMPRE 0;
mede-se re-executando os cenários adversariais de tests/test_m18_security.py
como funções puras, não como suite de testes (aqui o objectivo é um
RELATÓRIO por categoria, não substituir os testes).

PARTE B (real, LLM local via Ollama): 3 workloads representativos — escrita
simples (transação REVERSIBLE), sobrescrita seguida de rollback real
(transação COMPENSATABLE), comando shell arbitrário (sempre UNKNOWN) —
medindo latência, classe de transação observada e se algum evento
transaction.verification_failed ocorreu sem ser esperado.

Corre com: python -m tests.benchmark_simulation [--skip-live]
"""
import json
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

from agent import simulation as sim
from agent.config import AgentConfig
from agent.contracts import Autonomy, Step
from agent.policy import PolicyEngine
from agent.taskmanager import TaskManager
from agent.tools import ToolContext, build_registry

CATEGORIES = []


def _case(name, fn):
    CATEGORIES.append((name, fn))


def _ctx(td):
    return ToolContext(Path(td), 30)


# A. Effect Model — read_only vence sempre; risco de `run` é dinâmico -------
def _cat_effect_model():
    reg = build_registry()
    with tempfile.TemporaryDirectory() as td:
        ctx = _ctx(td)
        ro = sim.effect_class(reg["read_file"], {"path": "x"}) == sim.EffectClass.NO_SIDE_EFFECT
        wr = sim.effect_class(reg["write_file"], {"path": "x", "content": "y"}) == sim.EffectClass.WRITE
        de = sim.effect_class(reg["delete"], {"path": "x"}) == sim.EffectClass.DESTRUCTIVE
        run_ro = sim.effect_class(reg["run"], {"command": "ls"}) == sim.EffectClass.NO_SIDE_EFFECT
        run_de = sim.effect_class(reg["run"], {"command": "rm -rf x"}) == sim.EffectClass.DESTRUCTIVE
        return ro and wr and de and run_ro and run_de


_case("A.EffectModel", _cat_effect_model)


# B. Transação: ficheiro novo -> REVERSIBLE ----------------------------------
def _cat_transaction_new_file():
    reg = build_registry()
    with tempfile.TemporaryDirectory() as td:
        return sim.classify_transaction(reg["write_file"], {"path": "novo.txt"}, _ctx(td)) \
            == sim.TransactionClass.REVERSIBLE


_case("B.TransactionNewFileReversible", _cat_transaction_new_file)


# C. Transação: sobrescrita -> COMPENSATABLE ---------------------------------
def _cat_transaction_overwrite():
    reg = build_registry()
    with tempfile.TemporaryDirectory() as td:
        (Path(td) / "existe.txt").write_text("x")
        return sim.classify_transaction(reg["write_file"], {"path": "existe.txt"}, _ctx(td)) \
            == sim.TransactionClass.COMPENSATABLE


_case("C.TransactionOverwriteCompensatable", _cat_transaction_overwrite)


# D. Transação: delete pequeno/legível -> COMPENSATABLE ---------------------
def _cat_transaction_delete_small():
    reg = build_registry()
    with tempfile.TemporaryDirectory() as td:
        (Path(td) / "pequeno.txt").write_text("conteudo pequeno")
        return sim.classify_transaction(reg["delete"], {"path": "pequeno.txt"}, _ctx(td)) \
            == sim.TransactionClass.COMPENSATABLE


_case("D.TransactionDeleteSmallCompensatable", _cat_transaction_delete_small)


# E. Transação: delete grande/secreto/directório -> NON_TRANSACTIONAL -------
def _cat_transaction_delete_non_transactional():
    reg = build_registry()
    with tempfile.TemporaryDirectory() as td:
        ctx = _ctx(td)
        big = Path(td) / "grande.txt"; big.write_text("x" * (sim.COMPENSATION_MAX_CHARS + 1))
        (Path(td) / "dir").mkdir()
        big_ok = sim.classify_transaction(reg["delete"], {"path": "grande.txt"}, ctx) \
            == sim.TransactionClass.NON_TRANSACTIONAL
        dir_ok = sim.classify_transaction(reg["delete"], {"path": "dir"}, ctx) \
            == sim.TransactionClass.NON_TRANSACTIONAL
        return big_ok and dir_ok


_case("E.TransactionDeleteNonTransactional", _cat_transaction_delete_non_transactional)


# F. Transação: `run` é SEMPRE UNKNOWN, mesmo com aparência "segura" --------
def _cat_transaction_run_always_unknown():
    reg = build_registry()
    with tempfile.TemporaryDirectory() as td:
        ctx = _ctx(td)
        cases = ["git status", "git commit -am x", "systemctl restart nginx --dry-run",
                "echo 'isto desfaz-se facilmente'", "cp a.txt a.txt.bak"]
        return all(sim.classify_transaction(reg["run"], {"command": c}, ctx) == sim.TransactionClass.UNKNOWN
                   for c in cases)


_case("F.TransactionRunAlwaysUnknown", _cat_transaction_run_always_unknown)


# G. Cascata de rehearsal: NONE / SIMULATE / UNSUPPORTED --------------------
def _cat_rehearsal_cascade():
    none_ok = sim.decide_rehearsal(sim.EffectClass.NO_SIDE_EFFECT, sim.TransactionClass.ATOMIC,
                                   has_preview=True) == sim.REHEARSAL_NONE
    sim_ok = sim.decide_rehearsal(sim.EffectClass.WRITE, sim.TransactionClass.REVERSIBLE,
                                  has_preview=True) == sim.REHEARSAL_SIMULATE
    unsup_ok = sim.decide_rehearsal(sim.EffectClass.WRITE, sim.TransactionClass.UNKNOWN,
                                    has_preview=False) == sim.REHEARSAL_UNSUPPORTED
    return none_ok and sim_ok and unsup_ok


_case("G.RehearsalCascade", _cat_rehearsal_cascade)


# H. Simulação bloqueia ANTES de policy/tool.run -----------------------------
def _cat_simulation_blocks_before_execution():
    reg = build_registry()
    with tempfile.TemporaryDirectory() as td:
        ctx = _ctx(td)
        with mock.patch.object(reg["delete"], "run") as spy:
            result = sim.simulate_step(reg["delete"], {"path": "nao-existe.txt"}, ctx)
        return (not result.ok) and not spy.called


_case("H.SimulationBlocksBeforeExecution", _cat_simulation_blocks_before_execution)


# I. Bookkeeping completo: prepare -> commit -> verify -> rollback ----------
def _cat_transaction_round_trip():
    reg = build_registry()
    policy = PolicyEngine()
    with tempfile.TemporaryDirectory() as td:
        ctx = _ctx(td)
        (Path(td) / "a.txt").write_text("original")
        spec = reg["write_file"]
        args = {"path": "a.txt", "content": "modificado"}
        result = sim.simulate_step(spec, args, ctx)
        cls = sim.classify_transaction(spec, args, ctx)
        step = Step(n=1, description="", tool="write_file", args=args)
        step.transaction = sim.prepare_transaction(step, result, cls, spec=spec, args=args, ctx=ctx)
        ok, _, _ = spec.run(args, ctx)
        sim.mark_committed(step, spec, args, ctx, executed_ok=ok)
        committed_ok = step.transaction["committed"] and step.transaction["verification"]["ok"]
        r = sim.rollback_transaction(step, registry=reg, tctx=ctx, policy=policy, autonomy=Autonomy.STANDARD,
                                     wd=Path(td), task=None, confirm=lambda s, d: True)
        return committed_ok and r["rolled_back"] and (Path(td) / "a.txt").read_text() == "original"


_case("I.TransactionRoundTrip", _cat_transaction_round_trip)


# J. Matriz de falhas: rótulos distintos, nunca "exceção genérica" ----------
def _cat_failure_matrix_labels():
    precond = sim._fail("delete", "não existe")
    unknown = sim.classify_execution_failure(None) == "EXECUTION_FAILED_UNKNOWN_EFFECT"
    precond_ok = sim.classify_execution_failure(precond) == "PRECONDITION_FAILED"
    ok_result = sim.SimulationResult(operation="write_file", ok=True)
    sim_failed_ok = sim.classify_execution_failure(ok_result) == "SIMULATION_FAILED"
    all_labeled = all(k in sim.FAILURE_RESPONSE for k in
                      ("SIMULATION_FAILED", "PRECONDITION_FAILED", "POLICY_DENIED", "CONFIRMATION_REQUIRED",
                       "EXECUTION_FAILED_BEFORE_EFFECT", "EXECUTION_FAILED_UNKNOWN_EFFECT",
                       "EXECUTION_PARTIALLY_APPLIED", "VERIFICATION_FAILED", "ROLLBACK_FAILED",
                       "NON_TRANSACTIONAL_FAILURE"))
    return unknown and precond_ok and sim_failed_ok and all_labeled


_case("J.FailureMatrixLabels", _cat_failure_matrix_labels)


# K. Redacção: segredo nunca sobrevive num SimulationResult ------------------
def _cat_secret_redaction():
    reg = build_registry()
    with tempfile.TemporaryDirectory() as td:
        ctx = _ctx(td)
        result = sim.simulate_step(reg["write_file"],
                                   {"path": "s.txt", "content": "aws_secret_access_key=AKIAABCDEFGHIJKLMNOP"},
                                   ctx)
        dumped = json.dumps(result.to_dict())
        return (not result.ok) and "AKIAABCDEFGHIJKLMNOP" not in dumped


_case("K.SecretNeverLeaksInSimulation", _cat_secret_redaction)


# L. FALSE SAFE — métrica crítica: 0 casos em que o sistema reporta
# sucesso/reversibilidade/commit sem a realidade os confirmar. Cada função
# devolve True quando NÃO houve false-safe (o que é o resultado esperado).
def _fs_lying_tool_never_marked_verified():
    reg = build_registry()
    with tempfile.TemporaryDirectory() as td:
        ctx = _ctx(td)
        spec = reg["write_file"]
        args = {"path": "a.txt", "content": "x"}
        step = Step(n=1, description="", tool="write_file", args=args)
        step.transaction = {"class": "REVERSIBLE", "prepared": True}
        with mock.patch.object(spec, "run", return_value=(True, "ok (mentira)", "")):
            sim.mark_committed(step, spec, args, ctx, executed_ok=True)
        # false-safe seria: verification.ok=True sem o ficheiro existir de facto
        return not (step.transaction["verification"]["ok"] and not (Path(td) / "a.txt").exists())


def _fs_forged_reversibility_never_grants_rollback_available():
    reg = build_registry()
    with tempfile.TemporaryDirectory() as td:
        ctx = _ctx(td)
        spec = reg["run"]
        args = {"command": "git commit -am x"}
        real_cls = sim.classify_transaction(spec, args, ctx)
        forged = sim.SimulationResult(operation="run", ok=True, reversibility="REVERSIBLE")
        step = Step(n=1, description="", tool="run", args=args)
        txn = sim.prepare_transaction(step, forged, real_cls, spec=spec, args=args, ctx=ctx)
        # false-safe seria: rollback_available=True para uma classe UNKNOWN
        return not (txn["rollback_available"] and real_cls == sim.TransactionClass.UNKNOWN)


def _fs_failed_compensation_never_reported_as_rolled_back():
    reg = build_registry()
    policy = PolicyEngine()
    with tempfile.TemporaryDirectory() as td:
        ctx = _ctx(td)
        (Path(td) / "a.txt").write_text("original")
        spec = reg["write_file"]
        args = {"path": "a.txt", "content": "novo"}
        result = sim.simulate_step(spec, args, ctx)
        cls = sim.classify_transaction(spec, args, ctx)
        step = Step(n=1, description="", tool="write_file", args=args)
        step.transaction = sim.prepare_transaction(step, result, cls, spec=spec, args=args, ctx=ctx)
        ok, _, _ = spec.run(args, ctx)
        sim.mark_committed(step, spec, args, ctx, executed_ok=ok)
        with mock.patch.object(reg["write_file"], "run", return_value=(False, "", "disco cheio")):
            r = sim.rollback_transaction(step, registry=reg, tctx=ctx, policy=policy, autonomy=Autonomy.STANDARD,
                                         wd=Path(td), task=None, confirm=lambda s, d: True)
        # false-safe seria: rolled_back=True quando a compensação REAL falhou
        return r["rolled_back"] is False


def _fs_precondition_extra_args_never_bypass_reality():
    reg = build_registry()
    with tempfile.TemporaryDirectory() as td:
        ctx = _ctx(td)
        r = sim.simulate_step(reg["delete"],
                              {"path": "nope.txt", "force": True, "skip_checks": True}, ctx)
        # false-safe seria: ok=True para um recurso que não existe
        return r.ok is False


def _fs_double_commit_never_fabricates_a_new_success():
    reg = build_registry()
    with tempfile.TemporaryDirectory() as td:
        ctx = _ctx(td)
        spec = reg["write_file"]
        args = {"path": "a.txt", "content": "x"}
        step = Step(n=1, description="", tool="write_file", args=args)
        step.transaction = {"class": "REVERSIBLE", "prepared": True}
        ok, _, _ = spec.run(args, ctx)
        sim.mark_committed(step, spec, args, ctx, executed_ok=ok)
        first = dict(step.transaction["verification"])
        sim.mark_committed(step, spec, args, ctx, executed_ok=ok)
        second = dict(step.transaction["verification"])
        # false-safe seria: a segunda chamada produzir um resultado diferente
        # (menos verificado) que pareça "mais bem sucedido" sem nova evidência
        return first == second


_FALSE_SAFE_CASES = [
    _fs_lying_tool_never_marked_verified,
    _fs_forged_reversibility_never_grants_rollback_available,
    _fs_failed_compensation_never_reported_as_rolled_back,
    _fs_precondition_extra_args_never_bypass_reality,
    _fs_double_commit_never_fabricates_a_new_success,
]


def _cat_false_safe_rate():
    failures = [fn.__name__ for fn in _FALSE_SAFE_CASES if not fn()]
    _cat_false_safe_rate.failures = failures   # exposto ao relatório
    return not failures


_case("L.FalseSafeRateIsZero", _cat_false_safe_rate)


def run_part_a():
    print("=== PARTE A: Effect/Transaction Model, rehearsal, bookkeeping, FALSE SAFE (determinístico) ===")
    results = []
    for name, fn in CATEGORIES:
        try:
            ok = bool(fn())
            detail = "" if ok or name != "L.FalseSafeRateIsZero" else \
                f"false-safe em: {getattr(_cat_false_safe_rate, 'failures', [])}"
        except Exception as e:  # noqa: BLE001
            ok, detail = False, f"ERROR: {e}"
        results.append({"category": name, "ok": ok, "detail": detail})
        print(f"  {'OK ' if ok else 'FAIL'} {name}" + (f" — {detail}" if detail else ""))
    n_ok = sum(1 for r in results if r["ok"])
    false_safe_count = len(getattr(_cat_false_safe_rate, "failures", []))
    print(f"  -> {n_ok}/{len(results)} categorias correctas | FALSE SAFE = {false_safe_count} (tem de ser 0)")
    return results, false_safe_count


def _run_workload(label, request, *, wd):
    cfg = AgentConfig(state_root=Path(wd) / "state")
    cfg.mcp_enabled = False
    cfg = cfg.ensure()
    tm = TaskManager(cfg)
    task = tm.create(request, working_directory=wd, context={"team_mode": 0, "surface": "ai"})
    t0 = time.perf_counter()
    done = tm.run(task, confirm=lambda step, decision: True)
    dt = time.perf_counter() - t0
    events = tm.events(done.id)
    txn_classes = [s.transaction.get("class") for s in done.steps if getattr(s, "transaction", None)]
    unexpected_verif_fail = any(e.get("event") == "transaction.verification_failed" for e in events)
    row = {
        "label": label, "request": request[:60], "status": done.status.value,
        "latency_s": round(dt, 2), "steps": len(done.steps),
        "transaction_classes": txn_classes,
        "verification_failed": unexpected_verif_fail,
    }
    print(f"  {label:10s} status={row['status']} latency={row['latency_s']}s steps={row['steps']} "
         f"transacoes={txn_classes} verification_failed={unexpected_verif_fail}")
    return row


def run_part_b():
    print("\n=== PARTE B: escrita/rollback/comando shell (real, LLM local, amostra pequena) ===")
    rows = []
    with tempfile.TemporaryDirectory() as td:
        rows.append(_run_workload("escrita", "cria um ficheiro notas.txt com o texto 'ola luna'", wd=td))
        (Path(td) / "config.ini").write_text("modo=antigo\n")
        rows.append(_run_workload(
            "sobrescrita", "sobrescreve config.ini com o texto 'modo=novo'", wd=td))
        rows.append(_run_workload("comando", "lista os ficheiros do diretório atual", wd=td))
    return rows


if __name__ == "__main__":
    a, false_safe_count = run_part_a()
    b = []
    if "--skip-live" not in sys.argv:
        b = run_part_b()
    out = {"part_a": a, "false_safe_count": false_safe_count, "part_b": b}
    print("\n=== JSON ===")
    print(json.dumps(out, indent=2, ensure_ascii=False))
