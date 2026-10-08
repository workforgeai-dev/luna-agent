"""Bench e28878d-r3: o kb global (kb_hybrid) traz o catálogo de tools de OUTRO
agente (`tools/fs_ls --path`) e o planeador, sem saber que tools existem,
planeava `fs_ls` em 22/24 leituras (passo e chamada LLM desperdiçados). O plano
recebe agora os nomes das tools reais do registry."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import agent.runtime as rt
from agent.config import AgentConfig
from agent.contracts import Task
from agent.planner import make_plan
from agent.runtime import AgentRuntime


class _LLM:
    def __init__(self):
        self.msgs = None

    def complete_resilient(self, messages, **kw):
        self.msgs = messages
        return "1. listar"


class PlanoConheceAsTools(unittest.TestCase):

    def test_nomes_das_tools_entram_no_pedido_do_plano(self):
        llm = _LLM()
        make_plan(llm, "lista os ficheiros", {"tool_names": ["list_dir", "read_file"],
                                              "knowledge_block": "Ferramenta do agente OSINT: fs_ls"})
        user = llm.msgs[1]["content"]
        self.assertIn("só estas): list_dir, read_file", user)
        self.assertLess(user.index("list_dir"), user.index("fs_ls"))

    def test_sem_nomes_o_pedido_nao_muda(self):
        llm = _LLM()
        make_plan(llm, "lista", {})
        self.assertNotIn("EXISTEM", llm.msgs[1]["content"])

    def test_runtime_passa_os_nomes_do_registry(self):
        vistos = []

        def spy(llm, request, context):
            vistos.append(context.get("tool_names"))
            return ["passo"]
        with tempfile.TemporaryDirectory() as tmp:
            cfg = AgentConfig(state_root=Path(tmp) / "state")
            cfg.mcp_enabled = False
            cfg.rag_enabled = False
            runtime = AgentRuntime(cfg.ensure(), lambda *a: False)
            with mock.patch.object(rt, "make_plan", spy), \
                    mock.patch.object(rt, "next_action", lambda *a, **k: {"done": True, "result": "fim"}):
                runtime.run(Task(request="lista os ficheiros", working_directory=tmp))
            self.assertEqual(vistos[0], sorted(runtime.registry))
            self.assertIn("list_dir", vistos[0])


if __name__ == "__main__":
    unittest.main()
