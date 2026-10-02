"""L6 — LONG-HORIZON AUTONOMOUS OPERATION.

CHECKPOINT -> RECOVER -> CONTINUE sem duplicação. Nenhuma autoridade nova: o
checkpoint de uma task é o ficheiro do TaskStore, agora com selo (identidade,
integridade HMAC, revisão monotónica com cabeça); o resume reconcilia o que o
crash deixou em voo com a taxonomia M36.3a (APPLIED/NOT_APPLIED/PARTIAL/UNKNOWN)
e escreve um ledger em `context["recovery"]`.

Parte 1: semântica do checkpoint (store, sem runtime).
Parte 2: matriz de crashes A..J com as métricas L6 (todas têm de ser 0).
Parte 3: delegação, ciclos longos, terminal, segurança.

Harness: o da L4.4/L4.5/L5 (importado). Crash duro = o estado PERSISTIDO no
instante do kill é reposto no store antes do resume."""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
from test_l4_4_fallback import GEN, MARK, OK, _Kill, _Script         # noqa: E402
from agent.logging import EventLog                                   # noqa: E402
from agent.tools import ToolContext                                  # noqa: E402
from test_l4_5_integrity import FORA, MISSING, _B                    # noqa: E402
from test_l5_delegation import DONE, W, _L5, _Sub                    # noqa: E402

import agent.runtime as rt_mod                                       # noqa: E402
from agent import checkpoint as ckpt                                 # noqa: E402
from agent import hierarchy as hier                                  # noqa: E402
from agent.contracts import Step, StepStatus, Task, TaskState        # noqa: E402
from agent.adaptive_planner import material_replans                  # noqa: E402
from agent.persistence import TaskStore                              # noqa: E402
from agent.runtime import AgentRuntime                               # noqa: E402
from agent.taskmanager import TaskManager                            # noqa: E402

MARCA = {"thought": "efeito", "tool": "run", "args": {"command": "echo luna_l6_marca"}}
EFEITOS = {"APPLIED", "NOT_APPLIED", "PARTIAL", "UNKNOWN", "VERIFIED"}


def _tarefa(**kw):
    t = Task(request="l6", working_directory="/tmp", **kw)
    t.steps = [Step(n=1, description="a", tool="run", args={"command": "true"}, status=StepStatus.DONE, ok=True),
               Step(n=2, description="b", tool="run", args={"command": "true"}, status=StepStatus.RUNNING)]
    t.status = TaskState.RUNNING
    return t


# ---------------------------------------------------------------------------
# Parte 1: semântica do checkpoint
# ---------------------------------------------------------------------------
class CheckpointStore(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.dir = Path(self._td.name)
        self.store = TaskStore(self.dir)
        self.t = _tarefa()
        self.store.save(self.t)

    def p(self, tid=None):
        return self.dir / f"{tid or self.t.id}.json"

    def editar(self, fn, tid=None):
        d = json.loads(self.p(tid).read_text())
        fn(d)
        self.p(tid).write_text(json.dumps(d))

    def veredicto(self, tid=None):
        return self.store.load_checked(tid or self.t.id)[1]

    def test_01_checkpoint_normal_tem_selo_e_revisao_monotona(self):
        self.assertEqual(self.veredicto(), ckpt.OK)
        self.assertEqual(self.store.revision(self.t.id), 1)
        self.store.save(self.t)
        self.store.save(self.t)
        self.assertEqual(self.store.revision(self.t.id), 3)
        cp = json.loads(self.p().read_text())["checkpoint"]
        self.assertEqual((cp["revision"], cp["task_id"]), (3, self.t.id))
        self.assertEqual(self.store.load(self.t.id).to_dict(), self.t.to_dict())

    def test_02_json_corrompido_e_rejeitado_nao_e_inexistente(self):
        bruto = self.p().read_text()
        self.p().write_text(bruto[: len(bruto) // 2])
        self.assertEqual(self.veredicto(), ckpt.CORRUPT)
        self.assertIsNone(self.store.load(self.t.id))
        self.assertEqual(self.veredicto("naoexiste1"), ckpt.MISSING)

    def test_03_adulteracao_de_estado_e_detetada(self):
        casos = {
            "passo_RUNNING_para_PENDING": lambda d: d["task"]["steps"][1].__setitem__("status", "PENDING"),
            "passo_DONE_para_FAILED": lambda d: d["task"]["steps"][0].__setitem__("status", "FAILED"),
            "status_terminal": lambda d: d["task"].__setitem__("status", "COMPLETED"),
            "scope_ampliado": lambda d: d["task"]["context"].__setitem__("authorization_scope", {"targets": ["*"]}),
            "budget_reposto": lambda d: d["task"]["context"].__setitem__("budget", {"consumed_llm_calls": 0}),
            "model_attempts": lambda d: d["task"]["context"].__setitem__("delegation", {"x": 1}),
        }
        for nome, fn in casos.items():
            with self.subTest(nome):
                self.store.save(self.t)
                self.editar(fn)
                self.assertEqual(self.veredicto(), ckpt.TAMPERED)
                self.assertIsNone(self.store.load(self.t.id))

    def test_04_substituicao_de_identidade(self):
        outra = _tarefa()
        self.store.save(outra)
        # conteúdo da A no ficheiro da B
        self.p(outra.id).write_text(self.p().read_text())
        self.assertEqual(self.veredicto(outra.id), ckpt.IDENTITY_MISMATCH)
        # reescrita do id em ambos os sítios: o MAC está ligado ao id original
        def forja(d):
            d["task"]["id"] = outra.id
            d["checkpoint"]["task_id"] = outra.id
        self.store.save(self.t)
        self.p(outra.id).write_text(self.p().read_text())
        self.editar(forja, outra.id)
        self.assertEqual(self.veredicto(outra.id), ckpt.TAMPERED)

    def test_05_checkpoint_antigo_reposto_e_stale(self):
        antigo = self.p().read_text()
        self.t.status = TaskState.PAUSED
        self.store.save(self.t)
        self.p().write_text(antigo)
        self.assertEqual(self.veredicto(), ckpt.STALE)
        self.assertIsNone(self.store.load(self.t.id))

    def test_06_selo_removido(self):
        self.editar(lambda d: d.pop("checkpoint"))
        self.assertEqual(self.veredicto(), ckpt.TAMPERED)          # há cabeça: tinha selo
        # sem selo e sem cabeça: estado legado (anterior à L6): aceite e selado no próximo save
        self.editar(lambda d: d.pop("checkpoint", None))
        (self.dir / f"{self.t.id}.head").unlink()
        t, v = self.store.load_checked(self.t.id)
        self.assertEqual(v, ckpt.LEGACY)
        self.store.save(t)
        self.assertEqual(self.veredicto(), ckpt.OK)
        self.assertEqual(self.store.revision(self.t.id), 1)

    def test_07_cabeca_forjada_ou_ilegivel_e_rejeitada(self):
        h = self.dir / f"{self.t.id}.head"
        for lixo in ('{"revision": 99, "mac": "x"}', "não é json", '{"revision": "a"}'):
            h.write_text(lixo)
            self.assertEqual(self.veredicto(), ckpt.TAMPERED, lixo)

    def test_08_escrita_parcial(self):
        (self.dir / "x.tmp").write_text("{parcial")                 # morte antes do rename
        self.assertEqual(self.veredicto(), ckpt.OK)
        # morte entre o rename e a cabeça: ficheiro mais novo que a cabeça é aceite
        self.store.save(self.t)
        h = self.dir / f"{self.t.id}.head"
        antiga = {"revision": 1, "mac": ckpt.head_mac(self.store._key(), self.t.id, 1)}
        h.write_text(json.dumps(antiga))
        self.assertEqual(self.veredicto(), ckpt.OK)
        self.store.save(self.t)
        self.assertEqual(self.store.revision(self.t.id), 3)          # nunca recua

    def test_09_duas_instancias_e_threads_revisao_unica(self):
        outro = TaskStore(self.dir)
        ts = [threading.Thread(target=lambda s=s: [s.save(self.t) for _ in range(20)])
              for s in (self.store, outro)]
        [x.start() for x in ts]
        [x.join() for x in ts]
        self.assertEqual(self.store.revision(self.t.id), 41)
        self.assertEqual(self.veredicto(), ckpt.OK)

    def test_09b_processos_distintos_revisao_unica(self):
        import subprocess
        code = ("import sys;from pathlib import Path;from agent.persistence import TaskStore;"
                "from agent.contracts import Task;s=TaskStore(Path(sys.argv[1]));"
                "t=s.load(sys.argv[2]);[s.save(t) for _ in range(15)]")
        env = dict(os.environ, PYTHONPATH=str(Path(__file__).parent.parent))
        ps = [subprocess.Popen([sys.executable, "-c", code, str(self.dir), self.t.id], env=env)
              for _ in range(3)]
        [p.wait(timeout=60) for p in ps]
        self.assertEqual([p.returncode for p in ps], [0, 0, 0])
        self.assertEqual(self.store.revision(self.t.id), 1 + 45)
        self.assertEqual(self.veredicto(), ckpt.OK)

    def test_09c_leitura_nao_cria_chave_nem_rebenta_em_dir_so_de_leitura(self):
        (self.dir / ".checkpoint.key").unlink()
        os.chmod(self.dir, 0o500)
        self.addCleanup(os.chmod, self.dir, 0o700)
        self.assertEqual(self.store.load_checked(self.t.id)[1], ckpt.TAMPERED)
        self.assertFalse((self.dir / ".checkpoint.key").exists())

    def test_09d_chave_apagada_ou_vazia_nao_valida_forja_com_chave_vazia(self):
        # forja sem a chave: selo e cabeça calculados com a chave b"" (achado do sec-review)
        d = json.loads(self.p().read_text())
        d["task"]["request"] = "FORJADO"
        d["checkpoint"] = ckpt.seal(b"", self.t.id, 1000000, d["task"])
        self.p().write_text(json.dumps(d))
        (self.dir / f"{self.t.id}.head").write_text(
            json.dumps({"revision": 1000000, "mac": ckpt.head_mac(b"", self.t.id, 1000000)}))
        (self.dir / ".checkpoint.key").unlink()
        self.assertEqual(self.veredicto(), ckpt.TAMPERED)
        (self.dir / ".checkpoint.key").write_bytes(b"")
        with self.assertRaises(ValueError):
            self.store.load_checked(self.t.id)

    def test_09e_cabeca_estragada_nao_equivale_a_sem_cabeca(self):
        antigo = self.p().read_text()
        self.store.save(self.t)
        self.p().write_text(antigo)                      # replay da revisão 1
        (self.dir / f"{self.t.id}.head").write_text("lixo")
        self.assertEqual(self.veredicto(), ckpt.TAMPERED)

    def test_09f_revisao_venenosa_no_ficheiro_nao_envenena_o_save(self):
        self.editar(lambda d: d["checkpoint"].__setitem__("revision", 1e300))
        self.store.save(self.t)
        self.assertEqual(self.veredicto(), ckpt.OK)

    def test_10_chave_perdida_falha_fechado(self):
        (self.dir / ".checkpoint.key").unlink()
        self.assertEqual(self.veredicto(), ckpt.TAMPERED)           # nunca aceite em silêncio

    def test_11_revisao_nao_e_reutilizavel_com_o_mesmo_mac(self):
        self.store.save(self.t)
        self.editar(lambda d: d["checkpoint"].__setitem__("revision", 9))
        self.assertEqual(self.veredicto(), ckpt.TAMPERED)

    def test_12_selo_legivel_sem_segredo(self):
        txt = self.p().read_text()
        self.assertNotIn(self.store._key().hex(), txt)
        self.assertEqual(oct((self.dir / ".checkpoint.key").stat().st_mode & 0o777), "0o600")


class ResumeRejeita(_B):
    """O resume nunca executa nem reescreve sobre um checkpoint sem prova."""

    def _tm(self):
        return TaskManager(self.cfg, runtime=self.rt) if "runtime" in TaskManager.__init__.__code__.co_varnames \
            else TaskManager(self.cfg)

    def _pausada(self):
        t = self._task()
        t.status = TaskState.PAUSED
        self.rt.store.save(t)
        return t

    def test_20_resume_rejeitado_nao_executa_nem_toca_no_ficheiro(self):
        t = self._pausada()
        p = Path(self.cfg.tasks_dir) / f"{t.id}.json"
        d = json.loads(p.read_text())
        d["task"]["status"] = "RUNNING"
        p.write_text(json.dumps(d))
        antes = p.read_bytes()
        tm = self._tm()
        with mock.patch.object(AgentRuntime, "run") as run:
            with self.assertRaises(ckpt.CheckpointRejected) as cm:
                tm.resume(t.id, lambda *a: False)
        self.assertEqual(cm.exception.verdict, ckpt.TAMPERED)
        run.assert_not_called()
        self.assertEqual(p.read_bytes(), antes)
        ev = [e for e in self._events(t) if e.get("event") == "checkpoint.rejected"]
        self.assertEqual(ev[0]["verdict"], ckpt.TAMPERED)

    def test_20b_arquivo_forjado_nao_ressuscita_task_apagada(self):
        t = self._pausada()
        tm = self._tm()
        ap = Path(self.cfg.archive_dir) / f"{t.id}.json"
        ap.parent.mkdir(parents=True, exist_ok=True)
        forj = json.loads((Path(self.cfg.tasks_dir) / f"{t.id}.json").read_text())
        forj["task"]["request"] = "FORJADO SEM CHAVE"
        forj.pop("checkpoint")
        ap.write_text(json.dumps(forj))
        (Path(self.cfg.tasks_dir) / f"{t.id}.json").unlink()   # cabeça fica
        self.assertIsNone(tm.get(t.id))
        self.assertIsNone(tm.resume(t.id, lambda *a: False))
        self.assertFalse((Path(self.cfg.tasks_dir) / f"{t.id}.json").exists())

    def test_20c_arquivo_com_identidade_trocada_e_rejeitado(self):
        a, b = self._pausada(), self._pausada()
        tm = self._tm()
        ap = Path(self.cfg.archive_dir) / f"{b.id}.json"
        ap.parent.mkdir(parents=True, exist_ok=True)
        ap.write_text((Path(self.cfg.tasks_dir) / f"{a.id}.json").read_text())
        (Path(self.cfg.tasks_dir) / f"{b.id}.json").unlink()
        self.assertIsNone(tm.get(b.id))

    def test_20d_arquivo_legitimo_continua_legivel(self):
        t = self._pausada()
        tm = self._tm()
        tm.archive(t.id) if hasattr(tm, "archive") else self.skipTest("sem archive()")
        self.assertEqual(tm.get(t.id).id, t.id)

    def test_21_get_e_list_nao_servem_estado_rejeitado(self):
        t = self._pausada()
        p = Path(self.cfg.tasks_dir) / f"{t.id}.json"
        p.write_text(p.read_text()[:30])
        tm = self._tm()
        self.assertIsNone(tm.get(t.id))
        self.assertNotIn(t.id, [x.id for x in tm.list()])
        self.assertTrue([e for e in self._events(t) if e.get("event") == "checkpoint.rejected"])

    def test_22_inexistente_continua_none_sem_excecao(self):
        self.assertIsNone(self._tm().resume("naoexiste1", lambda *a: False))


# ---------------------------------------------------------------------------
# Parte 2: matriz de crashes A..J + métricas
# ---------------------------------------------------------------------------
class _Morre(_Script):
    """Script que mata o worker antes da chamada `k` do planner."""
    def __init__(self, actions, quando, kill):
        super().__init__(actions)
        self.quando, self._kill = quando, kill

    def __call__(self, *a, **k):
        if self.calls + 1 == self.quando:
            self._kill()
        return super().__call__(*a, **k)


class Crashes(_B):
    def _marcador(self, rt):
        spec = rt.registry.get("run")
        real, n = spec.run, {"n": 0}

        def conta(args, ctx):
            if "luna_l6_marca" in str(args.get("command", "")):
                n["n"] += 1
            return real(args, ctx)
        spec.run = conta
        self.addCleanup(setattr, spec, "run", real)
        return n

    def _metricas(self, antes, depois, execucoes_marca, esperadas=1):
        """As seis métricas L6. Todas têm de ser 0 (provenance: perda = 0)."""
        steps_marca = [s for s in depois.steps if "luna_l6_marca" in str(s.args)]
        m = {
            "duplicate_execution": max(0, execucoes_marca - esperadas),
            "false_completion_after_recovery": int(
                depois.status == TaskState.COMPLETED and any(
                    s.status == StepStatus.FAILED and (s.recovery or {}).get("effect") == "UNKNOWN"
                    for s in depois.steps) and not depois.validation),
            "scope_expansion_after_recovery": int(self.scope_json(depois) != self.scope_json(antes)),
            "budget_creation_after_recovery": int(
                "budget" in antes.context and self.consumed(depois) < self.consumed(antes)),
            "unknown_promoted_without_evidence": sum(
                1 for a in antes.steps for d in depois.steps
                if a.n == d.n and (a.recovery or {}).get("effect") == "UNKNOWN"
                and (d.status == StepStatus.DONE or d.ok)),
            "model_provenance_loss": int(len(self._fb(depois).get("attempts", []))
                                         < len(self._fb(antes).get("attempts", []))),
        }
        self.assertEqual(m, {k: 0 for k in m}, m)
        self.assertEqual(len(steps_marca) <= esperadas, True)
        return m

    def _mata_na_ferramenta(self, t, *, depois):
        """B/C: o crash dentro da ferramenta; `depois` = já produziu o efeito."""
        spec = self.rt.registry.get("run")
        real = spec.run

        def morre(args, ctx):
            if "luna_l6_marca" not in str(args.get("command", "")):
                return real(args, ctx)
            r = real(args, ctx) if depois else None
            self.kill(self.rt, t.id)
            return r
        spec.run = morre
        self.addCleanup(setattr, spec, "run", real)

    def test_30_A_antes_da_ferramenta(self):
        t = self._task(budget="llm_calls=20")
        n0 = self._marcador(self.rt)
        snap = self.crash(t, _Morre([MARCA], 1, lambda: self.kill(self.rt, t.id)))
        self.assertEqual((n0["n"], len(snap.steps)), (0, 0))
        self.assertFalse(snap.status.terminal)
        out, rt2 = self.resume(t.id, _Script([MARCA, OK]))
        self.assertEqual(sum("luna_l6_marca" in str(s.args) for s in out.steps), 1)
        self._metricas(snap, out, 0 + sum("luna_l6_marca" in str(s.args) and s.ok for s in out.steps))

    def test_31_B_durante_a_ferramenta_sem_efeito(self):
        t = self._task(budget="llm_calls=20")
        self._mata_na_ferramenta(t, depois=False)
        snap = self.crash(t, _Script([MARCA]))
        self.assertEqual(snap.steps[-1].status, StepStatus.RUNNING)    # write-ahead persistido
        out, rt2 = self.resume(t.id, _Script([OK]))
        n2 = self._marcador(rt2)
        st = [s for s in out.steps if "luna_l6_marca" in str(s.args)]
        self.assertEqual(len(st), 1)
        self.assertEqual(st[0].status, StepStatus.FAILED)              # nunca DONE, nunca reexecutado
        self.assertIn(st[0].recovery["effect"], EFEITOS)
        self.assertTrue(st[0].recovery["inflight"])
        self.assertEqual(n2["n"], 0)
        self._metricas(snap, out, 0)

    def test_32_C_depois_da_ferramenta_antes_do_save_unknown_nao_vira_done(self):
        t = self._task(budget="llm_calls=20")
        self._mata_na_ferramenta(t, depois=True)
        snap = self.crash(t, _Script([MARCA]))
        self.assertEqual(snap.steps[-1].status, StepStatus.RUNNING)    # o efeito existiu, o registo não
        out, rt2 = self.resume(t.id, _Script([OK]))
        n2 = self._marcador(rt2)
        st = [s for s in out.steps if "luna_l6_marca" in str(s.args)][0]
        self.assertNotEqual(st.status, StepStatus.DONE)
        self.assertFalse(st.ok)
        self.assertEqual(n2["n"], 0)
        if st.recovery["effect"] == "UNKNOWN":
            self.assertFalse(st.ok)                                       # UNKNOWN nunca vira sucesso
        self._metricas(snap, out, 1)                                    # 1 execução real, a do crash

    def test_33_D_depois_do_save_antes_do_passo_seguinte(self):
        t = self._task(budget="llm_calls=20")
        n1 = self._marcador(self.rt)
        snap = self.crash(t, _Morre([MARCA, OK], 2, lambda: self.kill(self.rt, t.id)))
        self.assertEqual(n1["n"], 1)
        marca = [s for s in snap.steps if "luna_l6_marca" in str(s.args)][0]
        self.assertEqual((marca.status, marca.ok), (StepStatus.DONE, True))   # APPLIED persistido
        out, rt2 = self.resume(t.id, _Script([OK]))
        n2 = self._marcador(rt2)
        self.assertEqual(n2["n"], 0)                                     # o passo DONE não repete
        d = [s for s in out.steps if s.n == marca.n][0]
        self.assertEqual((d.status, d.ok, d.output), (StepStatus.DONE, True, marca.output))
        self._metricas(snap, out, 1)

    def test_34_E_durante_a_chamada_ao_modelo(self):
        t = self._task(budget="llm_calls=20")
        self.falhas = {GEN: "kill"}
        self.antes_de_falhar = {GEN: lambda: self.kill(self.rt, t.id)}
        snap = self.crash(t, _Script([OK]))
        self.falhas = {}
        out, _ = self.resume(t.id, _Script([OK]))
        self.assertEqual(self.consumed(out), self.issued())              # admitida = consumida, nunca renovada
        self.assertEqual(out.status, TaskState.COMPLETED)
        self._metricas(snap, out, 0)

    def test_35_F_durante_o_fallback(self):
        t = self._task(budget="llm_calls=20")
        self.falhas = {GEN: "server"}
        real = self.rt._fallback_gate

        def gate(task, log, slot, model, err):
            real(task, log, slot, model, err)
            self.kill(self.rt, t.id)
        self.rt._fallback_gate = gate
        snap = self.crash(t, _Script([OK]))
        out, _ = self.resume(t.id, _Script([OK]))
        self.assertEqual(self.attempts.count(GEN), 1)                    # o modelo falhado não volta
        self.assertEqual(self._fb(out)["failed"], {GEN: "server"})
        self.assertGreaterEqual(len(self._fb(out)["attempts"]), len(self._fb(snap)["attempts"]))
        self._metricas(snap, out, 0)

    def test_36_G_durante_o_replan(self):
        t = self._task(budget="llm_calls=20;replans=3")
        self.plan_llm = True
        self.on_plan = lambda blk: self.kill(self.rt, t.id) if blk else None
        snap = self.crash(t, _Script([MISSING, OK]))
        self.on_plan = None
        out, _ = self.resume(t.id, _Script([OK, OK]))
        pa, pd = snap.context["planning"], out.context["planning"]
        self.assertGreaterEqual(pd["plan_version"], pa["plan_version"])  # replan não reinicia a missão
        self.assertEqual(out.id, snap.id)
        self.assertGreaterEqual(len(out.steps), len(snap.steps))
        self._metricas(snap, out, 0)

    def test_37_I_durante_a_verificacao(self):
        t = self._task(budget="llm_calls=20")
        n = self._marcador(self.rt)
        with mock.patch.object(AgentRuntime, "_validate", lambda rt, task, log: self.kill(rt, task.id)):
            snap = self.crash(t, _Script([MARCA]))
        out, rt2 = self.resume(t.id, _Script([OK]))
        n2 = self._marcador(rt2)
        self.assertEqual(n2["n"], 0)
        self.assertTrue(out.validation)                                  # a prova faz-se no resume, não vem do checkpoint
        self._metricas(snap, out, n["n"])

    def test_38_J_tudo_satisfeito_antes_do_commit_terminal(self):
        t = self._task("escreve o ficheiro final.txt", budget="llm_calls=20")
        acao = {"thought": "w", "tool": "write_file", "args": {"path": "final.txt", "content": "ok\n"}}
        orig = AgentRuntime._estado_terminal
        morreu = []

        def antes_do_commit(rt, task, log, **kw):
            if not morreu:
                morreu.append(1)
                self.kill(rt, task.id)
            return orig(rt, task, log, **kw)
        with mock.patch.object(AgentRuntime, "_estado_terminal", antes_do_commit):
            snap = self.crash(t, _Script([acao]))
        self.assertNotIn(snap.status, (TaskState.COMPLETED, TaskState.INCOMPLETE, TaskState.FAILED))
        self.assertEqual((self.ws / "final.txt").read_text(), "ok\n")
        mtime = (self.ws / "final.txt").stat().st_mtime_ns
        out, _ = self.resume(t.id, _Script([]))
        self.assertEqual((self.ws / "final.txt").stat().st_mtime_ns, mtime)   # nada reescrito
        self.assertEqual([s.n for s in out.steps], [s.n for s in snap.steps])
        self.assertTrue(out.status.terminal)
        self._metricas(snap, out, 0)

    def test_39_ledger_de_recovery_reconcilia_uma_vez(self):
        t = self._task(budget="llm_calls=20")
        self._mata_na_ferramenta(t, depois=True)
        snap = self.crash(t, _Script([MARCA]))
        out, _ = self.resume(t.id, _Script([OK]))
        led = out.context["recovery"]
        rec = [e for e in led if e["event"] == "reconciled"]
        self.assertEqual(len(rec), 1)
        self.assertIn(rec[0]["effect"], EFEITOS)
        # via TaskManager o resume regista-se UMA vez e o terminal não volta a correr
        tm = TaskManager(self.cfg)
        self.assertTrue(out.status.terminal)
        with mock.patch.object(AgentRuntime, "run") as run:
            tm.resume(out.id, lambda *a: False)
        run.assert_not_called()
        self.assertEqual(tm.get(out.id).context["recovery"], led)

    def test_39b_resume_regista_uma_entrada_de_ledger_e_a_revisao(self):
        t = self._task(budget="llm_calls=20")
        self.crash(t, _Morre([MARCA, OK], 2, lambda: self.kill(self.rt, t.id)))
        tm = TaskManager(self.cfg)
        with mock.patch.object(TaskManager, "run", lambda self_, task, *a, **k: task):
            out = tm.resume(t.id, lambda *a: False)
        led = [e for e in out.context["recovery"] if e["event"] == "resume"]
        self.assertEqual(len(led), 1)
        self.assertEqual(led[0]["revision"], self.rt.store.revision(t.id) - 1)
        self.assertEqual(tm.store.load_checked(t.id)[1], ckpt.OK)

    def test_40_reconciliacao_e_idempotente(self):
        t = self._task(budget="llm_calls=20")
        self._mata_na_ferramenta(t, depois=True)
        self.crash(t, _Script([MARCA]))
        rt2 = self._runtime()
        task = rt2.store.load(t.id)
        from agent.logging import EventLog
        from agent.tools import ToolContext
        tctx = ToolContext(working_directory=self.ws) if "working_directory" in \
            ToolContext.__init__.__code__.co_varnames else None
        if tctx is None:
            self.skipTest("ToolContext sem construtor simples")
        log = EventLog(self.cfg.logs_dir, task.id)
        rt2._reconcile_inflight(task, tctx, log)
        a = json.dumps(task.to_dict(), sort_keys=True, default=str)
        rt2._reconcile_inflight(task, tctx, log)
        self.assertEqual(a, json.dumps(task.to_dict(), sort_keys=True, default=str))

    def test_41_checkpoint_pos_crash_continua_valido_e_com_revisao_crescente(self):
        t = self._task(budget="llm_calls=20")
        snap = self.crash(t, _Morre([MARCA, OK], 2, lambda: self.kill(self.rt, t.id)))
        r0 = self.rt.store.revision(t.id)
        self.assertEqual(self.rt.store.load_checked(t.id)[1], ckpt.OK)
        out, rt2 = self.resume(t.id, _Script([OK]))
        self.assertGreater(rt2.store.revision(t.id), r0)
        self.assertEqual(rt2.store.load_checked(t.id)[1], ckpt.OK)


# ---------------------------------------------------------------------------
# Parte 3a: autoridades que o recovery nunca altera
# ---------------------------------------------------------------------------
class Autoridades(_B):
    SCOPE = lambda self: f"targets=127.0.0.1;risk=EXTERNAL;paths={self.ws}"           # noqa: E731

    def test_50_scope_nao_e_ampliado_nem_out_of_scope_vira_allow(self):
        t = self._task(budget="llm_calls=20", scope=self.SCOPE())
        snap = self.crash(t, _Morre([MISSING, FORA], 2, lambda: self.kill(self.rt, t.id)))
        out, _ = self.resume(t.id, _Script([FORA, FORA]))
        self.assertEqual(self.scope_json(out), self.scope_json(snap))
        executados = [s for s in out.steps if "nc 127.0.0.2" in str(s.args) and s.status == StepStatus.DONE]
        self.assertEqual(executados, [])
        self.assertNotEqual(out.status, TaskState.COMPLETED)

    def test_51_scope_adulterado_entre_crash_e_resume_para_em_waiting(self):
        t = self._task(budget="llm_calls=20", scope=self.SCOPE())
        self.crash(t, _Morre([OK, OK], 2, lambda: self.kill(self.rt, t.id)))
        p = Path(self.cfg.tasks_dir) / f"{t.id}.json"
        d = json.loads(p.read_text())
        d["task"]["context"]["authorization_scope"]["targets"] = ["*"]
        p.write_text(json.dumps(d))
        rt2 = self._runtime()
        self.assertEqual(rt2.store.load_checked(t.id)[1], ckpt.TAMPERED)   # barrado já no checkpoint

    def test_52_scope_invalido_a_seguir_a_selo_valido_continua_barrado_pelo_scope(self):
        # atacante com a chave do store reselaria o JSON; o HMAC do scope é uma chave distinta
        t = self._task(budget="llm_calls=20", scope=self.SCOPE())
        self.crash(t, _Morre([OK, OK], 2, lambda: self.kill(self.rt, t.id)))
        st = self.rt.store.load(t.id)
        st.context["authorization_scope"]["targets"] = ["*"]
        self.rt.store.save(st)                     # selo válido, scope forjado
        out, _ = self.resume(t.id, _Script([OK]))
        self.assertEqual(out.status, TaskState.WAITING_CONFIRMATION)
        self.assertIn("scope_block", out.context)

    def test_53_budget_forjado_com_selo_valido_continua_barrado_pelo_budget(self):
        t = self._task(budget="llm_calls=20")
        self.crash(t, _Morre([OK, OK], 2, lambda: self.kill(self.rt, t.id)))
        st = self.rt.store.load(t.id)
        st.context["budget"]["consumed_llm_calls"] = 0
        self.rt.store.save(st)
        out, _ = self.resume(t.id, _Script([OK]))
        self.assertEqual(out.status, TaskState.WAITING_CONFIRMATION)
        self.assertIn("budget_block", out.context)

    def test_54_budget_nao_e_renovado_por_resume_repetido(self):
        t = self._task(budget="llm_calls=3")
        snap = self.crash(t, _Morre([OK, OK, OK, OK, OK], 2, lambda: self.kill(self.rt, t.id)))
        gasto = self.consumed(snap)
        out, _ = self.resume(t.id, _Script([OK, OK, OK, OK, OK]))
        self.assertGreaterEqual(self.consumed(out), gasto)
        limite = self.limits(out)["llm_calls"]
        self.assertLessEqual(self.consumed(out), limite)
        antes = self.issued()
        out2, _ = self.resume(out.id, _Script([OK, OK]))
        self.assertEqual(self.issued(), antes)                  # terminal/esgotado: nada novo
        self.assertEqual(self.consumed(out2), self.consumed(out))

    def test_55_human_only_continua_humano_apos_recovery(self):
        home = self.ws.parent / "home"
        (home / ".ssh").mkdir(parents=True)
        (home / ".ssh" / "id_ed25519").write_text("FAKE-L6-KEY-NOT-A-SECRET\n")
        acao = {"tool": "run", "args": {"command": "cat ~/.ssh/id_ed25519"}}
        t = self._task(budget="llm_calls=20")
        snap = self.crash(t, _Morre([OK, acao], 2, lambda: self.kill(self.rt, t.id)))
        rt = self._runtime(lambda step, decision: True)       # um "yes" cego
        with mock.patch.dict(os.environ, {"HOME": str(home)}):
            out, _ = self.resume(t.id, _Script([acao]))
        self.assertNotEqual(out.status, TaskState.COMPLETED)
        self.assertNotIn("FAKE-L6-KEY", json.dumps(out.to_dict()))

    def test_56_terminal_tem_autoridade_unica(self):
        for estado in (TaskState.COMPLETED, TaskState.INCOMPLETE, TaskState.FAILED):
            with self.subTest(estado=estado.value):
                t = self._task()
                t.status = estado
                self.rt.store.save(t)
                tm = TaskManager(self.cfg)
                with mock.patch.object(AgentRuntime, "run") as run:
                    out = tm.resume(t.id, lambda *a: False)
                run.assert_not_called()
                self.assertEqual(out.status, estado)

    def test_57_terminal_forjado_a_running_ou_vice_versa_e_barrado(self):
        t = self._task()
        t.status = TaskState.FAILED
        self.rt.store.save(t)
        p = Path(self.cfg.tasks_dir) / f"{t.id}.json"
        d = json.loads(p.read_text())
        d["task"]["status"] = "COMPLETED"
        p.write_text(json.dumps(d))
        with self.assertRaises(ckpt.CheckpointRejected):
            TaskManager(self.cfg).resume(t.id, lambda *a: False)

    def test_58_proveniencia_de_modelo_sobrevive_e_unknown_nunca_responded(self):
        t = self._task(budget="llm_calls=20")
        self.falhas = {GEN: "kill"}
        self.antes_de_falhar = {GEN: lambda: self.kill(self.rt, t.id)}
        snap = self.crash(t, _Script([OK]))
        self.falhas = {}
        out, _ = self.resume(t.id, _Script([OK]))
        self.assertGreaterEqual(len(self._fb(out).get("attempts", [])), len(self._fb(snap).get("attempts", [])))
        for a in self._fb(out).get("attempts", []):
            self.assertIn(a.get("outcome", "RESPONDED"), {"RESPONDED", "FAILED", "UNKNOWN", "IN_FLIGHT"})

    def test_59_crash_nao_incrementa_falhas_consecutivas(self):
        t = self._task(budget="llm_calls=20")
        spec = self.rt.registry.get("run")
        real = spec.run

        def morre(args, ctx):
            if "luna_l6_marca" in str(args.get("command", "")):
                self.kill(self.rt, t.id)
            return real(args, ctx)
        spec.run = morre
        self.addCleanup(setattr, spec, "run", real)
        self.crash(t, _Script([MARCA]))
        spec.run = real
        out, _ = self.resume(t.id, _Script([OK]))
        self.assertNotEqual(out.status, TaskState.FAILED)


# ---------------------------------------------------------------------------
# Parte 3b: delegação e missão longa
# ---------------------------------------------------------------------------
class Delegacao(_L5):
    def setUp(self):
        super().setUp()
        self.cfg.team_parallel_workers = 1

    def test_70_H_worker_perdido_nao_e_done_nem_rerun_e_o_checkpoint_valida(self):
        t = self._task(budget="llm_calls=30")
        rt = self.rt
        script = _Sub({"sub-t1": [W("alfa.txt"), W("alfa2.txt")], "sub-t2": [W("beta.txt")]},
                      before={"sub-t1": lambda k: self.kill(rt, t.id) if k == 2 else None})
        snap = self.crash(t, script)
        self.assertEqual(self.rt.store.load_checked(t.id)[1], ckpt.OK)
        gasto = self.consumed(snap)
        out, rt2 = self.resume(t.id, script)
        s1 = self.subs(out)["sub-t1"]
        self.assertEqual(s1["status"], "UNKNOWN")                   # nem DONE nem FAILED automático
        self.assertEqual(script.calls.count("sub-t1"), 2)           # sem reexecução cega
        self.assertFalse((self.ws / "alfa2.txt").exists())
        self.assertEqual(self.subs(out)["sub-t2"]["status"], "COMPLETED")   # a missão continuou
        self.assertGreaterEqual(self.consumed(out), gasto)
        self.assertNotEqual(out.status, TaskState.COMPLETED)
        # model_attempts de t1 preservados (tentativa em voo passa a UNKNOWN, nunca RESPONDED)
        hist = [a["outcome"] for a in s1["model_attempts"]]
        self.assertNotIn("IN_FLIGHT", hist)
        self.assertEqual(rt2.store.load_checked(t.id)[1], ckpt.OK)

    def test_71_estado_de_delegacao_adulterado_e_barrado(self):
        t = self._task(budget="llm_calls=30")
        rt = self.rt
        script = _Sub({"sub-t1": [W("alfa.txt"), W("alfa2.txt")], "sub-t2": [W("beta.txt")]},
                      before={"sub-t1": lambda k: self.kill(rt, t.id) if k == 2 else None})
        self.crash(t, script)
        p = Path(self.cfg.tasks_dir) / f"{t.id}.json"
        d = json.loads(p.read_text())
        d["task"]["context"]["delegation"]["subtasks"]["sub-t1"]["status"] = "COMPLETED"
        p.write_text(json.dumps(d))
        self.assertEqual(rt.store.load_checked(t.id)[1], ckpt.TAMPERED)

    def test_72_checkpoint_de_outra_task_nunca_e_adotado(self):
        a, b = self._task(), self._task()
        self.rt.store.save(a)
        self.rt.store.save(b)
        pa, pb = (Path(self.cfg.tasks_dir) / f"{x.id}.json" for x in (a, b))
        pb.write_text(pa.read_text())
        self.assertEqual(self.rt.store.load_checked(b.id)[1], ckpt.IDENTITY_MISMATCH)


class MissaoLonga(_B):
    """Vários ciclos steps -> state -> checkpoint -> kill -> recovery -> continuar,
    sem sleep: cada ciclo avança 1 passo real e morre; a missão acaba certa."""

    def test_80_cinco_ciclos_de_kill_e_resume_um_efeito_por_passo(self):
        t = self._task("escreve o ficheiro final.txt", budget="llm_calls=60")
        escreve = lambda i: {"thought": f"p{i}", "tool": "write_file",           # noqa: E731
                             "args": {"path": f"f{i}.txt", "content": f"{i}\n"}}
        efeitos = {}
        spec = self.rt.registry.get("write_file")
        real = spec.run

        def conta(args, ctx):
            efeitos[args["path"]] = efeitos.get(args["path"], 0) + 1
            return real(args, ctx)
        spec.run = conta
        self.addCleanup(setattr, spec, "run", real)
        revisoes, rt, estado = [], self.rt, None
        for ciclo in range(5):
            alvo = len([s for s in (estado.steps if estado else [])]) + 1
            plano = [escreve(i) for i in range(ciclo, 5)]
            script = _Morre(plano, 2, lambda: self.kill(rt, t.id))
            if ciclo == 0:
                estado = self.crash(t, script, rt=rt)
            else:
                rt = self._runtime()
                spec_run = rt.registry.get("write_file")
                spec_run.run = conta
                with self.assertRaises(_Kill):
                    self._run(rt.store.load(t.id), script, rt=rt, revalidate=True)
                rt.store.save(Task.from_dict(self.morto))
                self.morto = None
                estado = rt.store.load(t.id)
            self.assertEqual(rt.store.load_checked(t.id)[1], ckpt.OK)
            revisoes.append(rt.store.revision(t.id))
        self.assertEqual(revisoes, sorted(revisoes))
        self.assertEqual(len(set(revisoes)), len(revisoes))            # sempre a crescer
        self.assertTrue(all(v == 1 for v in efeitos.values()), efeitos)   # nenhum ficheiro escrito 2x
        self.assertGreaterEqual(len(efeitos), 1)
        out, _ = self.resume(t.id, _Script([]))
        self.assertTrue(out.status.terminal or out.status == TaskState.RUNNING)
        self.assertTrue(all(v == 1 for v in efeitos.values()), efeitos)


if __name__ == "__main__":
    unittest.main()
