"""M37.2: dois resíduos de execução.

CE-1  Dois papéis de equipa (ou dois processos) no MESMO alvo preparavam a
      transacção a partir do mesmo `previous_sha256`; se o segundo morria
      antes de executar, a reconciliação via conteúdo de outro escritor e
      atribuía UNKNOWN por uma corrida interna. Agora `write_file`/`delete`
      correm sob `agent.effect_lock` (mutex + flock por alvo resolvido), da
      classificação ao commit. Alvos diferentes não se esperam.

W5    `JobManager._resolve_if_worker_lost` fecha já uma compensação em voo
      pelo MESMO `simulation.reconcile_rollback` do resume: CONFIRMED só com
      o estado esperado observado, senão UNKNOWN; nunca repete a compensação.
"""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import types
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest import mock

from agent import effect_lock as el
from agent import simulation as sim
from agent import team as team_mod
from agent.config import AgentConfig
from agent.contracts import Autonomy, Step, StepStatus, Task, TaskState
from agent.jobs import JobManager, _proc_start_identity
from agent.logging import EventLog
from agent.policy import PolicyEngine
from agent.runtime import AgentRuntime
from agent.team import TeamCoordinator
from agent.tools import ToolContext, build_registry
from tests.test_m36_3a_recovery import _Base, _TeamBase

ROOT = Path(__file__).resolve().parents[1]


def _write(path, content, thought="escrever"):
    return {"tool": "write_file", "args": {"path": path, "content": content}, "thought": thought}


# ---------------------------------------------------------------------------
# helper
# ---------------------------------------------------------------------------
class TestEffectLockHelper(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.root = Path(self.td.name)
        self.wd = self.root / "wd"
        self.wd.mkdir()
        self.dir = self.root / "locks"
        self.ctx = ToolContext(self.wd, 30)

    def tearDown(self):
        self.td.cleanup()

    def test_nao_mutante_e_caminho_fora_nao_trancam(self):
        with el.effect_lock(self.dir, "read_file", {"path": "a.txt"}, self.ctx) as alvo:
            self.assertIsNone(alvo)
        with el.effect_lock(self.dir, "write_file", {"path": "../fora.txt"}, self.ctx) as alvo:
            self.assertIsNone(alvo)
        self.assertFalse(self.dir.exists())

    def test_alvo_canonico_symlink_e_relativo_partilham_lock(self):
        (self.wd / "real.txt").write_text("x")
        (self.wd / "link.txt").symlink_to(self.wd / "real.txt")
        a = el.effect_target("write_file", {"path": "link.txt"}, self.ctx)
        b = el.effect_target("delete", {"path": "./sub/../real.txt"}, self.ctx)
        self.assertEqual(a, b)
        self.assertEqual(a, str((self.wd / "real.txt").resolve()))

    def test_reentrante_na_mesma_thread(self):
        with el.effect_lock(self.dir, "write_file", {"path": "a.txt"}, self.ctx):
            with el.effect_lock(self.dir, "delete", {"path": "a.txt"}, self.ctx) as alvo:
                self.assertIsNotNone(alvo)

    def _filho_segura(self, path):
        filho = textwrap.dedent(f"""
            import sys, time
            from pathlib import Path
            from agent import effect_lock as el
            from agent.tools import ToolContext
            with el.effect_lock(Path({str(self.dir)!r}), "write_file", {{"path": {path!r}}},
                                ToolContext(Path({str(self.wd)!r}), 30)):
                print("LOCKED", flush=True)
                time.sleep(60)
        """)
        p = subprocess.Popen([sys.executable, "-c", filho], cwd=ROOT, stdout=subprocess.PIPE,
                             env=dict(os.environ, PYTHONPATH=str(ROOT)))
        self.addCleanup(lambda: (p.poll() is None and p.kill(), p.wait()))
        self.assertEqual(p.stdout.readline().strip(), b"LOCKED")
        return p

    def _tentar(self, path):
        feito = threading.Event()

        def alvo():
            with el.effect_lock(self.dir, "write_file", {"path": path}, self.ctx):
                feito.set()
        th = threading.Thread(target=alvo, daemon=True)
        th.start()
        return feito, th

    def test_cross_process_serializa_e_sigkill_liberta(self):
        filho = self._filho_segura("a.txt")
        feito, th = self._tentar("a.txt")
        self.assertFalse(feito.wait(0.5), "outro processo detém o alvo: tem de esperar")
        os.kill(filho.pid, signal.SIGKILL)
        filho.wait()
        self.assertTrue(feito.wait(5), "o kernel liberta o flock quando o dono morre")
        th.join(5)

    def test_cross_process_alvo_diferente_nao_espera(self):
        self._filho_segura("a.txt")
        feito, th = self._tentar("b.txt")
        self.assertTrue(feito.wait(5))
        th.join(5)


# ---------------------------------------------------------------------------
# CE-1 na equipa
# ---------------------------------------------------------------------------
class TestTeamMesmoAlvo(_TeamBase):

    def _dois_papeis(self, accoes: dict, espiao_factory):
        """Os dois papéis passam `next_action` ao mesmo tempo (barreira) e só
        então disputam o alvo: é a janela da corrida CE-1."""
        barreira = threading.Barrier(len(accoes), timeout=10)
        seq = {k: [v] for k, v in accoes.items()}

        def fake(llm, request, plan_, registry, history, *a, **kw):
            acts = seq.get(self._papel(request), [])
            if acts:
                barreira.wait()
                return acts.pop(0)
            return {"done": True, "result": "fim"}

        team_mod.next_action = fake
        runtime = self._team_runtime()
        t = self._team_task()
        self.store = runtime.store
        spec = runtime.registry.get("write_file")
        real = spec.run
        spec.run = espiao_factory(runtime, t, real)
        self.addCleanup(setattr, spec, "run", real)
        log = EventLog(self.cfg.logs_dir, t.id)
        coord = TeamCoordinator(runtime, log)
        erros = []

        def papel(nome):
            try:
                coord._run_role(t, log, role=nome, capability="CODING", focus=nome.lower(),
                                history=[], budget=1)
            except Exception as e:  # noqa: BLE001
                erros.append(e)

        ths = [threading.Thread(target=papel, args=(nome,)) for nome in accoes]
        for th in ths:
            th.start()
        for th in ths:
            th.join(30)
        self.assertEqual(erros, [])
        return t, runtime

    def _contador(self, dormir=0.2):
        estado = {"activos": 0, "max": 0, "ordem": []}
        lock = threading.Lock()

        def factory(runtime, t, real):
            def espiao(args, ctx):
                with lock:
                    estado["activos"] += 1
                    estado["max"] = max(estado["max"], estado["activos"])
                time.sleep(dormir)
                try:
                    return real(args, ctx)
                finally:
                    with lock:
                        estado["activos"] -= 1
                        estado["ordem"].append(args["content"])
            return espiao
        return estado, factory

    def test_mesmo_ficheiro_sem_sobreposicao_e_hashes_encadeados(self):
        (self.wd / "a.txt").write_text("base")
        estado, factory = self._contador()
        t, runtime = self._dois_papeis({"SPECIALIST": _write("a.txt", "do especialista"),
                                        "RESEARCHER": _write("a.txt", "do investigador")},
                                       factory)
        self.assertEqual(estado["max"], 1, "duas escritas no mesmo alvo sobrepuseram-se")
        disco = runtime.store.load(t.id)
        self.assertEqual(len(disco.steps), 2)
        self.assertEqual(sorted(s.n for s in disco.steps), [1, 2])
        for s in disco.steps:
            self.assertEqual(s.status, StepStatus.DONE)
            self.assertTrue(s.transaction["committed"])
            self.assertTrue(s.transaction["verification"]["ok"])
        # quem executou primeiro é o anterior de quem executou depois
        por_conteudo = {s.args["content"]: s for s in disco.steps}
        primeiro = por_conteudo[estado["ordem"][0]]
        segundo = por_conteudo[estado["ordem"][1]]
        import hashlib
        self.assertEqual(primeiro.transaction["previous_sha256"],
                         hashlib.sha256(b"base").hexdigest())
        self.assertEqual(segundo.transaction["previous_sha256"],
                         primeiro.transaction["intended_sha256"])
        self.assertEqual((self.wd / "a.txt").read_text(), estado["ordem"][1])

    def _segundo_morre(self):
        """O primeiro a executar escreve de facto; o segundo morre dentro de
        `spec.run()` sem tocar no disco. Devolve o estado persistido nesse
        instante, que é o que um SIGKILL deixaria."""
        morto = {}

        def factory(runtime, t, real):
            chamadas = []

            def espiao(args, ctx):
                chamadas.append(args["content"])
                if len(chamadas) == 1:
                    # sem lock, isto dá tempo ao outro papel de preparar a
                    # partir do mesmo anterior; com lock, o outro nem prepara.
                    fim = time.time() + 1.0
                    while time.time() < fim and len(runtime.store.load(t.id).steps) < 2:
                        time.sleep(0.02)
                    return real(args, ctx)
                # morre depois de o outro escritor ter fechado o seu passo
                fim = time.time() + 3.0
                while time.time() < fim and not any(
                        s.status == StepStatus.DONE for s in runtime.store.load(t.id).steps):
                    time.sleep(0.02)
                morto["estado"] = runtime.store.load(t.id).to_dict()
                return True, "", ""
            return espiao

        (self.wd / "a.txt").write_text("base")
        t, runtime = self._dois_papeis({"SPECIALIST": _write("a.txt", "do especialista"),
                                        "RESEARCHER": _write("a.txt", "do investigador")},
                                       factory)
        runtime.store.save(Task.from_dict(morto["estado"]))
        lido = runtime.store.load(t.id)
        log = EventLog(self.cfg.logs_dir, t.id)
        runtime._reconcile_inflight(lido, ToolContext(self.wd, 30), log)
        return runtime.store.load(t.id)

    def test_segundo_escritor_morto_nao_fica_ambiguo(self):
        disco = self._segundo_morre()
        done = [s for s in disco.steps if s.status == StepStatus.DONE]
        voo = [s for s in disco.steps if (s.recovery or {}).get("inflight")]
        self.assertEqual(len(done), 1)
        self.assertEqual(len(voo), 1)
        self.assertEqual(voo[0].recovery["effect"], sim.EFFECT_NOT_APPLIED,
                         voo[0].recovery)
        self.assertEqual((self.wd / "a.txt").read_text(), done[0].args["content"])

    def test_controlo_sem_lock_reproduz_a_ambiguidade(self):
        """Prova de que é o lock que fecha CE-1: sem ele, a mesma sequência
        deixa o segundo passo UNKNOWN (conteúdo de outro escritor)."""
        with mock.patch.object(team_mod, "effect_lock", lambda *a, **k: nullcontext()):
            disco = self._segundo_morre()
        voo = [s for s in disco.steps if (s.recovery or {}).get("inflight")]
        self.assertEqual(voo[0].recovery["effect"], sim.EFFECT_UNKNOWN, voo[0].recovery)

    def test_alvos_diferentes_correm_em_simultaneo(self):
        barreira = threading.Barrier(2, timeout=5)

        def factory(runtime, t, real):
            def espiao(args, ctx):
                barreira.wait()   # só passa se os dois estiverem dentro de run() ao mesmo tempo
                return real(args, ctx)
            return espiao

        t, runtime = self._dois_papeis({"SPECIALIST": _write("a.txt", "A"),
                                        "RESEARCHER": _write("b.txt", "B")}, factory)
        disco = runtime.store.load(t.id)
        self.assertEqual({s.status for s in disco.steps}, {StepStatus.DONE})
        self.assertEqual((self.wd / "a.txt").read_text(), "A")
        self.assertEqual((self.wd / "b.txt").read_text(), "B")

    def test_equipa_e_processo_externo_no_mesmo_alvo(self):
        """Um job noutro processo detém o alvo: o papel espera, não prepara."""
        (self.wd / "a.txt").write_text("base")
        lock_dir = el.lock_dir(self.cfg)
        filho = textwrap.dedent(f"""
            import time
            from pathlib import Path
            from agent import effect_lock as el
            from agent.tools import ToolContext
            with el.effect_lock(Path({str(lock_dir)!r}), "write_file", {{"path": "a.txt"}},
                                ToolContext(Path({str(self.wd)!r}), 30)):
                print("LOCKED", flush=True)
                time.sleep(1.0)
                Path({str(self.wd / 'a.txt')!r}).write_text("externo")
        """)
        p = subprocess.Popen([sys.executable, "-c", filho], cwd=ROOT, stdout=subprocess.PIPE,
                             env=dict(os.environ, PYTHONPATH=str(ROOT)))
        self.addCleanup(p.wait)
        self.assertEqual(p.stdout.readline().strip(), b"LOCKED")
        self._team_script({"SPECIALIST": [_write("a.txt", "da equipa")]})
        runtime = self._team_runtime()
        t = self._correr(runtime, self._team_task())
        import hashlib
        passo = runtime.store.load(t.id).steps[0]
        self.assertEqual(passo.transaction["previous_sha256"], hashlib.sha256(b"externo").hexdigest())
        self.assertEqual((self.wd / "a.txt").read_text(), "da equipa")


# ---------------------------------------------------------------------------
# single-agent
# ---------------------------------------------------------------------------
class TestSingleAgent(_Base):

    def test_escrita_inalterada_e_lock_libertado(self):
        self._script([_write("a.txt", "x"), {"done": True, "result": "fim"}])
        runtime = self._runtime()
        t = runtime.run(self._task())
        passo = runtime.store.load(t.id).steps[0]
        self.assertEqual(passo.status, StepStatus.DONE)
        self.assertTrue(passo.transaction["committed"])
        self.assertTrue(passo.transaction["verification"]["ok"])
        self.assertEqual((self.wd / "a.txt").read_text(), "x")
        # nada ficou preso: outro escritor adquire logo
        feito = threading.Event()
        th = threading.Thread(target=lambda: (el.effect_lock(
            el.lock_dir(self.cfg), "write_file", {"path": "a.txt"},
            ToolContext(self.wd, 30)).__enter__(), feito.set()), daemon=True)
        th.start()
        self.assertTrue(feito.wait(5))

    def test_lock_detido_durante_classificacao_e_run(self):
        """O efeito corre com o alvo trancado: outra thread não entra."""
        self._script([_write("a.txt", "x"), {"done": True, "result": "fim"}])
        runtime = self._runtime()
        spec = runtime.registry.get("write_file")
        real = spec.run
        visto = {}

        def espiao(args, ctx):
            entrou = threading.Event()

            def tenta():
                with el.effect_lock(el.lock_dir(self.cfg), "write_file", {"path": "a.txt"}, ctx):
                    entrou.set()
            th = threading.Thread(target=tenta, daemon=True)
            th.start()
            visto["bloqueado"] = not entrou.wait(0.3)
            out = real(args, ctx)
            visto["th"] = th
            return out

        spec.run = espiao
        self.addCleanup(setattr, spec, "run", real)
        runtime.run(self._task())
        self.assertTrue(visto["bloqueado"])
        visto["th"].join(5)
        self.assertFalse(visto["th"].is_alive())

    def test_simulacao_recusada_solta_o_alvo_antes_da_recuperacao(self):
        """A recuperação (replaneamento via LLM, sondas) não corre com o alvo
        trancado: nada foi executado, outro escritor não tem de esperar."""
        self._script([_write("a.txt", "x"), {"done": True, "result": "fim"}])
        runtime = self._runtime()
        visto = {}

        def recuperacao(task, step, **kw):
            feito = threading.Event()
            threading.Thread(target=lambda: (el.effect_lock(
                el.lock_dir(self.cfg), "write_file", {"path": "a.txt"},
                ToolContext(self.wd, 30)).__enter__(), feito.set()), daemon=True).start()
            visto["livre"] = feito.wait(2)

        recusa = sim.SimulationResult(operation="write_file", ok=False, warnings=["recusado"])
        with mock.patch.object(sim, "simulate_step", return_value=recusa), \
                mock.patch.object(runtime, "_on_step_failure", side_effect=recuperacao):
            runtime.run(self._task())
        self.assertTrue(visto["livre"], "alvo continuava trancado durante a recuperação")
        self.assertFalse((self.wd / "a.txt").exists())

    def _sigkill(self, depois_da_escrita: bool):
        """Processo real com o runtime single-agent morto por SIGKILL dentro
        de `spec.run()`, antes ou depois da escrita real."""
        (self.wd / "a.txt").write_text("base")
        t = self._task()
        filho = textwrap.dedent(f"""
            import os, signal
            from pathlib import Path
            os.environ["AI_MEMORY"] = "0"; os.environ["AI_DOCUMENTS"] = "0"
            from agent import runtime as rt
            from agent.config import AgentConfig
            from agent.contracts import Task
            cfg = AgentConfig(state_root=Path({str(self.cfg.state_root)!r}))
            cfg.mcp_enabled = False; cfg.rag_enabled = False; cfg.ensure()
            rt.make_plan = lambda llm, request, context: ["passo"]
            seq = [{{"tool": "write_file", "args": {{"path": "a.txt", "content": "novo"}},
                    "thought": "escrever"}}]
            rt.next_action = lambda *a, **k: seq.pop(0) if seq else {{"done": True, "result": "fim"}}
            runtime = rt.AgentRuntime(cfg, lambda s, d: True)
            spec = runtime.registry.get("write_file")
            real = spec.run
            def espiao(args, ctx):
                if {depois_da_escrita!r}:
                    real(args, ctx)
                os.kill(os.getpid(), signal.SIGKILL)
            spec.run = espiao
            runtime.run(Task(request="faz", working_directory={str(self.wd)!r}, id={t.id!r}))
        """)
        p = subprocess.run([sys.executable, "-c", filho], cwd=ROOT, capture_output=True,
                           env=dict(os.environ, PYTHONPATH=str(ROOT)), timeout=120)
        self.assertEqual(p.returncode, -signal.SIGKILL, p.stderr.decode()[-800:])
        # o lock morreu com o processo
        feito = threading.Event()
        threading.Thread(target=lambda: (el.effect_lock(
            el.lock_dir(self.cfg), "write_file", {"path": "a.txt"},
            ToolContext(self.wd, 30)).__enter__(), feito.set()), daemon=True).start()
        self.assertTrue(feito.wait(5), "flock não foi libertado pelo SIGKILL")
        runtime = self._runtime()
        lido = runtime.store.load(t.id)
        self.assertEqual(lido.steps[-1].status, StepStatus.RUNNING)
        runtime._reconcile_inflight(lido, ToolContext(self.wd, 30), EventLog(self.cfg.logs_dir, t.id))
        return runtime.store.load(t.id).steps[-1]

    def test_sigkill_antes_da_escrita(self):
        passo = self._sigkill(False)
        self.assertEqual(passo.status, StepStatus.FAILED)
        self.assertEqual(passo.recovery["effect"], sim.EFFECT_NOT_APPLIED)
        self.assertEqual((self.wd / "a.txt").read_text(), "base")

    def test_sigkill_depois_da_escrita(self):
        passo = self._sigkill(True)
        self.assertEqual(passo.status, StepStatus.FAILED)
        self.assertEqual(passo.recovery["effect"], sim.EFFECT_APPLIED)
        self.assertEqual((self.wd / "a.txt").read_text(), "novo")


# ---------------------------------------------------------------------------
# W5: worker_lost com compensação em voo
# ---------------------------------------------------------------------------
class _Crash(Exception):
    pass


def _spawn_dead():
    pid = os.fork()
    if pid == 0:
        os._exit(0)
    identity = _proc_start_identity(pid)
    os.waitpid(pid, 0)
    return pid, identity


class TestWorkerLostRollback(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.root = Path(self.td.name)
        self.wd = self.root / "wd"
        self.wd.mkdir()
        self.cfg = AgentConfig(state_root=self.root / "state")
        self.cfg.rag_enabled = False
        self.jm = JobManager(self.cfg)
        self.reg = build_registry()
        self.ctx = ToolContext(self.wd, 30)

    def tearDown(self):
        self.td.cleanup()

    def _job_com_escrita(self):
        with mock.patch.object(type(self.jm), "_spawn_worker", lambda s, tid, env=None: None):
            t = self.jm.submit("faz", working_directory=str(self.wd))
        (self.wd / "a.txt").write_text("original")
        spec = self.reg["write_file"]
        args = {"path": "a.txt", "content": "novo"}
        cls = sim.classify_transaction(spec, args, self.ctx)
        step = Step(n=1, description="", tool="write_file", args=args)
        step.transaction = sim.prepare_transaction(
            step, sim.simulate_step(spec, args, self.ctx), cls, spec=spec, args=args, ctx=self.ctx)
        ok, _, _ = spec.run(args, self.ctx)
        sim.mark_committed(step, spec, args, self.ctx, executed_ok=ok)
        step.status, step.ok = StepStatus.FAILED, False
        t.steps = [step]
        t.status = TaskState.RUNNING
        self.jm.tm.store.save(t)
        return t

    def _compensa(self, t, persist, registry=None):
        return sim.rollback_transaction(
            t.steps[0], registry=registry or self.reg, tctx=self.ctx, policy=PolicyEngine(),
            autonomy=Autonomy.STANDARD, wd=self.wd, task=None,
            confirm=lambda s, d: True, persist=persist)

    def _crash_na_gravacao(self, t, n):
        chamadas = []

        def persist():
            chamadas.append(1)
            if len(chamadas) == n:
                raise _Crash
            self.jm.tm.store.save(t)
        return persist

    def _perder_worker(self, t, pid=None, identity=None):
        if pid is None:
            pid, identity = _spawn_dead()
        (self.cfg.tasks_dir / f"{t.id}.worker").write_text(f"{pid}:{identity or ''}")
        self.jm.show(t.id)
        return self.jm.tm.get(t.id)

    def _eventos(self, t):
        return [e for e in EventLog(self.cfg.logs_dir, t.id).read()
                if e.get("event") == "recovery.inflight_rollback"]

    def test_efeito_feito_fecha_confirmed_por_observacao(self):
        t = self._job_com_escrita()
        with self.assertRaises(_Crash):
            self._compensa(t, self._crash_na_gravacao(t, 2))
        self.assertEqual(self.jm.tm.get(t.id).steps[0].transaction["rollback"]["status"], "RUNNING")
        lido = self._perder_worker(t)
        rb = lido.steps[0].transaction["rollback"]
        self.assertEqual(rb["status"], "CONFIRMED")
        self.assertEqual(rb["verified_by"], "recovery:observed_state")
        self.assertTrue(rb["inflight"])
        self.assertEqual(lido.steps[0].transaction["rollback_status"], "ok")
        self.assertEqual(lido.status, TaskState.FAILED)
        self.assertTrue(lido.worker_lost())
        self.assertEqual(lido.context["execution_outcome"]["state"], "UNKNOWN")
        ev = self._eventos(t)
        self.assertEqual(len(ev), 1)
        self.assertEqual(ev[0]["state"], "CONFIRMED")
        self.assertEqual(ev[0]["cause"], "worker_lost")

    def test_intencao_sem_efeito_fica_unknown_e_nao_repete(self):
        t = self._job_com_escrita()
        real = self.reg["write_file"].run

        def morre(*a, **k):
            raise _Crash
        self.reg["write_file"].run = morre
        try:
            with self.assertRaises(_Crash):
                self._compensa(t, lambda: self.jm.tm.store.save(t))
        finally:
            self.reg["write_file"].run = real
        with mock.patch.object(sim, "rollback_transaction",
                               side_effect=AssertionError("compensação repetida")):
            lido = self._perder_worker(t)
        rb = lido.steps[0].transaction["rollback"]
        self.assertEqual(rb["status"], "UNKNOWN")
        self.assertNotEqual(rb["status"], "CONFIRMED")
        self.assertEqual(lido.steps[0].transaction["rollback_status"], "unknown")
        self.assertEqual((self.wd / "a.txt").read_text(), "novo")   # nunca reexecutado

    def test_alvo_adulterado_nao_confirma(self):
        t = self._job_com_escrita()
        with self.assertRaises(_Crash):
            self._compensa(t, self._crash_na_gravacao(t, 2))
        (self.wd / "a.txt").write_text("outro escritor")
        lido = self._perder_worker(t)
        self.assertEqual(lido.steps[0].transaction["rollback"]["status"], "UNKNOWN")
        self.assertEqual((self.wd / "a.txt").read_text(), "outro escritor")

    def test_workspace_da_task_e_o_observado(self):
        """O ToolContext é o do workspace da task, não o cwd do processo."""
        t = self._job_com_escrita()
        with self.assertRaises(_Crash):
            self._compensa(t, self._crash_na_gravacao(t, 2))
        antes = os.getcwd()
        os.chdir(self.root)
        try:
            lido = self._perder_worker(t)
        finally:
            os.chdir(antes)
        self.assertEqual(lido.steps[0].transaction["rollback"]["status"], "CONFIRMED")

    def test_idempotente_e_sem_compensacao_nada_muda(self):
        t = self._job_com_escrita()
        lido = self._perder_worker(t)
        self.assertEqual(lido.steps[0].transaction.get("rollback_status", ""), "")
        self.assertEqual(self._eventos(t), [])
        self.jm.show(t.id)
        self.assertEqual(self.jm.tm.get(t.id).to_dict(), lido.to_dict())

    def test_sigkill_real_do_worker_durante_a_compensacao(self):
        """O worker real morre por SIGKILL depois do efeito da compensação e
        antes do registo final; `show` detecta worker_lost e fecha já."""
        t = self._job_com_escrita()
        filho = textwrap.dedent(f"""
            import os, signal
            from pathlib import Path
            from agent import simulation as sim
            from agent.config import AgentConfig
            from agent.contracts import Autonomy
            from agent.jobs import _proc_start_identity
            from agent.persistence import TaskStore
            from agent.policy import PolicyEngine
            from agent.tools import ToolContext, build_registry
            cfg = AgentConfig(state_root=Path({str(self.cfg.state_root)!r}))
            (cfg.tasks_dir / {t.id + '.worker'!r}).write_text(
                f"{{os.getpid()}}:{{_proc_start_identity(os.getpid()) or ''}}")
            store = TaskStore(cfg.tasks_dir)
            task = store.load({t.id!r})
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
        p = subprocess.run([sys.executable, "-c", filho], cwd=ROOT, capture_output=True,
                           env=dict(os.environ, PYTHONPATH=str(ROOT)), timeout=60)
        self.assertEqual(p.returncode, -signal.SIGKILL, p.stderr.decode()[-500:])
        self.assertEqual(self.jm.tm.get(t.id).steps[0].transaction["rollback"]["status"], "RUNNING")
        self.jm.show(t.id)
        lido = self.jm.tm.get(t.id)
        self.assertTrue(lido.worker_lost())
        self.assertFalse((self.cfg.tasks_dir / f"{t.id}.worker").exists())
        self.assertEqual(lido.steps[0].transaction["rollback"]["status"], "CONFIRMED")
        self.assertEqual((self.wd / "a.txt").read_text(), "original")


if __name__ == "__main__":
    unittest.main()
