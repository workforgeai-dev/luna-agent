"""M36.3a — CRASH CONSISTENCY + HISTORY RECOVERY.

Dois defeitos medidos no pré-flight de M36.3:

BLOCKER A — o passo só entrava em `task.steps` DEPOIS de `spec.run()`. Um
SIGKILL entre o efeito e a persistência deixava o ficheiro escrito e o
estado da task sem rasto nenhum: `revalidate_before_resume()` dizia
`stale=False` e o resume repetia o efeito às cegas.

BLOCKER B — a reconstrução de `history` filtrava por DONE em dois sítios
(arranque de `_execute` e replan por estagnação), enquanto o history
acumulado ao vivo contém também FAILED, BLOCKED e SKIPPED. O resume e o
replan apagavam do contexto do modelo exactamente as falhas, os bloqueios e
as recusas que explicam o estado.

O que aqui se fixa: RUNNING persistido é um estado de recuperação explícito
com veredicto determinístico sobre o efeito, nunca um DONE e nunca uma
reexecução automática; e a reconstrução repõe a mesma população que o
runtime mostra ao vivo, dentro de um limite K declarado.
"""
from __future__ import annotations

import tempfile
import threading
import time
import unittest
from pathlib import Path

from agent import execution_controller as execctl
from agent import runtime as rt
from agent import simulation as sim
from agent import team as team_mod
from agent.broker import Plan
from agent.config import AgentConfig
from agent.contracts import Step, StepStatus, Task, TaskState
from agent.logging import EventLog
from agent.routing import Route
from agent.runtime import AgentRuntime
from agent.team import TeamCoordinator
from agent.tools import ToolContext


def _confirm_yes(step, decision):
    return True


class _Base(unittest.TestCase):
    """Mesmo harness de tests/test_m19_execution.py: planner determinístico,
    sem MCP e sem RAG — o que está sob teste é o runtime, não o modelo."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.wd = Path(self.tmp) / "wd"
        self.wd.mkdir()
        cfg = AgentConfig(state_root=Path(self.tmp) / "state")
        cfg.mcp_enabled = False
        cfg.rag_enabled = False
        self.cfg = cfg.ensure()
        self._make_plan, self._next_action = rt.make_plan, rt.next_action
        rt.make_plan = lambda llm, request, context: ["passo"]
        self.vistos: list[list[dict]] = []

    def tearDown(self):
        rt.make_plan, rt.next_action = self._make_plan, self._next_action

    def _script(self, accoes):
        seq = list(accoes)

        def fake_next(llm, request, plan_, registry, history, *a, **kw):
            self.vistos.append([dict(h) for h in history])
            return seq.pop(0) if seq else {"done": True, "result": "fim"}

        rt.next_action = fake_next

    def _runtime(self, **kw):
        return AgentRuntime(self.cfg, _confirm_yes, **kw)

    def _task(self):
        return Task(request="faz", working_directory=str(self.wd))

    def _armar_execucao_directa(self, runtime):
        """`_execute()` chamado à mão precisa do que `run()` normalmente põe."""
        runtime._exec_route = Route(intent="CODING", capabilities=["CODING"],
                                    matched=["p"], forced=False)
        runtime._broker_plan = None


# ---------------------------------------------------------------------------
# BLOCKER A — write-ahead
# ---------------------------------------------------------------------------
class TestWriteAhead(_Base):

    def _espiar_durante_run(self, accao, tool="write_file"):
        """Corre uma acção e captura o estado PERSISTIDO no instante exacto em
        que a tool está a produzir efeito — que é o estado que um SIGKILL
        deixaria para trás."""
        self._script([accao, {"done": True, "result": "fim"}])
        runtime = self._runtime()
        t = self._task()
        capturado = {}
        real = runtime.registry.get(tool).run

        def espiao(args, ctx):
            lido = runtime.store.load(t.id)
            capturado["steps"] = [(s.n, s.status.value, s.tool) for s in (lido.steps or [])]
            capturado["args"] = [dict(s.args or {}) for s in (lido.steps or [])]
            capturado["started"] = [s.started_at for s in (lido.steps or [])]
            capturado["txn"] = [dict(s.transaction or {}) for s in (lido.steps or [])]
            capturado["descricao"] = [s.description for s in (lido.steps or [])]
            capturado["revalidate"] = execctl.revalidate_before_resume(lido, self.cfg)
            return real(args, ctx)

        runtime.registry.get(tool).run = espiao
        try:
            t = runtime.run(t)
        finally:
            runtime.registry.get(tool).run = real
        return t, capturado, runtime

    def test_01_step_running_persistido_antes_de_spec_run(self):
        t, cap, _ = self._espiar_durante_run(
            {"tool": "write_file", "args": {"path": "a.txt", "content": "x"},
             "thought": "escrever a.txt"})
        self.assertEqual(cap["steps"], [(1, "RUNNING", "write_file")],
                         "o passo tem de estar PERSISTIDO em RUNNING antes do efeito")

    def test_02_o_running_persistido_traz_a_informacao_minima(self):
        t, cap, _ = self._espiar_durante_run(
            {"tool": "write_file", "args": {"path": "a.txt", "content": "x"},
             "thought": "escrever a.txt"})
        self.assertEqual(cap["args"][0].get("path"), "a.txt")
        self.assertEqual(cap["descricao"][0], "escrever a.txt")
        self.assertIsNotNone(cap["started"][0])
        # write_file sobre ficheiro novo é REVERSIBLE: a transação preparada
        # tem de estar lá, é dela que sai o veredicto de efeito na recuperação.
        self.assertTrue(cap["txn"][0].get("prepared"))
        self.assertEqual(cap["txn"][0].get("class"), sim.TransactionClass.REVERSIBLE.value)
        self.assertIsNone(cap["txn"][0].get("committed"))

    def test_03_apos_sucesso_o_mesmo_step_fica_done_sem_duplicar(self):
        t, _, _ = self._espiar_durante_run(
            {"tool": "write_file", "args": {"path": "a.txt", "content": "x"}})
        self.assertEqual(len(t.steps), 1, "o write-ahead não pode duplicar o Step")
        self.assertEqual(t.steps[0].status, StepStatus.DONE)
        self.assertTrue(t.steps[0].ok)
        self.assertEqual(t.current_step, 1)

    def test_04_apos_falha_o_mesmo_step_fica_failed_sem_duplicar(self):
        self._script([{"tool": "read_file", "args": {"path": "nao-existe.txt"}},
                      {"done": True, "result": "fim"}])
        t = self._runtime().run(self._task())
        alvo = [s for s in t.steps if s.tool == "read_file"]
        self.assertEqual(len(alvo), 1)
        self.assertEqual(alvo[0].status, StepStatus.FAILED)
        self.assertFalse(alvo[0].ok)

    def test_05_o_running_e_visivel_ao_resume(self):
        """SIGKILL simulado: o efeito ocorreu, o resultado nunca foi
        registado. É exactamente o estado que o espião observa."""
        _, cap, _ = self._espiar_durante_run(
            {"tool": "write_file", "args": {"path": "a.txt", "content": "x"}})
        self.assertEqual(cap["steps"][0][1], "RUNNING")
        self.assertTrue(cap["revalidate"]["stale"],
                        "um passo em voo tem de marcar o estado como obsoleto")
        self.assertTrue(any("efeito indeterminado" in r for r in cap["revalidate"]["reasons"]))


class TestRecuperacaoDoRunning(_Base):
    """Constrói à mão o estado pós-SIGKILL e retoma."""

    def _task_com_running(self, *, tool="write_file", args=None, txn=None, efeito=None):
        t = self._task()
        t.plan = ["passo"]
        s = Step(n=1, description="interrompido", tool=tool,
                 args=args if args is not None else {"path": "a.txt", "content": "novo"},
                 status=StepStatus.RUNNING)
        s.started_at = 1.0
        if txn is not None:
            s.transaction = txn
        t.steps.append(s)
        t.current_step = 1
        if efeito is not None:
            (self.wd / "a.txt").write_text(efeito, encoding="utf-8")
        return t

    def _retomar(self, t, accoes=None):
        self._script(accoes or [{"done": True, "result": "fim"}])
        runtime = self._runtime()
        self._armar_execucao_directa(runtime)
        runtime._execute(t, EventLog(self.cfg.logs_dir, t.id))
        return t, runtime

    def test_06_resume_nunca_transforma_running_em_done(self):
        for efeito in (None, "novo", "outra coisa"):
            with self.subTest(efeito=efeito):
                self.setUp()
                t = self._task_com_running(
                    txn=sim.prepare_transaction(
                        Step(n=1, description="", tool="write_file", args={}),
                        sim.SimulationResult(operation="write_file"),
                        sim.TransactionClass.REVERSIBLE, spec=self._runtime().registry.get("write_file"),
                        args={"path": "a.txt"}, ctx=ToolContext(self.wd, 10)),
                    efeito=efeito)
                t, _ = self._retomar(t)
                self.assertNotEqual(t.steps[0].status, StepStatus.DONE)
                self.assertEqual(t.steps[0].status, StepStatus.FAILED)
                self.assertFalse(t.steps[0].ok)

    def test_07_resume_nao_reexecuta_cegamente_o_running(self):
        """O efeito ocorreu. O resume não pode voltar a chamar a tool por
        iniciativa própria: `n = len(task.steps)` continua a impedi-lo."""
        t = self._task_com_running(efeito="novo")
        self._script([{"done": True, "result": "fim"}])
        runtime = self._runtime()
        self._armar_execucao_directa(runtime)
        chamadas = {"n": 0}
        real = runtime.registry.get("write_file").run

        def conta(args, ctx):
            chamadas["n"] += 1
            return real(args, ctx)

        runtime.registry.get("write_file").run = conta
        runtime._execute(t, EventLog(self.cfg.logs_dir, t.id))
        self.assertEqual(chamadas["n"], 0, "nenhuma reexecução automática do passo em voo")
        self.assertEqual(len(t.steps), 1, "e nenhum passo novo inventado pela recuperação")

    def test_08_recovery_conserva_que_o_efeito_e_indeterminado(self):
        """`run` não tem verificador de pós-condição: a resposta honesta é
        UNKNOWN, e tem de ficar escrita no estado E no que o modelo vê."""
        t = self._task_com_running(tool="run", args={"cmd": "echo ola"})
        t, _ = self._retomar(t)
        rec = t.steps[0].recovery
        self.assertTrue(rec.get("inflight"))
        self.assertEqual(rec.get("effect"), sim.EFFECT_UNKNOWN)
        self.assertIn("RECOVERY:UNKNOWN", t.steps[0].error)
        visto = self.vistos[0]
        self.assertTrue(any("RECOVERY:UNKNOWN" in h["summary"] for h in visto),
                        "o modelo tem de ver que houve uma operação de efeito indeterminado")

    def test_08b_os_quatro_casos_de_efeito_sao_distinguidos(self):
        wf = self._runtime().registry.get("write_file")
        ctx = ToolContext(self.wd, 10)

        # 1. efeito NÃO ocorreu: alvo era novo (REVERSIBLE) e continua ausente
        s = Step(n=1, description="", tool="write_file", args={"path": "novo.txt", "content": "c"},
                 status=StepStatus.RUNNING)
        s.transaction = sim.prepare_transaction(s, sim.SimulationResult(operation="write_file"),
                                                sim.TransactionClass.REVERSIBLE,
                                                spec=wf, args=s.args, ctx=ctx)
        self.assertEqual(sim.classify_inflight_effect(s, wf, ctx)["effect"], sim.EFFECT_NOT_APPLIED)

        # 2. efeito OCORREU: o mesmo passo, com o ficheiro presente
        (self.wd / "novo.txt").write_text("c", encoding="utf-8")
        self.assertEqual(sim.classify_inflight_effect(s, wf, ctx)["effect"], sim.EFFECT_APPLIED)

        # 2b. sobre ficheiro que JÁ existia (COMPENSATABLE): a existência não
        # prova nada — o estado anterior registado é que desempata.
        (self.wd / "velho.txt").write_text("antes", encoding="utf-8")
        s2 = Step(n=2, description="", tool="write_file", args={"path": "velho.txt", "content": "depois"},
                  status=StepStatus.RUNNING)
        s2.transaction = sim.prepare_transaction(s2, sim.SimulationResult(operation="write_file"),
                                                 sim.TransactionClass.COMPENSATABLE,
                                                 spec=wf, args=s2.args, ctx=ctx)
        self.assertEqual(sim.classify_inflight_effect(s2, wf, ctx)["effect"], sim.EFFECT_NOT_APPLIED,
                         "conteúdo anterior intacto: o write não chegou a acontecer")
        (self.wd / "velho.txt").write_text("depois", encoding="utf-8")
        self.assertEqual(sim.classify_inflight_effect(s2, wf, ctx)["effect"], sim.EFFECT_APPLIED)

        # 3. efeito PARCIAL: nem o estado anterior nem o esperado
        (self.wd / "velho.txt").unlink()
        self.assertEqual(sim.classify_inflight_effect(s2, wf, ctx)["effect"], sim.EFFECT_PARTIAL)

        # 4. informação insuficiente
        s3 = Step(n=3, description="", tool="run", args={"cmd": "x"}, status=StepStatus.RUNNING)
        self.assertEqual(sim.classify_inflight_effect(s3, self._runtime().registry.get("run"), ctx)["effect"],
                         sim.EFFECT_UNKNOWN)

    def test_08c_nunca_ha_caminho_automatico_running_para_done(self):
        """Adversarial: seja qual for o veredicto de efeito, o passo fecha
        FAILED. APPLIED é a leitura mais próxima de "correu bem" e continua
        a não ser sucesso — o `ok` da tool nunca foi observado."""
        for tool, args, efeito in (("write_file", {"path": "a.txt", "content": "x"}, "x"),
                                   ("write_file", {"path": "a.txt", "content": "x"}, None),
                                   ("run", {"cmd": "echo"}, None),
                                   ("read_file", {"path": "a.txt"}, "x")):
            with self.subTest(tool=tool, efeito=efeito):
                self.setUp()
                t = self._task_com_running(tool=tool, args=args, efeito=efeito)
                t, _ = self._retomar(t)
                self.assertEqual(t.steps[0].status, StepStatus.FAILED)
                self.assertIsNot(t.steps[0].ok, True)
                self.assertTrue(t.steps[0].recovery.get("inflight"))

    def test_08d_recuperacao_nao_conta_como_falha_consecutiva(self):
        """Ser interrompido não é estagnar: contar o passo em voo como falha
        consecutiva matava por estagnação uma task que só foi morta pelo SO."""
        t = self._task_com_running(tool="run", args={"cmd": "echo"})
        t, _ = self._retomar(t)
        st = execctl.state(t)
        self.assertEqual(st.get("consecutive_failures", 0), 0)
        self.assertEqual(st.get("total_failures", 0), 0)

    def test_17_round_trip_preserva_recovery_e_running(self):
        t = self._task_com_running(tool="run", args={"cmd": "echo"})
        ida = Task.from_dict(t.to_dict())
        self.assertEqual(ida.steps[0].status, StepStatus.RUNNING)
        self.assertEqual(ida.steps[0].recovery, {})
        t, _ = self._retomar(t)
        volta = Task.from_dict(t.to_dict())
        self.assertEqual(volta.steps[0].status, StepStatus.FAILED)
        self.assertEqual(volta.steps[0].recovery, t.steps[0].recovery)
        self.assertTrue(volta.steps[0].recovery["inflight"])


# ---------------------------------------------------------------------------
# BLOCKER B — reconstrução de history
# ---------------------------------------------------------------------------
class TestReconstrucaoDeHistory(_Base):

    def _steps_mistos(self):
        return [
            Step(n=1, description="", tool="list_dir", args={"path": "."},
                 status=StepStatus.DONE, ok=True, output="a.txt"),
            Step(n=2, description="", tool="read_file", args={"path": "x.txt"},
                 status=StepStatus.FAILED, ok=False, error="FileNotFoundError: x.txt"),
            Step(n=3, description="", tool="run", args={"cmd": "rm -rf /"},
                 status=StepStatus.BLOCKED, ok=False, error="negado pela policy: fora do workspace"),
            Step(n=4, description="", tool="write_file", args={"path": "b.txt"},
                 status=StepStatus.SKIPPED, ok=False, error="não confirmado pelo utilizador"),
            Step(n=5, description="", tool="list_dir", args={"path": "sub"},
                 status=StepStatus.DONE, ok=True, output="b.txt"),
            Step(n=6, description="", tool="run", args={"cmd": "pytest"},
                 status=StepStatus.FAILED, ok=False, error="2 failed"),
        ]

    def _reconstruir(self, steps):
        t = self._task()
        t.plan = ["passo"]
        t.steps = list(steps)
        t.current_step = len(t.steps)
        self._script([{"done": True, "result": "fim"}])
        runtime = self._runtime()
        self._armar_execucao_directa(runtime)
        runtime._execute(t, EventLog(self.cfg.logs_dir, t.id))
        return self.vistos[0]

    def test_09_10_11_history_reconstruido_inclui_failed_blocked_skipped(self):
        h = self._reconstruir(self._steps_mistos())
        ns = [e["n"] for e in h]
        self.assertEqual(ns, [1, 2, 3, 4, 5, 6], "a reconstrução perdeu passos terminais")

    def test_12_errors_e_reasons_sao_preservados(self):
        h = {e["n"]: e for e in self._reconstruir(self._steps_mistos())}
        self.assertIn("FileNotFoundError", h[2]["summary"])
        self.assertIn("negado pela policy", h[3]["summary"])
        self.assertIn("não confirmado pelo utilizador", h[4]["summary"])
        self.assertIn("2 failed", h[6]["summary"])

    def test_12b_nenhum_passo_aparece_como_done_se_nao_foi_done(self):
        h = {e["n"]: e for e in self._reconstruir(self._steps_mistos())}
        for n in (2, 3, 4, 6):
            self.assertFalse(h[n]["ok"], f"passo {n} não foi DONE e não pode aparecer como sucesso")
        for n in (1, 5):
            self.assertTrue(h[n]["ok"])

    def test_12c_igualdade_com_o_history_acumulado_ao_vivo(self):
        """A reconstrução não é uma política diferente da do runtime ao vivo:
        para o mesmo conjunto de passos tem de dar o mesmo."""
        steps = self._steps_mistos()
        runtime = self._runtime()
        acumulado = [runtime._hist(s) for s in steps]
        self.assertEqual(self._reconstruir(steps), acumulado)

    def test_13_limite_k_trunca_as_nao_done_e_preserva_todos_os_done(self):
        steps = [Step(n=1, description="", tool="list_dir", args={}, status=StepStatus.DONE,
                      ok=True, output="ok")]
        for i in range(2, 11):        # 9 falhas
            steps.append(Step(n=i, description="", tool="run", args={},
                              status=StepStatus.FAILED, ok=False, error=f"erro {i}"))
        steps.append(Step(n=11, description="", tool="list_dir", args={}, status=StepStatus.DONE,
                          ok=True, output="ok"))
        h = self._reconstruir(steps)
        ns = [e["n"] for e in h if e["n"]]
        self.assertIn(1, ns)
        self.assertIn(11, ns, "os DONE nunca são truncados")
        falhas = [n for n in ns if 2 <= n <= 10]
        self.assertEqual(falhas, [6, 7, 8, 9, 10],
                         f"K={rt._HISTORY_MAX_NAO_DONE} falhas mais recentes, em ordem")

    def test_14_contador_de_omissoes_existe_e_conta_certo(self):
        steps = [Step(n=i, description="", tool="run", args={}, status=StepStatus.FAILED,
                      ok=False, error=f"erro {i}") for i in range(1, 10)]
        h = self._reconstruir(steps)
        marcas = [e for e in h if e["n"] == 0]
        self.assertEqual(len(marcas), 1, "a omissão nunca pode ser silenciosa")
        self.assertIn("4 passo(s)", marcas[0]["summary"])
        self.assertEqual(h.index(marcas[0]), 0, "a marca fica onde os omitidos estavam")

    def test_14b_sem_omissoes_nao_ha_marca(self):
        h = self._reconstruir(self._steps_mistos())
        self.assertEqual([e for e in h if e["n"] == 0], [])

    def test_16_done_continua_a_nao_ser_reexecutado(self):
        steps = self._steps_mistos()
        t = self._task()
        t.plan = ["passo"]
        t.steps = list(steps)
        t.current_step = len(t.steps)
        self._script([{"done": True, "result": "fim"}])
        runtime = self._runtime()
        self._armar_execucao_directa(runtime)
        chamadas = {"n": 0}
        for nome in ("list_dir", "read_file", "run", "write_file"):
            spec = runtime.registry.get(nome)
            real = spec.run
            spec.run = lambda a, c, _r=real: (chamadas.__setitem__("n", chamadas["n"] + 1), _r(a, c))[1]
        runtime._execute(t, EventLog(self.cfg.logs_dir, t.id))
        self.assertEqual(chamadas["n"], 0)
        self.assertEqual(len(t.steps), 6, "nenhum passo acrescentado nem removido")


class TestHistoryAposReplanPorEstagnacao(_Base):
    """Segundo sítio de reconstrução: `runtime.py`, ramo de estagnação."""

    def _correr_ate_estagnar(self):
        """Três falhas idênticas disparam estagnação. O replan é forçado a
        material (o plano de teste é fixo, logo o replan real seria sempre
        não-material) e repõe os contadores exactamente como `_replan()` faz
        quando regenera plano — sem isso o loop volta a estagnar na iteração
        seguinte e nunca chega à reconstrução."""
        self.cfg.max_consecutive_failures = 3
        self.cfg.max_steps = 12
        self._script([{"tool": "read_file", "args": {"path": "nao-existe.txt"}}] * 3
                     + [{"done": True, "result": "fim"}] * 6)
        runtime = self._runtime()

        fase = {"v": "arranque"}
        reconstruidos: list[tuple[str, list[dict]]] = []
        real_rebuild = runtime._rebuild_history

        def espiar_rebuild(task):
            h = real_rebuild(task)
            reconstruidos.append((fase["v"], h))
            return h

        real_replan = runtime._replan

        def replan_material(task, log, **kw):
            real_replan(task, log, **kw)
            st = execctl.state(task)
            st["consecutive_failures"] = 0
            st["last_failure_signature"] = ""
            fase["v"] = "pos-estagnacao"
            return {"replanned": True, "material": True, "loop_detected": False}

        runtime._rebuild_history = espiar_rebuild
        runtime._replan = replan_material
        t = runtime.run(self._task())
        return t, reconstruidos

    def test_15_as_falhas_que_motivaram_o_replan_nao_desaparecem(self):
        t, reconstruidos = self._correr_ate_estagnar()
        pos = [h for fase, h in reconstruidos if fase == "pos-estagnacao"]
        self.assertTrue(pos, "o ramo de estagnação não chegou a reconstruir o history")
        falhas = [e for e in pos[0] if not e["ok"]]
        self.assertEqual(len(falhas), 3,
                         "a reconstrução pós-replan apagou as falhas que a motivaram")
        self.assertTrue(all("nao-existe.txt" in str(e["args"]) for e in falhas))
        self.assertTrue(all("não é ficheiro" in e["summary"] for e in falhas))

    def test_15b_essa_reconstrucao_chega_mesmo_ao_modelo(self):
        """Não basta reconstruir bem: o history reconstruído é o que vai na
        chamada seguinte a `next_action`."""
        t, reconstruidos = self._correr_ate_estagnar()
        pos = [h for fase, h in reconstruidos if fase == "pos-estagnacao"][0]
        self.assertIn(pos, self.vistos)
        self.assertEqual(self.vistos[-1], pos)


# ---------------------------------------------------------------------------
# Fronteira com M29/M36.1/M36.2 — history é contexto, nunca prova
# ---------------------------------------------------------------------------
class TestHistoryForaDaPipelineDeEvidencia(_Base):

    def test_18_o_history_nao_entra_na_evidencia_nem_na_verificacao(self):
        from agent import verification as verif
        t = self._task()
        t.plan = ["passo"]
        t.steps = [
            Step(n=1, description="", tool="run", args={"cmd": "pytest"},
                 status=StepStatus.FAILED, ok=False, error="2 failed"),
            Step(n=2, description="", tool="run", args={"cmd": "x"},
                 status=StepStatus.RUNNING),
        ]
        t.current_step = 2
        self._script([{"done": True, "result": "fim"}])
        runtime = self._runtime()
        self._armar_execucao_directa(runtime)
        runtime._execute(t, EventLog(self.cfg.logs_dir, t.id))

        evid = verif.gather_evidence(t, artifact_store=None)
        blob = repr(evid)
        self.assertNotIn("RECOVERY:UNKNOWN", blob,
                         "o veredicto de recuperação é contexto, nunca evidência")
        self.assertNotIn("2 failed", blob)
        self.assertEqual([e for e in evid if "recovery" in repr(e).lower()], [])
        # e nada disto criou resultados de verificação
        self.assertFalse((t.context or {}).get("verification", {}).get("results"))

    def test_18b_hist_continua_a_ser_so_os_cinco_campos_de_contexto(self):
        """`_hist()` não foi alterado: é o mesmo contrato para o history ao
        vivo e para o reconstruído."""
        s = Step(n=1, description="", tool="run", args={"cmd": "x"},
                 status=StepStatus.FAILED, ok=False, error="boom")
        self.assertEqual(set(self._runtime()._hist(s)), {"n", "tool", "args", "ok", "summary"})


# ---------------------------------------------------------------------------
# TeamCoordinator — a mesma propriedade, no outro caminho de execução
#
# `AgentRuntime.run()` escolhe ENTRE `TeamCoordinator.run()` e `_execute()`.
# O write-ahead e a reconciliação tinham sido postos só no segundo, por isso
# um papel de equipa aplicava efeitos com o store a zeros e uma equipa
# retomada nunca fechava o passo em voo — a task podia até terminar
# COMPLETED com um RUNNING por resolver lá dentro.
# ---------------------------------------------------------------------------
class _TeamBase(_Base):

    def setUp(self):
        super().setUp()
        self._team_next = team_mod.next_action
        self.team_vistos: list[tuple[str, list[dict]]] = []

    def tearDown(self):
        team_mod.next_action = self._team_next
        super().tearDown()

    @staticmethod
    def _papel(request: str) -> str:
        # "[PAPEL: SPECIALIST — foco: análise de dados] pedido"
        return request.split("PAPEL: ", 1)[1].split(" —", 1)[0]

    @staticmethod
    def _foco(request: str) -> str:
        return request.split("foco: ", 1)[1].split("]", 1)[0]

    def _team_script(self, por_papel: dict[str, list[dict]], *, por_foco=None):
        """`team.py` faz `from .planner import next_action` no seu PRÓPRIO
        namespace: é uma referência distinta da de `runtime.py` e tem de ser
        substituída em separado."""
        seq = {k: list(v) for k, v in por_papel.items()}
        seq_foco = {k: list(v) for k, v in (por_foco or {}).items()}

        def fake(llm, request, plan_, registry, history, *a, **kw):
            papel, foco = self._papel(request), self._foco(request)
            self.team_vistos.append((foco if foco in seq_foco else papel,
                                     [dict(h) for h in history]))
            acts = seq_foco.get(foco) if foco in seq_foco else seq.get(papel, [])
            return acts.pop(0) if acts else {"done": True, "result": "fim"}

        team_mod.next_action = fake

    def _team_runtime(self, capabilities=("CODING",), confirm=_confirm_yes):
        runtime = AgentRuntime(self.cfg, confirm)

        def fake_complete(messages, task="general", temperature=0.2, **kw):
            sys_msg = messages[0]["content"] if messages else ""
            return "[]" if sys_msg == team_mod._CRITIC_SYSTEM else "síntese final."

        runtime.llm.complete = fake_complete
        runtime._exec_route = Route(intent=capabilities[0], capabilities=list(capabilities),
                                    matched=[], forced=False)
        runtime._broker_plan = Plan(mode="FAST", model="m-test", placement="LOCAL",
                                    agents=len(capabilities), capabilities=list(capabilities))
        return runtime

    def _team_task(self):
        t = Task(request="faz", working_directory=str(self.wd))
        t.context = {"team_mode": 1, "surface": "ai"}
        return t

    def _correr(self, runtime, task):
        log = EventLog(self.cfg.logs_dir, task.id)
        TeamCoordinator(runtime, log).run(task, log)
        return task

    def _crash(self, *, aplicar_efeito, ficheiro="a.txt", conteudo="novo", pre=None):
        """Corre uma equipa até ao instante em que a tool produziria efeito,
        guarda o estado PERSISTIDO desse instante e repõe-no no store no fim:
        é exactamente o que um SIGKILL deixaria para trás. `aplicar_efeito`
        separa "morreu antes de tocar no disco" de "morreu depois de escrever
        e antes de registar" — no store as duas são indistinguíveis, que é
        precisamente o problema."""
        if pre is not None:
            (self.wd / ficheiro).write_text(pre)
        self._team_script({"SPECIALIST": [
            {"tool": "write_file", "args": {"path": ficheiro, "content": conteudo},
             "thought": "escrever"}]})
        runtime = self._team_runtime()
        t = self._team_task()
        morto = {}
        real = runtime.registry.get("write_file").run

        def espiao(args, ctx):
            morto["estado"] = runtime.store.load(t.id).to_dict()
            morto["existia_no_instante"] = (self.wd / ficheiro).exists()
            return real(args, ctx) if aplicar_efeito else (True, "", "")

        runtime.registry.get("write_file").run = espiao
        try:
            self._correr(runtime, t)
        finally:
            runtime.registry.get("write_file").run = real
        # o processo morreu no instante capturado: tudo o que foi persistido
        # depois disso nunca existiu.
        runtime.store.save(Task.from_dict(morto["estado"]))
        return morto, runtime

    def _retomar(self, runtime, task_id, script=None):
        lido = runtime.store.load(task_id)
        if script is not None:
            script()
        return self._correr(runtime, lido)


class TestTeamWriteAhead(_TeamBase):

    def _espiar(self, accao, *, tool="write_file", capabilities=("CODING",)):
        self._team_script({"SPECIALIST": [accao]})
        runtime = self._team_runtime(capabilities)
        t = self._team_task()
        cap = {}
        real = runtime.registry.get(tool).run

        def espiao(args, ctx):
            lido = runtime.store.load(t.id)
            cap["steps"] = [(s.n, s.status.value, s.tool) for s in (lido.steps or [])]
            cap["started"] = [s.started_at for s in (lido.steps or [])]
            cap["txn"] = [dict(s.transaction or {}) for s in (lido.steps or [])]
            cap["alvo_existe"] = (self.wd / str(args.get("path", ""))).exists()
            cap["revalidate"] = execctl.revalidate_before_resume(lido, self.cfg)
            return real(args, ctx)

        runtime.registry.get(tool).run = espiao
        try:
            self._correr(runtime, t)
        finally:
            runtime.registry.get(tool).run = real
        return t, cap, runtime

    def test_20_papel_persiste_running_antes_de_spec_run(self):
        t, cap, _ = self._espiar({"tool": "write_file", "args": {"path": "a.txt", "content": "x"},
                                  "thought": "escrever a.txt"})
        self.assertEqual(cap["steps"], [(1, "RUNNING", "write_file")],
                         "um papel de equipa tem de persistir o passo em RUNNING antes do efeito")
        self.assertIsNotNone(cap["started"][0])

    def test_21_o_store_ve_o_passo_antes_de_o_efeito_existir(self):
        t, cap, _ = self._espiar({"tool": "write_file", "args": {"path": "a.txt", "content": "x"},
                                  "thought": "escrever a.txt"})
        self.assertFalse(cap["alvo_existe"],
                         "o efeito não pode preceder a persistência do passo")
        self.assertTrue(cap["revalidate"]["stale"])
        self.assertIn("efeito indeterminado", " ".join(cap["revalidate"]["reasons"]))

    def test_22_transaccao_preparada_pelo_mecanismo_de_m18(self):
        (self.wd / "a.txt").write_text("antigo")
        t, cap, _ = self._espiar({"tool": "write_file", "args": {"path": "a.txt", "content": "novo"},
                                  "thought": "reescrever a.txt"})
        txn = cap["txn"][0]
        self.assertEqual(txn["class"], sim.TransactionClass.COMPENSATABLE.value)
        self.assertTrue(txn["prepared"])
        self.assertIsNone(txn["committed"])
        self.assertEqual(txn["previous_content_hash"],
                         sim.hashlib.sha256(b"antigo").hexdigest()[:16],
                         "sem o hash do estado anterior não há como distinguir "
                         "um write que correu de um que não chegou a correr")

    def test_23_o_formato_da_transaccao_e_o_mesmo_do_caminho_single_agent(self):
        """§3: nenhum formato novo — o que `team.py` produz tem de ser
        exactamente o que `classify_inflight_effect()` já sabe ler."""
        (self.wd / "a.txt").write_text("antigo")
        _, cap_team, _ = self._espiar({"tool": "write_file",
                                       "args": {"path": "a.txt", "content": "novo"},
                                       "thought": "reescrever"})
        (self.wd / "b.txt").write_text("antigo")
        self._script([{"tool": "write_file", "args": {"path": "b.txt", "content": "novo"},
                       "thought": "reescrever"}, {"done": True, "result": "fim"}])
        runtime = self._runtime()
        t2 = self._task()
        cap_single = {}
        real = runtime.registry.get("write_file").run

        def espiao(args, ctx):
            cap_single["txn"] = dict((runtime.store.load(t2.id).steps or [])[0].transaction or {})
            return real(args, ctx)

        runtime.registry.get("write_file").run = espiao
        try:
            runtime.run(t2)
        finally:
            runtime.registry.get("write_file").run = real
        self.assertEqual(set(cap_team["txn"][0]), set(cap_single["txn"]))
        self.assertEqual(cap_team["txn"][0]["class"], cap_single["txn"]["class"])
        self.assertEqual(cap_team["txn"][0]["previous_content_hash"],
                         cap_single["txn"]["previous_content_hash"])

    def test_24_transaccao_fechada_no_fim_nao_deixa_resume_falsamente_obsoleto(self):
        """Preparar sem fechar faria `revalidate_before_resume()` declarar
        obsoleto um passo de equipa que terminou bem."""
        (self.wd / "a.txt").write_text("antigo")
        t, _, _ = self._espiar({"tool": "write_file", "args": {"path": "a.txt", "content": "novo"},
                                "thought": "reescrever"})
        passo = [s for s in t.steps if s.tool == "write_file"][0]
        self.assertEqual(passo.status, StepStatus.DONE)
        self.assertTrue(passo.transaction["committed"])
        self.assertTrue(passo.transaction["verification"]["ok"])
        self.assertFalse(execctl.revalidate_before_resume(t, self.cfg)["stale"])

    def test_25_caminhos_sem_execucao_continuam_sem_running_persistido(self):
        """§11: tool desconhecida e recusa do utilizador não são passos em
        voo — nada foi executado, logo nada pode ter produzido efeito."""
        (self.wd / "alvo.txt").write_text("conteudo")
        self._team_script({"SPECIALIST": [
            {"tool": "nao_existe", "args": {}, "thought": "tool inventada"},
            {"tool": "delete", "args": {"path": "alvo.txt"}, "thought": "apagar"}]})
        runtime = self._team_runtime(confirm=lambda step, decision: False)
        t = self._correr(runtime, self._team_task())
        estados = {s.tool: s.status for s in t.steps}
        self.assertEqual(estados["nao_existe"], StepStatus.FAILED)
        self.assertEqual(estados["delete"], StepStatus.SKIPPED)
        self.assertTrue((self.wd / "alvo.txt").exists(), "recusa não pode ter efeito")
        for s in t.steps:
            self.assertNotEqual(s.status, StepStatus.RUNNING)
            self.assertFalse(s.transaction,
                             "um passo não aprovado não prepara transacção nenhuma")
        lido = runtime.store.load(t.id)
        self.assertFalse(execctl.revalidate_before_resume(lido, self.cfg)["stale"])

    def test_26_dois_papeis_em_paralelo_nao_se_apagam_no_store(self):
        """§6: o `save` de um worker serializa a task INTEIRA — o RUNNING do
        outro vai no mesmo snapshot e nunca desaparece."""
        self._team_script({}, por_foco={
            "Análise de Dados": [{"tool": "write_file", "args": {"path": "a.txt", "content": "A"},
                                  "thought": "A"}],
            "Documentos": [{"tool": "write_file", "args": {"path": "b.txt", "content": "B"},
                            "thought": "B"}]})
        runtime = self._team_runtime(("DATA", "DOCS"))
        t = self._team_task()
        real = runtime.registry.get("write_file").run
        porta = threading.Barrier(2, timeout=20)
        obs = {}

        def ler():
            return [(s.n, s.status.value, (s.args or {}).get("path"))
                    for s in (runtime.store.load(t.id).steps or [])]

        def espiao(args, ctx):
            porta.wait()                       # ambos já fizeram write-ahead + save
            if args["path"] == "a.txt":
                obs["ambos_running"] = ler()
                return real(args, ctx)         # A fecha primeiro
            for _ in range(400):               # B espera até ver A fechado no store
                estado = ler()
                if any(st == "DONE" for _, st, _ in estado):
                    break
                time.sleep(0.01)
            obs["a_done_b_running"] = estado
            return real(args, ctx)

        runtime.registry.get("write_file").run = espiao
        try:
            self._correr(runtime, t)
        finally:
            runtime.registry.get("write_file").run = real
        self.assertEqual({(n, st) for n, st, _ in obs["ambos_running"]},
                         {(1, "RUNNING"), (2, "RUNNING")},
                         "ambos os papéis têm de estar RUNNING no store antes de qualquer "
                         "um terminar")
        self.assertEqual({p for _, _, p in obs["ambos_running"]}, {"a.txt", "b.txt"})
        self.assertEqual(sorted(st for _, st, _ in obs["a_done_b_running"]), ["DONE", "RUNNING"])
        final = runtime.store.load(t.id)
        escritas = [s for s in final.steps if s.tool == "write_file"]
        self.assertEqual(len(escritas), 2, "nenhum passo pode ser perdido pelo save do outro")
        self.assertTrue(all(s.status == StepStatus.DONE for s in escritas))
        self.assertEqual({s.n for s in escritas}, {1, 2})


class TestTeamRecuperacaoDoRunning(_TeamBase):

    def test_27_crash_antes_do_efeito_deixa_running_persistido_e_alvo_intacto(self):
        morto, runtime = self._crash(aplicar_efeito=False)
        estado = Task.from_dict(morto["estado"])
        self.assertEqual([(s.n, s.status.value) for s in estado.steps], [(1, "RUNNING")])
        self.assertFalse((self.wd / "a.txt").exists())
        t = self._retomar(runtime, estado.id)
        passo = t.steps[0]
        self.assertEqual(passo.status, StepStatus.FAILED)
        self.assertEqual(passo.recovery["effect"], sim.EFFECT_NOT_APPLIED)
        self.assertTrue(passo.recovery["inflight"])

    def test_28_crash_depois_do_efeito_e_classificado_como_aplicado(self):
        morto, runtime = self._crash(aplicar_efeito=True)
        estado = Task.from_dict(morto["estado"])
        self.assertEqual(estado.steps[0].status, StepStatus.RUNNING)
        self.assertTrue((self.wd / "a.txt").exists())
        t = self._retomar(runtime, estado.id)
        self.assertEqual(t.steps[0].recovery["effect"], sim.EFFECT_APPLIED)
        self.assertEqual(t.steps[0].status, StepStatus.FAILED,
                         "RUNNING reconciliado nunca vira DONE")

    def test_29_ficheiro_preexistente_e_desempatado_pelo_hash_anterior(self):
        """§7D: a pós-condição de `write_file` só testa existência. Sobre um
        ficheiro que já existia responderia APPLIED nos dois casos; é o
        `previous_content_hash` da transacção que separa os dois."""
        morto, runtime = self._crash(aplicar_efeito=False, pre="antigo")
        t = self._retomar(runtime, Task.from_dict(morto["estado"]).id)
        self.assertEqual(t.steps[0].recovery["effect"], sim.EFFECT_NOT_APPLIED)
        self.assertEqual(t.steps[0].recovery["verified_by"],
                         "transaction:previous_content_hash")
        self.assertEqual((self.wd / "a.txt").read_text(), "antigo")

        self.setUp()                           # segundo cenário, workspace limpo
        morto2, runtime2 = self._crash(aplicar_efeito=True, pre="antigo")
        t2 = self._retomar(runtime2, Task.from_dict(morto2["estado"]).id)
        self.assertEqual(t2.steps[0].recovery["effect"], sim.EFFECT_APPLIED)
        self.assertEqual((self.wd / "a.txt").read_text(), "novo")

    def test_30_tool_read_only_interrompida_nunca_teve_efeito(self):
        """§7F: `read_file` interrompido não precisa de transacção nenhuma —
        o contrato da tool já prova que efeito externo não era possível."""
        t = self._team_task()
        t.plan = ["passo"]
        t.steps = [Step(n=1, description="[SPECIALIST] ler", tool="read_file",
                        args={"path": "a.txt"}, status=StepStatus.RUNNING)]
        self._team_script({})
        runtime = self._team_runtime()
        runtime.store.save(t)
        t = self._retomar(runtime, t.id)
        self.assertEqual(t.steps[0].recovery["effect"], sim.EFFECT_NOT_APPLIED)
        self.assertEqual(t.steps[0].recovery["verified_by"], "read_only")

    def test_31_varios_running_simultaneos_sao_todos_reconciliados(self):
        """§8.3: dois papéis em voo quando o processo morreu."""
        t = self._team_task()
        t.plan = ["passo"]
        (self.wd / "b.txt").write_text("existe")
        # as transacções são as que o write-ahead de `team.py` teria preparado:
        # 'a.txt' não existia (REVERSIBLE), 'b.txt' existia (COMPENSATABLE).
        t.steps = [Step(n=1, description="[A]", tool="write_file",
                        args={"path": "a.txt", "content": "x"}, status=StepStatus.RUNNING,
                        transaction={"class": sim.TransactionClass.REVERSIBLE.value,
                                     "prepared": True, "committed": None,
                                     "previous_content_hash": ""}),
                   Step(n=2, description="[B]", tool="write_file",
                        args={"path": "b.txt", "content": "y"}, status=StepStatus.RUNNING,
                        transaction={"class": sim.TransactionClass.COMPENSATABLE.value,
                                     "prepared": True, "committed": None,
                                     "previous_content_hash": "0" * 16})]
        self._team_script({})
        runtime = self._team_runtime()
        runtime.store.save(t)
        t = self._retomar(runtime, t.id)
        self.assertEqual([s.status for s in t.steps[:2]],
                         [StepStatus.FAILED, StepStatus.FAILED])
        self.assertTrue(all(s.recovery.get("inflight") for s in t.steps[:2]))
        self.assertEqual([s.recovery["effect"] for s in t.steps[:2]],
                         [sim.EFFECT_NOT_APPLIED, sim.EFFECT_APPLIED])

    def test_32_running_ja_reconciliado_nao_e_reclassificado(self):
        """§8.2: o veredicto é escrito uma vez. Um segundo resume não volta a
        interrogar o disco — o passo já não está em voo."""
        morto, runtime = self._crash(aplicar_efeito=True)
        tid = Task.from_dict(morto["estado"]).id
        chamadas = []
        real = sim.classify_inflight_effect

        def contar(step, spec, ctx):
            chamadas.append(step.n)
            return real(step, spec, ctx)

        sim.classify_inflight_effect = contar
        try:
            t1 = self._retomar(runtime, tid)
            veredicto, erro = dict(t1.steps[0].recovery), t1.steps[0].error
            t2 = self._retomar(runtime, tid)
        finally:
            sim.classify_inflight_effect = real
        self.assertEqual(chamadas, [1], "o passo foi reclassificado num segundo resume")
        self.assertEqual(t2.steps[0].recovery, veredicto)
        self.assertEqual(t2.steps[0].error, erro)
        self.assertEqual(t2.steps[0].status, StepStatus.FAILED)

    def test_33_resume_de_equipa_sem_running_nao_muda_nada(self):
        """§8.4: nenhum passo em voo, nenhum veredicto inventado."""
        t = self._team_task()
        t.plan = ["passo"]
        t.steps = [Step(n=1, description="[A]", tool="read_file", args={"path": "a.txt"},
                        status=StepStatus.DONE, ok=True, output="conteudo"),
                   Step(n=2, description="[B]", tool="run", args={"cmd": "x"},
                        status=StepStatus.FAILED, ok=False, error="boom")]
        self._team_script({})
        runtime = self._team_runtime()
        runtime.store.save(t)
        antes = [(s.n, s.status, s.ok, s.error) for s in t.steps]
        t = self._retomar(runtime, t.id)
        self.assertEqual([(s.n, s.status, s.ok, s.error) for s in t.steps[:2]], antes)
        self.assertTrue(all(not s.recovery for s in t.steps[:2]))


class TestTeamResumeOrdemEHistory(_TeamBase):

    def test_34_reconcile_corre_antes_de_qualquer_trabalho_novo(self):
        """§4: a ordem é reconcile -> rebuild -> trabalho novo. Ao contrário,
        um papel novo escreveria sobre um efeito em voo ainda por classificar."""
        morto, runtime = self._crash(aplicar_efeito=True)
        tid = Task.from_dict(morto["estado"]).id
        ordem = []
        real_rec, real_reb = runtime._reconcile_inflight, runtime._rebuild_history
        real_run = runtime.registry.get("write_file").run

        def rec(task, tctx, log):
            ordem.append("reconcile")
            return real_rec(task, tctx, log)

        def reb(task):
            ordem.append("rebuild")
            return real_reb(task)

        def tool(args, ctx):
            ordem.append("tool")
            return real_run(args, ctx)

        def espiar_next(llm, request, plan_, registry, history, *a, **kw):
            ordem.append("next_action")
            return {"tool": "write_file", "args": {"path": "c.txt", "content": "z"},
                    "thought": "novo"} if ordem.count("next_action") == 1 else \
                   {"done": True, "result": "fim"}

        runtime._reconcile_inflight, runtime._rebuild_history = rec, reb
        runtime.registry.get("write_file").run = tool
        team_mod.next_action = espiar_next
        try:
            self._retomar(runtime, tid)
        finally:
            runtime.registry.get("write_file").run = real_run
        self.assertEqual(ordem[:2], ["reconcile", "rebuild"])
        self.assertIn("tool", ordem, "o cenário tinha de produzir trabalho novo")
        self.assertLess(ordem.index("rebuild"), ordem.index("next_action"))
        self.assertLess(ordem.index("rebuild"), ordem.index("tool"))

    def test_35_o_papel_retomado_recebe_o_history_reconciliado(self):
        """§5: `history=[]` numa task retomada apagava do contexto o passo em
        voo e as falhas anteriores."""
        morto, runtime = self._crash(aplicar_efeito=True)
        tid = Task.from_dict(morto["estado"]).id
        self.team_vistos.clear()
        self._team_script({})
        t = self._retomar(runtime, tid)
        vistos = [h for _, h in self.team_vistos]
        self.assertTrue(vistos, "nenhum papel chegou a deliberar no resume")
        primeiro = vistos[0]
        self.assertTrue(primeiro, "o papel retomado recebeu history vazia")
        self.assertEqual([e["n"] for e in primeiro], [1])
        self.assertEqual(primeiro[0]["tool"], "write_file")
        self.assertFalse(primeiro[0]["ok"])
        self.assertIn("RECOVERY:APPLIED", primeiro[0]["summary"])
        # e é exactamente o que a reconstrução produz a partir do persistido
        self.assertEqual(primeiro, runtime._rebuild_history(t)[:1])

    def test_36_sem_rerun_cego_do_passo_reconciliado(self):
        """§9: o papel retomado vê no contexto que a escrita já aconteceu e
        não volta a pedi-la. `tool_calls_after_resume == 0`."""
        morto, runtime = self._crash(aplicar_efeito=True)
        tid = Task.from_dict(morto["estado"]).id
        chamadas = []
        real = runtime.registry.get("write_file").run

        def contar(args, ctx):
            chamadas.append(dict(args))
            return real(args, ctx)

        def papel_consciente(llm, request, plan_, registry, history, *a, **kw):
            # decisão real de um papel: só repete a escrita se nada no
            # contexto disser que ela já aconteceu.
            if any(h.get("tool") == "write_file" for h in history):
                return {"done": True, "result": "a escrita já consta do histórico"}
            return {"tool": "write_file", "args": {"path": "a.txt", "content": "novo"},
                    "thought": "escrever"}

        runtime.registry.get("write_file").run = contar
        team_mod.next_action = papel_consciente
        try:
            self._retomar(runtime, tid)
        finally:
            runtime.registry.get("write_file").run = real
        self.assertEqual(chamadas, [], "o efeito já aplicado foi repetido às cegas")

    def test_37_history_de_equipa_preserva_bloqueios_e_recusas(self):
        """A mesma população do caminho single-agent: DONE, FAILED, BLOCKED e
        SKIPPED. Um resume que só mostrasse DONE escondia as recusas."""
        t = self._team_task()
        t.plan = ["passo"]
        t.steps = [Step(n=1, description="", tool="read_file", args={"path": "a.txt"},
                        status=StepStatus.DONE, ok=True, output="ok"),
                   Step(n=2, description="", tool="delete", args={"path": "b.txt"},
                        status=StepStatus.BLOCKED, ok=False, error="negado pela policy: x"),
                   Step(n=3, description="", tool="delete", args={"path": "c.txt"},
                        status=StepStatus.SKIPPED, ok=False,
                        error="não confirmado pelo utilizador"),
                   Step(n=4, description="", tool="run", args={"cmd": "x"},
                        status=StepStatus.FAILED, ok=False, error="boom")]
        self._team_script({})
        runtime = self._team_runtime()
        runtime.store.save(t)
        self.team_vistos.clear()
        t = self._retomar(runtime, t.id)
        vistos = [h for _, h in self.team_vistos]
        self.assertTrue(vistos)
        self.assertEqual([e["n"] for e in vistos[0]], [1, 2, 3, 4])
        blob = " ".join(e["summary"] for e in vistos[0])
        self.assertIn("negado pela policy", blob)
        self.assertIn("não confirmado pelo utilizador", blob)

    def test_38_caminho_single_agent_intacto(self):
        """Regressão: a task sem `team_mode` continua a passar por
        `_execute()`, com o mesmo write-ahead e a mesma reconciliação."""
        t = self._task()
        t.plan = ["passo"]
        t.steps = [Step(n=1, description="", tool="write_file",
                        args={"path": "a.txt", "content": "x"}, status=StepStatus.RUNNING)]
        self._script([{"done": True, "result": "fim"}])
        runtime = self._runtime()
        self._armar_execucao_directa(runtime)
        runtime._execute(t, EventLog(self.cfg.logs_dir, t.id))
        self.assertEqual(t.steps[0].status, StepStatus.FAILED)
        self.assertTrue(t.steps[0].recovery["inflight"])
        self.assertEqual(self.vistos[0][0]["n"], 1,
                         "o history reconstruído do caminho single-agent não mudou")


if __name__ == "__main__":
    unittest.main()
