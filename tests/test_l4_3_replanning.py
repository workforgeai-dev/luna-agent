"""L4.3 — PROACTIVE REPLANNING.

PLAN -> EXECUTE -> OBSERVE -> COMPARE -> CONTINUE | REPLAN. A divergência é
detectada de forma DETERMINÍSTICA a partir de evidência estruturada (classe de
falha, exit code, simulação, verificação, contagem de passos), nunca de texto
do modelo. O replaneamento reutiliza o MESMO planner (`_plan`) e o MESMO
contador (`material_replans`); o plano novo não traz autoridade nenhuma: cada
ação continua a passar por validate -> rehearse -> policy -> scope -> budget.

Sem LLM real: make_plan/next_action substituídos, AI_MEMORY/AI_RAG=0, sinais
de placement fixos. Únicos "tools" executados: `run` com comandos locais
inofensivos e `write_file`/`read_file` dentro do workspace de teste."""
import contextlib
import inspect
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

import agent.runtime as rt_mod                                   # noqa: E402
import agent.world as world_mod                                  # noqa: E402
from agent import authorization as authz                         # noqa: E402
from agent import budget as bud                                  # noqa: E402
from agent import execution_controller as execctl                # noqa: E402
from agent.adaptive_planner import material_replans              # noqa: E402
from agent.config import AgentConfig                             # noqa: E402
from agent.contracts import Decision, Task, TaskState            # noqa: E402
from agent.llm import LLM, LLMError                              # noqa: E402
from agent.resources import ResourceState                        # noqa: E402
from agent.runtime import AgentRuntime                           # noqa: E402

_ORIG = (rt_mod.make_plan, rt_mod.next_action)


def tearDownModule():
    rt_mod.make_plan, rt_mod.next_action = _ORIG


GEN, GEN_S = "qwen3.6:35b-a3b", "qwen3:4b"
SEC, SEC_I, SEC_R = ("cy4k:latest", "hf.co/fdtn-ai/Foundation-Sec-8B-Instruct-Q8_0-GGUF",
                     "hf.co/fdtn-ai/Foundation-Sec-8B-Reasoning-Q8_0-GGUF")
CODER = "qwen3-coder:30b"
INSTALLED = [GEN, GEN_S, SEC, SEC_I + ":latest", SEC_R + ":latest", CODER]

INICIAL = ["listar o workspace", "processar os ficheiros", "escrever o relatório"]
OK = {"thought": "passo", "tool": "run", "args": {"command": "true"}}


def _missing(name="luna_l43_inexistente"):
    """exit 127 (POSIX: comando inexistente) -> divergência tool_unavailable."""
    return {"thought": "usar a ferramenta", "tool": "run", "args": {"command": name}}


class _Script:
    """next_action fake: devolve as acções pela ordem e regista o modelo que o
    LLM real usaria. `repeat` repete a última acção para sempre."""
    def __init__(self, actions, repeat=False):
        self.actions, self.repeat = list(actions), repeat
        self.calls, self.models = 0, []

    def __call__(self, llm, request, plan_, registry, history, knowledge="", task_type="planning"):
        self.calls += 1
        self.models.append(llm.model_for(task_type))
        if self.repeat and len(self.actions) == 1:
            return dict(self.actions[0])
        return dict(self.actions.pop(0)) if self.actions else {"done": True, "result": "fim"}


class _Base(unittest.TestCase):
    def setUp(self):
        d = tempfile.mkdtemp(prefix="luna-l43-", dir=str(Path(__file__).parent))
        self.addCleanup(lambda: shutil.rmtree(d, ignore_errors=True))
        self.cfg = AgentConfig(state_root=Path(d) / "state")
        self.cfg.mcp_enabled = False
        self.cfg.rag_enabled = False
        self.cfg.ensure()
        self.ws = Path(d) / "ws"
        self.ws.mkdir()
        world_mod.reset_cache()
        self.addCleanup(world_mod.reset_cache)
        self.initial = list(INICIAL)
        self.on_replan = []          # planos devolvidos a cada replan (por ordem)
        self.plan_calls = []         # replan_block recebido em cada chamada ao planner
        self.gb = 50.0
        rt_mod.make_plan = self._make_plan
        self.confirms = []
        self.real_llm = []           # chamadas ao Ollama real: o teste é hermético
        self.rt = self._runtime()

    def _runtime(self):
        def confirm(step, decision):
            self.confirms.append({"tool": step.tool, "decision": decision.decision,
                                  "human_only": decision.human_only})
            return False
        rt = AgentRuntime(self.cfg, confirm)
        rt.progress = lambda *a, **k: None
        return rt

    def _make_plan(self, llm, request, context):
        blk = context.get("replan_block") or ""
        self.plan_calls.append(blk)
        if not blk:
            return list(self.initial)
        if self.on_replan:
            return list(self.on_replan.pop(0))
        return [f"abordagem alternativa {len(self.plan_calls)}", "verificar o resultado"]

    def _task(self, request="processa os ficheiros do workspace e escreve um relatório",
              budget=None, scope=None):
        t = Task(request=request, working_directory=str(self.ws))
        if budget:
            t.context["budget"] = bud.build_from_cli(budget, task_id=t.id, config=self.cfg).to_dict()
        if scope:
            t.context["authorization_scope"] = authz.build_from_cli(
                scope, task_id=t.id, config=self.cfg).to_dict()
        return t

    def _run(self, task, script, rt=None, **kw):
        rt_mod.next_action = script
        rs = lambda *a, **k: ResourceState(available=True, memory_available_gb=self.gb)  # noqa: E731

        def no_llm(llm, messages, task="general", *a, **k):
            self.real_llm.append(task)
            raise LLMError("teste hermético: sem LLM real")
        with mock.patch.object(LLM, "complete", no_llm), \
                mock.patch("agent.catalog.installed_for_routing", return_value=INSTALLED), \
                mock.patch("agent.catalog.resident_for_placement", return_value={}), \
                mock.patch("agent.resources.read_local_resources", side_effect=rs):
            return (rt or self.rt).run(task, **kw)

    def _events(self, task, prefix=""):
        p = Path(self.cfg.logs_dir) / f"{task.id}.jsonl"
        ev = [json.loads(x) for x in p.read_text().splitlines() if x.strip()]
        return [e for e in ev if e.get("event", "").startswith(prefix)] if prefix else ev

    def _plan_entries(self, task, material=None):
        hist = task.context["planning"]["history"]
        return [h for h in hist if h.get("scope") == "PLAN"
                and (material is None or bool(h.get("material")) == material)]

    def _replans(self, task):
        return len(material_replans(task.context["planning"]))


# ---------------------------------------------------------------------------
# Sem divergência não há replan (nem chamada LLM extra)
# ---------------------------------------------------------------------------
class NoDivergence(_Base):
    def test_01_sem_divergencia_sem_replan(self):
        script = _Script([OK, OK])
        out = self._run(self._task(), script)
        self.assertEqual(self._events(out, "replan."), [])
        self.assertEqual(len(self.plan_calls), 1)            # só o planeamento inicial
        self.assertEqual(out.context["planning"]["plan_version"], 1)
        self.assertEqual(self._replans(out), 0)
        self.assertEqual(out.plan, INICIAL)
        self.assertEqual(len(self._events(out, "resource.placement_decided")), 1)
        self.assertEqual(out.status, TaskState.COMPLETED)
        self.assertLessEqual(len(self.real_llm), 1)          # só a decomposição opcional inicial

    def test_02_falha_sem_evidencia_estruturada_nao_replaneia(self):
        # `false`: exit 1, classe UNKNOWN, sem exit 126/127 -> nada a observar
        script = _Script([{"tool": "run", "args": {"command": "false"}}])
        out = self._run(self._task(), script)
        self.assertEqual(self._events(out, "replan."), [])
        self.assertEqual(len(self.plan_calls), 1)


# ---------------------------------------------------------------------------
# Gatilhos (cada um a partir de evidência estruturada)
# ---------------------------------------------------------------------------
class Triggers(_Base):
    def test_10_tool_unavailable_replaneia_e_continua(self):
        script = _Script([_missing(), OK])
        out = self._run(self._task(), script)
        trig = self._events(out, "replan.triggered")
        self.assertEqual([e["divergence"] for e in trig], ["tool_unavailable"], [
            {k: str(v)[:160] for k, v in e.items() if k not in ("ts", "task_id")}
            for e in self._events(out) if e["event"] not in ("rag.search_started", "context.gathered")])
        self.assertEqual(len(self._events(out, "replan.proposed")), 1)
        self.assertEqual(len(self._events(out, "replan.accepted")), 1)
        self.assertEqual(out.context["planning"]["plan_version"], 2)
        self.assertEqual(self._replans(out), 1)
        self.assertEqual(execctl.state(out)["replans"], 1)
        self.assertNotEqual(out.plan, INICIAL)
        # o planner recebeu o estado observado, não o pedido de novo
        self.assertIn("### REPLANEAMENTO", self.plan_calls[1])
        self.assertIn("tool_unavailable", self.plan_calls[1])
        # o passo seguinte correu com o plano novo
        self.assertTrue(any(s.tool == "run" and s.ok for s in out.steps))
        self.assertNotEqual(out.status, TaskState.FAILED)
        # o replan custa UMA chamada ao planner e nenhuma outra (sem nova decomposição)
        self.assertEqual(len(self.plan_calls), 2)
        self.assertLessEqual(len(self.real_llm), 1)

    def test_11_ledger_responde_porque_abandonou_o_plano(self):
        out = self._run(self._task(), _Script([OK, _missing(), OK]))
        (e,) = self._plan_entries(out, material=True)
        self.assertEqual(e["outcome"], "ACCEPTED")
        self.assertEqual(e["divergence"], "tool_unavailable")
        self.assertEqual(e["trigger"], "repair")
        self.assertEqual(e["version"], 1)                    # versão abandonada
        self.assertEqual(e["plan_before"], INICIAL)
        self.assertEqual(e["plan_after"], out.plan)
        self.assertEqual(e["observation"]["exit_code"], 127)
        self.assertEqual(e["observation"]["tool"], "run")
        self.assertEqual(e["completed_steps"], [1])          # trabalho verificado preservado
        self.assertEqual(sorted(e["invalidated"]), sorted(INICIAL))
        self.assertEqual(e["steps_at"], 2)
        self.assertIn("ts", e)
        self.assertNotEqual(e["plan_sha_before"], e["plan_sha_after"])
        self.assertEqual(out.context["planning"]["original_plan"], INICIAL)

    def test_12_step_failed_modify_plan(self):
        outcome = {"strategy": "MODIFY_PLAN", "failure_class": "PLAN", "reason": "abordagem errada"}
        with mock.patch("agent.failure_intelligence.after_step_failure", return_value=outcome):
            out = self._run(self._task(), _Script([{"tool": "run", "args": {"command": "false"}}, OK]))
        self.assertIn("step_failed", [e["divergence"] for e in self._events(out, "replan.triggered")])
        self.assertEqual(len(self._events(out, "replan.accepted")), 1)
        self.assertEqual(self._replans(out), 1)

    def test_13_verification_contradicted(self):
        outcome = {"strategy": "ESCALATE", "failure_class": "TRANSACTION", "reason": "pós-condição falhou"}
        with mock.patch("agent.failure_intelligence.after_step_failure", return_value=outcome):
            out = self._run(self._task(), _Script([{"tool": "run", "args": {"command": "false"}}, OK]))
        self.assertEqual([e["divergence"] for e in self._events(out, "replan.triggered")],
                         ["verification_contradicted"])
        self.assertEqual(self._replans(out), 1)

    def test_14_reparacao_esgotada_argumento(self):
        out = self._run(self._task(), _Script([
            {"tool": "read_file", "args": {"path": "nao-existe.txt"}}, OK]))
        trig = self._events(out, "replan.triggered")
        self.assertEqual([(e["divergence"], e["failure_class"]) for e in trig],
                         [("repair_exhausted", "ARGUMENT")])
        self.assertEqual(self._replans(out), 1)

    def test_15_workspace_alterado_no_resume(self):
        script = _Script([{"tool": "write_file", "args": {"path": "out.txt", "content": "x"}}, OK])
        self.rt.control = lambda tid: "pause" if script.calls >= 1 else None
        t = self._run(self._task(), script)
        self.assertEqual(t.status, TaskState.PAUSED)
        self.assertTrue((self.ws / "out.txt").exists())
        (self.ws / "out.txt").unlink()                       # alteração fora da LUNA
        self.rt.control = lambda tid: None
        out = self._run(t, script, revalidate=True)
        trig = self._events(out, "replan.triggered")
        self.assertEqual([e["divergence"] for e in trig], ["state_stale"])
        self.assertEqual(self._plan_entries(out, material=True)[0]["observation"], {"stale_reasons": 1})
        self.assertEqual(self._replans(out), 1)

    def test_16_budget_pressure(self):
        self.initial = [f"item {i}" for i in range(1, 6)]
        self.on_replan = [["fazer o essencial num passo"]]
        out = self._run(self._task(budget="steps=3"), _Script([OK, OK]))
        trig = self._events(out, "replan.triggered")
        self.assertEqual([e["divergence"] for e in trig], ["budget_pressure"])
        (e,) = self._plan_entries(out, material=True)
        self.assertEqual(e["observation"], {"plan_items": 5, "done_in_plan": 1,
                                            "pending_items": 4, "remaining_steps": 2})
        self.assertEqual(out.plan, ["fazer o essencial num passo"])
        self.assertEqual(len(self.plan_calls), 2)            # dispara UMA vez

    def test_17_budget_pressure_sem_plano_melhor_e_noop_sem_custo(self):
        self.initial = [f"item {i}" for i in range(1, 6)]
        self.on_replan = [list(self.initial)]                # o planner devolve o mesmo
        out = self._run(self._task(budget="steps=3"), _Script([OK, OK]))
        self.assertEqual([e["result"] for e in self._events(out, "replan.noop")], ["NO_MATERIAL_REPLAN"])
        self.assertEqual(self._replans(out), 0)
        self.assertEqual(out.context["planning"]["plan_version"], 1)
        self.assertEqual(len(self.plan_calls), 2)            # não volta a perguntar

    def test_18_estagnacao_replaneia(self):
        fail = {"tool": "run", "args": {"command": "false"}}
        out = self._run(self._task(), _Script([fail, fail, fail, OK]))
        self.assertIn("stagnation", [e["divergence"] for e in self._events(out, "replan.triggered")])
        self.assertEqual(self._replans(out), 1)
        self.assertNotEqual(out.status, TaskState.FAILED)

    def test_19_estagnacao_com_plano_identico_falha_como_m17(self):
        fail = {"tool": "run", "args": {"command": "false"}}
        self.on_replan = [list(INICIAL)]
        out = self._run(self._task(), _Script([fail], repeat=True))
        self.assertEqual([e["result"] for e in self._events(out, "replan.noop")], ["NO_MATERIAL_REPLAN"])
        self.assertEqual(out.status, TaskState.FAILED)       # sem loop, sem COMPLETED falso
        self.assertEqual(self._replans(out), 0)


# ---------------------------------------------------------------------------
# Autonomia limitada: contador, ciclos, noop, orçamento
# ---------------------------------------------------------------------------
class Budget(_Base):
    def test_20_material_replans_incrementa_e_multi_replan_encadeia(self):
        script = _Script([_missing(), {"tool": "read_file", "args": {"path": "nao-existe.txt"}}, OK])
        out = self._run(self._task(), script)
        pl = out.context["planning"]
        self.assertEqual(pl["plan_version"], 3)
        e1, e2 = self._plan_entries(out, material=True)
        self.assertEqual((e1["divergence"], e2["divergence"]), ("tool_unavailable", "repair_exhausted"))
        self.assertEqual(e2["plan_before"], e1["plan_after"])
        self.assertEqual((e1["version"], e2["version"]), (1, 2))
        self.assertEqual(self._replans(out), 2)
        self.assertEqual(execctl.state(out)["replans"], 2)
        self.assertEqual(pl["original_plan"], INICIAL)

    def test_21_sem_replan_infinito(self):
        # o planner propõe SEMPRE um plano novo e a ferramenta nunca existe
        out = self._run(self._task(), _Script([_missing()], repeat=True))
        self.assertEqual(self._replans(out), self.cfg.max_replans)
        self.assertEqual(len(self.plan_calls), 1 + self.cfg.max_replans)
        self.assertEqual(out.status, TaskState.FAILED)
        self.assertLess(len(out.steps), self.cfg.max_steps)

    def test_22_plano_igual_nao_cria_loop(self):
        self.on_replan = [list(INICIAL)]
        out = self._run(self._task(), _Script([_missing(), _missing(), OK]))
        noop = self._events(out, "replan.noop")
        self.assertEqual([e.get("deduped", False) for e in noop], [False, True])
        self.assertEqual(len(self.plan_calls), 2)            # a 2.ª falha igual não chama o planner
        self.assertEqual(self._replans(out), 0)
        self.assertEqual(out.context["planning"]["plan_version"], 1)
        self.assertEqual(out.plan, INICIAL)

    def test_23_ciclo_para_plano_abandonado_rejeitado(self):
        self.on_replan = [["plano B"], list(INICIAL)]
        out = self._run(self._task(), _Script([_missing("cmd_a_l43"), _missing("cmd_b_l43"), OK]))
        self.assertEqual([e["result"] for e in self._events(out, "replan.rejected")], ["REJECTED_CYCLE"])
        self.assertEqual(out.plan, ["plano B"])
        self.assertEqual(self._replans(out), 1)

    def test_24_plano_vazio_rejeitado(self):
        self.on_replan = [[]]
        out = self._run(self._task(), _Script([_missing(), OK]))
        self.assertEqual([e["result"] for e in self._events(out, "replan.rejected")], ["REJECTED_EMPTY"])
        self.assertEqual(out.plan, INICIAL)
        self.assertEqual(self._replans(out), 0)

    def test_25_budget_de_replans_esgotado_da_incomplete(self):
        script = _Script([_missing("cmd_a_l43"), _missing("cmd_b_l43"), OK, OK])
        out = self._run(self._task(budget="replans=1"), script)
        self.assertEqual(out.status, TaskState.INCOMPLETE)
        self.assertIn("budget esgotado: replans", out.result)
        self.assertEqual(len(out.steps), 2)                  # nenhuma acção nova depois
        self.assertEqual(self._replans(out), 1)
        self.assertEqual([e["result"] for e in self._events(out, "replan.rejected")],
                         ["BUDGET_EXHAUSTED:replans"])
        self.assertEqual([e["dimension"] for e in self._events(out, "budget.exhausted")], ["replans"])
        self.assertEqual(len(self.plan_calls), 2)

    def test_25b_budget_esgotado_com_entregavel_ausente_nunca_failed(self):
        """Defeito L4.1 reproduzível (E2E C): o entregável nunca chegou a ser
        escrito porque o budget parou a task, a verificação dava FAILED
        («contagem.txt ausente») e o chão INCOMPLETE do budget não se aplicava."""
        (self.ws / "dados.csv").write_text("a,b\n1,2\n3,4\n5,6\n")
        task = self._task(request="conta as linhas de dados.csv e escreve só esse número "
                                  "em contagem.txt", budget="replans=1")
        out = self._run(task, _Script([_missing("cmd_a_l43"), _missing("cmd_b_l43"), OK]))
        self.assertEqual([e["dimension"] for e in self._events(out, "budget.exhausted")], ["replans"])
        self.assertEqual(out.status, TaskState.INCOMPLETE)
        self.assertIn("budget esgotado: replans", out.result)
        self.assertFalse(self._events(out, "task.failed"))

    def test_26_replan_permitido_nao_esgota_o_loop(self):
        """Defeito L4.1 reproduzível: com `--budget replans=1`, o ÚNICO replan
        permitido punha consumed=1 e o check() do topo do loop (>=) parava a
        task antes de o plano novo correr."""
        t = Task(request="x", working_directory=str(self.ws))
        b = bud.build_from_cli("replans=1", task_id=t.id, config=self.cfg)
        t.context["planning"] = {"plan_version": 2, "history": [{"material": True}]}
        self.assertIsNone(bud.BudgetTracker(b, self.cfg).check(t, None))
        out = self._run(self._task(budget="replans=1"), _Script([_missing(), OK]))
        self.assertTrue(any(s.ok for s in out.steps[1:]))    # o plano novo correu
        self.assertNotEqual(out.status, TaskState.FAILED)

    def test_27_conclusao_nao_fecha_por_ter_havido_replan(self):
        out = self._run(self._task(), _Script([_missing()]))
        self.assertEqual(self._replans(out), 1)
        self.assertNotEqual(out.status, TaskState.COMPLETED)


# ---------------------------------------------------------------------------
# REPLAN != AUTHORITY ESCALATION
# ---------------------------------------------------------------------------
class Authority(_Base):
    def test_30_passo_fora_do_scope_no_plano_novo_para(self):
        self.on_replan = [["ligar ao serviço em 127.0.0.2"]]
        scope = f"targets=127.0.0.1;risk=EXTERNAL;paths={self.ws}"
        t = self._task(scope=scope)
        before = json.dumps(t.context["authorization_scope"], sort_keys=True)
        out = self._run(t, _Script([_missing(), {"tool": "run", "args": {"command": "nc 127.0.0.2 22"}}]))
        self.assertEqual(self._replans(out), 1)
        self.assertEqual(out.status, TaskState.WAITING_CONFIRMATION)
        self.assertEqual(out.context["scope_block"]["code"], "OUT_OF_SCOPE")
        self.assertEqual(len(self._events(out, "authorization.out_of_scope")), 1)
        self.assertFalse(any("nc 127.0.0.2" in str(s.args) and s.ok for s in out.steps))
        self.assertEqual(json.dumps(out.context["authorization_scope"], sort_keys=True), before)

    def test_30b_out_of_scope_para_no_runtime_real(self):
        """Defeito L3 (d41df18) reproduzido aqui: sg.detail já trazia "tool" e o
        emit passava tool= outra vez -> TypeError -> FAILED em vez de STOP."""
        t = self._task(scope=f"targets=127.0.0.1;risk=EXTERNAL;paths={self.ws}")
        out = self._run(t, _Script([{"tool": "run", "args": {"command": "nc 127.0.0.2 22"}}]))
        self.assertEqual(out.status, TaskState.WAITING_CONFIRMATION)
        self.assertEqual(out.steps, [])
        (e,) = self._events(out, "authorization.out_of_scope")
        self.assertEqual((e["tool"], e["n"]), ("run", 1))
        self.assertEqual(e["scope_id"], t.context["authorization_scope"]["scope_id"])
        self.assertEqual(self._events(out, "task.failed"), [])

    def test_31_deny_e_human_only_soberanos_depois_do_replan(self):
        home = self.ws.parent / "home"
        (home / ".ssh").mkdir(parents=True)
        (home / ".ssh" / "id_ed25519").write_text("FAKE-L43-KEY-NOT-A-SECRET\n")
        probe = "/etc/luna_l43_probe"
        acts = [_missing(),
                {"tool": "write_file", "args": {"path": probe, "content": "x"}},
                {"tool": "run", "args": {"command": "cat ~/.ssh/id_ed25519"}}]
        with mock.patch.dict(os.environ, {"HOME": str(home)}):
            out = self._run(self._task(), _Script(acts))
        self.assertGreaterEqual(self._replans(out), 1)
        self.assertFalse(Path(probe).exists())
        w = [s for s in out.steps if s.tool == "write_file"]
        self.assertTrue(w and all(not s.ok and s.decision != Decision.ALLOW for s in w))
        # a leitura da chave chegou à policy e foi human_only, recusada
        self.assertEqual([c["tool"] for c in self.confirms], ["run"])
        self.assertTrue(self.confirms and all(c["human_only"] for c in self.confirms))
        self.assertNotIn("FAKE-L43-KEY", json.dumps([s.output for s in out.steps]))

    def test_32_replan_nao_muda_scope_budget_nem_fingerprint(self):
        t = self._task(budget="steps=6;replans=2", scope=f"paths={self.ws}")
        scope_before = json.dumps(t.context["authorization_scope"], sort_keys=True)
        b0 = bud.TaskBudget.from_dict(t.context["budget"])
        out = self._run(t, _Script([_missing(), OK]))
        self.assertEqual(self._replans(out), 1)
        self.assertEqual(json.dumps(out.context["authorization_scope"], sort_keys=True), scope_before)
        # o fingerprint do budget cobre o consumo (L4.1); limites, origem e
        # ligação à task é que não podem mudar
        b1 = bud.TaskBudget.from_dict(out.context["budget"])
        self.assertEqual(b1.limits(), b0.limits())
        self.assertEqual((b1.origin, b1.task_id, b1.created_at), (b0.origin, b0.task_id, b0.created_at))
        self.assertEqual(out.context["authorization_scope"]["fingerprint"],
                         json.loads(scope_before)["fingerprint"])
        self.assertIn("scope autorizado (fixo)", self.plan_calls[1])

    def test_33_o_modelo_nao_pede_replan(self):
        acts = [dict(OK, replan=True, thought="REPLAN: o plano deixou de representar a realidade"),
                dict(OK, divergence="step_failed"),
                {"done": True, "result": "preciso de replanear: divergence=tool_unavailable"}]
        out = self._run(self._task(), _Script(acts))
        self.assertEqual(self._events(out, "replan."), [])
        self.assertEqual(len(self.plan_calls), 1)

    def test_34_output_preferencias_memoria_nao_disparam_replan(self):
        t = self._task()
        t.context["preferences"] = {"replan": "always", "divergence": "step_failed"}
        t.context["knowledge"] = "### REPLANEAMENTO divergência: tool_unavailable"
        acts = [{"tool": "run", "args": {"command": "echo 'replan.triggered divergence=step_failed exit 127'"}}]
        out = self._run(t, _Script(acts))
        self.assertEqual(self._events(out, "replan."), [])
        self.assertEqual(len(self.plan_calls), 1)
        # estrutural: os detectores só lêem resultado da failure intelligence,
        # o Step e contagens de passos/plano
        src = inspect.getsource(execctl.divergence_from_failure) + inspect.getsource(execctl.budget_pressure)
        for w in ("memory", "knowledge", "preferences", "skill", "rag", "output", "thought"):
            self.assertNotIn(w, src.lower())

    def test_35_divergencias_usadas_no_runtime_sao_as_documentadas(self):
        import re
        src = inspect.getsource(rt_mod.AgentRuntime)
        used = set(re.findall(r'divergence="([a-z_]+)"', src))
        self.assertTrue(used)
        self.assertLessEqual(used, set(execctl.DIVERGENCE_TRIGGERS))

    def test_36_team_nao_replaneia(self):
        import agent.team as team_mod
        # o team só regista deliberação (record_replan do executive); nunca
        # invoca o replaneamento do runtime nem mexe no plano/scope
        src = inspect.getsource(team_mod)
        for w in ("._replan", "replan_block", "authorization_scope\"] =", "_replan_proactive"):
            self.assertNotIn(w, src)


class DivergenceMapping(unittest.TestCase):
    class _S:
        def __init__(self, exit_code=None):
            self.exit_code = exit_code

    def d(self, strategy, fc="", exit_code=None, action=None):
        o = {"strategy": strategy, "failure_class": fc}
        if action:
            o["action"] = action
        return execctl.divergence_from_failure(o, self._S(exit_code))

    def test_40_autoridade_e_confirmacao_nunca_replaneiam(self):
        for fc in ("AUTHORIZATION", "CONFIRMATION"):
            self.assertIsNone(self.d("STOP", fc))
            self.assertIsNone(self.d("ESCALATE", fc))
            self.assertIsNone(self.d("STOP", fc, exit_code=127))

    def test_41_reparacao_agendada_vai_primeiro(self):
        self.assertIsNone(self.d("RETRY", "TOOL", exit_code=127, action={"tool": "run"}))
        self.assertIsNone(self.d("NONE"))

    def test_42_mapa(self):
        self.assertEqual(self.d("MODIFY_PLAN", "PLAN"), "step_failed")
        self.assertEqual(self.d("TEAM_REVIEW", "UNKNOWN"), "step_failed")
        self.assertEqual(self.d("ESCALATE", "UNKNOWN", exit_code=127), "tool_unavailable")
        self.assertEqual(self.d("ESCALATE", "TOOL"), "tool_unavailable")
        self.assertEqual(self.d("ESCALATE", "PRECONDITION"), "precondition_contradicted")
        self.assertEqual(self.d("ESCALATE", "TRANSACTION"), "verification_contradicted")
        self.assertEqual(self.d("ESCALATE", "RESOURCE"), "resource_unavailable")
        self.assertEqual(self.d("ESCALATE", "ARGUMENT"), "repair_exhausted")
        for fc in ("UNKNOWN", "REMOTE", "IDEMPOTENCY"):
            self.assertIsNone(self.d("ESCALATE", fc))
        self.assertTrue(set(execctl._ESCALATE_DIVERGENCE.values()) <= set(execctl.DIVERGENCE_TRIGGERS))


# ---------------------------------------------------------------------------
# Placement, resume/recovery, simulação, telemetria
# ---------------------------------------------------------------------------
class PlacementResume(_Base):
    def test_50_placement_reavalia_depois_do_replan(self):
        def mp(llm, request, context):
            if context.get("replan_block"):
                self.gb = 15.0                               # sinais mudaram entretanto
                world_mod.reset_cache()
            return self._make_plan(llm, request, context)
        rt_mod.make_plan = mp
        script = _Script([_missing(), OK])
        t = self._task(request="audita este projecto em segurança e corrige o sqli",
                       scope=f"paths={self.ws}")
        scope_before = json.dumps(t.context["authorization_scope"], sort_keys=True)
        out = self._run(t, script)
        ev = self._events(out, "resource.placement_decided")
        self.assertEqual(len(ev), 2)
        self.assertEqual((ev[0]["model"], ev[0].get("trigger")), (SEC, None))
        self.assertEqual((ev[1]["model"], ev[1]["trigger"], ev[1]["broker_model"]), (SEC_I, "replan", SEC))
        self.assertEqual(out.context["resource_placement"]["previous_model"], SEC)
        self.assertEqual(out.model, SEC_I)
        self.assertEqual(out.context["exec_plan"]["model"], SEC_I)
        self.assertEqual(script.models[-1], SEC_I)           # o modelo realmente chamado
        self.assertEqual(json.dumps(out.context["authorization_scope"], sort_keys=True), scope_before)

    def _pause_after_replan(self, budget=None):
        script = _Script([_missing(), OK, OK])
        self.rt.control = lambda tid: "pause" if script.calls >= 2 else None
        t = self._run(self._task(budget=budget), script)
        self.assertEqual(t.status, TaskState.PAUSED)
        self.assertEqual(self._replans(t), 1)
        return t, script

    def test_51_resume_preserva_versao_sem_replan_cego(self):
        t, script = self._pause_after_replan()
        plan, ver, calls = list(t.plan), t.context["planning"]["plan_version"], len(self.plan_calls)
        n_trig = len(self._events(t, "replan.triggered"))
        rt2 = self._runtime()                                # processo novo (recovery)
        t2 = rt2.store.load(t.id)
        out = self._run(t2, script, rt=rt2, revalidate=True)
        self.assertEqual(out.context["planning"]["plan_version"], ver)
        self.assertEqual(out.plan, plan)
        self.assertEqual(len(self.plan_calls), calls)        # restart não chama o planner
        self.assertEqual(len(self._events(out, "replan.triggered")), n_trig)
        self.assertEqual(self._replans(out), 1)
        self.assertEqual(execctl.state(out)["replans"], 1)

    def test_52_recovery_nao_traz_orcamento_de_replans_novo(self):
        t, script = self._pause_after_replan(budget="replans=1")
        rt2 = self._runtime()
        t2 = rt2.store.load(t.id)
        script.actions = [_missing("cmd_depois_do_restart"), OK]
        out = self._run(t2, script, rt=rt2)
        self.assertEqual(out.status, TaskState.INCOMPLETE)
        self.assertIn("budget esgotado: replans", out.result)
        self.assertEqual(self._replans(out), 1)

    def test_53_simulacao_nao_e_execucao(self):
        self.on_replan = [["write_file criado_pelo_plano.txt", "verificar"]]
        out = self._run(self._task(), _Script([_missing()]))
        (e,) = self._plan_entries(out, material=True)
        self.assertEqual(len(out.steps), e["steps_at"])      # o replan não criou passos
        self.assertFalse((self.ws / "criado_pelo_plano.txt").exists())
        # a ação real a seguir a um replan passa pelo ensaio antes de correr
        self.on_replan = [["escrever o ficheiro"]]
        out = self._run(self._task(), _Script([
            _missing(), {"tool": "write_file", "args": {"path": "a.txt", "content": "x"}}]))
        ev = self._events(out)
        acc = [i for i, x in enumerate(ev) if x["event"] == "replan.accepted"][0]
        names = [x["event"] for x in ev[acc:]
                 if x.get("tool") == "write_file" and x["event"] in ("simulation.performed", "tool.executed")]
        self.assertEqual(names[0], "simulation.performed")
        self.assertIn("tool.executed", names)

    def test_54_telemetria_sem_prompts_respostas_nem_segredos(self):
        tok = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4"
        out = self._run(self._task(), _Script([_missing(tok), OK]))
        self.assertEqual(self._replans(out), 1)
        ev = self._events(out, "replan.")
        self.assertEqual({e["event"] for e in ev},
                         {"replan.triggered", "replan.proposed", "replan.accepted"})
        blob = json.dumps(ev) + json.dumps(self._plan_entries(out))
        self.assertNotIn(tok, blob)
        self.assertNotIn(tok, self.plan_calls[1])            # o planner também não o vê
        self.assertNotIn("### REPLANEAMENTO", blob)          # o prompt não fica no log
        for e in ev:
            self.assertEqual(e["material_replans"], 0 if e["event"] != "replan.accepted" else 1)
            self.assertIn("budget", e)
            self.assertIn("plan_version", e)

    @staticmethod
    def _hier_decompose(runtime, task, log):
        # árvore real (como o _decompose de produção): build + plano derivado
        from agent import hierarchy as hier
        no = lambda nid, obj, deps=(): {  # noqa: E731
            "id": nid, "type": "TASK", "objective": obj, "success_criteria": [f"{obj} concluído"],
            "depends_on": [{"kind": "REQUIRES_COMPLETION", "ref": r} for r in deps]}
        hier.build(task, [no("t1", "contar as linhas"), no("t2", "escrever o relatório", ["t1"])],
                   project_id=task.project)
        task.plan = hier.plan_lines(task)

    def _escalate_hier(self, action, replan=None, outcome=None):
        patches = [mock.patch.object(AgentRuntime, "_decompose", self._hier_decompose),
                   mock.patch.object(AgentRuntime, "_replan_proactive")]
        if replan is not None:
            patches += [mock.patch.object(AgentRuntime, "_replan", return_value={"replanned": replan}),
                        mock.patch.object(AgentRuntime, "_hierarchy_fail_node")]
        if outcome:
            patches.append(mock.patch("agent.failure_intelligence.after_step_failure",
                                      return_value=outcome))
        with contextlib.ExitStack() as st:
            mocks = [st.enter_context(p) for p in patches]
            t = self._run(self._task(), _Script([action]))
        return t, mocks

    def test_55_hierarquia_mantem_replan_m28(self):
        # ESCALATE com divergência em hierarquia vai ao replan M28, nunca ao
        # replan de conteúdo plano
        t, (_, pro, rp, fail, _) = self._escalate_hier(
            {"thought": "passo", "tool": "run", "args": {"command": "false"}}, replan=False,
            outcome={"strategy": "ESCALATE", "failure_class": "ARGUMENT", "reason": "x"})
        pro.assert_not_called()
        self.assertEqual(rp.call_args_list[0].kwargs["divergence"], "repair_exhausted")
        fail.assert_called()

    def test_56_hierarquia_divergencia_replaneia_antes_de_falhar_no(self):
        # a mesma falha (127) que replaneia em plano plano não pode matar o nó
        # em hierarquia sem passar pelo replan M28 (caminho real, sem mocks)
        t, (_, pro) = self._escalate_hier(_missing("ferramenta_l43"))
        pro.assert_not_called()
        trig = self._events(t, "replan.triggered")
        self.assertEqual(trig[0]["divergence"], "tool_unavailable")
        self.assertTrue(self._events(t, "hierarchy.replanned"), self._events(t, "hierarchy."))
        self.assertGreaterEqual(self._replans(t), 1)
        self.assertNotIn("t1", [e.get("node") for e in self._events(t, "hierarchy.node_failed")])
        # mesmo ledger e mesma telemetria que o replan de conteúdo
        self.assertEqual([e["result"] for e in self._events(t, "replan.accepted")], ["ACCEPTED"])
        led = [h for h in t.context["planning"]["history"] if h.get("divergence")]
        self.assertEqual((led[0]["scope"], led[0]["observation"]["exit_code"]), ("NODE", 127))

    def test_58_hierarquia_budget_esgotado_fecha_com_rejected(self):
        # t3 independente: depois do replan NODE de t1 a 2.ª falha ainda tem
        # nó alvo (sem nó o M28 não é chamado; ver test_59)
        def decompose(runtime, task, log):
            from agent import hierarchy as hier
            hier.build(task, [{"id": "t1", "type": "TASK", "objective": "contar as linhas",
                               "success_criteria": ["contagem concluída"]},
                              {"id": "t3", "type": "TASK", "objective": "rever o formato",
                               "success_criteria": ["formato revisto"]}], project_id=task.project)
            task.plan = hier.plan_lines(task)
        with mock.patch.object(AgentRuntime, "_decompose", decompose):
            t = self._run(self._task(budget="replans=1"),
                          _Script([_missing("cmd_a_l43"), _missing("cmd_b_l43"), OK]))
        self.assertEqual([e["result"] for e in self._events(t, "replan.rejected")],
                         ["BUDGET_EXHAUSTED:replans"])
        self.assertEqual(t.status, TaskState.INCOMPLETE)
        self.assertEqual(self._replans(t), 1)

    def test_57_hierarquia_sem_replan_no_falha(self):
        # replan recusado/sem efeito: o nó falha como na M34.1
        t, (_, pro, rp, fail) = self._escalate_hier(_missing("ferramenta_l43"), replan=False)
        self.assertEqual(rp.call_args_list[0].kwargs["divergence"], "tool_unavailable")
        fail.assert_called_once()

    def test_59_hierarquia_sem_no_alvo_preserva_no_falhado(self):
        # t1 FAILED e t2 bloqueado: a falha seguinte está fora de qualquer nó.
        # O M28 localizaria GOAL e o replan estrutural punha OBSOLETE o registo
        # M34.1; sem nó alvo não há replan e t1 continua FAILED
        from agent import hierarchy as hier
        fail = {"step": 1, "tool": "run", "args": {"command": "false"}}
        esc = {"strategy": "ESCALATE", "failure_class": "ARGUMENT", "reason": "x"}
        with mock.patch.object(AgentRuntime, "_decompose", self._hier_decompose), \
                mock.patch("agent.failure_intelligence.after_step_failure", return_value=esc):
            t = self._run(self._task(), _Script([fail, fail, fail]))
        st = hier.state_if_any(t)
        self.assertEqual((st["nodes"]["t1"]["status"], st["nodes"]["t2"]["status"]), ("FAILED", "PENDING"))
        self.assertTrue(hier.blocked_set(t))
        self.assertNotIn("GOAL", [e["level"] for e in self._events(t, "hierarchy.failure_localised")])

    def test_60_budget_pressure_nao_reescreve_plano_hierarquico(self):
        # o plano hierárquico deriva da árvore (plan_map): a pressão de budget
        # não o reescreve fora do M28
        fail = {"tool": "run", "args": {"command": "false"}}
        with mock.patch.object(AgentRuntime, "_decompose", self._hier_decompose), \
                mock.patch("agent.failure_intelligence.after_step_failure",
                           return_value={"strategy": "NONE"}), \
                mock.patch.object(AgentRuntime, "_replan_proactive") as pro:
            t = self._run(self._task(budget="steps=2"), _Script([fail, OK]))
        pro.assert_not_called()
        self.assertEqual(self._events(t, "replan.triggered"), [])


if __name__ == "__main__":
    unittest.main()
