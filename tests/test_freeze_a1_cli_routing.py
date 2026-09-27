"""Freeze A1: o chat one-shot de `ai <pedido>` herda a rota de route() e o
modelo do catálogo, como o caminho agêntico; nunca impõe task="general"."""
from __future__ import annotations

import os
import unittest
from unittest import mock

from agent import catalog, cli
from agent import llm as llm_mod
from agent.config import AgentConfig
from agent.routing import route, wants_chat
from agent.runtime import _llm_task_for

_TEXT_ENVS = ("AI_MODEL_GENERAL", "AI_MODEL_CODING", "AI_MODEL_PLANNER",
              "AI_MODEL_SECURITY", "AI_MODEL_HEAVY", "AI_MODEL_VISION")
_INSTALADOS = ["qwen3.6:35b-a3b", "cy4k:latest", "qwen3-vl:30b-a3b", "qwen3-vl:8b"]

# (pedido, capability primária esperada); todos caem no fast-path de chat
CASOS = [
    ("como corrijo um off-by-one num loop em python?", "CODING"),
    ("o que é uma sql injection?", "SECURITY"),
    ("explica-me como agregar dados de vendas por mês em pandas", "DATA"),
    ("como formato um documento word com índice?", "DOCS"),
    ("explica-me o que é o systemd", "OPS"),
    ("qual é a capital de Portugal?", "GENERAL"),
]


class ChatHerdaRota(unittest.TestCase):
    def setUp(self):
        env = {k: v for k, v in os.environ.items() if k not in _TEXT_ENVS}
        env.pop("AI_MODEL_CATALOG", None)          # catálogo real do repositório
        p = mock.patch.dict(os.environ, env, clear=True)
        p.start()
        self.addCleanup(p.stop)
        i = mock.patch.object(catalog, "installed_for_routing", lambda cfg: list(_INSTALADOS))
        i.start()
        self.addCleanup(i.stop)
        self.config = AgentConfig()
        self.config.rag_enabled = False

    def _chat(self, pedido):
        visto = {}

        def fake_complete(llm, messages, task="general", **kw):
            visto["task"], visto["model"] = task, llm.model_for(task)
            return "ok"
        with mock.patch.object(llm_mod.LLM, "complete", fake_complete):
            self.assertEqual(cli._chat(pedido, self.config), 0)
        return visto

    def test_rota_de_cada_capability_chega_ao_chat(self):
        for pedido, cap in CASOS:
            with self.subTest(pedido=pedido):
                self.assertTrue(wants_chat(pedido))
                self.assertEqual(route(pedido).intent, cap)
                visto = self._chat(pedido)
                self.assertEqual(visto["task"], _llm_task_for(cap))

    def test_security_usa_o_modelo_de_seguranca(self):
        visto = self._chat("o que é uma sql injection?")
        self.assertEqual((visto["task"], visto["model"]), ("security", "cy4k:latest"))

    def test_geral_e_coding_usam_o_modelo_geral_do_catalogo(self):
        for pedido in ("qual é a capital de Portugal?",
                       "como corrijo um off-by-one num loop em python?"):
            with self.subTest(pedido=pedido):
                self.assertEqual(self._chat(pedido)["model"], "qwen3.6:35b-a3b")

    def test_chat_e_agente_escolhem_o_mesmo_modelo(self):
        """O chat não diverge do runtime: mesmo slot e mesmos overrides."""
        general_m, security_m = catalog.resolve_models(self.config, list(_INSTALADOS))
        agente = llm_mod.LLM(self.config)
        agente.set_model_overrides({"planning": general_m, "security": security_m})
        for pedido, cap in CASOS:
            with self.subTest(pedido=pedido):
                self.assertEqual(self._chat(pedido)["model"],
                                 agente.model_for(_llm_task_for(cap)))

    def test_chat_nao_tem_router_proprio(self):
        """route() é a única autoridade: o chat chama-a e usa o que devolve."""
        with mock.patch.object(cli, "route", wraps=route) as espiao:
            self._chat("o que é uma sql injection?")
        espiao.assert_called_once_with("o que é uma sql injection?")


if __name__ == "__main__":
    unittest.main()
