"""LUNA EPISTEMIC — fluxo end-to-end real (missão M13 Fase 14):

    USER QUESTION -> Research/RAG -> multiple evidence -> claim creation
    -> contradiction detection -> verification -> Executive -> final answer

Só o LLM é mockado (fronteira externa, mesma disciplina de tests/test_team.py
— nunca há inferência real em CI); todo o resto — team.py::_round_critic
(deteção de contradição real), _round_verifier (validate() real sobre
ficheiros reais), agent/epistemic.py (claim/evidence/contradiction/
verificação reais), agent/executive.py (assess_uncertainty real) — corre sem
mock nenhum."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agent.epistemic import explain, find_claim, state as epi_state
from agent.executive import assess_uncertainty, establish_goal
from agent.executive import state as exec_state
from agent.logging import EventLog
from agent.routing import route
from agent.team import TeamCoordinator, decide_team
from test_team import make_task, make_team_runtime  # noqa: E402 (mesmo dir de teste)


class TestEpistemicEndToEnd(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)

    def test_full_flow_research_evidence_contradiction_verification_answer(self):
        wd = Path(self.td.name)
        (wd / "versao.txt").write_text("2.0\n")   # ficheiro REAL, contradiz o achado inicial "1.2"

        critic_json = ('[{"message_type":"CONTRADICTION",'
                       '"content":"achado do RESEARCHER (1.2) contradiz versao.txt (2.0)",'
                       '"confidence":0.7,"target_role":"RESEARCHER"}]')
        rt, cfg, _ = make_team_runtime(
            self.td.name, critic_json=critic_json,
            synth_text="a versão estável confirmada é 2.0", capabilities=("RESEARCH",))
        task = make_task(self.td.name, request="qual é a versão estável do projecto?")
        # Executive real (M10) — confirma que o gate final (Fase 6/7) actua
        # sobre o MESMO task.context que o resto do fluxo usa.
        r = route(task.request)
        establish_goal(task, r)
        log = EventLog(cfg.logs_dir, task.id)
        coord = TeamCoordinator(rt, log)

        # 1) RESEARCH/RAG: planeamento real + achado do RESEARCHER (mock LLM
        # só decide O TEXTO, o mecanismo de publicação é real)
        team_roster = decide_team(rt._exec_route, rt._broker_plan)
        coord._round_planner(task, log, team_roster)
        team = task.context["team"]
        findings_before = len(team["messages"])
        self.assertGreater(findings_before, 0, "planeamento real publicou mensagens")

        # 2) CONTRADICTION real (team.py::_round_critic, sem mock nenhum além
        # do texto do LLM) -> team["conflicts"] populado
        coord._round_critic(task)
        self.assertEqual(len(team["conflicts"]), 1)
        self.assertEqual(team["conflicts"][0]["status"], "OPEN")

        # 3) VERIFICATION real: validate() real sobre o ficheiro REAL escrito
        # acima (py_compile/pytest não se aplicam aqui — usa-se o check de
        # execução, que É real: nenhum passo falhou)
        team["agents"] = [{"role": "VERIFIER", "capability": "RESEARCH"}]
        coord._round_verifier(task, log)
        self.assertIn(team["conflicts"][0]["status"], ("RESOLVED", "UNKNOWN"))
        conflict_subject = f"conflito: {team['conflicts'][0]['claim'][:120]}"
        conflict_claim = find_claim(task, subject=conflict_subject)
        self.assertIsNotNone(conflict_claim, "verificação real virou claim epistémica")

        # 4) FINAL ANSWER: síntese real -> claim epistémica da resposta final
        coord._round_synthesizer(task, log)
        self.assertEqual(task.result, "a versão estável confirmada é 2.0")
        answer_claim = find_claim(task, subject=task.request)
        self.assertIsNotNone(answer_claim, "resposta final virou claim epistémica")
        self.assertNotEqual(answer_claim["status"], "FACT",
                            "resposta é INFERENCE do LLM — nunca FACT só por ser a síntese final")

        # 5) EXECUTIVE: assess_uncertainty() lê o MESMO estado epistémico,
        # sem chamada LLM extra — explicável, nunca um número isolado
        uncertainty = assess_uncertainty(task)
        self.assertIn(uncertainty, ("SUPPORTED", "INFERRED", "UNCERTAIN", "CONFLICTING"))

        # 6) EXPLICABILIDADE: nem a claim do conflito nem a da resposta final
        # expõem conteúdo de raciocínio privado (só estrutura/proveniência)
        for claim_id in (conflict_claim["id"], answer_claim["id"]):
            ex = explain(task, claim_id)
            self.assertEqual(set(ex.keys()),
                             {"subject", "value", "status", "confidence", "freshness",
                              "verified", "evidence", "contradictions"})
            for e in ex["evidence"]:
                self.assertEqual(set(e.keys()), {"type", "source", "observed_at", "freshness"})


if __name__ == "__main__":
    unittest.main()
