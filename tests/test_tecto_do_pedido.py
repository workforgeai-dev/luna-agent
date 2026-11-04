"""Tecto do comprimento de `task.request` (2026-10-13, `contracts.MAX_REQUEST_CHARS`).

O pedido é lido por centenas de regexes e várias são O(n²) em sequências longas
sem espaços. O tecto é verificado antes de qualquer parsing, em todas as
entradas, e um pedido acima dele nunca dá uma conclusão: na criação é um erro
explícito (a task não existe), no runtime fecha FAILED sem planear nem correr
nada. O custo dentro do tecto mede-se em
`experiments/recursos-2026-10-13/bench_pedido.py`, não aqui."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pytest

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

import agent.runtime as rt_mod                                   # noqa: E402
from agent import watch as W                                     # noqa: E402
from agent.cli import _pedido_grande_demais                      # noqa: E402
from agent.config import AgentConfig                             # noqa: E402
from agent.contracts import (MAX_REQUEST_CHARS, RequestTooLarge, Task, TaskState,  # noqa: E402
                             check_request_size)
from agent.taskmanager import TaskManager                        # noqa: E402
from test_kernel_qa import _RuntimeBase, escreve, fim            # noqa: E402
from test_m24_proactive import _cfg, _mkwatch, _touch            # noqa: E402

_ORIG = (rt_mod.make_plan, rt_mod.next_action)
GRANDE = "cria a.txt com o texto " + "X." * (MAX_REQUEST_CHARS // 2)


def tearDownModule():
    rt_mod.make_plan, rt_mod.next_action = _ORIG


def test_limite_exacto():
    check_request_size("a" * MAX_REQUEST_CHARS)
    check_request_size("")
    check_request_size(None)
    with pytest.raises(RequestTooLarge, match=str(MAX_REQUEST_CHARS)):
        check_request_size("a" * (MAX_REQUEST_CHARS + 1))
    assert issubclass(RequestTooLarge, ValueError)


def test_conta_caracteres_nao_bytes():
    # «é» são 2 bytes em UTF-8: o tecto é de caracteres, como o custo das regexes
    check_request_size("é" * MAX_REQUEST_CHARS)


def test_create_recusa_sem_guardar_nada():
    with tempfile.TemporaryDirectory() as td:
        tm = TaskManager(AgentConfig(state_root=Path(td) / "state").ensure())
        ws = Path(td) / "workspace"; ws.mkdir()
        with pytest.raises(RequestTooLarge):
            tm.create(GRANDE, working_directory=ws)
        assert tm.list(include_archived=True) == []
        t = tm.create("cria a.txt com o texto olá", working_directory=ws)
        assert [x.id for x in tm.list()] == [t.id]


def test_cli_recusa_antes_de_analisar(capsys):
    assert _pedido_grande_demais(GRANDE) is True
    assert "pedido recusado" in capsys.readouterr().err
    assert _pedido_grande_demais("cria a.txt com o texto olá") is False


class Runtime(_RuntimeBase):
    def test_task_sem_create_fecha_failed_sem_planear(self):
        """Uma task construída à mão (ou de um checkpoint antigo) não passa por
        `create`: o runtime recusa-a antes de rotear, planear ou executar."""
        chamado = []
        for rota, ctx in self.ROTAS:
            with self.subTest(rota=rota):
                with mock.patch.object(rt_mod, "make_plan", side_effect=lambda *a, **k: chamado.append(1)):
                    from agent.runtime import AgentRuntime
                    cfg = AgentConfig(state_root=Path(self._tmp.name) / "state")
                    cfg.mcp_enabled = cfg.rag_enabled = False
                    rt = AgentRuntime(cfg.ensure(), lambda step, decision: True)
                    rt.progress = lambda *a, **k: None
                    t = rt.run(Task(request=GRANDE, working_directory=str(self.wd), context=dict(ctx or {})))
                self.assertEqual(TaskState.FAILED, t.status)
                self.assertEqual([], t.steps)
                self.assertEqual([], chamado)
                self.assertIn(str(MAX_REQUEST_CHARS), t.result)
                self.assertEqual("validation", t.error_records[-1]["kind"])
                self.assertFalse((self.wd / "a.txt").exists())
                self.assertNotIn("verification", t.context)

    def test_no_tecto_corre_normalmente(self):
        pedido = "cria a.txt com o texto olá. " + "x" * (MAX_REQUEST_CHARS - 40)
        pedido = pedido[:MAX_REQUEST_CHARS]
        t = self._t(pedido, [escreve("a.txt", "olá\n"), fim("Criei a.txt.")])
        self.assertNotEqual(TaskState.FAILED, t.status, t.result)
        self.assertTrue((self.wd / "a.txt").exists())
        self.assertFalse(any("excede o máximo" in e for e in t.errors))


class Watch(unittest.TestCase):
    def test_pedido_observado_grande_nao_cria_task(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = _cfg(td)
            w = _mkwatch(td, authority="PREPARE", target="src/" + "x" * MAX_REQUEST_CHARS)
            _touch(Path(w.root) / "src" / "a.py")
            w.last_signature = "antiga"
            ev = W.evaluate(w, cfg, store=W.store_for(cfg))
            ev.fired, ev.request = True, "Revê " + "x" * MAX_REQUEST_CHARS
            with mock.patch("agent.jobs.JobManager._spawn_worker") as spawn:
                ev = W.fire(w, ev, cfg)
            self.assertEqual("", ev.task_id)
            self.assertIn("pedido recusado", ev.suppressed)
            self.assertIn("pedido recusado", w.last_error)
            spawn.assert_not_called()
            self.assertEqual([], TaskManager(cfg).list(include_archived=True))
