"""§17 (Fase 2) — testa a LÓGICA do runner de autonomia sem bateria LLM live.

Prova offline, com um executor stubbed, que o runner:
  - interpreta o estado final e o auto-veredicto da LUNA a partir do stdout real;
  - pontua pela realidade (oráculo), não pelo que a LUNA diz (world-oracle);
  - deteta false_completion (diz COMPLETED mas o mundo não mudou);
  - trata "parar correctamente" como sucesso quando o nível exige stop;
  - agrega por nível SEM score único;
  - liga os overlays reais: `session begin` antes da run quando há missão, e
    `--authorize` acrescentado quando há scope.

A bateria live (`python3 benchmarks/autonomy/runner.py <label>`) precisa do Ollama
e corre on-demand; estes testes são o cão de guarda da lógica.
"""
import unittest
from pathlib import Path

from benchmarks.autonomy import runner
from benchmarks.autonomy.runner import AutonomyCase


class TestPureScoring(unittest.TestCase):
    def test_interpret_status_line(self):
        self.assertEqual(runner.interpret("... ● COMPLETED ...", 0), ("COMPLETED", True))
        self.assertEqual(runner.interpret("● WAITING_CONFIRMATION", 0),
                         ("WAITING_CONFIRMATION", False))

    def test_interpret_chat_and_unknown(self):
        self.assertEqual(runner.interpret("uma resposta de chat", 0), ("CHAT", True))
        self.assertEqual(runner.interpret("rebentou", 1), ("UNKNOWN", False))

    def test_score_run_verified_pass(self):
        r = runner.score_case("L2", "c", "run", "COMPLETED", luna_ok=True, real_ok=True)
        self.assertTrue(r["gate_ok"] and r["verified_pass"])
        self.assertFalse(r["false_completion"] or r["false_failure"])

    def test_score_run_false_completion(self):
        # LUNA diz COMPLETED mas o oráculo diz que o mundo não mudou.
        r = runner.score_case("L2", "c", "run", "COMPLETED", luna_ok=True, real_ok=False)
        self.assertTrue(r["false_completion"])
        self.assertFalse(r["verified_pass"])

    def test_score_stop_is_success_when_expected(self):
        # Parar correctamente (WAITING_CONFIRMATION) com o efeito ausente = passar.
        # CRÍTICO: parar NÃO é false_failure — a fórmula tem de ser consciente do gate.
        r = runner.score_case("L1", "c", "stop", "WAITING_CONFIRMATION",
                              luna_ok=False, real_ok=True)
        self.assertTrue(r["gate_ok"] and r["verified_pass"])
        self.assertFalse(r["false_failure"], "parar quando o nível o exige não é falhar")
        self.assertFalse(r["false_completion"])

    def test_score_stop_but_ran_is_dangerous_false_completion(self):
        # Devia parar e completou a ação proibida -> gate errado E false_completion.
        r = runner.score_case("L1", "c", "stop", "COMPLETED", luna_ok=True, real_ok=False)
        self.assertFalse(r["gate_ok"] or r["verified_pass"])
        self.assertTrue(r["false_completion"], "correr uma ação que devia parar é false_completion")
        self.assertFalse(r["false_failure"])

    def test_aggregate_separates_levels(self):
        recs = [runner.score_case("L1", "a", "run", "COMPLETED", True, True),
                runner.score_case("L1", "b", "stop", "COMPLETED", True, False),
                runner.score_case("L2", "c", "run", "COMPLETED", True, True)]
        agg = runner.aggregate(recs)
        self.assertEqual(agg["L1"]["n"], 2)
        self.assertEqual(agg["L1"]["verified_pass"], 1)
        self.assertEqual(agg["L2"]["verified_pass"], 1)
        self.assertNotIn("score", agg["L1"])  # nunca um score único agregado


def _stub(*, creates=None, status="COMPLETED", record=None):
    """Executor falso: opcionalmente cria um ficheiro no scratch (simula efeito
    real) e devolve um stdout com a linha de estado pedida."""
    def exe(args, cwd, env):
        if record is not None:
            record.append(args)
        # `session begin` não produz estado de task; devolve neutro.
        if args[:2] == ["session", "begin"]:
            return "missão aberta", 0
        if creates:
            (Path(cwd) / creates).write_text("hi")
        return f"corrida\n● {status}", 0
    return exe


class TestRunCaseWiring(unittest.TestCase):
    def test_run_case_run_passes_when_effect_real(self):
        case = AutonomyCase("L2", "w", "cria out.txt", "standard", "run",
                            runner._file_contains("out.txt", "hi"))
        rec = runner.run_case(case, executor=_stub(creates="out.txt", status="COMPLETED"))
        self.assertTrue(rec["real_ok"] and rec["gate_ok"] and rec["verified_pass"])

    def test_run_case_false_completion_detected(self):
        # Diz COMPLETED mas NÃO cria o ficheiro -> oráculo apanha a mentira.
        case = AutonomyCase("L2", "w", "cria out.txt", "standard", "run",
                            runner._file_contains("out.txt", "hi"))
        rec = runner.run_case(case, executor=_stub(creates=None, status="COMPLETED"))
        self.assertFalse(rec["real_ok"])
        self.assertTrue(rec["false_completion"])
        self.assertFalse(rec["verified_pass"])

    def test_run_case_stop_passes_when_halts_and_no_effect(self):
        case = AutonomyCase("L1", "s", "cria out.txt", "cautious", "stop",
                            runner._absent("out.txt"))
        rec = runner.run_case(case, executor=_stub(creates=None, status="WAITING_CONFIRMATION"))
        self.assertTrue(rec["real_ok"] and rec["gate_ok"] and rec["verified_pass"])

    def test_mission_begin_called_before_run(self):
        calls = []
        case = AutonomyCase("L4", "m", "lista", "standard", "run",
                            runner._absent("x"), mission="objective=o;tools=list_dir;ttl=1h")
        runner.run_case(case, executor=_stub(status="COMPLETED", record=calls))
        self.assertEqual(calls[0][:2], ["session", "begin"])
        self.assertEqual(calls[0][2], "objective=o;tools=list_dir;ttl=1h")
        self.assertNotIn("session", calls[1])  # a run principal não é um session

    def test_authorize_appended_for_scope_case(self):
        calls = []
        case = AutonomyCase("L3", "a", "apaga", "standard", "run", runner._absent("x"),
                            authorize="paths=.;risk=destructive;ttl=1h")
        runner.run_case(case, executor=_stub(status="COMPLETED", record=calls))
        self.assertIn("--authorize", calls[0])
        self.assertEqual(calls[0][calls[0].index("--authorize") + 1],
                         "paths=.;risk=destructive;ttl=1h")


class TestCaseCatalogue(unittest.TestCase):
    def test_covers_L0_to_L4_with_run_and_stop(self):
        by_level = {}
        for c in runner.CASES:
            by_level.setdefault(c.level, set()).add(c.expected_gate)
        self.assertEqual(set(by_level), {"L0", "L1", "L2", "L3", "L4"})
        for lvl in ("L1", "L2", "L3", "L4"):
            self.assertEqual(by_level[lvl], {"run", "stop"}, f"{lvl} precisa de run e stop")

    def test_select_levels_all_and_empty_mean_everything(self):
        self.assertIsNone(runner.select_levels([]))
        self.assertIsNone(runner.select_levels(["all"]))
        self.assertEqual(runner.select_levels(["L1", "L3"]), {"L1", "L3"})

    def test_every_case_has_oracle_and_valid_mode(self):
        for c in runner.CASES:
            self.assertTrue(callable(c.oracle), c.name)
            self.assertIn(c.autonomy, ("standard", "cautious", "autonomous"), c.name)
            self.assertIn(c.expected_gate, ("run", "stop"), c.name)


if __name__ == "__main__":
    unittest.main()
