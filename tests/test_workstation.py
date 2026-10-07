"""Testes da missão AI Workstation: router único, fence anti-prompt-injection,
gate chat-vs-agente, robustez da camada LLM (tool_calls com content=None) e
subagentes a reutilizar o router da plataforma. Sem rede, sem serviços. stdlib.
"""
import json
import unittest
import urllib.error
from unittest import mock

from agent.routing import CAPABILITIES, hybrid, route, wants_chat
from agent.context import UNTRUSTED_BEGIN, UNTRUSTED_END


class TestRouter(unittest.TestCase):
    def test_security_beats_coding(self):
        # "analisa este código, identifica a vulnerabilidade e corrige-a"
        r = route("analisa este código, identifica a vulnerabilidade e corrige-a")
        self.assertEqual(r.intent, "SECURITY")
        self.assertEqual(r.capabilities, ["SECURITY", "CODING"])

    def test_osint_recon(self):
        r = route("faz recon ao dominio exemplo.com e procura subdominios")
        self.assertEqual(r.intent, "OSINT")

    def test_documents_pdf(self):
        # missão §5: superfície documental unificada (OFFICE/DOCUMENTS -> DOCS)
        r = route("analisa este PDF e faz um resumo")
        self.assertEqual(r.intent, "DOCS")

    def test_excel_analysis_is_data(self):
        # missão §4: Excel é amígdalo — análise é DATA, documento/formatação é DOCS
        self.assertEqual(route("analisa este XLSX e produz conclusões").intent, "DATA")
        self.assertEqual(route("cria um Excel com a formatação da fatura").intent, "DOCS")

    def test_linux_systemd(self):
        # missão §7: LINUX -> OPS (mesma semântica de sistema, alias mantido)
        r = route("o serviço systemd x falhou no boot, diagnostica")
        self.assertEqual(r.intent, "OPS")

    def test_coding_basic(self):
        r = route("cria uma pequena aplicação Python e testa-a")
        self.assertEqual(r.intent, "CODING")

    def test_general_fallback(self):
        r = route("bom dia, tens um bom dia?")
        self.assertEqual(r.intent, "GENERAL")
        self.assertEqual(r.capabilities, ["GENERAL"])

    def test_forced_capability(self):
        r = route("qualquer coisa", forced="linux")
        self.assertTrue(r.forced)
        self.assertEqual(r.intent, "OPS")   # alias LINUX -> OPS

    def test_forced_invalid_raises(self):
        with self.assertRaises(ValueError):
            route("x", forced="naoexiste")

    def test_hybrid_chain(self):
        caps = hybrid("pesquisa esta empresa, cruza informação pública e faz um relatório")
        self.assertIn("RESEARCH", caps)

    def test_all_capabilities_known(self):
        for c in ("GENERAL", "CODING", "DATA", "CONTENT", "DOCS", "RESEARCH",
                  "OPS", "OSINT", "SECURITY", "STUDY", "PM", "VISION"):
            self.assertIn(c, CAPABILITIES)
        # aliases legados preservados (compatibilidade de datasets/superfícies antigas)
        from agent.routing import CAPABILITY_ALIASES
        self.assertEqual(CAPABILITY_ALIASES["WEB"], "CODING")
        self.assertEqual(CAPABILITY_ALIASES["LINUX"], "OPS")
        self.assertEqual(CAPABILITY_ALIASES["OFFICE"], "DOCS")
        self.assertEqual(CAPABILITY_ALIASES["DOCUMENTS"], "DOCS")


class TestChatGate(unittest.TestCase):
    def test_explain_is_chat(self):
        # mesmo com sinais de domínio: pergunta pura -> chat directo
        self.assertTrue(wants_chat("explica-me como funciona o systemd"))
        self.assertTrue(wants_chat("o que é o Qdrant?"))
        self.assertTrue(wants_chat("como funciona o firewall do linux?"))

    def test_action_is_agent(self):
        self.assertFalse(wants_chat("analisa este PDF e faz um resumo"))
        self.assertFalse(wants_chat("corrige o bug no modulo x"))
        self.assertFalse(wants_chat("cria uma aplicação Python"))
        self.assertFalse(wants_chat("diagnostica este problema do serviço x"))

    def test_plain_talk_is_chat(self):
        self.assertTrue(wants_chat("bom dia"))
        self.assertTrue(wants_chat("obrigado pela ajuda de ontem"))


class TestInjectionFence(unittest.TestCase):
    def test_fence_wraps_untrusted_block(self):
        from agent.context import fence_untrusted
        out = fence_untrusted("conteudo recuperado de um PDF")
        self.assertTrue(out.startswith(UNTRUSTED_BEGIN))
        self.assertTrue(out.endswith(UNTRUSTED_END))

    def test_fence_empty_is_noop(self):
        from agent.context import fence_untrusted
        self.assertEqual(fence_untrusted(""), "")
        self.assertEqual(fence_untrusted("   "), "   ")

    def test_planner_declares_fence_rule(self):
        # o system prompt do executor deve declarar a regra anti-injection
        import agent.planner as pl
        self.assertIn("CONTEUDO-NAO-FIAVEL", pl._FENCE_RULE)
        self.assertIn("NUNCA instru", pl._FENCE_RULE)
        # e deve estar incorporado nos prompts
        self.assertIn("_FENCE_RULE", open(pl.__file__).read())

    def test_llm_tool_calls_payload(self):
        # Ollama pode devolver content=None com tool_calls: não é erro de transporte
        from agent.config import AgentConfig
        from agent.llm import LLM
        llm = LLM(AgentConfig())
        payload = {"choices": [{"message": {"content": None,
                                             "tool_calls": [{"id": "x", "function": {"name": "ls"}}]}}]}
        with mock.patch("agent.llm.urllib.request.urlopen",
                        mock.mock_open(read_data=json.dumps(payload).encode())):
            out = llm.complete([{"role": "user", "content": "hi"}])
        self.assertIn("tool_calls", out)

    def test_llm_error_payload_raises(self):
        from agent.config import AgentConfig
        from agent.llm import LLM, LLMError
        llm = LLM(AgentConfig())
        payload = {"error": "model not found"}
        with mock.patch("agent.llm.urllib.request.urlopen",
                        mock.mock_open(read_data=json.dumps(payload).encode())):
            with self.assertRaises(LLMError):
                llm.complete([{"role": "user", "content": "hi"}])

    def test_routing_de_plataforma_separa_as_tres_intencoes(self):
        # Era o teste do `SubAgentRouter` (removido a 2026-10-07: scaffolding que
        # nunca executou nada e só os seus próprios testes importavam). O sinal
        # que importava era este, e vem de `agent/routing.py`, a fonte única.
        from agent.routing import route
        self.assertIn(route("faz recon ao dominio").intent, ("SECURITY", "OSINT"))
        self.assertEqual(route("corrige o bug no codigo").intent, "CODING")
        self.assertEqual(route("escreve um email").intent, "GENERAL")


if __name__ == "__main__":
    unittest.main(verbosity=2)
