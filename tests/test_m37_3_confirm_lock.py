"""M37.3: a confirmação interactiva não segura o lock do alvo.

Contrato (runtime single-agent e TeamCoordinator, mesmo `effect_lock`):
  1. policy e confirmação ANTES de trancar o alvo;
  2. aprovado -> tranca o alvo;
  3. simulação/transacção recalculadas sob o lock (o `previous_content_hash`
     descreve o estado que vai mesmo ser mutado);
  4. RUNNING persistido e execução/commit como antes;
  5. recusa ou adiamento: nenhum lock de alvo, nenhuma transacção;
  6. recuperação/replaneamento só depois de soltar o alvo;
  7. alvos diferentes continuam concorrentes.
"""
from __future__ import annotations

import hashlib
import threading
import time
from contextlib import contextmanager
from unittest import mock

from agent import effect_lock as el
from agent import runtime as rt_mod
from agent import simulation as sim
from agent import team as team_mod
from agent.contracts import Decision, RiskLevel, StepStatus, TaskState
from agent.logging import EventLog
from agent.policy import PolicyResult
from agent.runtime import AgentRuntime, ConfirmationDeferred
from agent.team import TeamCoordinator
from agent.tools import ToolContext
from tests.test_m36_3a_recovery import _Base, _TeamBase

CONFIRMAR = "confirmar"


def _write(path, content, thought="escrever"):
    return {"tool": "write_file", "args": {"path": path, "content": content}, "thought": thought}


def _h16(texto: str) -> str:
    return hashlib.sha256(texto.encode()).hexdigest()[:16]


class _Comum:
    """Policy que pede confirmação só para escritas com conteúdo CONFIRMAR*;
    espião que conta aquisições REAIS (alvo mutante) do effect lock."""

    def _policy_confirma(self, runtime):
        real = runtime.policy.decide

        def decide(spec, args, *a, **kw):
            if spec.name == "write_file" and str(args.get("content", "")).startswith(CONFIRMAR):
                return PolicyResult(Decision.CONFIRM, RiskLevel.DESTRUCTIVE, "teste M37.3")
            return real(spec, args, *a, **kw)

        p = mock.patch.object(runtime.policy, "decide", side_effect=decide)
        p.start()
        self.addCleanup(p.stop)

    def _espiar_lock(self, modulo):
        adquiridos = []
        real = el.effect_lock

        @contextmanager
        def espiao(directory, tool_name, args, ctx):
            with real(directory, tool_name, args, ctx) as alvo:
                if alvo is not None:
                    adquiridos.append(alvo)
                yield alvo

        p = mock.patch.object(modulo, "effect_lock", espiao)
        p.start()
        self.addCleanup(p.stop)
        return adquiridos

    def _livre(self, path="a.txt", espera=2.0) -> bool:
        """Outra thread (o lock é reentrante na mesma) consegue o alvo?"""
        feito = threading.Event()

        def tenta():
            with el.effect_lock(el.lock_dir(self.cfg), "write_file", {"path": path},
                                ToolContext(self.wd, 30)):
                feito.set()
        th = threading.Thread(target=tenta, daemon=True)
        th.start()
        ok = feito.wait(espera)
        th.join(espera)
        return ok


# ---------------------------------------------------------------------------
# single-agent
# ---------------------------------------------------------------------------
class TestSingleAgent(_Comum, _Base):

    def _correr(self, confirm, accoes=None):
        self._script(accoes or [_write("a.txt", CONFIRMAR), {"done": True, "result": "fim"}])
        runtime = AgentRuntime(self.cfg, confirm)
        self._policy_confirma(runtime)
        adquiridos = self._espiar_lock(rt_mod)
        t = runtime.run(self._task())
        return runtime, runtime.store.load(t.id), adquiridos

    def test_confirmacao_lenta_nao_segura_o_alvo(self):
        visto = {}

        def confirm(step, decision):
            time.sleep(1.5)                  # humano a pensar
            visto["livre"] = self._livre()
            return True

        _, disco, adquiridos = self._correr(confirm)
        self.assertTrue(visto["livre"], "o alvo estava trancado durante a confirmação")
        self.assertEqual(disco.steps[0].status, StepStatus.DONE)
        self.assertEqual(len(adquiridos), 1)

    def test_recusa_sem_transaccao_nem_lock(self):
        (self.wd / "a.txt").write_text("base")
        _, disco, adquiridos = self._correr(lambda s, d: False)
        passo = disco.steps[0]
        self.assertEqual(passo.status, StepStatus.SKIPPED)
        self.assertFalse(passo.transaction)
        self.assertEqual(adquiridos, [])
        self.assertEqual((self.wd / "a.txt").read_text(), "base")

    def test_adiada_sem_transaccao_nem_lock(self):
        def confirm(step, decision):
            raise ConfirmationDeferred()

        _, disco, adquiridos = self._correr(confirm)
        self.assertEqual(disco.status, TaskState.WAITING_CONFIRMATION)
        self.assertEqual(disco.steps, [])
        self.assertEqual(adquiridos, [])
        self.assertTrue(self._livre())

    def test_hash_anterior_capturado_sob_o_lock_depois_da_aprovacao(self):
        """Outro escritor muda o alvo durante a confirmação: a transacção
        descreve o estado que vai ser mutado, não o da altura da policy."""
        (self.wd / "a.txt").write_text("base")
        visto = {}

        def confirm(step, decision):
            (self.wd / "a.txt").write_text("mudou durante a confirmação")
            return True

        real_prep = sim.prepare_transaction

        def prep(*a, **kw):
            visto["trancado"] = not self._livre(espera=0.3)
            return real_prep(*a, **kw)

        with mock.patch.object(sim, "prepare_transaction", side_effect=prep):
            _, disco, _ = self._correr(confirm)
        passo = disco.steps[0]
        self.assertTrue(visto["trancado"], "prepare_transaction correu sem o alvo trancado")
        self.assertEqual(passo.transaction["previous_content_hash"], _h16("mudou durante a confirmação"))
        self.assertEqual(passo.status, StepStatus.DONE)
        self.assertEqual((self.wd / "a.txt").read_text(), CONFIRMAR)

    def test_simulacao_recalculada_sob_lock_recusa_e_solta_antes_da_recuperacao(self):
        """A 1.ª simulação (sem lock) aprova, a autoritativa (sob lock) recusa:
        nada executa e a recuperação corre com o alvo livre."""
        visto = {}
        ok = sim.SimulationResult(operation="write_file", ok=True)
        recusa = sim.SimulationResult(operation="write_file", ok=False, warnings=["recusado sob lock"])

        def recuperacao(task, step, **kw):
            visto["livre"] = self._livre()

        self._script([_write("a.txt", CONFIRMAR), {"done": True, "result": "fim"}])
        runtime = AgentRuntime(self.cfg, lambda s, d: True)
        self._policy_confirma(runtime)
        adquiridos = self._espiar_lock(rt_mod)
        with mock.patch.object(sim, "simulate_step", side_effect=[ok, recusa]), \
                mock.patch.object(runtime, "_on_step_failure", side_effect=recuperacao):
            t = runtime.run(self._task())
        passo = runtime.store.load(t.id).steps[0]
        self.assertEqual(passo.status, StepStatus.FAILED)
        self.assertIn("recusado sob lock", passo.error)
        self.assertFalse(passo.transaction)
        self.assertEqual(len(adquiridos), 1)
        self.assertTrue(visto["livre"], "alvo continuava trancado durante a recuperação")
        self.assertFalse((self.wd / "a.txt").exists())

    def test_simulacao_recusada_antes_da_confirmacao_nao_pergunta_nem_tranca(self):
        perguntas = []
        recusa = sim.SimulationResult(operation="write_file", ok=False, warnings=["recusado"])
        with mock.patch.object(sim, "simulate_step", return_value=recusa):
            _, disco, adquiridos = self._correr(lambda s, d: perguntas.append(s) or True)
        self.assertEqual(perguntas, [])
        self.assertEqual(adquiridos, [])
        self.assertEqual(disco.steps[0].status, StepStatus.FAILED)

    def test_compensacao_confirma_sem_o_alvo_trancado(self):
        """A compensação (rollback) também pede confirmação fora do lock e
        só tranca o alvo para o efeito."""
        (self.wd / "a.txt").write_text("base")
        self._script([_write("a.txt", "novo"), {"done": True, "result": "fim"}])
        runtime = AgentRuntime(self.cfg, lambda s, d: True)
        t = runtime.run(self._task())
        passo = t.steps[0]
        self.assertTrue(passo.transaction["committed"])
        visto = {}

        def confirm(step, decision):
            visto["livre"] = self._livre()
            return True

        runtime.confirm = confirm
        real = sim.rollback_transaction

        def rb(*a, **kw):
            visto["tem_lock"] = kw.get("target_lock") is not None
            return real(*a, **kw)

        with mock.patch.object(runtime.policy, "decide",
                               return_value=PolicyResult(Decision.CONFIRM, RiskLevel.DESTRUCTIVE, "t")), \
                mock.patch("agent.failure_intelligence.after_step_failure",
                           return_value={"strategy": "APPLY_COMPENSATION"}), \
                mock.patch.object(sim, "rollback_transaction", side_effect=rb):
            runtime._on_step_failure(t, passo, spec=runtime.registry.get("write_file"),
                                     tctx=ToolContext(self.wd, 30), log=EventLog(self.cfg.logs_dir, t.id))
        self.assertTrue(visto["tem_lock"])
        self.assertTrue(visto["livre"], "o alvo estava trancado durante a confirmação da compensação")
        self.assertEqual((self.wd / "a.txt").read_text(), "base")


# ---------------------------------------------------------------------------
# equipa
# ---------------------------------------------------------------------------
class TestTeam(_Comum, _TeamBase):

    def _papeis(self, accoes: dict, confirm, espiao_run=None):
        """Os papéis correm em paralelo, cada um com UMA acção."""
        seq = {k: [v] for k, v in accoes.items()}

        def fake(llm, request, plan_, registry, history, *a, **kw):
            acts = seq.get(self._papel(request), [])
            return acts.pop(0) if acts else {"done": True, "result": "fim"}

        team_mod.next_action = fake
        runtime = self._team_runtime(confirm=confirm)
        self._policy_confirma(runtime)
        adquiridos = self._espiar_lock(team_mod)
        if espiao_run:
            spec = runtime.registry.get("write_file")
            real = spec.run
            spec.run = espiao_run(real)
            self.addCleanup(setattr, spec, "run", real)
        t = self._team_task()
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
            time.sleep(0.05)       # ordem determinística: o primeiro chega à policy primeiro
        for th in ths:
            th.join(30)
        self.assertEqual(erros, [])
        return runtime.store.load(t.id), adquiridos

    def test_confirmacao_lenta_deixa_outro_papel_trancar_o_mesmo_alvo(self):
        """Durante a confirmação de A (que segura `self._lock`, semântica de
        pending_confirmation), o lock do alvo está livre: B ou qualquer outro
        escritor consegue-o. B pode esperar na camada de cima, não no alvo."""
        (self.wd / "a.txt").write_text("base")
        visto = {}

        def confirm(step, decision):
            time.sleep(1.5)
            visto["livre"] = self._livre()
            return True

        disco, adquiridos = self._papeis({"SPECIALIST": _write("a.txt", CONFIRMAR + " A"),
                                          "RESEARCHER": _write("a.txt", "do investigador")}, confirm)
        self.assertTrue(visto["livre"], "o alvo estava trancado durante a confirmação")
        self.assertEqual([s.status for s in disco.steps], [StepStatus.DONE, StepStatus.DONE])
        self.assertEqual(sorted(s.n for s in disco.steps), [1, 2])
        self.assertEqual(len(adquiridos), 2)
        # encadeados: o segundo prepara a partir do que o primeiro escreveu
        primeiro, segundo = sorted(disco.steps, key=lambda s: s.n)
        self.assertEqual(segundo.transaction["previous_sha256"], primeiro.transaction["intended_sha256"])

    def test_recusa_sem_transaccao_nem_lock(self):
        (self.wd / "a.txt").write_text("base")
        disco, adquiridos = self._papeis({"SPECIALIST": _write("a.txt", CONFIRMAR)}, lambda s, d: False)
        passo = disco.steps[0]
        self.assertEqual(passo.status, StepStatus.SKIPPED)
        self.assertFalse(passo.transaction)
        self.assertEqual(adquiridos, [])
        self.assertEqual((self.wd / "a.txt").read_text(), "base")

    def test_adiada_sem_transaccao_nem_lock(self):
        def confirm(step, decision):
            raise ConfirmationDeferred()

        disco, adquiridos = self._papeis({"SPECIALIST": _write("a.txt", CONFIRMAR)}, confirm)
        self.assertEqual(disco.status, TaskState.WAITING_CONFIRMATION)
        self.assertEqual(disco.steps, [])
        self.assertEqual(adquiridos, [])
        self.assertTrue(self._livre())

    def test_hash_anterior_capturado_sob_o_lock_depois_da_aprovacao(self):
        (self.wd / "a.txt").write_text("base")
        visto = {}

        def confirm(step, decision):
            (self.wd / "a.txt").write_text("mudou durante a confirmação")
            return True

        real_prep = sim.prepare_transaction

        def prep(*a, **kw):
            visto["trancado"] = not self._livre(espera=0.3)
            return real_prep(*a, **kw)

        with mock.patch.object(sim, "prepare_transaction", side_effect=prep):
            disco, _ = self._papeis({"SPECIALIST": _write("a.txt", CONFIRMAR)}, confirm)
        passo = disco.steps[0]
        self.assertTrue(visto["trancado"], "prepare_transaction correu sem o alvo trancado")
        self.assertEqual(passo.transaction["previous_content_hash"], _h16("mudou durante a confirmação"))
        self.assertEqual(passo.status, StepStatus.DONE)

    def test_alvos_diferentes_concorrentes_depois_da_aprovacao(self):
        barreira = threading.Barrier(2, timeout=5)

        def espiao_run(real):
            def run(args, ctx):
                barreira.wait()   # só passa se os dois estiverem dentro de run() ao mesmo tempo
                return real(args, ctx)
            return run

        disco, adquiridos = self._papeis({"SPECIALIST": _write("a.txt", CONFIRMAR + " A"),
                                          "RESEARCHER": _write("b.txt", CONFIRMAR + " B")},
                                         lambda s, d: True, espiao_run)
        self.assertEqual({s.status for s in disco.steps}, {StepStatus.DONE})
        self.assertEqual(len(adquiridos), 2)
        self.assertEqual((self.wd / "a.txt").read_text(), CONFIRMAR + " A")
        self.assertEqual((self.wd / "b.txt").read_text(), CONFIRMAR + " B")
