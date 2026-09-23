"""Testes unitários da missão M19 — FAILURE INTELLIGENCE, SELF-REPAIR &
OUTCOME-DRIVEN RECOVERY. Determinístico, sem LLM/runtime real (mesmo padrão
de tests/test_epistemic.py e tests/test_simulation.py): cada função de
agent/failure_intelligence.py é exercida directamente sobre Task/Step
manufacturados."""
import tempfile
import unittest
from pathlib import Path

from agent.config import AgentConfig
from agent.contracts import Decision, RiskLevel, Step, StepStatus, Task
from agent.tools import ToolContext, ToolSpec
from agent import failure_intelligence as fi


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


class TestClassifyFailure(unittest.TestCase):
    """Sinais estruturais primeiro, texto livre só como último recurso."""

    def test_deny_is_authorization(self):
        t = _task()
        s = _step(decision=Decision.DENY)
        self.assertEqual(fi.classify_failure(t, s, spec=_spec()), "AUTHORIZATION")

    def test_skipped_unconfirmed_is_confirmation(self):
        t = _task()
        s = _step(status=StepStatus.SKIPPED, error="não confirmado pelo utilizador")
        self.assertEqual(fi.classify_failure(t, s, spec=_spec()), "CONFIRMATION")

    def test_no_spec_is_tool(self):
        t = _task()
        s = _step(tool="mcp_unknown")
        self.assertEqual(fi.classify_failure(t, s, spec=None), "TOOL")

    def test_simulation_precondition_failed(self):
        t = _task()
        s = _step(simulation={"ok": False}, error="[PRECONDITION_FAILED] ficheiro não existe")
        self.assertEqual(fi.classify_failure(t, s, spec=_spec()), "PRECONDITION")

    def test_simulation_blocked_without_precondition_marker_is_evidence(self):
        t = _task()
        s = _step(simulation={"ok": False}, error="efeito previsto diverge")
        self.assertEqual(fi.classify_failure(t, s, spec=_spec()), "EVIDENCE")

    def test_transaction_verification_failed_is_transaction(self):
        t = _task()
        s = _step(transaction={"committed": True, "verification": {"ok": False}})
        self.assertEqual(fi.classify_failure(t, s, spec=_spec()), "TRANSACTION")

    def test_non_idempotent_repeated_call_is_idempotency(self):
        t = _task()
        s1 = _step(n=1, tool="delete_file", args={"path": "a.txt"}, ok=False)
        s2 = _step(n=2, tool="delete_file", args={"path": "a.txt"}, ok=False)
        t.steps = [s1, s2]
        spec = _spec(name="delete_file", idempotent=False)
        self.assertEqual(fi.classify_failure(t, s2, spec=spec), "IDEMPOTENCY")

    def test_idempotent_repeated_call_is_not_idempotency(self):
        t = _task()
        s1 = _step(n=1, tool="write_file", args={"path": "a.txt"}, ok=False)
        s2 = _step(n=2, tool="write_file", args={"path": "a.txt"}, ok=False)
        t.steps = [s1, s2]
        spec = _spec(name="write_file", idempotent=True)
        self.assertNotEqual(fi.classify_failure(t, s2, spec=spec), "IDEMPOTENCY")

    def test_infra_pattern_in_error(self):
        t = _task()
        s = _step(error="connection refused ao endpoint")
        self.assertEqual(fi.classify_failure(t, s, spec=_spec()), "INFRASTRUCTURE")

    # -- missão M21: RESOURCE (evidence-backed, nunca de texto vago) --------
    def test_resource_pattern_ollama_out_of_memory(self):
        t = _task()
        s = _step(error="model requires more system memory (32.0 GiB) than is available (12.1 GiB)")
        self.assertEqual(fi.classify_failure(t, s, spec=_spec()), "RESOURCE")

    def test_resource_pattern_out_of_memory(self):
        t = _task()
        s = _step(error="Killed: out of memory")
        self.assertEqual(fi.classify_failure(t, s, spec=_spec()), "RESOURCE")

    def test_resource_pattern_no_space_left_on_device(self):
        t = _task()
        s = _step(error="write failed: no space left on device")
        self.assertEqual(fi.classify_failure(t, s, spec=_spec()), "RESOURCE")

    def test_resource_pattern_checked_before_infrastructure(self):
        """RESOURCE é mais específico e verificado ANTES de INFRASTRUCTURE —
        nunca deve haver colisão real (nenhum padrão RESOURCE contém
        'timeout'/'connection refused'/etc.), mas o teste fixa a ordem."""
        t = _task()
        s = _step(error="cannot allocate memory: connection refused depois")
        self.assertEqual(fi.classify_failure(t, s, spec=_spec()), "RESOURCE")

    def test_generic_timeout_stays_infrastructure_never_resource(self):
        """Nunca classifica 'timeout' genérico como RESOURCE só por texto
        vago (brief M21: 'do not classify all failures as resource failures
        based on vague wording')."""
        t = _task()
        s = _step(error="request timeout after 30s")
        self.assertEqual(fi.classify_failure(t, s, spec=_spec()), "INFRASTRUCTURE")

    def test_argument_pattern_in_error(self):
        t = _task()
        s = _step(error="argumento inválido: campo obrigatório em falta")
        self.assertEqual(fi.classify_failure(t, s, spec=_spec()), "ARGUMENT")

    def test_empty_stderr_is_unknown_not_model(self):
        """Regressão: stderr vazio NÃO é sinal de MODEL — muitas tools
        legítimas (run, p.ex.) escrevem tudo em stdout num falhanço real e
        determinístico (ex.: pytest reportando um teste falhado de facto).
        Tratar isto como MODEL causava RETRY cego de falhas deterministas
        (ver tests/test_selfreview_doctor.py e tests/test_quality_gates.py,
        que regrediram até esta correcção)."""
        t = _task()
        s = _step(tool="run", args={"command": "pytest test_x.py -q"}, ok=False, error="")
        self.assertEqual(fi.classify_failure(t, s, spec=_spec()), "UNKNOWN")

    def test_false_command_empty_stderr_is_unknown(self):
        t = _task()
        s = _step(tool="run", args={"command": "false"}, ok=False, error="")
        self.assertEqual(fi.classify_failure(t, s, spec=_spec()), "UNKNOWN")

    def test_ok_step_never_misclassified(self):
        # ok=True não é uma falha; chamador (after_step_failure) já filtra
        # isto, mas classify_failure não deve assumir ok=False.
        t = _task()
        s = _step(ok=True)
        self.assertIn(fi.classify_failure(t, s, spec=_spec()), fi.FAILURE_CLASS)


class TestClassifyTaskFailureClass(unittest.TestCase):
    def test_wraps_classify_outcome_without_duplicating_taxonomy(self):
        t = _task()
        t.validation = {"verdict": "FAIL", "checks": []}
        cls = fi.classify_task_failure_class(t)
        self.assertIn(cls, (None, "VALIDATION", "PROCEDURAL", "PLAN", "EVIDENCE"))


class TestCauseKey(unittest.TestCase):
    def test_deterministic_and_bounded(self):
        t = _task()
        s = _step(tool="run", args={"command": "x" * 500})
        k1 = fi.cause_key(s, "TOOL")
        k2 = fi.cause_key(s, "TOOL")
        self.assertEqual(k1, k2)
        self.assertLessEqual(len(k1), 160)

    def test_different_cause_different_key(self):
        s = _step(tool="run")
        self.assertNotEqual(fi.cause_key(s, "TOOL"), fi.cause_key(s, "ARGUMENT"))


class TestState(unittest.TestCase):
    def test_default_shape(self):
        t = _task()
        st = fi.state(t)
        self.assertEqual(st["diagnoses"], {})
        self.assertEqual(st["repairs"], [])
        self.assertEqual(st["attempts_by_cause"], {})
        self.assertIsNone(st.get("pending_repair_action"))

    def test_same_dict_across_calls(self):
        t = _task()
        self.assertIs(fi.state(t), fi.state(t))


class TestGatherEvidence(unittest.TestCase):
    def setUp(self):
        self.td = Path(tempfile.mkdtemp())
        self.tctx = ToolContext(working_directory=self.td)

    def test_precondition_gathers_path_exists(self):
        t = _task()
        s = _step(args={"path": "missing.txt"})
        ids = fi.gather_evidence(t, s, "PRECONDITION", spec=_spec(), tctx=self.tctx)
        self.assertEqual(len(ids), 1)

    def test_dedup_does_not_regather_same_kind(self):
        t = _task()
        s = _step(args={"path": "missing.txt"})
        fi.gather_evidence(t, s, "PRECONDITION", spec=_spec(), tctx=self.tctx)
        ids2 = fi.gather_evidence(t, s, "PRECONDITION", spec=_spec(), tctx=self.tctx)
        self.assertEqual(ids2, [])

    def test_tool_class_gathers_tool_result(self):
        t = _task()
        s = _step(tool="run", args={"command": "x"})
        ids = fi.gather_evidence(t, s, "TOOL", spec=_spec(), tctx=self.tctx)
        self.assertEqual(len(ids), 1)

    def test_unknown_class_gathers_nothing(self):
        t = _task()
        s = _step()
        ids = fi.gather_evidence(t, s, "UNKNOWN", spec=_spec(), tctx=self.tctx)
        self.assertEqual(ids, [])

    def test_never_a_side_effect(self):
        """Bounded, read-only — só chama tctx.resolve()/Path.exists(),
        nunca uma tool com side effect."""
        t = _task()
        s = _step(args={"path": "novo_dir/novo.txt"})
        fi.gather_evidence(t, s, "STALE_STATE", spec=_spec(), tctx=self.tctx)
        self.assertFalse((self.td / "novo_dir").exists())


class TestDiagnose(unittest.TestCase):
    def setUp(self):
        self.td = Path(tempfile.mkdtemp())
        self.tctx = ToolContext(working_directory=self.td)

    def test_creates_claim_with_status(self):
        t = _task()
        s = _step(args={"path": "missing.txt"})
        result = fi.diagnose(t, s, "PRECONDITION", spec=_spec(), tctx=self.tctx)
        self.assertIn("status", result)
        self.assertIn(result["status"], ("FACT", "EVIDENCE_SUPPORTED", "INFERENCE",
                                         "ASSUMPTION", "UNCERTAIN", "UNKNOWN", "CONFLICTING"))

    def test_reuses_existing_claim_same_subject_and_value(self):
        t = _task()
        s = _step(n=3, args={"path": "missing.txt"})
        fi.diagnose(t, s, "PRECONDITION", spec=_spec(), tctx=self.tctx)
        n_claims_1 = len(t.context["epistemic"]["claims"])
        fi.diagnose(t, s, "PRECONDITION", spec=_spec(), tctx=self.tctx)
        n_claims_2 = len(t.context["epistemic"]["claims"])
        self.assertEqual(n_claims_1, n_claims_2)


class TestCauseStrength(unittest.TestCase):
    def test_maps_epistemic_status_never_a_second_vocabulary(self):
        self.assertEqual(fi.cause_strength({"status": "FACT"}), "CONFIRMED")
        self.assertEqual(fi.cause_strength({"status": "EVIDENCE_SUPPORTED"}), "SUPPORTED")
        self.assertEqual(fi.cause_strength({"status": "INFERENCE"}), "PLAUSIBLE")
        self.assertEqual(fi.cause_strength({"status": "ASSUMPTION"}), "PLAUSIBLE")
        self.assertEqual(fi.cause_strength({"status": "UNCERTAIN"}), "PLAUSIBLE")
        self.assertEqual(fi.cause_strength({"status": "UNKNOWN"}), "UNRESOLVED")
        self.assertEqual(fi.cause_strength({"status": "CONFLICTING"}), "UNRESOLVED")


class TestSelectRepair(unittest.TestCase):
    def setUp(self):
        self.cfg = AgentConfig()
        self.td = tempfile.TemporaryDirectory()
        self.tctx = ToolContext(working_directory=Path(self.td.name))

    def tearDown(self):
        self.td.cleanup()

    def test_authorization_and_confirmation_always_stop(self):
        t = _task()
        s = _step()
        for cls in ("AUTHORIZATION", "CONFIRMATION"):
            d = fi.select_repair(t, s, cls, {"status": "FACT"}, config=self.cfg, spec=_spec())
            self.assertEqual(d["strategy"], "STOP")

    def test_budget_exhausted_escalates_regardless_of_class(self):
        t = _task()
        s = _step(tool="run")
        ck = fi.cause_key(s, "INFRASTRUCTURE")
        fi.state(t)["attempts_by_cause"][ck] = self.cfg.max_repair_attempts_per_cause
        d = fi.select_repair(t, s, "INFRASTRUCTURE", {"status": "UNKNOWN"}, config=self.cfg, spec=_spec())
        self.assertEqual(d["strategy"], "ESCALATE")

    def test_idempotency_always_escalates_never_retries(self):
        t = _task()
        s = _step(tool="delete_file")
        d = fi.select_repair(t, s, "IDEMPOTENCY", {"status": "UNKNOWN"}, config=self.cfg,
                             spec=_spec(name="delete_file", idempotent=False))
        self.assertEqual(d["strategy"], "ESCALATE")

    def test_infra_retries_when_tool_is_readonly_or_idempotent(self):
        t = _task()
        s = _step()
        d = fi.select_repair(t, s, "INFRASTRUCTURE", {"status": "UNKNOWN"}, config=self.cfg,
                             spec=_spec(read_only=True))
        self.assertEqual(d["strategy"], "RETRY")

    def test_infra_refreshes_state_when_tool_not_safe_to_blind_retry(self):
        t = _task()
        s = _step()
        d = fi.select_repair(t, s, "INFRASTRUCTURE", {"status": "UNKNOWN"}, config=self.cfg,
                             spec=_spec(read_only=False, idempotent=None))
        self.assertEqual(d["strategy"], "REFRESH_STATE")

    def test_resource_always_refreshes_state_even_for_readonly_tool(self):
        """RESOURCE nunca RETRY cego (brief M21: 'never blindly retry on the
        same saturated placement') — ao contrário de INFRASTRUCTURE, nem
        sequer para uma tool read-only/idempotente."""
        t = _task()
        s = _step()
        d = fi.select_repair(t, s, "RESOURCE", {"status": "UNKNOWN"}, config=self.cfg,
                             spec=_spec(read_only=True))
        self.assertEqual(d["strategy"], "REFRESH_STATE")

    def test_precondition_confirmed_corrects_arguments(self):
        t = _task()
        s = _step()
        d = fi.select_repair(t, s, "PRECONDITION", {"status": "FACT"}, config=self.cfg, spec=_spec())
        self.assertEqual(d["strategy"], "CORRECT_ARGUMENTS")

    def test_precondition_unresolved_revalidates_first(self):
        t = _task()
        s = _step()
        d = fi.select_repair(t, s, "PRECONDITION", {"status": "UNKNOWN"}, config=self.cfg, spec=_spec())
        self.assertEqual(d["strategy"], "REVALIDATE")

    def test_argument_corrects(self):
        t = _task()
        d = fi.select_repair(t, _step(), "ARGUMENT", {"status": "UNKNOWN"}, config=self.cfg, spec=_spec())
        self.assertEqual(d["strategy"], "CORRECT_ARGUMENTS")

    def test_stale_state_refreshes(self):
        t = _task()
        d = fi.select_repair(t, _step(), "STALE_STATE", {"status": "UNKNOWN"}, config=self.cfg, spec=_spec())
        self.assertEqual(d["strategy"], "REFRESH_STATE")

    def test_external_state_repeats_simulation(self):
        t = _task()
        d = fi.select_repair(t, _step(), "EXTERNAL_STATE", {"status": "UNKNOWN"}, config=self.cfg, spec=_spec())
        self.assertEqual(d["strategy"], "REPEAT_SIMULATION")

    def test_transaction_with_compensation_applies_it(self):
        t = _task()
        s = _step(transaction={"compensation_available": True})
        d = fi.select_repair(t, s, "TRANSACTION", {"status": "UNKNOWN"}, config=self.cfg, spec=_spec())
        self.assertEqual(d["strategy"], "APPLY_COMPENSATION")

    def test_transaction_without_compensation_escalates_never_guesses(self):
        t = _task()
        s = _step(transaction={})
        d = fi.select_repair(t, s, "TRANSACTION", {"status": "UNKNOWN"}, config=self.cfg, spec=_spec())
        self.assertEqual(d["strategy"], "ESCALATE")

    def test_tool_class_suggests_alternative(self):
        t = _task()
        d = fi.select_repair(t, _step(), "TOOL", {"status": "UNKNOWN"}, config=self.cfg, spec=_spec())
        self.assertEqual(d["strategy"], "ALTERNATIVE_TOOL")

    def test_task_level_classes_modify_plan(self):
        t = _task()
        for cls in ("VALIDATION", "PROCEDURAL", "PLAN"):
            d = fi.select_repair(t, _step(), cls, {"status": "UNKNOWN"}, config=self.cfg, spec=_spec())
            self.assertEqual(d["strategy"], "MODIFY_PLAN")

    def test_evidence_researches_first_then_team_review(self):
        # M36.3b: a escada RESEARCH -> TEAM_REVIEW mantém-se, mas o primeiro
        # degrau exige agora investigação a sério (aqui, um caminho por
        # observar; stdout deixou de ser sonda na auditoria de M36.3b).
        t = _task()
        s = _step(tool="read_file", args={"path": "alvo.txt"})
        d1 = fi.select_repair(t, s, "EVIDENCE", {"status": "UNKNOWN"}, config=self.cfg,
                              spec=_spec("read_file", read_only=True), tctx=self.tctx)
        self.assertEqual(d1["strategy"], "RESEARCH")
        fi.state(t)["attempts_by_cause"][fi.cause_key(s, "EVIDENCE")] = 1
        d2 = fi.select_repair(t, s, "EVIDENCE", {"status": "UNKNOWN"}, config=self.cfg,
                              spec=_spec("read_file", read_only=True), tctx=self.tctx)
        self.assertEqual(d2["strategy"], "TEAM_REVIEW")

    def test_evidence_sem_investigacao_vai_direto_a_team_review(self):
        t = _task()
        d = fi.select_repair(t, _step(), "EVIDENCE", {"status": "UNKNOWN"}, config=self.cfg, spec=_spec())
        self.assertEqual(d["strategy"], "TEAM_REVIEW")

    def test_unknown_sem_investigacao_escala_a_primeira_ocorrencia(self):
        # CONTRATO NOVO (M36.3b). Este teste esperava RESEARCH aqui, e RESEARCH
        # era um no-op: `_step()` não tem `path` nem `output`, logo não existe
        # sonda determinística que produza informação nova sobre este passo.
        # A escolha antiga gastava uma tentativa do orçamento para não observar
        # nada e a MESMA falha escalava à segunda ocorrência à mesma.
        t = _task()
        d = fi.select_repair(t, _step(), "UNKNOWN", {"status": "UNKNOWN"}, config=self.cfg, spec=_spec())
        self.assertEqual(d["strategy"], "ESCALATE")
        self.assertIn("investigação determinística", d["reason"])

    def test_unknown_com_investigacao_disponivel_investiga(self):
        # e o outro lado do contrato: havendo MUNDO por observar (um caminho
        # que classify_failure() nunca consulta), RESEARCH volta a ser
        # legítimo. stdout não conta: ver test_m36_3b_recovery_intelligence.
        t = _task()
        s = _step(tool="read_file", args={"path": "alvo.txt"})
        d = fi.select_repair(t, s, "UNKNOWN", {"status": "UNKNOWN"}, config=self.cfg,
                             spec=_spec("read_file", read_only=True), tctx=self.tctx)
        self.assertEqual(d["strategy"], "RESEARCH")
        self.assertIn("path_exists", d["reason"])

    def test_unknown_after_research_escalates_never_loops_forever(self):
        t = _task()
        s = _step()
        fi.state(t)["attempts_by_cause"][fi.cause_key(s, "UNKNOWN")] = 1
        d = fi.select_repair(t, s, "UNKNOWN", {"status": "UNKNOWN"}, config=self.cfg, spec=_spec())
        self.assertEqual(d["strategy"], "ESCALATE")

    def test_no_strategy_ever_bypasses_via_model_only(self):
        """Nenhuma estratégia devolvida por select_repair() é um valor fora
        do vocabulário fechado REPAIR_STRATEGY (guarda determinística
        explícita, nunca um score opaco)."""
        t = _task()
        for cls in fi.FAILURE_CLASS:
            d = fi.select_repair(t, _step(), cls, {"status": "UNKNOWN"}, config=self.cfg, spec=_spec())
            self.assertIn(d["strategy"], fi.REPAIR_STRATEGY)


class TestBuildRepairAction(unittest.TestCase):
    def setUp(self):
        self.td = Path(tempfile.mkdtemp())
        self.tctx = ToolContext(working_directory=self.td)

    def test_retry_repeats_exact_call(self):
        t = _task()
        s = _step(tool="run", args={"command": "ls"})
        action = fi.build_repair_action(t, s, "RETRY", spec=_spec(), tctx=self.tctx)
        self.assertEqual(action["tool"], "run")
        self.assertEqual(action["args"], {"command": "ls"})

    def test_correct_arguments_finds_close_filename_match(self):
        (self.td / "relatorio.txt").write_text("x")
        t = _task()
        s = _step(tool="read_file", args={"path": "relatrio.txt"})
        action = fi.build_repair_action(t, s, "CORRECT_ARGUMENTS", spec=_spec(), tctx=self.tctx)
        self.assertIsNotNone(action)
        self.assertEqual(action["args"]["path"], "relatorio.txt")

    def test_correct_arguments_no_close_match_returns_none(self):
        t = _task()
        s = _step(tool="read_file", args={"path": "totalmente_diferente.txt"})
        action = fi.build_repair_action(t, s, "CORRECT_ARGUMENTS", spec=_spec(), tctx=self.tctx)
        self.assertIsNone(action)

    def test_revalidate_lists_parent_dir_never_writes(self):
        t = _task()
        s = _step(tool="read_file", args={"path": "sub/f.txt"})
        action = fi.build_repair_action(t, s, "REVALIDATE", spec=_spec(), tctx=self.tctx)
        self.assertEqual(action["tool"], "list_dir")

    def test_refresh_state_lists_root(self):
        t = _task()
        action = fi.build_repair_action(t, _step(), "REFRESH_STATE", spec=_spec(), tctx=self.tctx)
        self.assertEqual(action, {"tool": "list_dir", "args": {"path": "."},
                                  "thought": action["thought"]})

    def test_alternative_tool_doc_read_to_read_file_for_plain_text(self):
        t = _task()
        s = _step(tool="doc_read", args={"path": "notas.txt"})
        action = fi.build_repair_action(t, s, "ALTERNATIVE_TOOL", spec=_spec(), tctx=self.tctx)
        self.assertEqual(action["tool"], "read_file")

    def test_alternative_tool_doc_read_pdf_has_no_deterministic_alternative(self):
        t = _task()
        s = _step(tool="doc_read", args={"path": "relatorio.pdf"})
        action = fi.build_repair_action(t, s, "ALTERNATIVE_TOOL", spec=_spec(), tctx=self.tctx)
        self.assertIsNone(action)

    def test_non_actionable_strategies_never_produce_a_tool_call(self):
        t = _task()
        s = _step()
        for strategy in ("MODIFY_PLAN", "TEAM_REVIEW", "RESEARCH", "ESCALATE", "STOP",
                         "APPLY_COMPENSATION", "REPEAT_SIMULATION"):
            action = fi.build_repair_action(t, s, strategy, spec=_spec(), tctx=self.tctx)
            self.assertIsNone(action)


class TestRecordRepairAttempt(unittest.TestCase):
    def test_increments_attempts_and_appends_history(self):
        t = _task()
        s = _step(tool="run")
        fi.record_repair_attempt(t, s, "INFRASTRUCTURE", "RETRY")
        st = fi.state(t)
        ck = fi.cause_key(s, "INFRASTRUCTURE")
        self.assertEqual(st["attempts_by_cause"][ck], 1)
        self.assertEqual(len(st["repairs"]), 1)

    def test_history_bounded(self):
        t = _task()
        s = _step(tool="run")
        for i in range(30):
            fi.record_repair_attempt(t, s, "INFRASTRUCTURE", "RETRY")
        self.assertLessEqual(len(fi.state(t)["repairs"]), fi._MAX_REPAIRS_HISTORY)


class TestRepairLoopDetected(unittest.TestCase):
    def test_true_once_budget_reached(self):
        t = _task()
        s = _step(tool="run")
        cfg = AgentConfig()
        for _ in range(cfg.max_repair_attempts_per_cause):
            fi.record_repair_attempt(t, s, "INFRASTRUCTURE", "RETRY")
        self.assertTrue(fi.repair_loop_detected(t, s, "INFRASTRUCTURE", config=cfg))

    def test_false_below_budget(self):
        t = _task()
        s = _step(tool="run")
        cfg = AgentConfig()
        self.assertFalse(fi.repair_loop_detected(t, s, "INFRASTRUCTURE", config=cfg))


class TestVerifyRepair(unittest.TestCase):
    def test_failed_step_is_repair_failed(self):
        t = _task()
        s = _step(ok=False)
        self.assertEqual(fi.verify_repair(t, s), "REPAIR_FAILED")

    def test_transaction_verification_ok_is_confirmed_or_supported(self):
        t = _task()
        s = _step(ok=True, transaction={"verification": {"ok": True}})
        outcome = fi.verify_repair(t, s)
        self.assertIn(outcome, ("REPAIR_CONFIRMED", "REPAIR_SUPPORTED"))

    def test_transaction_verification_failed_is_repair_failed(self):
        t = _task()
        s = _step(ok=True, transaction={"verification": {"ok": False}})
        self.assertEqual(fi.verify_repair(t, s), "REPAIR_FAILED")

    def test_ok_without_transaction_is_never_blind_returncode_proof(self):
        """Um passo ok=True sem verificação estrutural fica UNVERIFIED, nunca
        promovido a CONFIRMED só por 'returncode == 0'."""
        t = _task()
        s = _step(ok=True)
        outcome = fi.verify_repair(t, s)
        self.assertIn(outcome, fi.REPAIR_OUTCOME)
        self.assertNotEqual(outcome, "REPAIR_CONFIRMED")


class TestResolvePendingRepairVerification(unittest.TestCase):
    def test_noop_without_marker(self):
        t = _task()
        s = _step(ok=True)
        self.assertIsNone(fi.resolve_pending_repair_verification(t, s))

    def test_backfills_outcome_when_marker_present(self):
        t = _task()
        s_fail = _step(n=1, tool="run", ok=False)
        fi.record_repair_attempt(t, s_fail, "INFRASTRUCTURE", "RETRY")
        ck = fi.cause_key(s_fail, "INFRASTRUCTURE")
        fi.state(t)["pending_repair_verify_ck"] = ck
        s_repair = _step(n=2, tool="run", ok=True, transaction={"verification": {"ok": True}})
        outcome = fi.resolve_pending_repair_verification(t, s_repair)
        self.assertIsNotNone(outcome)
        self.assertEqual(fi.state(t)["repairs"][-1]["outcome"], outcome)
        self.assertIsNone(fi.state(t).get("pending_repair_verify_ck"))


class TestAfterStepFailure(unittest.TestCase):
    def setUp(self):
        self.td = Path(tempfile.mkdtemp())
        self.tctx = ToolContext(working_directory=self.td)
        self.cfg = AgentConfig()

    def test_ok_step_is_a_noop(self):
        t = _task()
        s = _step(ok=True)
        result = fi.after_step_failure(t, s, spec=_spec(), tctx=self.tctx, config=self.cfg)
        self.assertEqual(result["strategy"], "NONE")
        self.assertIsNone(fi.state(t)["pending_repair_action"])

    def test_deny_never_produces_a_repair_action(self):
        t = _task()
        s = _step(decision=Decision.DENY, ok=False)
        result = fi.after_step_failure(t, s, spec=_spec(), tctx=self.tctx, config=self.cfg)
        self.assertEqual(result["strategy"], "STOP")
        self.assertIsNone(fi.state(t)["pending_repair_action"])

    def test_probe_like_tool_failure_never_gets_retried_blindly(self):
        """Regressão concreta: um `run pytest ...` que falha de facto
        (assert real) nunca deve injectar uma acção de reparação — cai em
        UNKNOWN -> RESEARCH, sem tool call."""
        t = _task()
        s = _step(tool="run", args={"command": "pytest test_x.py -q"}, ok=False, error="")
        result = fi.after_step_failure(t, s, spec=_spec(), tctx=self.tctx, config=self.cfg)
        self.assertIsNone(result["action"])
        self.assertIsNone(fi.state(t)["pending_repair_action"])

    def test_infra_failure_on_readonly_tool_schedules_a_retry_action(self):
        t = _task()
        s = _step(tool="run", args={"command": "x"}, ok=False, error="connection refused")
        result = fi.after_step_failure(t, s, spec=_spec(read_only=True), tctx=self.tctx, config=self.cfg)
        self.assertEqual(result["strategy"], "RETRY")
        self.assertIsNotNone(fi.state(t)["pending_repair_action"])

    def test_repair_never_downgrades_a_never_repair_class_even_via_budget_path(self):
        t = _task()
        s = _step(decision=Decision.DENY, ok=False)
        ck = fi.cause_key(s, "AUTHORIZATION")
        fi.state(t)["attempts_by_cause"][ck] = 99
        result = fi.after_step_failure(t, s, spec=_spec(), tctx=self.tctx, config=self.cfg)
        self.assertEqual(result["strategy"], "STOP")
        self.assertIsNone(result["action"])


class TestConsumePendingRepairAction(unittest.TestCase):
    def test_pops_and_clears(self):
        t = _task()
        fi.state(t)["pending_repair_action"] = {"tool": "run", "args": {}}
        action = fi.consume_pending_repair_action(t)
        self.assertIsNotNone(action)
        self.assertIsNone(fi.consume_pending_repair_action(t))


class TestConsiderFailureOutcomes(unittest.TestCase):
    def test_no_store_returns_empty(self):
        t = _task()
        self.assertEqual(fi.consider_failure_outcomes(t, None), [])

    def test_no_validated_repairs_returns_empty(self):
        t = _task()
        s = _step(tool="run")
        fi.record_repair_attempt(t, s, "INFRASTRUCTURE", "RETRY", outcome="REPAIR_FAILED")

        class _Store:
            pass
        self.assertEqual(fi.consider_failure_outcomes(t, _Store()), [])


class TestSearchSimilarFailures(unittest.TestCase):
    def test_no_store_returns_empty(self):
        self.assertEqual(fi.search_similar_failures(None, "proj", "TOOL", "run"), [])

    def test_no_project_id_returns_empty(self):
        class _Store:
            def search(self, *a, **k):
                raise AssertionError("nunca deve chamar search sem project_id")
        self.assertEqual(fi.search_similar_failures(_Store(), "", "TOOL", "run"), [])

    def test_store_error_never_blocks_diagnosis(self):
        class _Store:
            def search(self, *a, **k):
                raise RuntimeError("qdrant indisponível")
        self.assertEqual(fi.search_similar_failures(_Store(), "proj", "TOOL", "run"), [])


class TestNeverRepairClasses(unittest.TestCase):
    def test_matches_the_two_boundary_classes(self):
        self.assertEqual(fi._NEVER_REPAIR_CLASSES, {"AUTHORIZATION", "CONFIRMATION"})


if __name__ == "__main__":
    unittest.main()
