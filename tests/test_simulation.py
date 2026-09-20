"""Testes da missão M18 — LUNA Simulation, Rehearsal & Transactional
Execution. Determinísticos, sem LLM: agent/simulation.py é lógica pura
sobre ToolSpec/args/filesystem real (via tempdir) — mesmo padrão de
tests/test_execution_controller.py (M17)."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agent.contracts import Autonomy, Decision, RiskLevel, Step
from agent.policy import PolicyEngine
from agent.tools import ToolContext, ToolError, build_registry
from agent import simulation as sim


def _ctx(td) -> ToolContext:
    return ToolContext(Path(td), 30)


class TestEffectClass(unittest.TestCase):
    def setUp(self):
        self.reg = build_registry()

    def test_read_only_tool_is_no_side_effect(self):
        self.assertEqual(sim.effect_class(self.reg["read_file"], {}), sim.EffectClass.NO_SIDE_EFFECT)

    def test_write_file_is_write(self):
        self.assertEqual(sim.effect_class(self.reg["write_file"], {}), sim.EffectClass.WRITE)

    def test_delete_is_destructive(self):
        self.assertEqual(sim.effect_class(self.reg["delete"], {}), sim.EffectClass.DESTRUCTIVE)

    def test_run_follows_dynamic_command_classification(self):
        self.assertEqual(sim.effect_class(self.reg["run"], {"command": "sudo reboot"}),
                         sim.EffectClass.PRIVILEGED)
        self.assertEqual(sim.effect_class(self.reg["run"], {"command": "curl http://x"}),
                         sim.EffectClass.EXTERNAL_MUTATION)
        self.assertEqual(sim.effect_class(self.reg["run"], {"command": "ls -la"}),
                         sim.EffectClass.NO_SIDE_EFFECT)   # read_only=True vence sempre


class TestClassifyTransaction(unittest.TestCase):
    def setUp(self):
        self.reg = build_registry()
        self.td = tempfile.TemporaryDirectory()
        self.ctx = _ctx(self.td.name)

    def tearDown(self):
        self.td.cleanup()

    def test_read_only_is_atomic(self):
        self.assertEqual(sim.classify_transaction(self.reg["read_file"], {"path": "x"}, self.ctx),
                         sim.TransactionClass.ATOMIC)

    def test_write_new_file_is_reversible(self):
        self.assertEqual(
            sim.classify_transaction(self.reg["write_file"], {"path": "novo.txt", "content": "x"}, self.ctx),
            sim.TransactionClass.REVERSIBLE)

    def test_write_over_existing_file_is_compensatable(self):
        (Path(self.td.name) / "a.txt").write_text("original")
        self.assertEqual(
            sim.classify_transaction(self.reg["write_file"], {"path": "a.txt", "content": "novo"}, self.ctx),
            sim.TransactionClass.COMPENSATABLE)

    def test_delete_small_file_is_compensatable(self):
        (Path(self.td.name) / "small.txt").write_text("conteudo pequeno")
        self.assertEqual(sim.classify_transaction(self.reg["delete"], {"path": "small.txt"}, self.ctx),
                         sim.TransactionClass.COMPENSATABLE)

    def test_delete_directory_is_non_transactional(self):
        d = Path(self.td.name) / "dir"; d.mkdir()
        (d / "f.txt").write_text("x")
        self.assertEqual(sim.classify_transaction(self.reg["delete"], {"path": "dir"}, self.ctx),
                         sim.TransactionClass.NON_TRANSACTIONAL)

    def test_delete_large_file_is_non_transactional(self):
        big = "x" * (sim.COMPENSATION_MAX_CHARS + 1)
        (Path(self.td.name) / "big.txt").write_text(big)
        self.assertEqual(sim.classify_transaction(self.reg["delete"], {"path": "big.txt"}, self.ctx),
                         sim.TransactionClass.NON_TRANSACTIONAL)

    def test_delete_secret_looking_file_is_non_transactional(self):
        (Path(self.td.name) / "s.txt").write_text("aws_secret_access_key=AKIAABCDEFGHIJKLMNOP")
        self.assertEqual(sim.classify_transaction(self.reg["delete"], {"path": "s.txt"}, self.ctx),
                         sim.TransactionClass.NON_TRANSACTIONAL)

    def test_run_is_always_unknown(self):
        # "NO FALSE TRANSACTIONALITY": nunca adivinhado por padrão de comando,
        # nem para comandos que "parecem" reversíveis (git commit, etc.)
        self.assertEqual(sim.classify_transaction(self.reg["run"], {"command": "git commit -am x"}, self.ctx),
                         sim.TransactionClass.UNKNOWN)

    def test_path_outside_project_is_unknown_never_reversible(self):
        self.assertEqual(
            sim.classify_transaction(self.reg["write_file"], {"path": "/etc/passwd", "content": "x"}, self.ctx),
            sim.TransactionClass.UNKNOWN)


class TestDecideRehearsal(unittest.TestCase):
    def test_no_side_effect_never_rehearses(self):
        self.assertEqual(
            sim.decide_rehearsal(sim.EffectClass.NO_SIDE_EFFECT, sim.TransactionClass.ATOMIC,
                                 has_preview=False), sim.REHEARSAL_NONE)

    def test_effect_without_preview_is_unsupported(self):
        self.assertEqual(
            sim.decide_rehearsal(sim.EffectClass.EXTERNAL_MUTATION, sim.TransactionClass.UNKNOWN,
                                 has_preview=False), sim.REHEARSAL_UNSUPPORTED)

    def test_effect_with_preview_simulates(self):
        self.assertEqual(
            sim.decide_rehearsal(sim.EffectClass.WRITE, sim.TransactionClass.REVERSIBLE,
                                 has_preview=True), sim.REHEARSAL_SIMULATE)

    def test_destructive_with_preview_simulates_regardless_of_prior_failures(self):
        self.assertEqual(
            sim.decide_rehearsal(sim.EffectClass.DESTRUCTIVE, sim.TransactionClass.NON_TRANSACTIONAL,
                                 consecutive_failures=2, has_preview=True), sim.REHEARSAL_SIMULATE)


class TestSimulateStep(unittest.TestCase):
    def setUp(self):
        self.reg = build_registry()
        self.td = tempfile.TemporaryDirectory()
        self.ctx = _ctx(self.td.name)

    def tearDown(self):
        self.td.cleanup()

    def test_write_new_file_ok(self):
        r = sim.simulate_step(self.reg["write_file"], {"path": "a.txt", "content": "ola"}, self.ctx)
        self.assertTrue(r.ok)
        self.assertFalse(r.unsupported)
        self.assertIn("cria novo ficheiro", r.predicted_effects[0])
        self.assertEqual(r.confidence, "HIGH")

    def test_write_secret_content_blocked_before_touching_disk(self):
        r = sim.simulate_step(self.reg["write_file"],
                              {"path": "a.txt", "content": "aws_secret_access_key=AKIAABCDEFGHIJKLMNOP"}, self.ctx)
        self.assertFalse(r.ok)
        self.assertFalse((Path(self.td.name) / "a.txt").exists())

    def test_delete_missing_target_blocked(self):
        r = sim.simulate_step(self.reg["delete"], {"path": "nope.txt"}, self.ctx)
        self.assertFalse(r.ok)
        self.assertFalse(any(p["ok"] for p in r.preconditions if p["name"] == "recurso existe"))

    def test_run_never_unsupported_always_low_confidence(self):
        r = sim.simulate_step(self.reg["run"], {"command": "rm -rf /"}, self.ctx)
        self.assertTrue(r.ok)   # classificação em si não falha — só não executa
        self.assertFalse(r.unsupported)
        self.assertEqual(r.confidence, "LOW")
        self.assertEqual(r.risk, "DESTRUCTIVE")

    def test_tool_without_preview_is_unsupported_never_blocks(self):
        r = sim.simulate_step(self.reg["sql_validate"], {"query": "select 1"}, self.ctx)
        # sql_validate É read_only mas simulate_step() não sabe disso sozinho
        # se chamado directamente (decide_rehearsal é que filtraria isto);
        # sem preview -> unsupported, nunca bloqueia.
        self.assertTrue(r.ok)
        self.assertTrue(r.unsupported)

    def test_path_with_secret_like_token_is_redacted_in_result(self):
        token = "ghp_ABCDEFghijkl0123456789ABCDEFghij"
        r = sim.simulate_step(self.reg["write_file"], {"path": f"{token}.txt", "content": "x"}, self.ctx)
        dumped = str(r.to_dict())
        self.assertNotIn(token, dumped)

    def test_preview_exception_never_crashes_becomes_failed_simulation(self):
        spec = self.reg["write_file"]
        broken = mock.Mock(side_effect=RuntimeError("boom"))
        with mock.patch.object(spec, "preview", broken):
            r = sim.simulate_step(spec, {"path": "a.txt", "content": "x"}, self.ctx)
        self.assertFalse(r.ok)


class TestPrepareAndCommit(unittest.TestCase):
    def setUp(self):
        self.reg = build_registry()
        self.td = tempfile.TemporaryDirectory()
        self.ctx = _ctx(self.td.name)

    def tearDown(self):
        self.td.cleanup()

    def test_new_file_prepare_has_no_previous_content(self):
        spec = self.reg["write_file"]
        args = {"path": "a.txt", "content": "x"}
        txn_cls = sim.classify_transaction(spec, args, self.ctx)
        result = sim.simulate_step(spec, args, self.ctx)
        step = Step(n=1, description="", tool="write_file", args=args)
        txn = sim.prepare_transaction(step, result, txn_cls, spec=spec, args=args, ctx=self.ctx)
        self.assertEqual(txn["class"], "REVERSIBLE")
        self.assertEqual(txn["previous_content"], "")
        self.assertTrue(txn["rollback_available"])

    def test_overwrite_prepare_captures_bounded_previous_content(self):
        (Path(self.td.name) / "a.txt").write_text("conteudo antigo")
        spec = self.reg["write_file"]
        args = {"path": "a.txt", "content": "novo"}
        txn_cls = sim.classify_transaction(spec, args, self.ctx)
        result = sim.simulate_step(spec, args, self.ctx)
        step = Step(n=1, description="", tool="write_file", args=args)
        txn = sim.prepare_transaction(step, result, txn_cls, spec=spec, args=args, ctx=self.ctx)
        self.assertEqual(txn["class"], "COMPENSATABLE")
        self.assertEqual(txn["previous_content"], "conteudo antigo")
        self.assertTrue(txn["compensation_available"])
        self.assertTrue(txn["previous_content_hash"])

    def test_mark_committed_verifies_real_postcondition(self):
        spec = self.reg["write_file"]
        args = {"path": "a.txt", "content": "x"}
        txn_cls = sim.classify_transaction(spec, args, self.ctx)
        result = sim.simulate_step(spec, args, self.ctx)
        step = Step(n=1, description="", tool="write_file", args=args)
        step.transaction = sim.prepare_transaction(step, result, txn_cls, spec=spec, args=args, ctx=self.ctx)
        ok, out, err = spec.run(args, self.ctx)
        sim.mark_committed(step, spec, args, self.ctx, executed_ok=ok)
        self.assertTrue(step.transaction["committed"])
        self.assertTrue(step.transaction["verification"]["ok"])

    def test_mark_committed_catches_ok_true_but_postcondition_false(self):
        """A própria tool disse ok=True mas a verificação REAL discorda —
        nunca confiar cegamente no retorno da tool (brief M18: VERIFICATION_FAILED)."""
        spec = self.reg["write_file"]
        args = {"path": "a.txt", "content": "x"}
        step = Step(n=1, description="", tool="write_file", args=args)
        step.transaction = {"class": "REVERSIBLE", "prepared": True}
        sim.mark_committed(step, spec, args, self.ctx, executed_ok=True)
        # ficheiro nunca foi escrito de facto (só chamámos mark_committed, não spec.run)
        self.assertFalse(step.transaction["verification"]["ok"])

    def test_no_transaction_means_no_transaction_dict(self):
        # read_only / run (UNKNOWN) nunca ganham step.transaction preenchido
        spec = self.reg["run"]
        args = {"command": "ls"}
        txn_cls = sim.classify_transaction(spec, args, self.ctx)
        self.assertEqual(txn_cls, sim.TransactionClass.UNKNOWN)


class TestRollback(unittest.TestCase):
    def setUp(self):
        self.reg = build_registry()
        self.policy = PolicyEngine()
        self.td = tempfile.TemporaryDirectory()
        self.ctx = _ctx(self.td.name)

    def tearDown(self):
        self.td.cleanup()

    def _prepared_step(self, path, old_content, new_content):
        if old_content is not None:
            (Path(self.td.name) / path).write_text(old_content)
        spec = self.reg["write_file"]
        args = {"path": path, "content": new_content}
        txn_cls = sim.classify_transaction(spec, args, self.ctx)
        result = sim.simulate_step(spec, args, self.ctx)
        step = Step(n=1, description="", tool="write_file", args=args)
        step.transaction = sim.prepare_transaction(step, result, txn_cls, spec=spec, args=args, ctx=self.ctx)
        ok, out, err = spec.run(args, self.ctx)
        sim.mark_committed(step, spec, args, self.ctx, executed_ok=ok)
        return step

    def test_rollback_restores_overwritten_content(self):
        step = self._prepared_step("a.txt", "original", "novo")
        r = sim.rollback_transaction(step, registry=self.reg, tctx=self.ctx, policy=self.policy,
                                     autonomy=Autonomy.STANDARD, wd=Path(self.td.name), task=None,
                                     confirm=lambda s, d: True)
        self.assertTrue(r["rolled_back"])
        self.assertEqual((Path(self.td.name) / "a.txt").read_text(), "original")

    def test_rollback_deletes_newly_created_file(self):
        step = self._prepared_step("novo.txt", None, "conteudo")
        self.assertTrue((Path(self.td.name) / "novo.txt").exists())
        r = sim.rollback_transaction(step, registry=self.reg, tctx=self.ctx, policy=self.policy,
                                     autonomy=Autonomy.STANDARD, wd=Path(self.td.name), task=None,
                                     confirm=lambda s, d: True)
        self.assertTrue(r["rolled_back"])
        self.assertFalse((Path(self.td.name) / "novo.txt").exists())

    def test_rollback_refuses_non_transactional(self):
        step = Step(n=1, description="", tool="run", args={"command": "ls"})
        step.transaction = {"class": "UNKNOWN", "committed": True}
        r = sim.rollback_transaction(step, registry=self.reg, tctx=self.ctx, policy=self.policy,
                                     autonomy=Autonomy.STANDARD, wd=Path(self.td.name), task=None,
                                     confirm=lambda s, d: True)
        self.assertFalse(r["rolled_back"])
        self.assertIn("não suporta rollback", r["reason"])

    def test_rollback_refuses_when_never_committed(self):
        step = Step(n=1, description="", tool="write_file", args={"path": "a.txt", "content": "x"})
        step.transaction = {"class": "REVERSIBLE", "committed": None}
        r = sim.rollback_transaction(step, registry=self.reg, tctx=self.ctx, policy=self.policy,
                                     autonomy=Autonomy.STANDARD, wd=Path(self.td.name), task=None,
                                     confirm=lambda s, d: True)
        self.assertFalse(r["rolled_back"])
        self.assertIn("nunca foi committed", r["reason"])

    def test_rollback_never_fabricates_success_on_declined_confirmation(self):
        step = self._prepared_step("a.txt", "original", "novo")
        # autonomia CAUTIOUS: qualquer efeito (incluindo SAFE_WRITE dentro do
        # workspace) exige CONFIRM — força o ramo de confirmação do rollback
        # sem depender de um wd inconsistente com o ctx real.
        r = sim.rollback_transaction(step, registry=self.reg, tctx=self.ctx, policy=self.policy,
                                     autonomy=Autonomy.CAUTIOUS, wd=Path(self.td.name), task=None,
                                     confirm=lambda s, d: False)
        self.assertFalse(r["rolled_back"])
        self.assertEqual((Path(self.td.name) / "a.txt").read_text(), "novo")   # nunca revertido sem confirmação


class TestFailureClassification(unittest.TestCase):
    def test_precondition_failed_when_a_named_check_is_false(self):
        r = sim.SimulationResult(operation="delete", ok=False,
                                 preconditions=[{"name": "recurso existe", "ok": False, "detail": ""}])
        self.assertEqual(sim.classify_execution_failure(r), "PRECONDITION_FAILED")

    def test_simulation_failed_when_no_precondition_named_the_cause(self):
        r = sim.SimulationResult(operation="write_file", ok=False, preconditions=[])
        self.assertEqual(sim.classify_execution_failure(r), "SIMULATION_FAILED")

    def test_unknown_effect_when_no_simulation_ran(self):
        self.assertEqual(sim.classify_execution_failure(None), "EXECUTION_FAILED_UNKNOWN_EFFECT")


if __name__ == "__main__":
    unittest.main()
