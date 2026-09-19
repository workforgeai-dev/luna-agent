"""Testes da TaskManager: ciclo de vida, persistência, checkpoints, resume,
pause/cancel, artefactos, isolamento, estado corrompido, confirmação stale.

O loop REAL do runtime é exercido com um planner determinístico (make_plan/
next_action monkeypatched) — sem LLM, sem Qdrant. stdlib unittest.
"""
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

from agent import runtime as runtime_mod          # noqa: E402
from agent.config import AgentConfig               # noqa: E402
from agent.contracts import Autonomy, Step, StepStatus, TaskState  # noqa: E402
from agent.llm import LLMError                      # noqa: E402
from agent.taskmanager import TaskManager          # noqa: E402


def _confirm_yes(step, decision):
    return True


def _confirm_defer(step, decision):
    from agent.runtime import ConfirmationDeferred
    raise ConfirmationDeferred()


class _Base(unittest.TestCase):
    def setUp(self):
        self.td = Path(tempfile.mkdtemp())
        os.environ["AI_STATE"] = str(self.td / "state")
        self.cfg = AgentConfig()
        self.cfg.rag_enabled = False
        self.tm = TaskManager(self.cfg)
        self.wd = self.td / "proj"; self.wd.mkdir()
        self._orig_plan = runtime_mod.make_plan
        self._orig_next = runtime_mod.next_action
        runtime_mod.make_plan = lambda llm, req, ctx: ["passo único"]

    def tearDown(self):
        runtime_mod.make_plan = self._orig_plan
        runtime_mod.next_action = self._orig_next

    def _script(self, actions):
        it = iter(actions)
        runtime_mod.next_action = lambda llm, req, plan, reg, hist: next(it, {"done": True, "result": "fim"})


class TestLifecycle(_Base):
    def test_create_persist_reload(self):
        t = self.tm.create("Analisa o projeto", working_directory=str(self.wd), project="alpha")
        self.assertEqual(t.status, TaskState.QUEUED)
        self.assertEqual(t.title, "Analisa o projeto")
        reloaded = self.tm.get(t.id)
        self.assertIsNotNone(reloaded)
        self.assertEqual(reloaded.project, "alpha")
        self.assertEqual(reloaded.workspace_id, "alpha")

    def test_run_produces_validated_artifact(self):
        t = self.tm.create("cria ficheiro", working_directory=str(self.wd), project="alpha")
        self._script([{"tool": "write_file", "args": {"path": "out.txt", "content": "olá"},
                       "thought": "escrever"}, {"done": True, "result": "feito"}])
        t = self.tm.run(t, _confirm_yes)
        self.assertEqual(t.status, TaskState.COMPLETED)
        self.assertEqual(len(t.artifact_ids), 1)
        arts = self.tm.artifacts(t.id)
        self.assertEqual(len(arts), 1)
        self.assertIn(arts[0].status, ("VALIDATED", "FINAL"))
        self.assertEqual(arts[0].sha256, __import__("hashlib").sha256("olá".encode()).hexdigest())

    def test_state_transitions_list_filter(self):
        a = self.tm.create("t alpha", working_directory=str(self.wd), project="alpha")
        b = self.tm.create("t beta", working_directory=str(self.wd), project="beta")
        self.assertEqual({t.id for t in self.tm.list(project="alpha")}, {a.id})
        self.assertEqual({t.id for t in self.tm.list(status="QUEUED")}, {a.id, b.id})


class TestPauseCancel(_Base):
    def test_cancel_before_first_step(self):
        t = self.tm.create("x", working_directory=str(self.wd), project="alpha")
        self._script([{"tool": "write_file", "args": {"path": "a.txt", "content": "x"}}])
        rt = runtime_mod.AgentRuntime(self.cfg, _confirm_yes, control=lambda tid: "cancel")
        t = rt.run(t)                                   # sinal cooperativo captado no loop
        self.assertEqual(t.status, TaskState.CANCELLED)
        self.assertFalse((self.wd / "a.txt").exists())  # não chegou a executar
        self.assertIsNotNone(t.finished_at)

    def test_pause_then_resume(self):
        t = self.tm.create("y", working_directory=str(self.wd), project="alpha")
        self._script([{"tool": "write_file", "args": {"path": "b.txt", "content": "y"}}])
        rt = runtime_mod.AgentRuntime(self.cfg, _confirm_yes, control=lambda tid: "pause")
        t = rt.run(t)
        self.assertEqual(t.status, TaskState.PAUSED)
        # resume: controlo limpo, executa e conclui
        self._script([{"tool": "write_file", "args": {"path": "b.txt", "content": "y"}},
                      {"done": True, "result": "ok"}])
        t2 = self.tm.resume(t.id, _confirm_yes)
        self.assertEqual(t2.status, TaskState.COMPLETED)
        self.assertTrue((self.wd / "b.txt").exists())

    def test_cancel_inactive_queued(self):
        t = self.tm.create("z", working_directory=str(self.wd), project="alpha")
        t2 = self.tm.cancel(t.id)
        self.assertEqual(t2.status, TaskState.CANCELLED)

    def test_cancel_preserves_artifacts(self):
        t = self.tm.create("c", working_directory=str(self.wd), project="alpha")
        self._script([{"tool": "write_file", "args": {"path": "keep.txt", "content": "k"}},
                      {"tool": "write_file", "args": {"path": "keep2.txt", "content": "k2"}}])
        # cancela após o 1º passo: usa um control que dispara na 2ª leitura
        calls = {"n": 0}
        def ctrl(tid):
            calls["n"] += 1
            return "cancel" if calls["n"] >= 2 else None
        rt = runtime_mod.AgentRuntime(self.cfg, _confirm_yes, control=ctrl,
                                      on_artifact=lambda p, tk: self.tm.artifact_store(tk.project)
                                      .register_file((Path(tk.working_directory) / p), task_id=tk.id).id)
        t = rt.run(t)
        self.assertEqual(t.status, TaskState.CANCELLED)
        self.assertGreaterEqual(len(t.artifact_ids), 1)   # artefacto do 1º passo preservado


class TestConfirmationPersistence(_Base):
    def test_deferred_confirmation_survives(self):
        t = self.tm.create("apaga algo", working_directory=str(self.wd), project="alpha")
        self._script([{"tool": "run", "args": {"command": "rm -rf build"}, "thought": "limpar"}])
        t = self.tm.run(t, _confirm_defer)
        self.assertEqual(t.status, TaskState.WAITING_CONFIRMATION)
        self.assertIsNotNone(t.pending_confirmation)
        self.assertEqual(t.pending_confirmation["tool"], "run")
        # persiste em disco
        self.assertEqual(self.tm.get(t.id).status, TaskState.WAITING_CONFIRMATION)

    def test_stale_confirmation_flagged_on_resume(self):
        t = self.tm.create("apaga", working_directory=str(self.wd), project="alpha")
        self._script([{"tool": "run", "args": {"command": "rm -rf x"}}])
        t = self.tm.run(t, _confirm_defer)
        # muda o contexto (novo ficheiro no wd) -> fingerprint diferente
        (self.wd / "novo.txt").write_text("mudou")
        self._script([{"done": True, "result": "revisto"}])
        t2 = self.tm.resume(t.id, _confirm_yes)
        evs = [e["event"] for e in self.tm.events(t.id)]
        self.assertIn("task.needs_review", evs)            # nunca assume a confirmação antiga
        self.assertIsNone(t2.pending_confirmation)


class TestRobustness(_Base):
    def test_corrupted_state_does_not_crash(self):
        t = self.tm.create("ok", working_directory=str(self.wd), project="alpha")
        (self.cfg.tasks_dir / f"{t.id}.json").write_text("{lixo corrompido")  # adulterado
        self.assertIsNone(self.tm.get(t.id))               # não rebenta
        self.assertIsInstance(self.tm.list(), list)         # list ignora o corrompido

    def test_archive_and_delete_keeps_artifacts(self):
        t = self.tm.create("arq", working_directory=str(self.wd), project="alpha")
        self._script([{"tool": "write_file", "args": {"path": "r.txt", "content": "r"}}])
        t = self.tm.run(t, _confirm_yes)
        aid = t.artifact_ids[0]
        self.assertTrue(self.tm.archive(t.id))
        self.assertIsNotNone(self.tm.get(t.id))            # ainda acessível pelo arquivo
        self.tm.delete(t.id)
        self.assertIsNone(self.tm.get(t.id))
        self.assertIsNotNone(self.tm.artifact_store("alpha").get(aid))  # artefacto preservado

    def test_task_id_traversal_rejected(self):
        # BLOQUEADOR (verifier): task_id absoluto/.. não pode compor caminhos fora do state
        outside = self.td / "outside.json"
        outside.write_text('{"schema":1,"task":{"request":"x","working_directory":"/tmp"}}')
        evil = str(self.td / "outside")            # -> tentaria ler .../outside.json fora de tasks_dir
        self.assertIsNone(self.tm.get(evil))       # não lê fora
        self.assertIsNone(self.tm.get("/etc/shadow"))
        self.assertIsNone(self.tm.get("../../etc/passwd"))
        self.assertFalse(self.tm.archive("../../etc/passwd"))
        self.assertFalse(self.tm.delete(str(self.td / "outside")))
        self.assertTrue(outside.is_file())         # ficheiro externo intacto
        self.assertEqual(self.tm.events("/etc/x"), [])

    def test_secret_in_artifact_path_not_persisted(self):
        # BLOQUEADOR (verifier): segredo no nome do ficheiro não fica em claro no estado/logs
        token = "ghp_ABCDEFghijkl0123456789ABCDEFghij"
        t = self.tm.create("cria segredo", working_directory=str(self.wd), project="alpha")
        self._script([{"tool": "write_file", "args": {"path": f"{token}.txt", "content": "x"}}])
        t = self.tm.run(t, _confirm_yes)
        # 1) checkpoint em disco não contém o token
        disk = (self.cfg.tasks_dir / f"{t.id}.json").read_text()
        self.assertNotIn(token, disk)
        # 2) eventos (jsonl) não contêm o token
        log = (self.cfg.logs_dir / f"{t.id}.jsonl").read_text()
        self.assertNotIn(token, log)
        # 3) lista legado redigida
        self.assertFalse(any(token in a for a in t.artifact_ids + t.artifacts))
        # o ficheiro real na cwd continua a existir (é a escolha do modelo, não o apagamos)
        self.assertTrue((self.wd / f"{token}.txt").exists())

    def test_delete_force_removes_artifacts(self):
        # IMPORTANTE (verifier): keep_artifacts=False apaga mesmo os artefactos da task
        t = self.tm.create("f", working_directory=str(self.wd), project="alpha")
        self._script([{"tool": "write_file", "args": {"path": "d.txt", "content": "d"}}])
        t = self.tm.run(t, _confirm_yes)
        store = self.tm.artifact_store("alpha")
        aid = t.artifact_ids[0]
        fpath = store.path_of(aid)
        self.assertTrue(fpath.is_file())
        self.assertTrue(self.tm.delete(t.id, keep_artifacts=False))
        self.assertFalse(fpath.is_file())                          # bytes removidos
        self.assertEqual(store.get(aid).status, "DELETED")         # tombstone p/ auditoria
        self.assertNotIn(aid, [a.id for a in store.list()])        # fora da listagem ativa

    def test_search(self):
        self.tm.create("relatório de segurança website", working_directory=str(self.wd), project="alpha")
        self.assertTrue(self.tm.search("segurança"))
        self.assertFalse(self.tm.search("inexistente_xyzzy"))

    def test_project_isolation_artifacts(self):
        ta = self.tm.create("a", working_directory=str(self.wd), project="alpha")
        self._script([{"tool": "write_file", "args": {"path": "af.txt", "content": "alpha"}}])
        ta = self.tm.run(ta, _confirm_yes)
        aid = ta.artifact_ids[0]
        self.assertIsNone(self.tm.artifact_store("beta").get(aid))   # beta não vê artefacto de alpha
        self.assertIsNotNone(self.tm.artifact_store("alpha").get(aid))


class _ExcecaoInesperada(Exception):
    """Excepção propositadamente alheia a LLMError/ToolError — simula um bug
    genuinamente imprevisto em next_action() (missão de hardening do runtime:
    a causa concreta é irrelevante, o que importa é que NENHUMA excepção não
    prevista escapa de AgentRuntime.run())."""


class TestUnexpectedExecutionErrors(_Base):
    """Regressão: agent/runtime.py::AgentRuntime.run() só apanhava LLMError —
    qualquer outra excepção lançada por next_action() (nomeadamente num passo
    POSTERIOR ao primeiro, como observado em produção) escapava do try/except
    e derrubava o processo inteiro. Cobre o `except Exception` adicionado a
    seguir ao `except LLMError` já existente."""

    def test_llm_error_continua_no_handler_especifico(self):
        # não-regressão: LLMError continua com kind="model", tratamento intacto
        t = self.tm.create("x", working_directory=str(self.wd), project="alpha")
        def boom(llm, req, plan, reg, hist, **kw):
            raise LLMError("modelo offline")
        runtime_mod.next_action = boom
        t = self.tm.run(t, _confirm_yes)
        self.assertEqual(t.status, TaskState.FAILED)
        self.assertEqual(t.error_records[-1]["kind"], "model")
        self.assertTrue(any("offline" in e for e in t.errors))

    def test_runtime_error_generica_termina_a_task_sem_derrubar_o_processo(self):
        t = self.tm.create("x", working_directory=str(self.wd), project="alpha")
        def boom(llm, req, plan, reg, hist, **kw):
            raise RuntimeError("bug genuinamente inesperado")
        runtime_mod.next_action = boom
        t = self.tm.run(t, _confirm_yes)          # não deve levantar RuntimeError
        self.assertEqual(t.status, TaskState.FAILED)
        self.assertEqual(t.error_records[-1]["kind"], "infrastructure")
        self.assertIn("RuntimeError", t.errors[-1])

    def test_excecao_customizada_inesperada_tambem_e_apanhada(self):
        t = self.tm.create("x", working_directory=str(self.wd), project="alpha")
        def boom(llm, req, plan, reg, hist, **kw):
            raise _ExcecaoInesperada("algo que ninguém previu")
        runtime_mod.next_action = boom
        t = self.tm.run(t, _confirm_yes)
        self.assertEqual(t.status, TaskState.FAILED)
        self.assertIn("_ExcecaoInesperada", t.errors[-1])

    def test_excecao_no_primeiro_passo(self):
        t = self.tm.create("x", working_directory=str(self.wd), project="alpha")
        def boom(llm, req, plan, reg, hist, **kw):
            raise RuntimeError("falha logo na 1ª next_action")
        runtime_mod.next_action = boom
        t = self.tm.run(t, _confirm_yes)
        self.assertEqual(t.status, TaskState.FAILED)
        self.assertEqual(t.current_step, 0)     # nenhum passo chegou a materializar-se
        self.assertEqual(t.steps, [])

    def test_excecao_num_passo_posterior_ao_primeiro(self):
        # 1ª chamada devolve uma acção real (passo materializado); só a 2ª
        # explode — reproduz o cenário observado em produção ("passo posterior").
        t = self.tm.create("x", working_directory=str(self.wd), project="alpha")
        calls = {"n": 0}
        def boom(llm, req, plan, reg, hist, **kw):
            calls["n"] += 1
            if calls["n"] == 1:
                return {"tool": "write_file", "args": {"path": "a.txt", "content": "ok"}}
            raise RuntimeError("falha só no passo seguinte")
        runtime_mod.next_action = boom
        t = self.tm.run(t, _confirm_yes)
        self.assertEqual(t.status, TaskState.FAILED)
        self.assertEqual(t.current_step, 1)             # o 1º passo ficou registado
        self.assertTrue((self.wd / "a.txt").exists())   # efeito do 1º passo preservado
        self.assertEqual(t.error_records[-1]["step"], 1)

    def test_excecao_no_preambulo_do_broker_tambem_e_apanhada(self):
        # achado da revisão adversarial: route()/resolve_models()/decide() corriam
        # ANTES do try — uma falha aí (routing/broker/catálogo) ainda derrubava o
        # processo pelo mesmo mecanismo do bug original. Agora ficam dentro do try.
        import agent.broker as broker_mod
        orig_decide = broker_mod.decide
        def boom(*a, **k):
            raise ValueError("falha no broker antes de qualquer passo")
        broker_mod.decide = boom
        try:
            t = self.tm.create("x", working_directory=str(self.wd), project="alpha")
            t = self.tm.run(t, _confirm_yes)     # não deve levantar ValueError
        finally:
            broker_mod.decide = orig_decide
        self.assertEqual(t.status, TaskState.FAILED)
        self.assertIn("ValueError", t.errors[-1])
        self.assertIsNotNone(t.finished_at)

    def test_cleanup_finally_corre_e_task_persiste_em_disco(self):
        t = self.tm.create("x", working_directory=str(self.wd), project="alpha")
        def boom(llm, req, plan, reg, hist, **kw):
            raise RuntimeError("falha")
        runtime_mod.next_action = boom
        t = self.tm.run(t, _confirm_yes)
        self.assertIsNotNone(t.finished_at)
        self.assertIsNotNone(t.updated_at)
        reloaded = self.tm.get(t.id)                    # finally chamou store.save()
        self.assertEqual(reloaded.status, TaskState.FAILED)

    def test_task_seguinte_continua_a_funcionar_apos_o_crash(self):
        t1 = self.tm.create("x", working_directory=str(self.wd), project="alpha")
        def boom(llm, req, plan, reg, hist, **kw):
            raise RuntimeError("falha")
        runtime_mod.next_action = boom
        t1 = self.tm.run(t1, _confirm_yes)
        self.assertEqual(t1.status, TaskState.FAILED)
        # sem qualquer resíduo global: uma task NOVA, com next_action normal, corre bem
        t2 = self.tm.create("y", working_directory=str(self.wd), project="alpha")
        self._script([{"tool": "write_file", "args": {"path": "b.txt", "content": "ok"}},
                      {"done": True, "result": "feito"}])
        t2 = self.tm.run(t2, _confirm_yes)
        self.assertEqual(t2.status, TaskState.COMPLETED)
        self.assertTrue((self.wd / "b.txt").exists())

    def test_nenhum_secret_no_erro_persistido(self):
        t = self.tm.create("x", working_directory=str(self.wd), project="alpha")
        segredo = "sk-ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
        def boom(llm, req, plan, reg, hist, **kw):
            raise RuntimeError(f"chamada ao endpoint falhou com api_key={segredo}")
        runtime_mod.next_action = boom
        t = self.tm.run(t, _confirm_yes)
        self.assertEqual(t.status, TaskState.FAILED)
        self.assertNotIn(segredo, " ".join(t.errors))
        self.assertNotIn(segredo, str(t.error_records))
        log_path = self.cfg.logs_dir / f"{t.id}.jsonl"
        self.assertNotIn(segredo, log_path.read_text())


if __name__ == "__main__":
    unittest.main()
