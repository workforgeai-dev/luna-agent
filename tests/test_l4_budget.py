"""L4.1 — ORÇAMENTO CUMULATIVO + TELEMETRIA DE EXECUÇÃO.

O budget decide se ainda EXISTEM RECURSOS; não autoriza nada (isso é o
AuthorizationScope) nem decide se uma ação é permitida (isso é o PolicyEngine).
Estes testes provam os invariantes do brief L4.1:

  - consumo só de EXECUÇÃO REAL (passos/tools derivados de task.steps; llm/tokens/
    elapsed dobrados do telemetry do run), nunca de texto do modelo, simulação ou
    tool calls que não correram;
  - cumulativo, persistente, monotónico: resume/worker loss NÃO repõe a zero;
  - o modelo NUNCA é autoridade: não há API para subir um limite; subir o ledger
    à mão (ou baixar o consumo) falha a assinatura HMAC -> BUDGET_INVALID;
  - esgotamento produz INCOMPLETE (não FAILED) e nenhuma ação nova corre depois;
  - dimensão não medível (tokens sem usage) fica UNAVAILABLE, nunca um número
    inventado.

Fixtures SÓ locais; o único "tool" executado é `run command=true`. Nenhum alvo
externo (brief secção 12).
"""
import os
import tempfile
import time
import unittest
from pathlib import Path

# Hermeticidade local: não mutar os.environ global no import — essa mutação
# contaminava testes de factories 5B.5 na suite combinada. Cada teste que
# precisa desliga RAG/memória na sua própria configuração.

import agent.runtime as rt_mod                                   # noqa: E402
from agent import budget as bud                                 # noqa: E402
from agent.config import AgentConfig                            # noqa: E402
from agent.contracts import Step, StepStatus, Task, TaskState   # noqa: E402
from agent.runtime import AgentRuntime                          # noqa: E402

_ORIG = (rt_mod.make_plan, rt_mod.next_action)


def tearDownModule():
    rt_mod.make_plan, rt_mod.next_action = _ORIG


def _cfg():
    d = tempfile.mkdtemp(prefix="luna-l4-", dir=str(Path(__file__).parent))
    cfg = AgentConfig(state_root=Path(d).with_name(Path(d).name + "-state"))
    cfg.mcp_enabled = False
    cfg.rag_enabled = False
    return cfg.ensure()


class _FakeLLM:
    """Só o que o BudgetTracker lê: telemetry_summary()."""
    def __init__(self, calls=0, tokens=0):
        self._c, self._t = calls, tokens

    def telemetry_summary(self):
        return {"calls": self._c, "total_tokens": self._t}


def _task(tmp, steps_done=0, with_finished=0):
    t = Task(request="x", working_directory=tmp)
    for i in range(steps_done):
        s = Step(n=i + 1, description="p", tool="run", args={})
        s.status = StepStatus.DONE
        s.ok = True
        if i < with_finished:
            s.finished_at = time.time()      # só estes contam como tool_execution real
        t.steps.append(s)
    return t


# ---------------------------------------------------------------------------
# Spec + integridade do ledger assinado (adversarial)
# ---------------------------------------------------------------------------
class L4Spec(unittest.TestCase):
    def setUp(self):
        self.cfg = _cfg()
        self.key = bud.authorization.scope_key(self.cfg)
        self.addCleanup(lambda: __import__("shutil").rmtree(self.cfg.state_root, ignore_errors=True))

    def _b(self, spec, task_id="t1", carry=None):
        return bud.build_from_cli(spec, task_id=task_id, config=self.cfg, carry=carry)

    def test_01_spec_valido_assina_e_verifica(self):
        b = self._b("steps=20;llm_calls=10;elapsed=5m")
        self.assertEqual(b.max_steps, 20)
        self.assertEqual(b.max_llm_calls, 10)
        self.assertEqual(b.max_elapsed_seconds, 300.0)
        ok, why = b.verify(self.key, task_id="t1")
        self.assertTrue(ok, why)

    def test_02_spec_vazio_rejeitado(self):
        with self.assertRaises(bud.BudgetError):
            bud.parse_budget_spec("id=só-nome")

    def test_03_spec_chave_desconhecida_rejeitada(self):
        with self.assertRaises(bud.BudgetError):
            bud.parse_budget_spec("passos=5")

    def test_04_spec_valor_nao_positivo_rejeitado(self):
        for s in ("steps=0", "steps=-3", "elapsed=0"):
            with self.assertRaises(bud.BudgetError):
                bud.parse_budget_spec(s)

    def test_05_ligacao_a_outra_task_falha(self):
        b = self._b("steps=5", task_id="t1")
        ok, _ = b.verify(self.key, task_id="outra")
        self.assertFalse(ok)

    def test_06_limite_adulterado_falha_assinatura(self):
        b = self._b("steps=5")
        d = b.to_dict()
        d["max_steps"] = 500            # humano/modelo a subir o tecto à mão
        tampered = bud.TaskBudget.from_dict(d)
        ok, why = tampered.verify(self.key, task_id="t1")
        self.assertFalse(ok)
        self.assertRegex(why.lower(), r"fingerprint|assinatura")

    def test_07_consumo_baixado_a_mao_falha_assinatura(self):
        b = self._b("steps=5")
        folded = b.folded(self.key, consumed_elapsed=10, consumed_llm_calls=4,
                          consumed_tokens=0, tokens_measured=False)
        d = folded.to_dict()
        d["consumed_llm_calls"] = 0     # fingir que não se gastou nada
        tampered = bud.TaskBudget.from_dict(d)
        ok, _ = tampered.verify(self.key, task_id="t1")
        self.assertFalse(ok)

    def test_08_origem_nao_humana_rejeitada(self):
        from dataclasses import replace
        b = self._b("steps=5")
        forged = replace(b, origin="model")._signed(self.key)   # re-assina com origem forjada
        ok, why = forged.verify(self.key, task_id="t1")
        self.assertFalse(ok)
        self.assertIn("humana", why)

    def test_09_fold_e_monotonico(self):
        b = self._b("llm_calls=10")
        b1 = b.folded(self.key, consumed_elapsed=5, consumed_llm_calls=4,
                      consumed_tokens=0, tokens_measured=False)
        # um run posterior que reporta MENOS (worker perdido) não regride
        b2 = b1.folded(self.key, consumed_elapsed=2, consumed_llm_calls=1,
                       consumed_tokens=0, tokens_measured=False)
        self.assertEqual(b2.consumed_llm_calls, 4)
        self.assertGreaterEqual(b2.consumed_elapsed_seconds, 5)

    def test_10_round_trip_dict(self):
        b = self._b("steps=3;tokens=100")
        again = bud.TaskBudget.from_dict(b.to_dict())
        self.assertEqual(again.to_dict(), b.to_dict())

    def test_11_carry_preserva_consumo_ao_alargar(self):
        b = self._b("steps=2")
        used = b.folded(self.key, consumed_elapsed=9, consumed_llm_calls=7,
                        consumed_tokens=50, tokens_measured=True)
        bigger = self._b("steps=20", carry=used)
        self.assertEqual(bigger.max_steps, 20)        # tecto subiu
        self.assertEqual(bigger.consumed_llm_calls, 7)  # consumo preservado
        self.assertEqual(bigger.consumed_tokens, 50)
        self.assertTrue(bigger.verify(self.key, task_id="t1")[0])


# ---------------------------------------------------------------------------
# Tracker: consumo, limites, UNAVAILABLE (determinístico)
# ---------------------------------------------------------------------------
class L4Tracker(unittest.TestCase):
    def setUp(self):
        self.cfg = _cfg()
        self.key = bud.authorization.scope_key(self.cfg)
        self.tmp = self.cfg.state_root.with_name(self.cfg.state_root.name + "-workspace")
        self.tmp.mkdir(parents=True, exist_ok=True)
        self.tmp = self.tmp.as_posix()
        self.addCleanup(lambda: __import__("shutil").rmtree(self.cfg.state_root, ignore_errors=True))
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))

    def _trk(self, spec, task_id="t1", run_start=None):
        b = bud.build_from_cli(spec, task_id=task_id, config=self.cfg)
        return bud.BudgetTracker(b, self.cfg, run_start=run_start)

    def test_20_budget_disponivel_continua(self):
        trk = self._trk("steps=5")
        t = _task(self.tmp, steps_done=2)
        self.assertIsNone(trk.check(t, _FakeLLM()))

    def test_21_exatamente_no_limite_esgota(self):
        trk = self._trk("steps=2")
        t = _task(self.tmp, steps_done=2)
        self.assertEqual(trk.check(t, _FakeLLM()), "steps")

    def test_22_ultrapassagem_esgota(self):
        trk = self._trk("steps=2")
        t = _task(self.tmp, steps_done=5)
        self.assertEqual(trk.check(t, _FakeLLM()), "steps")

    def test_23_tool_executions_so_contam_finished_at(self):
        # 5 passos materializados, mas só 2 com finished_at (execução real).
        # Os outros 3 são simulação/bloqueados: NÃO contam (brief secção 6).
        trk = self._trk("tools=2")
        t = _task(self.tmp, steps_done=5, with_finished=2)
        live = trk.live(t, _FakeLLM())
        self.assertEqual(live["tool_executions"], 2)
        self.assertEqual(trk.check(t, _FakeLLM()), "tool_executions")

    def test_24_tool_failure_e_execucao_nao_sucesso(self):
        # um tool que correu e FALHOU tem finished_at -> conta como execução
        # (o recurso foi gasto), nunca como sucesso.
        trk = self._trk("tools=1")
        t = Task(request="x", working_directory=self.tmp)
        s = Step(n=1, description="p", tool="run", args={})
        s.status = StepStatus.FAILED
        s.ok = False
        s.finished_at = time.time()
        t.steps.append(s)
        self.assertEqual(trk.live(t, _FakeLLM())["tool_executions"], 1)
        self.assertEqual(trk.check(t, _FakeLLM()), "tool_executions")

    def test_25_llm_calls_cumulativo_base_mais_run(self):
        b = bud.build_from_cli("llm_calls=10", task_id="t1", config=self.cfg)
        base = b.folded(self.key, consumed_elapsed=0, consumed_llm_calls=6,
                        consumed_tokens=0, tokens_measured=False)   # 6 de runs anteriores
        trk = bud.BudgetTracker(base, self.cfg)
        t = _task(self.tmp)
        self.assertEqual(trk.live(t, _FakeLLM(calls=3))["llm_calls"], 9)   # 6+3
        self.assertIsNone(trk.check(t, _FakeLLM(calls=3)))
        self.assertEqual(trk.check(t, _FakeLLM(calls=4)), "llm_calls")     # 6+4=10

    def test_26_tokens_unavailable_nunca_esgota(self):
        trk = self._trk("tokens=100")
        t = _task(self.tmp)
        live = trk.live(t, _FakeLLM(calls=5, tokens=0))      # backend sem usage
        self.assertEqual(live["tokens"], bud.UNAVAILABLE)
        self.assertIsNone(trk.check(t, _FakeLLM(calls=5, tokens=0)))

    def test_27_tokens_medivel_esgota(self):
        trk = self._trk("tokens=100")
        t = _task(self.tmp)
        self.assertEqual(trk.live(t, _FakeLLM(tokens=100))["tokens"], 100)
        self.assertEqual(trk.check(t, _FakeLLM(tokens=100)), "tokens")

    def test_28_multiplas_dimensoes_primeira_esgotada(self):
        trk = self._trk("steps=2;llm_calls=50")
        t = _task(self.tmp, steps_done=2)
        self.assertEqual(trk.check(t, _FakeLLM(calls=1)), "steps")

    def test_29_fold_persiste_no_contexto_com_vista_consumed(self):
        trk = self._trk("steps=5")
        t = _task(self.tmp, steps_done=2)
        trk.fold(t, _FakeLLM(calls=3))
        self.assertIn("budget", t.context)
        self.assertEqual(t.context["budget"]["consumed"]["steps"], 2)
        self.assertEqual(t.context["budget"]["consumed_llm_calls"], 3)

    def test_30_fold_idempotente(self):
        trk = self._trk("steps=5")
        t = _task(self.tmp, steps_done=1)
        llm = _FakeLLM(calls=2, tokens=10)
        now = time.time()
        trk.fold(t, llm, now=now)
        d1 = dict(t.context["budget"])
        trk.fold(t, llm, now=now)
        d2 = dict(t.context["budget"])
        self.assertEqual(d1["signature"], d2["signature"])   # mesmo input -> mesmo ledger

    def test_31_resume_preserva_consumo(self):
        # ledger persistido com consumo; load_for_run reconstrói sem reset.
        b = bud.build_from_cli("llm_calls=10", task_id="abc", config=self.cfg)
        used = b.folded(self.key, consumed_elapsed=30, consumed_llm_calls=7,
                        consumed_tokens=0, tokens_measured=False)
        t = Task(request="x", working_directory=self.tmp, id="abc")
        t.context["budget"] = used.to_dict()
        load = bud.load_for_run(t, self.cfg)
        self.assertEqual(load.code, "")
        self.assertEqual(load.budget.consumed_llm_calls, 7)

    def test_32_worker_loss_nao_reseta(self):
        # Mesmo cenário de resume: um worker perdido deixou o ledger com consumo;
        # um novo tracker arranca COM esse consumo como base, nunca de zero.
        b = bud.build_from_cli("llm_calls=10", task_id="abc", config=self.cfg)
        used = b.folded(self.key, consumed_elapsed=0, consumed_llm_calls=8,
                        consumed_tokens=0, tokens_measured=False)
        trk = bud.BudgetTracker(used, self.cfg)
        t = _task(self.tmp)
        # o novo run ainda não fez nada (telemetry 0), mas a base já é 8
        self.assertEqual(trk.live(t, _FakeLLM(calls=0))["llm_calls"], 8)
        self.assertEqual(trk.check(t, _FakeLLM(calls=2)), "llm_calls")

    def test_33_load_adulterado_e_invalid(self):
        b = bud.build_from_cli("steps=5", task_id="abc", config=self.cfg)
        t = Task(request="x", working_directory=self.tmp, id="abc")
        d = b.to_dict()
        d["max_steps"] = 999
        t.context["budget"] = d
        load = bud.load_for_run(t, self.cfg)
        self.assertEqual(load.code, "BUDGET_INVALID")
        self.assertIsNone(load.budget)

    def test_34_sem_budget_comportamento_atual(self):
        t = Task(request="x", working_directory=self.tmp)
        self.assertEqual(bud.load_for_run(t, self.cfg).budget, None)

    def test_35_observe_so_dimensoes_com_limite(self):
        trk = self._trk("steps=5")
        t = _task(self.tmp, steps_done=2)
        obs = trk.observe(t, _FakeLLM())
        self.assertIn("steps", obs)
        self.assertNotIn("llm_calls", obs)            # sem limite -> fora da vista
        self.assertEqual(obs["steps"]["consumed"], 2)


# ---------------------------------------------------------------------------
# E2E no runtime real (brief secção 12): esgotamento real -> INCOMPLETE,
# nenhuma ação nova depois, resume sem reset, novo ato humano alarga.
# ---------------------------------------------------------------------------
_OK = {"thought": "passo real", "tool": "run", "args": {"command": "true"}}


class _Seq:
    def __init__(self, n_ok):
        self.left = n_ok

    def __call__(self, llm, request, plan_, registry, history, knowledge="", task_type="planning"):
        if self.left > 0:
            self.left -= 1
            return dict(_OK)
        return {"done": True, "result": "fim"}


class L4E2E(unittest.TestCase):
    def setUp(self):
        self.cfg = _cfg()
        self.ws = self.cfg.state_root.with_name(self.cfg.state_root.name + "-workspace")
        self.ws.mkdir(parents=True, exist_ok=True)
        self.addCleanup(lambda: __import__("shutil").rmtree(self.cfg.state_root, ignore_errors=True))
        self.addCleanup(lambda: __import__("shutil").rmtree(self.ws, ignore_errors=True))
        rt_mod.make_plan = lambda llm, request, context: ["passo"]
        self.rt = AgentRuntime(self.cfg, lambda step, decision: True)
        self.rt.progress = lambda *a, **k: None

    def _task_with_budget(self, spec):
        t = Task(request="corre a tarefa", working_directory=self.ws.as_posix())
        b = bud.build_from_cli(spec, task_id=t.id, config=self.cfg)
        t.context["budget"] = b.to_dict()
        return t

    def test_40_esgotamento_real_produz_incomplete_e_para(self):
        rt_mod.next_action = _Seq(20)                 # o modelo "quer" continuar
        t = self._task_with_budget("steps=2")
        out = self.rt.run(t)
        self.assertEqual(out.status, TaskState.INCOMPLETE)   # nunca FAILED, nunca COMPLETED
        self.assertEqual(len(out.steps), 2)                  # NENHUMA ação nova após o limite
        self.assertIn("budget", out.result.lower())
        self.assertGreaterEqual(out.context["budget"]["consumed"]["steps"], 2)

    def test_41_resume_nao_reseta_e_nao_executa_mais(self):
        rt_mod.next_action = _Seq(20)
        t = self._task_with_budget("steps=2")
        t = self.rt.run(t)
        self.assertEqual(len(t.steps), 2)
        # resume: mesmo task/ledger. Budget continua esgotado -> para já,
        # sem executar mais um passo, sem repor o consumo.
        t.status = TaskState.RUNNING
        t2 = self.rt.run(t)
        self.assertEqual(t2.status, TaskState.INCOMPLETE)
        self.assertEqual(len(t2.steps), 2)                   # continua 2, não reiniciou

    def test_42_novo_ato_humano_alarga_preservando_consumo(self):
        rt_mod.next_action = _Seq(20)
        t = self._task_with_budget("steps=2")
        t = self.rt.run(t)
        consumido_antes = t.context["budget"]["consumed_llm_calls"]
        # novo --budget humano com carry: tecto sobe, consumo preservado
        old = bud.TaskBudget.from_dict(t.context["budget"])
        bigger = bud.build_from_cli("steps=6", task_id=t.id, config=self.cfg, carry=old)
        t.context["budget"] = bigger.to_dict()
        self.assertGreaterEqual(t.context["budget"]["consumed_llm_calls"], consumido_antes)
        t.status = TaskState.RUNNING
        rt_mod.next_action = _Seq(2)                  # agora o trabalho acaba dentro do novo tecto
        t3 = self.rt.run(t)
        self.assertGreater(len(t3.steps), 2)          # executou mais passos (tecto subiu)
        self.assertNotEqual(t3.status, TaskState.FAILED)

    def test_43_budget_adulterado_nao_executa(self):
        rt_mod.next_action = _Seq(20)
        t = self._task_with_budget("steps=2")
        d = t.context["budget"]
        d["max_steps"] = 999                          # adulteração à mão
        t.context["budget"] = d
        out = self.rt.run(t)
        self.assertEqual(out.status, TaskState.WAITING_CONFIRMATION)
        self.assertEqual(out.context["budget_block"]["code"], "BUDGET_INVALID")
        self.assertEqual(out.steps, [])               # nada executou


if __name__ == "__main__":
    unittest.main()
