"""Continuum (LUNA 3.0 incremento 1): fila persistente de missões sobre o
JobManager EXISTENTE. Sem LLM, sem rede, sem worker real — o JobManager é
substituído por um fake; o que se prova aqui é a máquina de estados ENTRE
missões: submissão, sequencialidade, herança de desfecho, bloqueio humano,
recuperação, paragem e observabilidade.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agent.config import AgentConfig
from agent.contracts import Task, TaskState


def _cfg(tmp: str) -> AgentConfig:
    cfg = AgentConfig(state_root=Path(tmp))
    cfg.mcp_enabled = False
    cfg.rag_enabled = False
    return cfg.ensure()


class FakeJobManager:
    """Submete tarefas fictícias (não lança worker); `list` devolve as tasks
    com o estado que o teste programar."""

    def __init__(self, fail_submit=False):
        self.tasks: dict[str, Task] = {}
        self.fail_submit = fail_submit
        self.submitted: list[str] = []

    def submit(self, request, *, working_directory, project=None, surface="ai",
               forced_cap="", team_mode=True, team_force=False):
        if self.fail_submit:
            raise RuntimeError("infrastrutura indisponível")
        t = Task(request=request, working_directory=working_directory,
                 project=project or "p", context={"job": 1})
        t.status = TaskState.QUEUED
        self.tasks[t.id] = t
        self.submitted.append(t.id)
        return t

    def list(self, *, status=None):
        out = list(self.tasks.values())
        if status:
            out = [t for t in out if t.status.value == status]
        return out

    def set_status(self, task_id, state: TaskState):
        self.tasks[task_id].status = state


class ContinuumBase(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.cfg = _cfg(self.td.name)
        self.fjm = FakeJobManager()
        from agent.continuum import ContinuumManager
        self.cm = ContinuumManager(self.cfg, job_manager=self.fjm)

    def _submit_pending(self, request="missão de teste"):
        return self.cm.submit(request, working_directory=self.td.name)

    def _ledger_events(self):
        p = self.cm.ledger_path
        if not p.exists():
            return []
        return [json.loads(l) for l in p.read_text().splitlines() if l.strip()]


class TestFila(ContinuumBase):
    def test_submissao_persiste_e_e_observavel(self):
        e = self._submit_pending()
        self.assertEqual(e.status, "PENDING")
        self.assertEqual(e.entry_id, 1)
        # sobrevive a outra instância (ficheiro é a fonte)
        from agent.continuum import ContinuumManager
        cm2 = ContinuumManager(self.cfg, job_manager=self.fjm)
        self.assertEqual([x.entry_id for x in cm2.entries()], [1])
        evs = self._ledger_events()
        self.assertTrue(any(x["event"] == "mission_submitted" for x in evs))

    def test_ids_monotonicos_mesmo_apos_fechar(self):
        a = self._submit_pending("um")
        self.cm.cancel(a.entry_id)
        b = self._submit_pending("dois")
        self.assertEqual(b.entry_id, a.entry_id + 1)

    def test_pedido_vazio_recusado(self):
        from agent.continuum import ContinuumError
        with self.assertRaises(ContinuumError):
            self.cm.submit("   ", working_directory=self.td.name)

    def test_kill_switch(self):
        from agent.continuum import ContinuumError
        with mock.patch.dict(os.environ, {"AI_CONTINUUM": "0"}):
            with self.assertRaises(ContinuumError):
                self.cm.submit("x", working_directory=self.td.name)


class TestExecucaoSequencial(ContinuumBase):
    def test_run_once_submete_primeira_e_marca_running(self):
        self._submit_pending("A")
        self._submit_pending("B")
        touched = self.cm.run_once()
        self.assertIsNotNone(touched)
        self.assertEqual(touched.status, "RUNNING")
        self.assertEqual(len(self.fjm.submitted), 1)
        es = self.cm.entries()
        self.assertEqual([e.status for e in es], ["RUNNING", "PENDING"])
        # segunda chamada não avança (sequencial de propósito)
        self.assertIsNone(self.cm.run_once())
        self.assertEqual(len(self.fjm.submitted), 1)

    def test_run_once_sem_fila(self):
        self.assertIsNone(self.cm.run_once())

    def test_falha_de_submissao_mantem_pending_e_registra(self):
        self.fjm.fail_submit = True
        self._submit_pending("A")
        touched = self.cm.run_once()
        self.assertIsNone(touched)              # não há transição
        self.assertEqual(self.cm.entries()[0].status, "PENDING")
        evs = self._ledger_events()
        self.assertTrue(any(x["event"] == "mission_submit_failed" for x in evs))


class TestDesfechos(ContinuumBase):
    def _in_flight(self) -> int:
        self._submit_pending("A")
        e = self.cm.run_once()
        return e.job_id

    def test_job_completo_fechar_entrada_done(self):
        jid = self._in_flight()
        self.fjm.set_status(jid, TaskState.COMPLETED)
        self.cm.run_once()
        e = self.cm.entries()[0]
        self.assertEqual(e.status, "DONE")
        self.assertEqual(e.outcome, "COMPLETED")
        self.assertTrue(any(x["event"] == "mission_finished"
                            for x in self._ledger_events()))

    def test_job_failed_fechar_entrada_failed_e_continua_para_proxima(self):
        jid = self._in_flight()
        self._submit_pending("B")
        self.fjm.set_status(jid, TaskState.FAILED)
        self.cm.run_once()                       # fecha A como FAILED
        self.assertEqual(self.cm.entries()[0].status, "FAILED")
        self.cm.run_once()                       # lança B (recuperação segue em frente)
        self.assertEqual(self.cm.entries()[1].status, "RUNNING")

    def test_incomplete_nunca_e_sucesso_nem_fracasso(self):
        jid = self._in_flight()
        self.fjm.set_status(jid, TaskState.INCOMPLETE)
        self.cm.run_once()
        e = self.cm.entries()[0]
        self.assertEqual(e.status, "BLOCKED")
        self.assertEqual(e.outcome, "INCOMPLETE")

    def test_waiting_confirmation_bloqueia_sem_aprovar_nunca(self):
        jid = self._in_flight()
        self.fjm.set_status(jid, TaskState.WAITING_CONFIRMATION)
        self.cm.run_once()
        e = self.cm.entries()[0]
        self.assertEqual(e.status, "BLOCKED")
        self.assertIn("approve", e.note)
        # e o continuum nunca invocou aprovação nenhuma
        self.assertFalse([m for m in dir(self.fjm) if "approve" in m])

    def test_worker_morto_e_resolvido_pelo_jobmanager(self):
        # o resolve de worker_lost pertence ao JobManager (M7); o continuum
        # tem de o CHAMAR via list() e herdar o desfecho em vez de repetir
        # ou fingir sucesso.
        jid = self._in_flight()
        self.fjm.set_status(jid, TaskState.FAILED)
        with mock.patch.object(self.fjm, "list",
                               return_value=[self.fjm.tasks[jid]]) as m:
            self.cm.run_once()
        self.assertTrue(m.called)                # a sincronização passou pelo JobManager
        self.assertEqual(self.cm.entries()[0].status, "FAILED")


class TestCancelamento(ContinuumBase):
    def test_cancelar_pending(self):
        e = self._submit_pending("A")
        c = self.cm.cancel(e.entry_id)
        self.assertEqual(c.status, "CANCELLED")
        # não submete nada
        self.assertIsNone(self.cm.run_once())
        self.assertEqual(self.fjm.submitted, [])

    def test_cancelar_running_nao_mata_job(self):
        self._submit_pending("A")
        e = self.cm.run_once()
        c = self.cm.cancel(e.entry_id)
        self.assertEqual(c.status, "CANCELLED")
        self.assertIn("ai job show", c.note)
        self.assertEqual(len(self.fjm.submitted), 1)   # job ficou ao seu ciclo

    def test_cancelar_inexistente(self):
        self.assertIsNone(self.cm.cancel(99))


class TestDaemon(ContinuumBase):
    def test_run_forever_max_missions_e_lock_limpo(self):
        self._submit_pending("A")
        self._submit_pending("B")
        n = self.cm.run_forever(max_missions=1, poll=0.01)
        self.assertEqual(n, 1)
        self.assertIsNone(self.cm.daemon_alive())      # lock removido no fim
        evs = self._ledger_events()
        self.assertTrue(any(x["event"] == "daemon_started" for x in evs))
        self.assertTrue(any(x["event"] == "daemon_stopped" for x in evs))
        self.assertEqual(self.cm.entries()[0].status, "RUNNING")

    def test_lock_impede_segundo_daemon(self):
        from agent.continuum import DaemonAlreadyRunning
        self.cm._acquire_daemon_lock()
        try:
            self.assertIsNotNone(self.cm.daemon_alive())
            with self.assertRaises(DaemonAlreadyRunning):
                self.cm.run_forever(poll=0.01)
        finally:
            self.cm.daemon_lock.unlink(missing_ok=True)

    def test_lock_stale_nao_bloqueia(self):
        # identidade de um processo morto: starttime nunca casa
        self.cm.daemon_lock.write_text("999999:424242")
        self.assertIsNone(self.cm.daemon_alive())


class TestCLI(unittest.TestCase):
    def test_cli_wiring_status(self):
        from agent.continuum import main
        with tempfile.TemporaryDirectory() as td:
            cfg = _cfg(td)
            with mock.patch("agent.continuum.AgentConfig") as mc:
                mc.return_value = cfg
                rc = main(["status"])
        self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
