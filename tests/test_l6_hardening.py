"""L6 hardening (auditoria sobre o L6 commitado em 951301d).

Quatro defeitos reais encontrados pela matriz adversarial, cada um com o teste
que o reproduzia a falhar antes da correcção:

* dois `TaskManager.resume` da mesma task em simultâneo (dois terminais, ou
  job + resume manual) executavam ambos: `duplicate_execution` != 0 fora do
  `jobs`. Agora um `flock` em `<id>.run.lock` cobre leitura + execução; o
  segundo sai com `TaskBusy` sem escrever nada.
* a cabeça `<id>.head` era escrita sem fsync: perdida numa falha de energia,
  um checkpoint antigo reposto voltava a ser OK (anti-replay desligado).
* `TaskManager.list()` omitia tasks rejeitadas em silêncio (sem evento).
* JSON absurdamente profundo rebentava com RecursionError em vez de CORRUPT.
"""
import json
import os
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
from test_l4_5_integrity import _B                                   # noqa: E402

from agent import checkpoint as ckpt                                 # noqa: E402
from agent import persistence                                        # noqa: E402
from agent.contracts import Task, TaskState                          # noqa: E402
from agent.persistence import TaskStore                              # noqa: E402
from agent.runtime import AgentRuntime                               # noqa: E402
from agent.taskmanager import TaskBusy, TaskManager                  # noqa: E402


class ExecucaoUnica(_B):
    """Uma execução por task em toda a máquina, sem sleeps: a corrida é
    sincronizada por eventos/locks, nunca por tempo."""

    def _pausada(self):
        t = self._task(budget="llm_calls=20")
        t.status = TaskState.PAUSED
        self.rt.store.save(t)
        return t

    def test_resume_concorrente_na_mesma_maquina_executa_uma_vez(self):
        t = self._pausada()
        entrou, larga, execucoes = threading.Event(), threading.Event(), []

        def run(self_, task, **kw):
            execucoes.append(task.id)
            entrou.set()
            larga.wait(10)
            return task
        a, b = TaskManager(self.cfg), TaskManager(self.cfg)
        erro = []

        def vencedor():
            try:
                a.resume(t.id, lambda *a_: False)
            except Exception as e:      # noqa: BLE001 - só para o relatar no assert
                erro.append(e)
        with mock.patch.object(AgentRuntime, "run", run):
            th = threading.Thread(target=vencedor)
            th.start()
            self.assertTrue(entrou.wait(10))
            p = Path(self.cfg.tasks_dir) / f"{t.id}.json"
            antes = p.read_bytes()
            with self.assertRaises(TaskBusy):
                b.resume(t.id, lambda *a_: False)
            self.assertEqual(p.read_bytes(), antes)       # o perdedor não escreveu nada
            larga.set()
            th.join(10)
        self.assertEqual(erro, [])
        self.assertEqual(execucoes, [t.id])
        led = [e for e in self.rt.store.load(t.id).context["recovery"] if e["event"] == "resume"]
        self.assertEqual(len(led), 1)

    def test_resume_concorrente_entre_processos_executa_uma_vez(self):
        t = self._pausada()
        base = Path(self.cfg.state_root)
        gate = base / "gate"
        gfd = os.open(gate, os.O_WRONLY | os.O_CREAT)
        self.addCleanup(os.close, gfd)
        import fcntl
        fcntl.flock(gfd, fcntl.LOCK_EX)                    # o filho vencedor fica preso aqui
        code = (
            "import sys,os,fcntl;from pathlib import Path\n"
            "os.environ.update({'AI_MEMORY':'0','AI_RAG':'0','AI_DOCUMENTS':'0'})\n"
            "from agent.config import AgentConfig;from agent.taskmanager import TaskManager\n"
            "from agent.runtime import AgentRuntime\n"
            "base=Path(sys.argv[1]);c=AgentConfig(state_root=base);c.mcp_enabled=c.rag_enabled=False;c.ensure()\n"
            "def run(self,task,**kw):\n"
            "    (base/f'exec.{os.getpid()}').write_text('x');(base/'entrou').write_text(str(os.getpid()))\n"
            "    fd=os.open(base/'gate',os.O_WRONLY);fcntl.flock(fd,fcntl.LOCK_EX);return task\n"
            "AgentRuntime.run=run\n"
            "TaskManager(c).resume(sys.argv[2],lambda *a:False)\n")
        env = dict(os.environ, PYTHONPATH=str(Path(__file__).parent.parent))
        argv = [sys.executable, "-c", code, str(base), t.id]
        p1 = subprocess.Popen(argv, env=env, stderr=subprocess.PIPE)
        self.addCleanup(p1.kill)
        import time
        for _ in range(400):                               # espera por condição, não por tempo
            if (base / "entrou").exists() or p1.poll() is not None:
                break
            time.sleep(0.025)
        if not (base / "entrou").exists():                 # só aqui se pode esperar por p1
            self.fail(p1.communicate(timeout=10)[1].decode()[-400:])
        p2 = subprocess.run(argv, env=env, stderr=subprocess.PIPE, timeout=60)
        self.assertEqual(p2.returncode, 1)
        self.assertIn("TaskBusy", p2.stderr.decode())
        fcntl.flock(gfd, fcntl.LOCK_UN)
        err = p1.communicate(timeout=60)[1].decode()
        self.assertEqual(p1.returncode, 0, err[-400:])
        self.assertEqual(len(list(base.glob("exec.*"))), 1)
        self.assertEqual(self.rt.store.load_checked(t.id)[1], ckpt.OK)

    def test_lock_liberta_se_a_execucao_rebentar(self):
        t = self._pausada()
        tm = TaskManager(self.cfg)
        with mock.patch.object(AgentRuntime, "run", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                tm.resume(t.id, lambda *a: False)
        with mock.patch.object(AgentRuntime, "run", lambda self_, task, **kw: task):
            self.assertIsNotNone(TaskManager(self.cfg).resume(t.id, lambda *a: False))

    def test_outra_thread_da_mesma_instancia_nao_contorna_o_lock(self):
        """sec-review: `_held` por task deixava outra thread da MESMA instância
        entrar sem lock (e a 1.ª a sair libertava o flock com a 2.ª a executar)."""
        t = self._pausada()
        tm = TaskManager(self.cfg)
        entrou, larga, execucoes = threading.Event(), threading.Event(), []

        def run(self_, task, **kw):
            execucoes.append(threading.get_ident())
            entrou.set()
            larga.wait(10)
            return task
        with mock.patch.object(AgentRuntime, "run", run):
            th = threading.Thread(target=lambda: tm.resume(t.id, lambda *a: False))
            th.start()
            self.assertTrue(entrou.wait(10))
            with self.assertRaises(TaskBusy):
                tm.resume(t.id, lambda *a: False)
            larga.set()
            th.join(10)
        self.assertEqual(len(execucoes), 1)

    def test_run_com_objecto_antigo_nao_executa_por_cima_de_estado_novo(self):
        """sec-review: `run(task)` recebe um objecto lido ANTES do lock; se outro
        executor a correu entretanto, correr por cima duplicava a execução."""
        t = self._task()
        self.rt.store.save(t)                                  # QUEUED em disco
        antigo = TaskManager(self.cfg).get(t.id)
        with mock.patch.object(AgentRuntime, "run", lambda self_, task, **kw: task):
            TaskManager(self.cfg).run(antigo, lambda *a: False)  # mesmo estado: corre
        t.status = TaskState.COMPLETED
        self.rt.store.save(t)                                  # outro executor terminou-a
        p = Path(self.cfg.tasks_dir) / f"{t.id}.json"
        antes = p.read_bytes()
        with mock.patch.object(AgentRuntime, "run", lambda self_, task, **kw: task) as m:
            with self.assertRaises(TaskBusy):
                TaskManager(self.cfg).run(antigo, lambda *a: False)
        self.assertEqual(p.read_bytes(), antes)
        self.assertEqual(self.rt.store.load(t.id).status, TaskState.COMPLETED)

    def test_lock_plantado_como_symlink_falha_sem_seguir_nem_vazar(self):
        t = self._pausada()
        alvo = Path(self.cfg.state_root) / "alvo"
        alvo.write_text("intacto")
        lock = Path(self.cfg.tasks_dir) / f"{t.id}.run.lock"
        lock.symlink_to(alvo)
        with mock.patch.object(AgentRuntime, "run", lambda self_, task, **kw: task):
            with self.assertRaises(OSError) as cm:
                TaskManager(self.cfg).resume(t.id, lambda *a: False)
        self.assertNotIsInstance(cm.exception, TaskBusy)
        self.assertEqual(alvo.read_text(), "intacto")

    def test_run_lock_e_por_task_nao_global(self):
        t1, t2 = self._pausada(), self._pausada()
        entrou, larga = threading.Event(), threading.Event()

        def run(self_, task, **kw):
            if task.id == t1.id:
                entrou.set()
                larga.wait(10)
            return task
        with mock.patch.object(AgentRuntime, "run", run):
            th = threading.Thread(target=lambda: TaskManager(self.cfg).resume(t1.id, lambda *a: False))
            th.start()
            self.assertTrue(entrou.wait(10))
            self.assertIsNotNone(TaskManager(self.cfg).resume(t2.id, lambda *a: False))
            larga.set()
            th.join(10)


class CabecaDuravel(unittest.TestCase):
    def setUp(self):
        import tempfile
        self._td = tempfile.TemporaryDirectory()
        self.dir = Path(self._td.name)
        self.addCleanup(self._td.cleanup)
        self.store = TaskStore(self.dir)
        self.t = Task(request="x", working_directory=str(self.dir))
        self.store.save(self.t)

    def test_falha_de_fsync_na_cabeca_propaga_e_nao_deixa_tmp(self):
        real = os.fsync
        n = {"files": 0}

        def fsync(fd):
            import stat
            if not stat.S_ISDIR(os.fstat(fd).st_mode):
                n["files"] += 1
                if n["files"] == 2:                        # a 2.ª é a cabeça
                    raise OSError(5, "EIO simulado na cabeça")
            return real(fd)
        with mock.patch.object(persistence.os, "fsync", side_effect=fsync):
            with self.assertRaises(OSError):
                self.store.save(self.t)
        self.assertEqual(list(self.dir.glob("*.tmp")), [])
        # o ficheiro ficou à frente da cabeça (revisão 2 vs 1): aceite, nunca STALE
        self.assertEqual(self.store.load_checked(self.t.id)[1], ckpt.OK)
        self.assertEqual(json.loads((self.dir / f"{self.t.id}.json").read_text())["checkpoint"]["revision"], 2)
        self.assertEqual(self.store.revision(self.t.id), 1)
        self.store.save(self.t)
        self.assertEqual(self.store.revision(self.t.id), 3)

    def test_json_profundo_e_corrupt_nao_crash(self):
        (self.dir / f"{self.t.id}.json").write_text("[" * 100000 + "]" * 100000)
        self.assertEqual(self.store.load_checked(self.t.id)[1], ckpt.CORRUPT)

    def test_profundidade_que_passa_no_loads_mas_rebenta_depois_e_corrupt(self):
        """sec-review: ~50k níveis passam no json.loads e rebentam só no digest
        (verify) ou no from_dict. O limiar depende da plataforma, por isso o teste
        força a RecursionError nesses dois pontos em vez de adivinhar a profundidade."""
        for alvo in ("verify", "digest"):
            with self.subTest(alvo):
                with mock.patch.object(ckpt, alvo, side_effect=RecursionError):
                    self.assertEqual(self.store.load_checked(self.t.id)[1], ckpt.CORRUPT)
        with mock.patch.object(Task, "from_dict", side_effect=RecursionError):
            self.assertEqual(self.store.load_checked(self.t.id)[1], ckpt.CORRUPT)

    def test_save_concorrente_a_meio_da_leitura_nunca_da_falso_stale(self):
        """sec-review: ler o ficheiro (rev N) e só depois a cabeça (já N+1 por um
        save concorrente) dava STALE a um checkpoint legítimo. A cabeça lê-se primeiro."""
        real = self.store._head_revision
        done = []

        def head(task_id, key):
            if not done:                                   # o save concorrente cai aqui
                done.append(1)
                self.store.save(self.t)                    # usa _head_revision: só uma vez
            return real(task_id, key)
        with mock.patch.object(self.store, "_head_revision", side_effect=head):
            task, verdict = self.store.load_checked(self.t.id)
        self.assertEqual(verdict, ckpt.OK)
        self.assertEqual(self.store.revision(self.t.id), 2)


class ListaRegista(_B):
    def test_list_omite_rejeitada_mas_regista_o_veredicto(self):
        t = self._task()
        self.rt.store.save(t)
        p = Path(self.cfg.tasks_dir) / f"{t.id}.json"
        d = json.loads(p.read_text())
        d["task"]["status"] = "COMPLETED"
        p.write_text(json.dumps(d))
        tm = TaskManager(self.cfg)
        self.assertEqual([x.id for x in tm.list()], [])
        ev = [e for e in self._events(t) if e.get("event") == "checkpoint.rejected"]
        self.assertEqual((ev[-1]["verdict"], ev[-1]["on"]), (ckpt.TAMPERED, "list"))

    def test_list_com_json_profundo_nao_rebenta(self):
        t = self._task()
        self.rt.store.save(t)
        (Path(self.cfg.tasks_dir) / f"{t.id}.json").write_text("[" * 100000 + "]" * 100000)
        self.assertEqual(TaskManager(self.cfg).list(), [])


if __name__ == "__main__":
    unittest.main()


class EscritaForaDoLock(_B):
    """Auditoria de recovery (2026-10-04): dois caminhos gravavam uma leitura
    antiga por cima do checkpoint de uma execução viva/terminada.

    * `--resume --authorize/--budget` lia e gravava a task FORA do `.run.lock`:
      com o executor a meio, a cópia antiga apagava passos já DONE/RUNNING e,
      após um crash, o passo em voo era reexecutado.
    * o `except` do `run_worker` gravava o `task` lido ANTES do resume: os passos,
      artefactos e o ledger de recovery registados durante a execução sumiam.
    """

    _ENV = {"AI_MCP": "0", "AI_RAG": "0", "AI_MEMORY": "0", "AI_DOCUMENTS": "0"}

    def _pausada(self):
        t = self._task(budget="llm_calls=20")
        t.status = TaskState.PAUSED
        self.rt.store.save(t)
        return t

    def _cli(self, *extra):
        from agent import cli
        t = self._pausada()
        p = Path(self.cfg.tasks_dir) / f"{t.id}.json"
        dono = TaskManager(self.cfg)
        env = dict(self._ENV, AI_STATE=str(self.cfg.state_root))
        with mock.patch.dict(os.environ, env), \
                mock.patch.object(AgentRuntime, "run", side_effect=AssertionError("executou")):
            with dono._exclusive(t.id):             # executor vivo noutro TaskManager
                antes = p.read_bytes()
                rc = cli.main(["--resume", t.id, *extra, "--yes", "--no-rag"])
                self.assertEqual(p.read_bytes(), antes)   # nada gravado por cima
        self.assertEqual(rc, 1)
        return self.rt.store.load(t.id)

    def test_resume_authorize_com_executor_vivo_nao_grava(self):
        st = self._cli("--authorize", f"paths={self.ws};risk=DESTRUCTIVE;ttl=600")
        self.assertNotIn("authorization_scope", st.context)

    def test_resume_budget_com_executor_vivo_nao_grava(self):
        self._cli("--budget", "llm_calls=99")

    def test_excepcao_do_worker_depois_do_resume_preserva_o_progresso(self):
        from agent.contracts import Step, StepStatus
        from agent.jobs import JobManager
        t = self._pausada()

        def run(self_, task, **kw):
            task.steps.append(Step(n=1, description="feito", tool="write_file",
                                   status=StepStatus.DONE, ok=True))
            self_.store.save(task)                  # progresso já com prova em disco
            raise RuntimeError("rebenta depois do passo")
        with mock.patch.object(AgentRuntime, "run", run):
            self.assertEqual(JobManager(self.cfg).run_worker(t.id), 1)
        st, verdict = TaskManager(self.cfg).store.load_checked(t.id)
        self.assertEqual(verdict, ckpt.OK)
        self.assertEqual(st.status, TaskState.FAILED)
        self.assertEqual([(s.n, s.status) for s in st.steps], [(1, StepStatus.DONE)])
        self.assertIn("resume", [e["event"] for e in st.context.get("recovery", [])])
        self.assertTrue(any("rebenta depois do passo" in str(e) for e in st.errors))

    def test_excepcao_do_worker_com_outro_executor_nao_toca_no_estado(self):
        from agent.jobs import JobManager
        t = self._pausada()
        p = Path(self.cfg.tasks_dir) / f"{t.id}.json"
        jm, dono = JobManager(self.cfg), TaskManager(self.cfg)

        def resume(task_id, **kw):
            raise RuntimeError("falha fora do lock")
        with mock.patch.object(jm.tm, "resume", resume), dono._exclusive(t.id):
            antes = p.read_bytes()
            self.assertEqual(jm.run_worker(t.id), 1)
            self.assertEqual(p.read_bytes(), antes)
