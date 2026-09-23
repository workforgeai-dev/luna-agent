"""M36.4: o rollback de `simulation.rollback_transaction` no MESMO registo
durável do passo (`step.transaction`, ledger M18), com write-ahead da
intenção, confirmação só por observação do estado e recuperação das janelas
de crash sem afirmar rollback sem prova.

Janelas:
    W0  crash antes do write-ahead          -> nada registado, nada afirmado
    W1  intenção gravada, compensação não   -> UNKNOWN (estado não é o anterior)
    W2  compensação feita, fim não gravado  -> CONFIRMED por observação
    W3  fim gravado                         -> CONFIRMED tal como ficou
"""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import tempfile
import textwrap
import types
import unittest
from pathlib import Path

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

from agent import simulation as sim                              # noqa: E402
from agent.contracts import Autonomy, Step, StepStatus, Task    # noqa: E402
from agent.persistence import TaskStore                          # noqa: E402
from agent.policy import PolicyEngine                            # noqa: E402
from agent.runtime import AgentRuntime                           # noqa: E402
from agent.tools import ToolContext, build_registry              # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


class _Crash(Exception):
    pass


class _Base(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.root = Path(self.td.name)
        self.wd = self.root / "wd"
        self.wd.mkdir()
        self.reg = build_registry()
        self.ctx = ToolContext(self.wd, 30)
        self.policy = PolicyEngine()
        self.store = TaskStore(self.root / "tasks")

    def tearDown(self):
        self.td.cleanup()

    def _task_com_escrita(self, path, antes, depois):
        """Task com um `write_file` committed, persistida: o ponto de partida
        de uma compensação."""
        if antes is not None:
            (self.wd / path).write_text(antes)
        spec = self.reg["write_file"]
        args = {"path": path, "content": depois}
        cls = sim.classify_transaction(spec, args, self.ctx)
        step = Step(n=1, description="", tool="write_file", args=args)
        step.transaction = sim.prepare_transaction(
            step, sim.simulate_step(spec, args, self.ctx), cls, spec=spec, args=args, ctx=self.ctx)
        ok, _, _ = spec.run(args, self.ctx)
        sim.mark_committed(step, spec, args, self.ctx, executed_ok=ok)
        step.status, step.ok = StepStatus.FAILED, False
        task = Task(request="teste", working_directory=str(self.wd))
        task.steps.append(step)
        self.store.save(task)
        return task

    def _rollback(self, task, persist=None, registry=None):
        return sim.rollback_transaction(
            task.steps[0], registry=registry or self.reg, tctx=self.ctx, policy=self.policy,
            autonomy=Autonomy.STANDARD, wd=self.wd, task=None,
            confirm=lambda s, d: True, persist=persist)


class TestLedger(_Base):
    def test_intencao_persistida_antes_da_compensacao(self):
        task = self._task_com_escrita("a.txt", "original", "novo")
        vistos = []

        def persist():
            rb = task.steps[0].transaction["rollback"]
            vistos.append((rb["status"], (self.wd / "a.txt").read_text()))
            self.store.save(task)

        r = self._rollback(task, persist)
        self.assertTrue(r["rolled_back"])
        # 1.ª gravação: RUNNING com o efeito AINDA por fazer; 2.ª: fechado.
        self.assertEqual(vistos, [("RUNNING", "novo"), ("CONFIRMED", "original")])
        disco = self.store.load(task.id).steps[0].transaction
        self.assertEqual(disco["rollback"]["status"], "CONFIRMED")
        self.assertEqual(disco["rollback"]["verified_by"], "observed_state")
        self.assertEqual(disco["rollback_status"], "ok")

    def test_ok_da_tool_sem_estado_observado_nao_confirma(self):
        task = self._task_com_escrita("a.txt", "original", "novo")
        mentiroso = types.SimpleNamespace(
            name="write_file", run=lambda args, ctx: (True, "escrito", ""))
        orig_get = self.reg.get
        registry = types.SimpleNamespace(
            get=lambda n: mentiroso if n == "write_file" else orig_get(n))
        self.policy.decide = lambda *a, **k: types.SimpleNamespace(decision="ALLOW")
        r = self._rollback(task, registry=registry)
        self.assertFalse(r["rolled_back"])
        txn = task.steps[0].transaction
        self.assertEqual(txn["rollback"]["status"], "UNVERIFIED")
        self.assertEqual(txn["rollback_status"], "unverified")
        self.assertEqual((self.wd / "a.txt").read_text(), "novo")

    def test_anterior_nao_capturado_nunca_apaga(self):
        grande = "x" * (sim.COMPENSATION_MAX_CHARS + 10)
        task = self._task_com_escrita("g.txt", grande, "novo")
        self.assertEqual(task.steps[0].transaction["class"], "COMPENSATABLE")
        r = self._rollback(task)
        self.assertFalse(r["rolled_back"])
        self.assertIn("não foi capturado", r["reason"])
        self.assertEqual((self.wd / "g.txt").read_text(), "novo")   # não apagado
        self.assertNotIn("rollback", task.steps[0].transaction)

    def test_anterior_vazio_e_reposto_e_nao_apagado(self):
        task = self._task_com_escrita("v.txt", "", "novo")
        r = self._rollback(task)
        self.assertTrue(r["rolled_back"])
        self.assertTrue((self.wd / "v.txt").exists())
        self.assertEqual((self.wd / "v.txt").read_text(), "")

    def test_ficheiro_novo_confirmado_por_ausencia(self):
        task = self._task_com_escrita("n.txt", None, "novo")
        r = self._rollback(task)
        self.assertTrue(r["rolled_back"])
        self.assertEqual(task.steps[0].transaction["rollback"]["expected"], {"absent": True})


class TestJanelasDeCrash(_Base):
    def _crash_na_gravacao(self, task, n):
        """persist() grava as primeiras n-1 vezes e na n-ésima morre SEM gravar."""
        chamadas = []

        def persist():
            chamadas.append(1)
            if len(chamadas) == n:
                raise _Crash
            self.store.save(task)
        return persist

    def test_w0_sem_intencao_nada_afirmado(self):
        task = self._task_com_escrita("a.txt", "original", "novo")
        recuperada = self.store.load(task.id)
        self.assertIsNone(sim.reconcile_rollback(recuperada.steps[0], self.ctx))
        self.assertEqual(recuperada.steps[0].transaction["rollback_status"], "")

    def test_w1_intencao_sem_efeito_fica_unknown(self):
        task = self._task_com_escrita("a.txt", "original", "novo")
        orig_run = self.reg["write_file"].run
        registry = types.SimpleNamespace(get=self.reg.get)

        def morre(*a, **k):
            raise _Crash

        self.reg["write_file"].run = morre      # morre antes do efeito
        try:
            with self.assertRaises(_Crash):
                self._rollback(task, persist=lambda: self.store.save(task), registry=registry)
        finally:
            self.reg["write_file"].run = orig_run
        recuperada = self.store.load(task.id)
        self.assertEqual(recuperada.steps[0].transaction["rollback"]["status"], "RUNNING")
        rb = sim.reconcile_rollback(recuperada.steps[0], self.ctx)
        self.assertEqual(rb["status"], "UNKNOWN")
        self.assertTrue(rb["inflight"])
        self.assertEqual(recuperada.steps[0].transaction["rollback_status"], "unknown")
        self.assertEqual((self.wd / "a.txt").read_text(), "novo")   # nunca repetido

    def test_w2_efeito_feito_fim_perdido_confirma_por_observacao(self):
        task = self._task_com_escrita("a.txt", "original", "novo")
        with self.assertRaises(_Crash):
            self._rollback(task, persist=self._crash_na_gravacao(task, 2))
        recuperada = self.store.load(task.id)
        self.assertEqual(recuperada.steps[0].transaction["rollback"]["status"], "RUNNING")
        rb = sim.reconcile_rollback(recuperada.steps[0], self.ctx)
        self.assertEqual(rb["status"], "CONFIRMED")
        self.assertEqual(rb["verified_by"], "recovery:observed_state")

    def test_w3_fechado_nao_e_reconciliado(self):
        task = self._task_com_escrita("a.txt", "original", "novo")
        self._rollback(task, persist=lambda: self.store.save(task))
        recuperada = self.store.load(task.id)
        self.assertIsNone(sim.reconcile_rollback(recuperada.steps[0], self.ctx))
        self.assertEqual(recuperada.steps[0].transaction["rollback"]["status"], "CONFIRMED")

    def test_recuperacao_adulterada_nao_confirma(self):
        """W2 com o alvo mexido depois do crash: o registo diz RUNNING, o
        estado não é o anterior, e a recuperação não afirma rollback."""
        task = self._task_com_escrita("a.txt", "original", "novo")
        with self.assertRaises(_Crash):
            self._rollback(task, persist=self._crash_na_gravacao(task, 2))
        (self.wd / "a.txt").write_text("outro escritor")
        rb = sim.reconcile_rollback(self.store.load(task.id).steps[0], self.ctx)
        self.assertEqual(rb["status"], "UNKNOWN")

    def test_sigkill_real_entre_efeito_e_registo(self):
        """O processo que compensa morre por SIGKILL depois do efeito e antes
        da gravação final; outro processo recupera a partir do disco."""
        task = self._task_com_escrita("a.txt", "original", "novo")
        filho = textwrap.dedent(f"""
            import os, signal
            from pathlib import Path
            from agent import simulation as sim
            from agent.contracts import Autonomy
            from agent.persistence import TaskStore
            from agent.policy import PolicyEngine
            from agent.tools import ToolContext, build_registry
            store = TaskStore(Path({str(self.root / 'tasks')!r}))
            task = store.load({task.id!r})
            n = []
            def persist():
                n.append(1)
                if len(n) == 2:
                    os.kill(os.getpid(), signal.SIGKILL)
                store.save(task)
            sim.rollback_transaction(task.steps[0], registry=build_registry(),
                tctx=ToolContext(Path({str(self.wd)!r}), 30), policy=PolicyEngine(),
                autonomy=Autonomy.STANDARD, wd=Path({str(self.wd)!r}), task=None,
                confirm=lambda s, d: True, persist=persist)
        """)
        env = dict(os.environ, PYTHONPATH=str(ROOT))
        p = subprocess.run([sys.executable, "-c", filho], cwd=ROOT, env=env,
                           capture_output=True, timeout=60)
        self.assertEqual(p.returncode, -signal.SIGKILL, p.stderr.decode()[-500:])
        self.assertEqual((self.wd / "a.txt").read_text(), "original")
        recuperada = self.store.load(task.id)
        self.assertEqual(recuperada.steps[0].transaction["rollback"]["status"], "RUNNING")
        self.assertEqual(recuperada.steps[0].transaction["rollback_status"], "pending")
        rb = sim.reconcile_rollback(recuperada.steps[0], self.ctx)
        self.assertEqual(rb["status"], "CONFIRMED")


class TestRuntimeReconcilia(_Base):
    def test_resume_fecha_compensacao_em_voo(self):
        task = self._task_com_escrita("a.txt", "original", "novo")
        with self.assertRaises(_Crash):
            self._rollback(task, persist=TestJanelasDeCrash._crash_na_gravacao(self, task, 2))
        recuperada = self.store.load(task.id)
        eventos = []
        fake = types.SimpleNamespace(registry=self.reg, store=self.store)
        log = types.SimpleNamespace(emit=lambda ev, **f: eventos.append((ev, f)))
        AgentRuntime._reconcile_inflight(fake, recuperada, self.ctx, log)
        disco = self.store.load(task.id).steps[0].transaction
        self.assertEqual(disco["rollback"]["status"], "CONFIRMED")
        self.assertEqual(disco["rollback_status"], "ok")
        self.assertIn("recovery.inflight_rollback", [e for e, _ in eventos])


if __name__ == "__main__":
    unittest.main()
