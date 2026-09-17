# -*- coding: utf-8 -*-
"""Maturidade: modelo de segurança não pode ser o que derruba o serviço (OOM),
e respostas com reasoning não devem vazar <think> para o utilizador/artifacts."""
import json
import os
import unittest
from unittest import mock

from agent.config import AgentConfig
from agent.llm import LLM


class TestSecurityModelDefault(unittest.TestCase):
    def test_default_security_model_is_not_oom_bomb(self):
        # Q6_K (26 GB, ctx default 262k) provocou OOM-kill do Ollama em produção.
        # O default tem de ser carregável no host (Q4_K local) ou override explícito.
        cfg = AgentConfig()
        self.assertNotIn("Q6_K", cfg.model_security,
                         "model_security default não pode ser Q6_K (OOM-kill com ctx default)")

    def test_env_override_still_wins(self):
        with mock.patch.dict(os.environ, {"AI_MODEL_SECURITY": "meu-modelo-x"}):
            cfg = AgentConfig()
            self.assertEqual(cfg.model_security, "meu-modelo-x")


class TestThinkingStrip(unittest.TestCase):
    def _complete(self, content):
        llm = LLM(AgentConfig())
        payload = {"choices": [{"message": {"content": content}}]}
        with mock.patch("agent.llm.urllib.request.urlopen",
                        mock.mock_open(read_data=json.dumps(payload).encode())):
            return llm.complete([{"role": "user", "content": "hi"}])

    def test_think_block_removed(self):
        out = self._complete("<think>plano interno secreto</think>Resposta final.")
        self.assertNotIn("<think>", out)
        self.assertIn("Resposta final", out)

    def test_open_think_removed_till_end(self):
        # stream truncado: <think> aberto sem fecho — não deve vazar reasoning cru
        out = self._complete("Hmm <think>raciocinio em curso...")
        self.assertNotIn("raciocinio em curso", out)

    def test_normal_content_untouched(self):
        text = "A resposta normal, com <b>html</b> e matemática 2+2=4."
        self.assertEqual(self._complete(text), text)

    def test_multiline_think_removed(self):
        out = self._complete("<think>\nlinha1\nlinha2\n</think>\n\nOK final")
        self.assertNotIn("linha1", out)
        self.assertIn("OK final", out)


if __name__ == "__main__":
    unittest.main()
