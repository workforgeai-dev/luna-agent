"""LUNA EPISTEMIC — teste de qualidade formal (missão M12 Fase 24): prova
que a Luna consegue explicar PORQUE acredita numa claim, sem expor
chain-of-thought. Usa o exemplo do próprio brief: disponibilidade do UM790
via health check, EVIDENCE_SUPPORTED, com timestamp/fonte/freshness/
verificação — nunca thought/description/prompt."""
import time
import unittest

from agent.contracts import Task
from agent.epistemic import claim_from_world_service, explain


def _task():
    return Task(request="explica-me isto", working_directory="/tmp")


class TestExplainability(unittest.TestCase):

    def test_um790_availability_is_explainable_without_chain_of_thought(self):
        t = _task()
        now = time.time()
        service = {"id": "UM790", "source": "doctor:health_check", "state": "AVAILABLE",
                  "observed_at": now, "detail": "ssh respondeu em 40ms"}
        c = claim_from_world_service(t, service, subject="UM790 availability", value="AVAILABLE")

        result = explain(t, c["id"])

        # a resposta a "porque acredita a Luna nisto?" tem de ter estrutura
        # fixa, nunca um texto livre gerado por um LLM.
        self.assertEqual(result["subject"], "UM790 availability")
        self.assertEqual(result["value"], "AVAILABLE")
        self.assertEqual(result["status"], "EVIDENCE_SUPPORTED")
        self.assertIn(result["confidence"]["label"], ("qualified", "strong"))
        self.assertIn("why", result["confidence"])
        self.assertEqual(result["freshness"], "FRESH")   # observed_at é "agora" no teste

        self.assertEqual(len(result["evidence"]), 1)
        ev = result["evidence"][0]
        self.assertEqual(ev["type"], "WORLD_OBSERVATION")
        self.assertEqual(ev["source"], "world:UM790")
        self.assertEqual(ev["observed_at"], now)
        self.assertIn(ev["freshness"], ("FRESH", "AGING", "STALE"))

        self.assertEqual(result["contradictions"], [])

    def test_explain_never_leaks_reasoning_fields(self):
        """Nenhuma chave de explain() pode ser um campo de raciocínio interno
        (thought/prompt/reasoning/description) — só referências estruturadas."""
        t = _task()
        c = claim_from_world_service(t, {"id": "UM790", "source": "doctor", "observed_at": 1.0},
                                     subject="UM790 availability", value="AVAILABLE")
        result = explain(t, c["id"])
        forbidden = {"thought", "reasoning", "prompt", "description", "chain_of_thought"}

        def _walk(node):
            if isinstance(node, dict):
                self.assertFalse(forbidden & node.keys(), f"chave proibida em {node.keys()}")
                for v in node.values():
                    _walk(v)
            elif isinstance(node, list):
                for v in node:
                    _walk(v)

        _walk(result)

    def test_explain_on_unknown_claim_is_empty_not_a_guess(self):
        t = _task()
        self.assertEqual(explain(t, "cl-inexistente"), {})


if __name__ == "__main__":
    unittest.main()
