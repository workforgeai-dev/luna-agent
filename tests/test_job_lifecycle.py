"""Testes da missão LUNA M7: lifecycle robusto de Jobs perante crash/kill -9/
timeout do worker desanexado. Sem rede, sem LLM (monkeypatch de make_plan/
next_action, como test_nextgen.py::TestJobs). Usa os.fork() real (Linux) para
obter PIDs vivos/mortos determinísticos — nada de sleeps a adivinhar timing.
"""
import os
import signal
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from agent.config import AgentConfig
from agent.contracts import Step, StepStatus, TaskState
from agent.jobs import (JobManager, STALE_PROGRESS_WARN_S, _acquire_worker_lock,
                        _proc_start_identity, _read_lock, _worker_alive)


def _spawn_dummy_worker():
    """Fork um processo filho que só dorme — 'worker' real para os testes de
    liveness. Devolve (pid, identity). O chamador tem de o terminar (kill -9 +
    waitpid) para não deixar zombies."""
    pid = os.fork()
    if pid == 0:
        try:
            time.sleep(30)
        finally:
            os._exit(0)
    time.sleep(0.05)                            # dar tempo ao /proc/<pid>/stat existir
    identity = _proc_start_identity(pid)
    return pid, identity


def _reap_dead(pid: int) -> None:
    try:
        os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    try:
        os.waitpid(pid, 0)
    except ChildProcessError:
        pass


class TestWorkerIdentity(unittest.TestCase):
    """§3/§7: PID sozinho não basta (reciclável) — starttime de /proc confirma
    que é o MESMO processo que criou o lock."""

    def test_alive_worker_with_matching_identity_is_alive(self):
        pid, identity = _spawn_dummy_worker()
        try:
            self.assertTrue(_worker_alive(pid, identity))
        finally:
            _reap_dead(pid)

    def test_dead_pid_is_not_alive(self):
        pid, identity = _spawn_dummy_worker()
        _reap_dead(pid)
        self.assertFalse(_worker_alive(pid, identity))

    def test_pid_reuse_simulation_mismatched_identity_is_not_alive(self):
        """Simula reciclagem de PID: processo genuinamente vivo, mas a
        identidade gravada no lock não é a dele (era doutro processo,
        entretanto morto, cujo PID o SO reatribuiu)."""
        pid, real_identity = _spawn_dummy_worker()
        try:
            self.assertFalse(_worker_alive(pid, "0-nao-e-esta-identidade"))
        finally:
            _reap_dead(pid)

    def test_legacy_lock_without_identity_falls_back_to_pid_only(self):
        """Locks pré-M7 (só PID, sem ':'): continuam a funcionar (fail-safe:
        sem identidade gravada, confia só no PID vivo/morto, como antes)."""
        pid, _ = _spawn_dummy_worker()
        try:
            self.assertTrue(_worker_alive(pid, None))
        finally:
            _reap_dead(pid)
        self.assertFalse(_worker_alive(pid, None))

    def test_zero_or_negative_pid_never_alive(self):
        self.assertFalse(_worker_alive(0, None))
        self.assertFalse(_worker_alive(-1, "x"))


class TestLockAcquisition(unittest.TestCase):
    """§7: stale lock recovery — só reclama com prova de morte."""

    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.lock = Path(self.td.name) / "job.worker"

    def tearDown(self):
        self.td.cleanup()

    def test_fresh_lock_acquired_and_contains_pid_and_identity(self):
        self.assertTrue(_acquire_worker_lock(self.lock))
        pid, identity = _read_lock(self.lock)
        self.assertEqual(pid, os.getpid())
        self.assertIsNotNone(identity)

    def test_alive_owner_blocks_second_acquire(self):
        pid, identity = _spawn_dummy_worker()
        try:
            self.lock.write_text(f"{pid}:{identity}")
            self.assertFalse(_acquire_worker_lock(self.lock))   # não duplica
        finally:
            _reap_dead(pid)

    def test_dead_owner_lock_is_reclaimed(self):
        pid, identity = _spawn_dummy_worker()
        _reap_dead(pid)
        self.lock.write_text(f"{pid}:{identity}")
        self.assertTrue(_acquire_worker_lock(self.lock))        # reclama
        new_pid, _ = _read_lock(self.lock)
        self.assertEqual(new_pid, os.getpid())

    def test_pid_reused_lock_is_reclaimed_not_mistaken_for_alive(self):
        """O caso mais perigoso do §17: um processo novo, genuinamente vivo,
        tem o MESMO pid que o worker morto tinha — sem a identidade, seria
        tratado como vivo e nunca reclamado."""
        pid, _ = _spawn_dummy_worker()
        try:
            self.lock.write_text(f"{pid}:0-identidade-de-outro-processo-morto")
            self.assertTrue(_acquire_worker_lock(self.lock))
        finally:
            _reap_dead(pid)

    def test_legacy_pid_only_lock_still_honoured(self):
        pid, _ = _spawn_dummy_worker()
        try:
            self.lock.write_text(str(pid))               # formato pré-M7
            self.assertFalse(_acquire_worker_lock(self.lock))
        finally:
            _reap_dead(pid)


class TestJobLifecycleRecovery(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.cfg = AgentConfig(state_root=Path(self.td.name) / "state")
        self.cfg.rag_enabled = False
        self.jm = JobManager(self.cfg)
        self.ws = Path(self.td.name) / "workspace"
        self.ws.mkdir()

    def tearDown(self):
        self.td.cleanup()

    def _mk_running_job_with_lock(self, pid: int, identity):
        with mock.patch.object(type(self.jm), "_spawn_worker", lambda self_, tid, env=None: None):
            t = self.jm.submit("job de teste", working_directory=self.ws,
                               surface="hack", forced_cap="SECURITY")
        t.status = TaskState.RUNNING
        t.steps = [Step(n=1, description="passo em curso", status=StepStatus.RUNNING)]
        self.jm.tm.store.save(t)
        lock = self.cfg.tasks_dir / f"{t.id}.worker"
        lock.write_text(f"{pid}:{identity or ''}")
        return t

    # -- 4/6: worker já morto antes do cancel / kill -9 ----------------------
    def test_show_resolves_dead_worker_to_failed_not_running_forever(self):
        pid, identity = _spawn_dummy_worker()
        _reap_dead(pid)
        t = self._mk_running_job_with_lock(pid, identity)
        s = self.jm.show(t.id)
        self.assertEqual(s["status"], "FAILED")
        self.assertTrue(s["worker_lost"])
        self.assertFalse((self.cfg.tasks_dir / f"{t.id}.worker").is_file())  # lock libertado

    def test_cancel_on_dead_worker_resolves_to_failed_not_cancelled(self):
        """§5: causa distinguível — nunca CANCELLED se a task nunca observou
        o sinal (morreu por outra razão antes)."""
        pid, identity = _spawn_dummy_worker()
        _reap_dead(pid)
        t = self._mk_running_job_with_lock(pid, identity)
        result = self.jm.cancel(t.id)
        self.assertEqual(result.status.value, "FAILED")
        self.assertNotEqual(result.status.value, "CANCELLED")

    def test_kill_minus_9_real_worker_is_detected_and_resolved(self):
        """§6/§14-C: reprodução real de kill -9 num worker vivo."""
        pid, identity = _spawn_dummy_worker()
        t = self._mk_running_job_with_lock(pid, identity)
        self.assertEqual(self.jm.show(t.id)["status"], "RUNNING")   # worker ainda vivo
        _reap_dead(pid)                                              # kill -9 real
        s = self.jm.show(t.id)
        self.assertEqual(s["status"], "FAILED")
        self.assertTrue(s["worker_lost"])

    # -- 3: cancel cooperativo continua a funcionar com worker vivo ---------
    def test_cooperative_cancel_unaffected_when_worker_alive(self):
        pid, identity = _spawn_dummy_worker()
        try:
            t = self._mk_running_job_with_lock(pid, identity)
            result = self.jm.cancel(t.id)
            # RUNNING com worker vivo: cancel() do TaskManager só grava o sinal
            # cooperativo (o worker é que transita ao observá-lo); não é worker_lost.
            self.assertEqual(result.status.value, "RUNNING")
            self.assertEqual(self.jm.tm.read_control(t.id), "cancel")
        finally:
            _reap_dead(pid)

    # -- 8/10: retry safety — worker_lost nunca se auto-retoma ---------------
    def test_worker_lost_never_auto_resumes_or_retries(self):
        pid, identity = _spawn_dummy_worker()
        _reap_dead(pid)
        t = self._mk_running_job_with_lock(pid, identity)
        self.jm.show(t.id)                        # resolve para FAILED
        with mock.patch.object(type(self.jm), "_spawn_worker",
                               lambda self_, tid, env=None: (_ for _ in ()).throw(
                                   AssertionError("não devia relançar worker"))):
            r = self.jm.resume(t.id)
        self.assertEqual(r.status.value, "FAILED")   # resume recusa (não é PAUSED)

    def test_cli_resume_worker_lost_does_not_claim_relaunch(self):
        """Audit 2026-09-28: `ai job resume` imprimia «FAILED (worker relançado)»
        sem worker algum; worker_lost tem de dizer que não foi relançado."""
        import contextlib
        import io
        from agent import jobs as jobs_mod
        pid, identity = _spawn_dummy_worker()
        _reap_dead(pid)
        t = self._mk_running_job_with_lock(pid, identity)
        for cmd in ("resume", "approve"):
            out = io.StringIO()
            with mock.patch.object(jobs_mod, "AgentConfig", return_value=self.cfg), \
                 mock.patch.object(JobManager, "_spawn_worker",
                                   lambda self_, tid, env=None: self.fail("relançou")), \
                 mock.patch.object(JobManager, "_spawn_worker_env",
                                   lambda self_, tid, env: self.fail("relançou")), \
                 contextlib.redirect_stdout(out):
                self.assertEqual(jobs_mod.main([cmd, t.id]), 0)
            linha = out.getvalue()
            self.assertIn("FAILED", linha)
            self.assertNotIn("(worker relançado)", linha)
            self.assertIn("NÃO relançado", linha)
            self.assertIn("resubmeta", linha)

    def test_cli_resume_paused_reports_relaunch(self):
        import contextlib
        import io
        from agent import jobs as jobs_mod
        with mock.patch.object(JobManager, "_spawn_worker", lambda self_, tid, env=None: None):
            t = self.jm.submit("job pausável", working_directory=self.ws)
        self.jm.pause(t.id)
        lancados, out = [], io.StringIO()
        with mock.patch.object(jobs_mod, "AgentConfig", return_value=self.cfg), \
             mock.patch.object(JobManager, "_spawn_worker",
                               lambda self_, tid, env=None: lancados.append(tid)), \
             contextlib.redirect_stdout(out):
            jobs_mod.main(["resume", t.id])
        self.assertEqual(lancados, [t.id])
        self.assertIn("(worker relançado)", out.getvalue())

    # -- 12/15: estado terminal inequívoco, nunca fake success ---------------
    def test_worker_lost_is_terminal_and_never_completed(self):
        pid, identity = _spawn_dummy_worker()
        _reap_dead(pid)
        t = self._mk_running_job_with_lock(pid, identity)
        s = self.jm.show(t.id)
        self.assertNotEqual(s["status"], "COMPLETED")
        self.assertEqual(self.jm.tm.get(t.id).status.terminal, True)

    # -- 13: event log regista job.worker_lost -------------------------------
    def test_worker_lost_emits_event(self):
        pid, identity = _spawn_dummy_worker()
        _reap_dead(pid)
        t = self._mk_running_job_with_lock(pid, identity)
        self.jm.show(t.id)
        events = [e.get("event") for e in self.jm.tm.events(t.id)]
        self.assertIn("job.worker_lost", events)

    # -- 16: recuperação não vaza informação sensível ------------------------
    def test_worker_lost_message_has_no_request_content(self):
        pid, identity = _spawn_dummy_worker()
        _reap_dead(pid)
        with mock.patch.object(type(self.jm), "_spawn_worker", lambda self_, tid, env=None: None):
            t = self.jm.submit("segredo-super-secreto-nao-deve-vazar-AKIA1234567890ABCD",
                               working_directory=self.ws)
        t.status = TaskState.RUNNING
        self.jm.tm.store.save(t)
        (self.cfg.tasks_dir / f"{t.id}.worker").write_text(f"{pid}:{identity or ''}")
        self.jm.show(t.id)
        errs = " ".join(self.jm.tm.get(t.id).errors)
        self.assertNotIn("segredo-super-secreto", errs)
        self.assertNotIn("AKIA1234567890ABCD", errs)

    # -- 9: lock release em todos os caminhos --------------------------------
    def test_list_also_releases_stale_lock(self):
        pid, identity = _spawn_dummy_worker()
        _reap_dead(pid)
        t = self._mk_running_job_with_lock(pid, identity)
        jobs = self.jm.list()
        self.assertIn(t.id, [j.id for j in jobs])
        self.assertEqual([j for j in jobs if j.id == t.id][0].status.value, "FAILED")
        self.assertFalse((self.cfg.tasks_dir / f"{t.id}.worker").is_file())

    # -- 14: um job seguinte não é contaminado pelo anterior -----------------
    def test_subsequent_job_unaffected_by_previous_worker_loss(self):
        pid, identity = _spawn_dummy_worker()
        _reap_dead(pid)
        t1 = self._mk_running_job_with_lock(pid, identity)
        self.jm.show(t1.id)                        # resolve t1 para FAILED, liberta lock
        with mock.patch.object(type(self.jm), "_spawn_worker", lambda self_, tid, env=None: None):
            t2 = self.jm.submit("job seguinte, limpo", working_directory=self.ws)
        lock2 = self.cfg.tasks_dir / f"{t2.id}.worker"
        self.assertFalse(lock2.is_file())           # submit não cria lock (só o worker real cria)
        self.assertTrue(_acquire_worker_lock(lock2))  # novo job adquire o SEU lock sem obstáculo
        pid2, _ = _read_lock(lock2)
        self.assertEqual(pid2, os.getpid())
        lock2.unlink()

    # -- 2: falha normal (não worker_lost) continua distinguível -------------
    def test_normal_failure_is_not_marked_worker_lost(self):
        import agent.runtime as rt_mod

        def acao(llm, request, plan, registry, history, **kw):
            raise RuntimeError("falha normal do modelo/tool")

        with mock.patch.object(type(self.jm), "_spawn_worker", lambda self_, tid, env=None: None):
            t = self.jm.submit("job que falha a sério", working_directory=self.ws)
        orig = (rt_mod.make_plan, rt_mod.next_action)
        rt_mod.make_plan = lambda llm, request, context: ["passo"]
        rt_mod.next_action = acao
        try:
            self.jm.run_worker(t.id)
        finally:
            rt_mod.make_plan, rt_mod.next_action = orig
        s = self.jm.show(t.id)
        self.assertEqual(s["status"], "FAILED")
        self.assertFalse(s["worker_lost"])
        self.assertFalse(any("worker_lost:" in e for e in self.jm.tm.get(t.id).errors))

    # -- 1: conclusão normal continua limpa -----------------------------------
    def test_normal_completion_has_no_worker_lost_markers(self):
        import agent.runtime as rt_mod
        actions = iter([{"thought": "fim", "done": True, "result": "ok"}])
        orig = (rt_mod.make_plan, rt_mod.next_action)
        rt_mod.make_plan = lambda llm, request, context: ["passo único"]
        rt_mod.next_action = lambda llm, request, plan, registry, history, **kw: next(actions)
        try:
            with mock.patch.object(type(self.jm), "_spawn_worker", lambda self_, tid, env=None: None):
                t = self.jm.submit("job simples", working_directory=self.ws)
            self.assertEqual(self.jm.run_worker(t.id), 0)
        finally:
            rt_mod.make_plan, rt_mod.next_action = orig
        s = self.jm.show(t.id)
        self.assertEqual(s["status"], "COMPLETED")
        self.assertFalse(s["worker_lost"])
        self.assertIsNone(s["stale_seconds"])

    # -- 8: heartbeat stale (informativo, nunca falha a task sozinho) --------
    def test_stale_progress_reported_but_never_auto_fails_alive_worker(self):
        pid, identity = _spawn_dummy_worker()
        try:
            t = self._mk_running_job_with_lock(pid, identity)
            task_path = self.cfg.tasks_dir / f"{t.id}.json"
            old = time.time() - STALE_PROGRESS_WARN_S - 60
            os.utime(task_path, (old, old))
            s = self.jm.show(t.id)
            self.assertEqual(s["status"], "RUNNING")     # nunca auto-falha um worker vivo
            self.assertIsNotNone(s["stale_seconds"])
            self.assertGreaterEqual(s["stale_seconds"], STALE_PROGRESS_WARN_S)
        finally:
            _reap_dead(pid)

    def test_stale_not_reported_when_worker_lost_already_resolved(self):
        pid, identity = _spawn_dummy_worker()
        _reap_dead(pid)
        t = self._mk_running_job_with_lock(pid, identity)
        task_path = self.cfg.tasks_dir / f"{t.id}.json"
        old = time.time() - STALE_PROGRESS_WARN_S - 60
        os.utime(task_path, (old, old))
        s = self.jm.show(t.id)
        self.assertTrue(s["worker_lost"])
        self.assertIsNone(s["stale_seconds"])          # não duplica o aviso: já é FAILED


class TestRenderShowsRecoveryState(unittest.TestCase):
    def test_render_flags_worker_lost(self):
        from agent.jobs import _render
        job = {"job_id": "x", "status": "FAILED", "title": "t", "progress": "0/10 passos",
              "worker_lost": True, "stale_seconds": None}
        out = _render(job)
        self.assertIn("WORKER LOST", out)

    def test_render_flags_stale_progress(self):
        from agent.jobs import _render
        job = {"job_id": "x", "status": "RUNNING", "title": "t", "progress": "1/10 passos",
              "worker_lost": False, "stale_seconds": 900}
        out = _render(job)
        self.assertIn("sem progresso", out)

    def test_render_clean_when_healthy(self):
        from agent.jobs import _render
        job = {"job_id": "x", "status": "RUNNING", "title": "t", "progress": "1/10 passos",
              "worker_lost": False, "stale_seconds": None}
        out = _render(job)
        self.assertNotIn("WORKER LOST", out)
        self.assertNotIn("sem progresso", out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
