"""Testes de integração da missão M21 (RESOURCE-AWARE ROUTING) através do
runtime REAL (agent/taskmanager.py::TaskManager -> agent/runtime.py::
AgentRuntime.run()) — LLM mockado por spy (mesmo padrão de
tests/test_broker.py::test_catalog_model_reaches_real_llm_call), nunca uma
task real contra Ollama."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import agent.llm as llm_mod
import agent.world as world_mod
from agent.config import AgentConfig
from agent.contracts import TaskState
from agent.resources import ResourceState
from agent.taskmanager import TaskManager


def _spy_complete(calls):
    def _complete(self, messages, task="general", **kw):
        calls.append(task)
        if len(calls) == 1:
            return "1. responde directamente ao pedido"
        return json.dumps({"thought": "fim", "done": True, "result": "ok"})
    return _complete


def _run(request, *, td, low_headroom=False):
    calls = []
    world_mod.reset_cache()
    with mock.patch.object(llm_mod.LLM, "complete", _spy_complete(calls)):
        cfg = AgentConfig(state_root=Path(td) / "state")
        cfg.mcp_enabled = False
        cfg.rag_enabled = False
        tm = TaskManager(cfg)
        ws = Path(td) / "workspace"; ws.mkdir()
        task = tm.create(request, working_directory=ws)
        if low_headroom:
            with mock.patch("agent.resources.read_local_resources",
                            return_value=ResourceState(available=True, memory_available_gb=1.0)):
                done = tm.run(task, confirm=lambda step, decision: True)
        else:
            done = tm.run(task, confirm=lambda step, decision: True)
    return done


class TestResourceAwareRuntimeIntegration(unittest.TestCase):
    def setUp(self):
        world_mod.reset_cache()
        self.addCleanup(world_mod.reset_cache)

    def test_fast_trivial_task_never_observes_world_for_placement(self):
        """Brief M21: 'never add seconds of overhead to trivial tasks'. L4.2:
        o placement passa a ser ACTIVE em todas as tasks, mas uma pergunta
        simples (FAST/LOW) continua sem pagar o sweep do World Model para o
        placement: a memória fica UNKNOWN e nunca rejeita candidatos."""
        with tempfile.TemporaryDirectory() as td:
            done = _run("qual é a capital de Portugal?", td=td)
        dec = done.context["resource_placement"]
        self.assertEqual(dec["mode"], "ACTIVE")
        self.assertEqual(dec["requirement_class"], "LOW")
        self.assertIsNone(dec["signals"]["memory_available_gb"])
        self.assertIsNone(dec["fits"])

    def test_deep_task_observes_world_model_and_records_decision(self):
        with tempfile.TemporaryDirectory() as td:
            done = _run("audita este projecto em segurança e corrige o sqli", td=td)
        self.assertIn("resource_placement", done.context)
        dec = done.context["resource_placement"]
        self.assertIn("requirement_class", dec)
        self.assertIn("fits", dec)

    def test_hard_blocked_resource_never_fails_the_task(self):
        """Headroom artificialmente baixo (1GB) não deve nunca fazer a task
        FAILED por si só — a decisão M21 é observacional/preventiva, a
        classificação RESOURCE real (M19) é reactiva, não este ponto.

        A asserção era `status in (COMPLETED, FAILED)`, escrita antes do gate de
        M35/B1: hoje uma task cujo objectivo não tem prova positiva fica
        INCOMPLETE, e este pedido ('audita e corrige') nunca é provado por um LLM
        mockado que só responde `ok`. Comparar os dois desfechos é o que o teste
        sempre quis dizer: o recurso não muda o estado terminal, e em nenhum caso
        inventa FAILED (ausência de recursos != refutação, runtime.py:1372)."""
        with tempfile.TemporaryDirectory() as td:
            bloqueado = _run("audita este projecto em segurança e corrige o sqli",
                             td=td, low_headroom=True)
        with tempfile.TemporaryDirectory() as td:
            livre = _run("audita este projecto em segurança e corrige o sqli", td=td)
        self.assertNotEqual(bloqueado.status, TaskState.FAILED)
        self.assertEqual(bloqueado.status, livre.status)
        self.assertFalse(bloqueado.context["resource_placement"]["fits"])

    def test_no_valid_candidate_is_explicit_unavailable_never_invented_swap(self):
        """L4.2 ACTIVE (substitui o antigo 'never silently swaps' da M21, que
        era a semântica SHADOW): com 1GB nenhum modelo SECURITY cabe, por isso
        o resultado é UNAVAILABLE explícito (evento + contexto) e o modelo do
        broker fica, sem troca inventada nem mudança de capability."""
        with tempfile.TemporaryDirectory() as td:
            done = _run("audita este projecto em segurança e corrige o sqli",
                       td=td, low_headroom=True)
        dec = done.context["resource_placement"]
        self.assertEqual(dec["outcome"], "UNAVAILABLE")
        self.assertTrue(dec["hard_blocked"])
        self.assertEqual(done.model, "cy4k:latest")
        self.assertEqual(done.context["exec_plan"]["model"], "cy4k:latest")

    def test_resource_placement_decision_logged_as_event(self):
        with tempfile.TemporaryDirectory() as td:
            done = _run("audita este projecto em segurança e corrige o sqli", td=td)
            log_path = Path(td) / "state" / "logs" / f"{done.id}.jsonl"
            events = [json.loads(line)["event"] for line in log_path.read_text().splitlines() if line.strip()]
        self.assertIn("resource.placement_decided", events)


if __name__ == "__main__":
    unittest.main()
