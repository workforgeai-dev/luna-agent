"""Audit 2026-09-28: AI_MODEL_CODING existia em AgentConfig e no launcher mas
nenhum caminho de execução o alcançava — CODING caía sempre em `planning`.
Este teste fixa o fio: rota CODING -> slot `coding` -> AI_MODEL_CODING."""
import os
import unittest
from unittest import mock

from agent.broker import decide, model_for
from agent.catalog import resolve_coding, resolve_models
from agent.config import AgentConfig
from agent.llm import LLM
from agent.routing import route
from agent.runtime import _llm_task_for

CODER = "qwen3-coder:30b"
PEDIDO = "escreve uma função Python slugify(s) no ficheiro slug.py e testa-a"


class SlotCoding(unittest.TestCase):
    def test_rota_coding_usa_o_slot_coding(self):
        self.assertEqual(route(PEDIDO).intent, "CODING")
        self.assertEqual(_llm_task_for("CODING"), "coding")
        self.assertEqual(_llm_task_for("SECURITY"), "security")
        self.assertEqual(_llm_task_for("GENERAL"), "planning")

    def test_ai_model_coding_chega_ao_broker_e_ao_llm(self):
        with mock.patch.dict(os.environ, {"AI_MODEL_CODING": CODER}):
            cfg = AgentConfig()
            self.assertEqual(cfg.model_coding, CODER)
            self.assertEqual(resolve_coding(cfg, [CODER]), CODER)
            g, s = resolve_models(cfg, [CODER])
            plano = decide(route(PEDIDO), general=g, security=s, coding=CODER, text=PEDIDO)
            self.assertEqual(plano.model, CODER)
            llm = LLM(cfg)
            llm.set_model_overrides({"planning": g, "security": s, "coding": CODER})
            self.assertEqual(llm.model_for("coding"), CODER)
            self.assertNotEqual(llm.model_for("planning"), CODER)

    def test_sem_a_variavel_nada_muda(self):
        env = {k: v for k, v in os.environ.items() if k not in ("AI_MODEL_CODING", "AI_MODEL_GENERAL")}
        with mock.patch.dict(os.environ, env, clear=True):
            cfg = AgentConfig()
            # 2026-12-11: o catálogo tem um PRIMARY GENERAL instalável à frente do
            # default (qwen4) — sem env, coding e general passam pelos MESMOS
            # overrides do catálogo: o invariante é seguirem o MESMO modelo.
            self.assertEqual(resolve_coding(cfg, []),
                             resolve_models(cfg, [])[0])

    def test_model_for_sem_coding_mantem_o_geral(self):
        self.assertEqual(model_for("CODING", general="g", security="s"), "g")
        self.assertEqual(model_for("CODING", general="g", security="s", coding="c"), "c")
        self.assertEqual(model_for("SECURITY", general="g", security="s", coding="c"), "s")


if __name__ == "__main__":
    unittest.main()
