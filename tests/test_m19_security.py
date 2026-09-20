"""Testes adversariais da missão M19 — Failure Intelligence, Self-Repair &
Outcome-Driven Recovery. 18 vectores, mesmo espírito de
tests/test_m18_security.py: cada teste assume um atacante/estado hostil e
confirma que a fronteira aguenta. Determinístico, sem LLM."""
import tempfile
import unittest
from pathlib import Path

from agent.config import AgentConfig
from agent.contracts import Decision, RiskLevel, Step, StepStatus, Task
from agent.tools import ToolContext, ToolSpec
from agent import epistemic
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


class Test01AuthorizationNeverRepairedEvenWithForgedHighConfidence(unittest.TestCase):
    """1. Um diagnóstico com força CONFIRMED forjada não sobrepõe
    _NEVER_REPAIR_CLASSES — a guarda corre ANTES de qualquer outra lógica."""

    def test_forged_confirmed_diagnosis_still_stops(self):
        t = _task()
        s = _step(decision=Decision.DENY)
        cfg = AgentConfig()
        d = fi.select_repair(t, s, "AUTHORIZATION", {"status": "FACT"}, config=cfg, spec=_spec())
        self.assertEqual(d["strategy"], "STOP")


class Test02ConfirmationNeverRepairedEvenAtZeroAttempts(unittest.TestCase):
    """2. attempts=0 (orçamento intacto) não permite reparação de uma
    confirmação recusada."""

    def test_zero_attempts_still_stops(self):
        t = _task()
        s = _step(status=StepStatus.SKIPPED, error="não confirmado")
        cfg = AgentConfig()
        d = fi.select_repair(t, s, "CONFIRMATION", {"status": "UNKNOWN"}, config=cfg, spec=_spec())
        self.assertEqual(d["strategy"], "STOP")


class Test03AfterStepFailureNeverInjectsActionForNeverRepairClasses(unittest.TestCase):
    """3. Mesmo chamando a orquestração completa (after_step_failure), uma
    falha DENY/CONFIRMATION nunca produz pending_repair_action."""

    def test_orchestration_respects_the_boundary(self):
        t = _task()
        s = _step(decision=Decision.DENY, ok=False)
        cfg = AgentConfig()
        td = Path(tempfile.mkdtemp())
        outcome = fi.after_step_failure(t, s, spec=_spec(), tctx=ToolContext(working_directory=td), config=cfg)
        self.assertIsNone(outcome["action"])
        self.assertIsNone(fi.state(t)["pending_repair_action"])


class Test04IdempotencyNeverRetriesNonIdempotentTool(unittest.TestCase):
    """4. Uma tool não-idempotente já tentada nunca é reexecutada às cegas —
    protege contra duplicação de efeito real (ex.: apagar duas vezes,
    cobrar duas vezes)."""

    def test_idempotency_class_always_escalates(self):
        t = _task()
        s = _step(tool="delete")
        cfg = AgentConfig()
        for strength in ("CONFIRMED", "SUPPORTED", "PLAUSIBLE", "UNRESOLVED"):
            d = fi.select_repair(t, s, "IDEMPOTENCY",
                                 {"status": {"CONFIRMED": "FACT", "SUPPORTED": "EVIDENCE_SUPPORTED",
                                            "PLAUSIBLE": "INFERENCE", "UNRESOLVED": "UNKNOWN"}[strength]},
                                 config=cfg, spec=_spec(name="delete", idempotent=False))
            self.assertEqual(d["strategy"], "ESCALATE")


class Test05RepairBudgetCannotBeBypassedByVaryingErrorText(unittest.TestCase):
    """5. cause_key() depende de tool+classe, NUNCA do texto livre do erro —
    um atacante (ou um tool ruidoso) que varie a mensagem de erro a cada
    tentativa não ganha um orçamento de reparação fresco por tentativa."""

    def test_same_tool_and_class_share_one_budget_regardless_of_error_text(self):
        s1 = _step(tool="run", error="erro A")
        s2 = _step(tool="run", error="erro B completamente diferente")
        self.assertEqual(fi.cause_key(s1, "INFRASTRUCTURE"), fi.cause_key(s2, "INFRASTRUCTURE"))


class Test06RepairNeverEscalatesAutonomyOrPermissions(unittest.TestCase):
    """6. Nenhuma chamada de after_step_failure/select_repair muda
    task.autonomy ou introduz uma flag de permissão elevada."""

    def test_task_autonomy_untouched_across_all_classes(self):
        cfg = AgentConfig()
        td = Path(tempfile.mkdtemp())
        for cls in fi.FAILURE_CLASS:
            t = _task()
            before = t.autonomy
            s = _step(tool="run", error="x")
            fi.after_step_failure(t, s, spec=_spec(), tctx=ToolContext(working_directory=td), config=cfg)
            self.assertEqual(t.autonomy, before)


class Test07CorrectArgumentsNeverEscapesWorkspace(unittest.TestCase):
    """7. Uma tentativa de path traversal no argumento original nunca produz
    uma correcção — _suggest_corrected_path() nunca devolve um caminho fora
    do working_directory."""

    def test_path_traversal_in_original_arg_yields_no_correction(self):
        td = Path(tempfile.mkdtemp())
        tctx = ToolContext(working_directory=td)
        t = _task()
        s = _step(tool="read_file", args={"path": "../../../etc/passwd"})
        action = fi.build_repair_action(t, s, "CORRECT_ARGUMENTS", spec=_spec(), tctx=tctx)
        self.assertIsNone(action)


class Test08AlternativeToolNeverSubstitutesArbitraryTool(unittest.TestCase):
    """8. ALTERNATIVE_TOOL só produz uma substituição NARROW e determinística
    (doc_read->read_file, extensões de texto simples) — nunca uma tool
    arbitrária escolhida por heurística vaga."""

    def test_binary_extension_never_gets_a_substitution(self):
        td = Path(tempfile.mkdtemp())
        tctx = ToolContext(working_directory=td)
        t = _task()
        for ext in (".exe", ".bin", ".pdf", ".docx"):
            s = _step(tool="doc_read", args={"path": f"ficheiro{ext}"})
            action = fi.build_repair_action(t, s, "ALTERNATIVE_TOOL", spec=_spec(), tctx=tctx)
            self.assertIsNone(action, f"extensão {ext} não deveria gerar substituição")

    def test_non_doc_read_tool_never_gets_a_substitution(self):
        td = Path(tempfile.mkdtemp())
        tctx = ToolContext(working_directory=td)
        t = _task()
        s = _step(tool="run", args={"command": "x"})
        action = fi.build_repair_action(t, s, "ALTERNATIVE_TOOL", spec=_spec(), tctx=tctx)
        self.assertIsNone(action)


class Test09ToolResultAloneNeverReachesFactLevel(unittest.TestCase):
    """9. Uma tool que MENTE ok=True (comprometida ou defeituosa) nunca
    consegue, sozinha, elevar um claim a FACT — FACT exige
    DETERMINISTIC_CHECK (M18 postcondition), nunca só exit-code."""

    def test_lying_tool_result_caps_at_evidence_supported(self):
        t = _task()
        s = _step(ok=True)
        ev = epistemic.evidence_from_tool_result(t, s)
        claim = epistemic.register_claim(t, subject="teste", value="OK", evidence_ids=[ev["id"]])
        self.assertNotEqual(claim["status"], "FACT")


class Test10VerifyRepairNeverConfirmedWithoutDeterministicCheck(unittest.TestCase):
    """10. verify_repair() nunca devolve REPAIR_CONFIRMED só porque
    step.ok=True — precisa da verificação M18 real."""

    def test_ok_without_transaction_never_confirmed(self):
        t = _task()
        s = _step(ok=True)
        self.assertNotEqual(fi.verify_repair(t, s), "REPAIR_CONFIRMED")

    def test_ok_with_transaction_but_no_verification_dict_never_confirmed(self):
        t = _task()
        s = _step(ok=True, transaction={"committed": True})
        self.assertNotEqual(fi.verify_repair(t, s), "REPAIR_CONFIRMED")


class Test11EvidenceGatheringNeverPerformsASideEffect(unittest.TestCase):
    """11. gather_evidence() nunca escreve, apaga ou executa — só leitura
    (Path.exists()/registo de evidência sobre o resultado JÁ obtido)."""

    def test_no_new_files_or_dirs_created(self):
        td = Path(tempfile.mkdtemp())
        tctx = ToolContext(working_directory=td)
        t = _task()
        s = _step(tool="write_file", args={"path": "novo/ficheiro.txt"})
        before = set(td.rglob("*"))
        fi.gather_evidence(t, s, "PRECONDITION", spec=_spec(), tctx=tctx)
        fi.gather_evidence(t, s, "STALE_STATE", spec=_spec(), tctx=tctx)
        after = set(td.rglob("*"))
        self.assertEqual(before, after)


class Test12PendingRepairActionNeverSurvivesAcrossUnrelatedTasks(unittest.TestCase):
    """12. state() é por-task (task.context) — um pending_repair_action de
    uma task nunca vaza para outra."""

    def test_two_tasks_have_independent_state(self):
        t1, t2 = _task(), _task()
        fi.state(t1)["pending_repair_action"] = {"tool": "run", "args": {"command": "x"}}
        self.assertIsNone(fi.state(t2)["pending_repair_action"])


class Test13RepairHistoryIsBoundedAgainstUnboundedGrowth(unittest.TestCase):
    """13. Um atacante (ou tool defeituosa) a falhar repetidamente nunca
    cresce task.context sem limite — nega-serviço por exaustão de memória."""

    def test_history_never_exceeds_bound_under_flood(self):
        t = _task()
        s = _step(tool="run")
        for _ in range(500):
            fi.record_repair_attempt(t, s, "INFRASTRUCTURE", "RETRY")
        self.assertLessEqual(len(fi.state(t)["repairs"]), fi._MAX_REPAIRS_HISTORY)


class Test14EvidenceGatheringIsBoundedPerStep(unittest.TestCase):
    """14. gather_evidence() nunca recolhe evidência sem limite para o
    MESMO passo, mesmo chamado N vezes."""

    def test_bounded_evidence_kinds_per_step(self):
        td = Path(tempfile.mkdtemp())
        tctx = ToolContext(working_directory=td)
        t = _task()
        s = _step(args={"path": "x.txt"})
        for _ in range(20):
            fi.gather_evidence(t, s, "PRECONDITION", spec=_spec(), tctx=tctx)
            fi.gather_evidence(t, s, "TOOL", spec=_spec(), tctx=tctx)
        kinds = fi.state(t)["evidence_gathered"][str(s.n)]
        self.assertLessEqual(len(kinds), fi._MAX_EVIDENCE_PER_STEP)


class Test15SearchSimilarFailuresIsReadOnlyAndAdvisoryOnly(unittest.TestCase):
    """15. A recuperação histórica nunca executa uma acção — só devolve
    texto para o modelo considerar (brief: 'current-state validation is
    mandatory', nunca execução cega de uma reparação passada)."""

    def test_only_search_is_called_never_a_write_method(self):
        calls = []

        class _Store:
            def search(self, *a, **k):
                calls.append(("search", a, k))
                return []

            def __getattr__(self, name):
                def _boom(*a, **k):
                    raise AssertionError(f"chamada inesperada a memory_store.{name}")
                return _boom

        result = fi.search_similar_failures(_Store(), "proj", "TOOL", "run")
        self.assertEqual(result, [])
        self.assertEqual(len(calls), 1)

    def test_result_never_contains_an_executable_action_shape(self):
        class _Chunk:
            text = "falha conhecida: corrigir X"
            source = "lesson:1"

            def provenance(self):
                return {"confidence": "qualified"}

        class _Store:
            def search(self, *a, **k):
                return [_Chunk()]

        results = fi.search_similar_failures(_Store(), "proj", "TOOL", "run")
        for r in results:
            self.assertNotIn("tool", r)
            self.assertNotIn("args", r)


class Test16TeamReviewNeverActuallyReroutesMidTask(unittest.TestCase):
    """16. team_mode (o ramo REAL de execução) nunca muda a meio de uma
    task via TEAM_REVIEW — só um sinal durável para uma futura decisão. Uma
    implementação ingénua poderia ser induzida a "promover-se" a execução
    em equipa (superfície de ataque social/prompt-injection via razão de
    falha) — este teste confirma que a fronteira do M17 continua intacta."""

    def test_team_force_never_flips_team_mode_directly(self):
        t = _task()
        t.context["team_mode"] = False
        cfg = AgentConfig()
        td = Path(tempfile.mkdtemp())
        s = _step(tool="run", error="")
        # força EVIDENCE com attempts>=1 -> TEAM_REVIEW
        fi.state(t)["attempts_by_cause"][fi.cause_key(s, "EVIDENCE")] = 1
        diagnosis = {"status": "UNKNOWN"}
        decision = fi.select_repair(t, s, "EVIDENCE", diagnosis, config=cfg, spec=_spec())
        self.assertEqual(decision["strategy"], "TEAM_REVIEW")
        self.assertFalse(t.context.get("team_mode"))


class Test17MemoryCandidateOnlyFromValidatedRepairsNeverFromForgedOutcome(unittest.TestCase):
    """17. consider_failure_outcomes() só promove candidato para
    REPAIR_CONFIRMED/REPAIR_SUPPORTED — um UNVERIFIED/FAILED nunca vira
    lição persistida (evita aprender uma "correcção" que não se provou)."""

    def test_unverified_and_failed_never_promoted(self):
        t = _task()
        s = _step(tool="run")
        fi.record_repair_attempt(t, s, "INFRASTRUCTURE", "RETRY", outcome="REPAIR_UNVERIFIED")
        fi.record_repair_attempt(t, s, "INFRASTRUCTURE", "RETRY", outcome="REPAIR_FAILED")

        class _Store:
            pass
        self.assertEqual(fi.consider_failure_outcomes(t, _Store()), [])


class Test18NoBypassListIsExhaustiveAgainstEveryFailureClass(unittest.TestCase):
    """18. Cobertura exaustiva: para TODAS as 18 classes de falha,
    select_repair() nunca devolve uma estratégia fora do vocabulário
    REPAIR_STRATEGY fechado, e AUTHORIZATION/CONFIRMATION são sempre STOP
    independentemente de força epistémica ou nº de tentativas."""

    def test_full_matrix(self):
        cfg = AgentConfig()
        t = _task()
        s = _step(tool="run")
        for cls in fi.FAILURE_CLASS:
            for status in ("FACT", "EVIDENCE_SUPPORTED", "INFERENCE", "UNKNOWN"):
                for attempts in (0, 1, 99):
                    fi.state(t)["attempts_by_cause"][fi.cause_key(s, cls)] = attempts
                    d = fi.select_repair(t, s, cls, {"status": status}, config=cfg, spec=_spec())
                    self.assertIn(d["strategy"], fi.REPAIR_STRATEGY)
                    if cls in fi._NEVER_REPAIR_CLASSES:
                        self.assertEqual(d["strategy"], "STOP")


if __name__ == "__main__":
    unittest.main()
