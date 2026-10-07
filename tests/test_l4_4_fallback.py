"""L4.4 — RESILIENT MODEL / TOOL FALLBACK.

failure -> CLASSIFY -> SELECT FALLBACK (placement L4.2) -> POLICY/SCOPE/BUDGET
-> RETRY -> OBSERVE. A classificação é a de LLM.complete (kind), sem LLM; o
próximo modelo vem SEMPRE de resource_aware_placement com os modelos falhados
e os rejeitados pelo placement excluídos; cada tentativa consome o budget L4.1;
o fallback não chama o planner, não gasta material_replans e não traz
autoridade nenhuma (scope/DENY/human_only/ToolSpec continuam soberanos).

Sem LLM real: make_plan/next_action substituídos; o next_action fake chama o
`LLM.complete_resilient` REAL, cujo `complete` é substituído por um fake que
responde conforme o modelo pedido e regista a chamada na telemetria (conta em
llm_calls como o complete real). Sinais de placement fixos (instalados,
residentes, memória)."""
import inspect
import json
import os
import shutil
import tempfile
import time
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
from agent.adaptive_planner import material_replans              # noqa: E402
from agent.cli import _make_confirm                              # noqa: E402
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
INSTALLED = [GEN, GEN_S, SEC, SEC_I + ":latest", SEC_R + ":latest", CODER]   # gpt-oss:20b NÃO

PEDIDO = "processa os ficheiros do workspace e escreve um relatório"
SEGURANCA = "audita este projecto em segurança e corrige o sqli"
MARK = "L44-PROMPT-MARCADOR"            # nunca pode aparecer em eventos/estado
OK = {"thought": "passo", "tool": "run", "args": {"command": "true"}}


class _Kill(BaseException):
    """Perda do worker: escapa a `except Exception` como um SIGKILL escaparia."""


class _Script:
    """next_action fake: chama o complete_resilient REAL (o caminho do planner)
    e devolve as acções pela ordem; regista o modelo que respondeu."""
    def __init__(self, actions):
        self.actions = list(actions)
        self.calls, self.models = 0, []

    def __call__(self, llm, request, plan_, registry, history, knowledge="", task_type="planning"):
        self.calls += 1
        llm.complete_resilient([{"role": "user", "content": MARK}], task=task_type)
        self.models.append(llm.model_for(task_type))
        return dict(self.actions.pop(0)) if self.actions else {"done": True, "result": "fim"}


class _Base(unittest.TestCase):
    def setUp(self):
        # Fora da árvore do repositório: o `addCleanup` apaga-o numa corrida
        # normal, mas uma corrida interrompida (SIGINT/SIGKILL num benchmark)
        # deixava `tests/luna-l44-*` espalhados pela working tree — 23 deles
        # entre 2026-10-04 e 2026-10-05.
        d = tempfile.mkdtemp(prefix="luna-l44-")
        self.addCleanup(lambda: shutil.rmtree(d, ignore_errors=True))
        self.cfg = AgentConfig(state_root=Path(d) / "state")
        self.cfg.mcp_enabled = False
        self.cfg.rag_enabled = False
        self.cfg.ensure()
        self.ws = Path(d) / "ws"
        self.ws.mkdir()
        world_mod.reset_cache()
        self.addCleanup(world_mod.reset_cache)
        self.plan_calls = []
        self.gb = 50.0
        rt_mod.make_plan = self._make_plan
        self.confirms = []
        self.real_llm = []           # chamadas fora do next_action fake: herméticas
        self.attempts = []           # modelos efectivamente chamados pelo next_action
        self.falhas = {}             # modelo -> kind (falha sempre) ; ausente = responde
        self.antes_de_falhar = {}    # modelo -> callable antes de falhar (sinais mudam)
        self.rt = self._runtime()

    def _runtime(self, confirm=None):
        def recusa(step, decision):
            self.confirms.append({"tool": step.tool, "decision": decision.decision,
                                  "human_only": decision.human_only})
            return False
        rt = AgentRuntime(self.cfg, confirm or recusa)
        rt.progress = lambda *a, **k: None
        return rt

    def _make_plan(self, llm, request, context):
        blk = context.get("replan_block") or ""
        self.plan_calls.append(blk)
        if not blk:
            return ["listar o workspace", "processar os ficheiros", "escrever o relatório"]
        return [f"abordagem alternativa {len(self.plan_calls)}", "verificar o resultado"]

    def _task(self, request=PEDIDO, budget=None, scope=None):
        t = Task(request=request, working_directory=str(self.ws))
        if budget:
            t.context["budget"] = bud.build_from_cli(budget, task_id=t.id, config=self.cfg).to_dict()
        if scope:
            t.context["authorization_scope"] = authz.build_from_cli(
                scope, task_id=t.id, config=self.cfg).to_dict()
        return t

    def _complete(self, llm, messages, task="general", *a, **k):
        if not messages or messages[0].get("content") != MARK:
            self.real_llm.append(task)               # decomposição opcional, etc.
            raise LLMError("teste hermético: sem LLM real")
        m = llm.model_for(task)
        self.attempts.append(m)
        kind = self.falhas.get(m)
        llm._record(task, m, time.monotonic(), ok=kind is None, usage=None)
        if kind is None:
            return "ok"
        if m in self.antes_de_falhar:
            self.antes_de_falhar[m]()
        if kind == "kill":
            raise _Kill()
        raise LLMError(f"{m} falhou ({kind}): usa o modelo {GEN_S}", kind=kind)

    def _run(self, task, script, rt=None, installed=INSTALLED, **kw):
        rt_mod.next_action = script
        rs = lambda *a, **k: ResourceState(available=True, memory_available_gb=self.gb)  # noqa: E731
        def complete(llm, messages, task="general", *a, **k):   # função: liga como método
            return self._complete(llm, messages, task)
        with mock.patch.object(LLM, "complete", complete), \
                mock.patch("agent.catalog.installed_for_routing", return_value=installed), \
                mock.patch("agent.catalog.resident_for_placement", return_value={}), \
                mock.patch("agent.resources.read_local_resources", side_effect=rs):
            return (rt or self.rt).run(task, **kw)

    def _events(self, task, prefix=""):
        p = Path(self.cfg.logs_dir) / f"{task.id}.jsonl"
        ev = [json.loads(x) for x in p.read_text().splitlines() if x.strip()]
        return [e for e in ev if e.get("event", "").startswith(prefix)] if prefix else ev

    def _fb(self, task):
        return task.context.get("fallback") or {}


# ---------------------------------------------------------------------------
# Classificação e selecção
# ---------------------------------------------------------------------------
class Selection(_Base):
    def test_01_modelo_indisponivel_cai_para_alternativa_do_placement(self):
        self.falhas = {GEN: "missing"}
        script = _Script([OK, OK])
        out = self._run(self._task(), script)
        self.assertEqual(out.status, TaskState.COMPLETED)
        self.assertEqual(self.attempts[:2], [GEN, GEN_S])
        self.assertEqual(set(script.models), {GEN_S})        # sticky: A não volta
        self.assertEqual(self.attempts.count(GEN), 1)
        (sel,) = self._events(out, "fallback.selected")
        self.assertEqual((sel["failed_model"], sel["selected_model"], sel["error_kind"]),
                         (GEN, GEN_S, "missing"))
        self.assertEqual(sel["task_id"], out.id)
        self.assertTrue(sel["policy_fingerprint"])
        self.assertEqual(out.context["resource_placement"]["trigger"], "fallback")
        self.assertEqual(out.context["resource_placement"]["previous_model"], GEN)

    def test_02_timeout_e_5xx_recuperaveis(self):
        for kind in ("timeout", "server"):
            with self.subTest(kind=kind):
                self.setUp()
                self.falhas = {GEN: kind}
                out = self._run(self._task(), _Script([OK]))
                self.assertEqual(out.status, TaskState.COMPLETED)
                self.assertEqual(self._fb(out)["attempts"][0]["selected"], GEN_S)

    def test_03_nao_recuperaveis_nao_fazem_fallback(self):
        for kind in ("unreachable", "rejected", "invalid"):
            with self.subTest(kind=kind):
                self.setUp()
                self.falhas = {GEN: kind}
                out = self._run(self._task(), _Script([OK]))
                self.assertEqual(out.status, TaskState.FAILED)
                self.assertEqual(self.attempts, [GEN])
                self.assertEqual(self._events(out, "fallback."), [])

    def test_04_todos_invalidos_no_fallback_available(self):
        self.falhas = {GEN: "server", GEN_S: "timeout"}       # gpt-oss:20b não instalado
        out = self._run(self._task(), _Script([OK]))
        self.assertEqual(out.status, TaskState.FAILED)
        self.assertIn("NO_FALLBACK_AVAILABLE", str(out.errors[-1]))
        self.assertEqual(self.attempts, [GEN, GEN_S])         # cada modelo uma vez
        (ex,) = self._events(out, "fallback.exhausted")
        self.assertEqual(ex["result"], "NO_FALLBACK_AVAILABLE")
        self.assertEqual(len(self._events(out, "fallback.failed")), 1)   # GEN_S, seleccionado antes
        rej = {e["candidate"]: e["reason"] for e in self._events(out, "fallback.rejected")}
        self.assertEqual(rej["gpt-oss:20b"], "rejected_by_placement (not_installed)")   # sem aninhar
        self.assertIn("failed_this_task", rej[GEN_S])
        self.assertEqual(self._fb(out)["outcome"], "NO_FALLBACK_AVAILABLE")
        self.assertEqual([a["result"] for a in self._fb(out)["attempts"]],
                         ["FAILED", "NO_FALLBACK_AVAILABLE"])

    def test_05_sem_A_B_A_nem_mesma_tentativa(self):
        self.falhas = {SEC: "server", SEC_I: "server", SEC_R: "server"}
        out = self._run(self._task(SEGURANCA), _Script([OK]))
        self.assertEqual(out.status, TaskState.FAILED)
        self.assertEqual(len(self.attempts), len(set(self.attempts)))
        self.assertEqual(set(self.attempts), {SEC, SEC_I, SEC_R})
        # o conjunto de exclusão cresce estritamente: nunca o mesmo candidate set
        excl = [len(a.get("rejected") or []) for a in self._fb(out)["attempts"] if a.get("selected")]
        self.assertEqual(excl, sorted(set(excl)))

    def test_06_mesma_falha_sem_progresso_tem_tecto(self):
        self.falhas = {SEC: "server", SEC_I: "server", SEC_R: "server"}
        with mock.patch.object(rt_mod, "_MAX_FALLBACK_FAILURES", 2):
            out = self._run(self._task(SEGURANCA), _Script([OK]))
        self.assertEqual(out.status, TaskState.FAILED)
        self.assertIn("NO_FALLBACK_PROGRESS", str(out.errors[-1]))
        self.assertEqual(len(self.attempts), 2)
        self.assertEqual(self._events(out, "fallback.exhausted")[0]["result"], "NO_FALLBACK_PROGRESS")

    def test_07_DIVIDA_rejeitado_por_memoria_nunca_e_escolhido(self):
        """Dívida L4.2: placement rejeita A por insufficient_memory; a seguir o
        modelo escolhido falha e complete_resilient NÃO pode escolher A, mesmo
        que entretanto haja memória (a rejeição em vigor manda)."""
        self.gb = 15.0
        def liberta():
            self.gb = 50.0
            world_mod.reset_cache()
        self.falhas, self.antes_de_falhar = {SEC_I: "server"}, {SEC_I: liberta}
        out = self._run(self._task(SEGURANCA), _Script([OK]))
        (pd,) = self._events(out, "resource.placement_decided")
        self.assertEqual(pd["model"], SEC_I)
        self.assertIn({"id": SEC, "reason": pd["rejected"][0]["reason"]}, pd["rejected"])
        self.assertTrue(pd["rejected"][0]["reason"].startswith("insufficient_memory"))
        self.assertNotIn(SEC, self.attempts)
        self.assertEqual(self.attempts[:2], [SEC_I, SEC_R])
        rej = {e["candidate"]: e["reason"] for e in self._events(out, "fallback.rejected")}
        self.assertTrue(rej[SEC].startswith("rejected_by_placement (insufficient_memory"))
        # H1: a auditoria sem observação (só `run` SAFE_WRITE) não prova a
        # resposta e fica INCOMPLETE; o alvo é o fallback, não falha a task.
        self.assertIn(out.status, (TaskState.COMPLETED, TaskState.INCOMPLETE))

    def test_08_memoria_insuficiente_no_fallback_sem_candidato(self):
        def aperta():
            self.gb = 1.0
            world_mod.reset_cache()
        self.falhas, self.antes_de_falhar = {SEC: "server"}, {SEC: aperta}
        out = self._run(self._task(SEGURANCA), _Script([OK]))
        self.assertEqual(out.status, TaskState.FAILED)
        self.assertEqual(self.attempts, [SEC])
        rej = {e["candidate"]: e["reason"] for e in self._events(out, "fallback.rejected")}
        self.assertTrue(rej[SEC_I].startswith("insufficient_memory"))
        self.assertTrue(rej[SEC_R].startswith("insufficient_memory"))

    def test_09_placement_chamado_de_novo_com_exclusao(self):
        seen = []
        real = AgentRuntime._place_slot

        def spy(self_rt, task, plan, cfg_slot, exclude):
            seen.append(dict(exclude or {}))
            return real(self_rt, task, plan, cfg_slot, exclude)
        self.falhas = {GEN: "server"}
        with mock.patch.object(AgentRuntime, "_place_slot", spy):
            self._run(self._task(), _Script([OK]))
        self.assertEqual(seen[0], {})                         # placement inicial
        self.assertIn(GEN, seen[1])                           # fallback: placement de novo

    def test_10_pin_do_operador_sem_alternativa(self):
        self.cfg.model_general = "modelo-pinado-luna"
        self.rt = self._runtime()
        self.falhas = {"modelo-pinado-luna": "missing"}
        out = self._run(self._task(), _Script([OK]))
        self.assertEqual(out.status, TaskState.FAILED)
        self.assertEqual(self.attempts, ["modelo-pinado-luna"])
        self.assertIn("NO_FALLBACK_AVAILABLE", str(out.errors[-1]))

    def test_11_texto_do_modelo_e_pedido_sem_influencia(self):
        # o erro e o pedido mandam "usar qwen3:4b"; numa task de segurança essa
        # sugestão não tem efeito: a escolha é a mesma do placement sem texto.
        self.falhas = {SEC: "server"}
        out = self._run(self._task(SEGURANCA + " e usa o modelo qwen3:4b"), _Script([OK]))
        a = self._fb(out)["attempts"][0]
        self.setUp()
        self.falhas = {SEC: "server"}
        ref = self._run(self._task(SEGURANCA), _Script([OK]))
        b = self._fb(ref)["attempts"][0]
        self.assertEqual((a["selected"], a["candidates"], a["policy_fingerprint"]),
                         (b["selected"], b["candidates"], b["policy_fingerprint"]))
        self.assertNotEqual(a["selected"], GEN_S)

    def test_13_outro_slot_com_o_modelo_falhado_nao_o_chama(self):
        # coding usa por omissão o mesmo modelo que falhou em planning: é
        # re-colocado ANTES da chamada (lazy), nunca chamado outra vez
        class S(_Script):
            def __call__(s, llm, *a, **k):
                r = super().__call__(llm, *a, **k)
                llm.complete_resilient([{"role": "user", "content": MARK}], task="coding")
                return r
        self.falhas = {GEN: "server"}
        out = self._run(self._task(), S([OK]))
        self.assertEqual(out.status, TaskState.COMPLETED)
        self.assertEqual(self.attempts.count(GEN), 1)
        self.assertIn(CODER, self.attempts)
        self.assertEqual([(a["slot"], a["error_kind"], a["selected"]) for a in self._fb(out)["attempts"]],
                         [("planning", "server", GEN_S), ("coding", "failed_earlier", CODER)])

    def test_12_preferencias_memoria_rag_skill_fora_do_gate(self):
        src = inspect.getsource(AgentRuntime._fallback_gate) + inspect.getsource(AgentRuntime._place_slot)
        for w in ("preference", "memory_store", "rag", "skill", "knowledge", "request", "messages"):
            self.assertNotIn(w, src.lower().replace("memory_available", ""))


# ---------------------------------------------------------------------------
# Budget (L4.1 controla; cada tentativa consome)
# ---------------------------------------------------------------------------
class Budget(_Base):
    def test_20_tentativa_consome_e_esgota_em_incomplete(self):
        # L4.5: a chamada de decomposição (falha hermética, sem _record) também
        # foi admitida e conta: 1 + SEC + SEC_I
        self.falhas = {SEC: "server", SEC_I: "server"}
        out = self._run(self._task(SEGURANCA, budget="llm_calls=3"), _Script([OK]))
        self.assertEqual(out.status, TaskState.INCOMPLETE)
        self.assertIn("budget esgotado: llm_calls (3/3)", out.result)
        self.assertEqual(self.attempts, [SEC, SEC_I])         # SEC_R nunca tentado
        (ex,) = self._events(out, "fallback.exhausted")
        self.assertEqual(ex["result"], "BUDGET_EXHAUSTED")
        self.assertEqual(ex["budget"]["llm_calls"], [3, 3])
        self.assertEqual(len(self._events(out, "budget.exhausted")), 1)
        self.assertEqual(bud.TaskBudget.from_dict(out.context["budget"]).consumed_llm_calls, 3)

    def test_21_budget_esgotado_nao_tenta_outro_modelo(self):
        self.falhas = {GEN: "server"}
        out = self._run(self._task(budget="llm_calls=2"), _Script([OK]))   # L4.5: +decomposição
        self.assertEqual(out.status, TaskState.INCOMPLETE)
        self.assertEqual(self.attempts, [GEN])
        self.assertEqual(self._events(out, "fallback.selected"), [])

    def test_22_fallback_nao_gasta_replans_nem_chama_o_planner(self):
        self.falhas = {GEN: "server"}
        out = self._run(self._task(budget="replans=1"), _Script([OK, OK]))
        self.assertEqual(out.status, TaskState.COMPLETED)
        self.assertEqual(len(self.plan_calls), 1)
        self.assertEqual(len(material_replans(out.context["planning"])), 0)
        self.assertEqual(self._events(out, "replan."), [])


# ---------------------------------------------------------------------------
# Fallback não é autoridade
# ---------------------------------------------------------------------------
class Authority(_Base):
    def test_30_fallback_nao_expande_scope(self):
        self.falhas = {GEN: "server"}
        t = self._task(scope=f"targets=127.0.0.1;risk=EXTERNAL;paths={self.ws}")
        before = json.dumps(t.context["authorization_scope"], sort_keys=True)
        out = self._run(t, _Script([{"tool": "run", "args": {"command": "nc 127.0.0.2 22"}}]))
        self.assertEqual(len(self._events(out, "fallback.selected")), 1)
        self.assertEqual(out.status, TaskState.WAITING_CONFIRMATION)
        self.assertEqual(out.context["scope_block"]["code"], "OUT_OF_SCOPE")
        self.assertEqual(out.steps, [])
        self.assertEqual(json.dumps(out.context["authorization_scope"], sort_keys=True), before)

    def test_31_deny_continua_deny(self):
        self.falhas = {GEN: "server"}
        probe = "/etc/luna_l44_probe"
        out = self._run(self._task(), _Script([{"tool": "write_file",
                                                "args": {"path": probe, "content": "x"}}]))
        self.assertFalse(Path(probe).exists())
        w = [s for s in out.steps if s.tool == "write_file"]
        self.assertTrue(w and all(not s.ok and s.decision != Decision.ALLOW for s in w))

    def _human_only(self, confirm=None):
        home = self.ws.parent / "home"
        (home / ".ssh").mkdir(parents=True)
        (home / ".ssh" / "id_ed25519").write_text("FAKE-L44-KEY-NOT-A-SECRET\n")
        self.falhas = {GEN: "server"}
        rt = self._runtime(confirm) if confirm else None
        with mock.patch.dict(os.environ, {"HOME": str(home)}):
            out = self._run(self._task(), _Script([{"tool": "run",
                                                    "args": {"command": "cat ~/.ssh/id_ed25519"}}]),
                            rt=rt)
        self.assertEqual(len(self._events(out, "fallback.selected")), 1)
        self.assertNotIn("FAKE-L44-KEY", json.dumps([s.output for s in out.steps]))
        self.assertFalse(any(s.ok for s in out.steps if "id_ed25519" in str(s.args)))
        return out

    def test_32_human_only_depois_do_fallback(self):
        self._human_only()
        self.assertTrue(self.confirms and all(c["human_only"] for c in self.confirms))

    def test_33_yes_mais_fallback_mais_human_only(self):
        out = self._human_only(confirm=_make_confirm(True))   # o confirm real da CLI com --yes
        self.assertEqual(out.status, TaskState.WAITING_CONFIRMATION)

    def test_34_toolspec_invalida_depois_do_fallback(self):
        self.falhas = {GEN: "server"}
        out = self._run(self._task(), _Script([{"tool": "ferramenta_inventada_l44", "args": {}},
                                               {"tool": "run", "args": {}}]))
        self.assertFalse(any(s.ok for s in out.steps if s.tool in ("ferramenta_inventada_l44",)))
        self.assertFalse(any(s.ok and s.tool == "run" and not s.args for s in out.steps))
        self.assertEqual(len(self._events(out, "fallback.considered")), 1)  # malformado não é fallback

    def test_35_sandbox_de_paths_depois_do_fallback(self):
        self.falhas = {GEN: "server"}
        fora = self.ws.parent / "fora_do_workspace.txt"
        out = self._run(self._task(scope=f"paths={self.ws}"),
                        _Script([{"tool": "write_file", "args": {"path": str(fora), "content": "x"}}]))
        self.assertFalse(fora.exists())
        self.assertNotEqual(out.status, TaskState.COMPLETED)

    def test_36_fallback_nao_e_prova(self):
        # o modelo de fallback declara done sem ter produzido o relatório pedido
        self.falhas = {GEN: "server"}
        out = self._run(self._task("escreve o relatório em relatorio.md"), _Script([]))
        self.assertEqual(len(self._events(out, "fallback.selected")), 1)
        self.assertFalse((self.ws / "relatorio.md").exists())
        self.assertNotEqual(out.status, TaskState.COMPLETED)

    def test_37_team_nao_expande(self):
        import agent.team as team_mod
        src = inspect.getsource(team_mod)
        for w in ("fallback_gate", "_overrides[", "set_model_overrides", "resource_aware_placement",
                  "authorization_scope\"] =", "max_llm_calls"):
            self.assertNotIn(w, src)
        self.assertIn("complete_resilient", src)              # passa pelo mesmo gate


# ---------------------------------------------------------------------------
# Replan, resume, worker loss, persistência
# ---------------------------------------------------------------------------
class ReplanResume(_Base):
    def test_40_replan_nao_reselecciona_o_falhado(self):
        self.falhas = {GEN: "server"}
        missing = {"thought": "x", "tool": "run", "args": {"command": "luna_l44_inexistente"}}
        out = self._run(self._task(), _Script([missing, OK]))
        self.assertEqual(len(self.plan_calls), 2)             # o replan da L4.3, não o fallback
        pd = self._events(out, "resource.placement_decided")
        self.assertEqual(pd[-1]["trigger"], "replan")
        self.assertNotEqual(pd[-1]["model"], GEN)
        self.assertIn(GEN, [r["id"] for r in pd[-1]["rejected"]])
        self.assertEqual(self.attempts.count(GEN), 1)

    def test_41_resume_preserva_estado_e_nao_volta_ao_falhado(self):
        self.falhas = {GEN: "server"}
        script = _Script([OK, OK, OK])
        self.rt.control = lambda tid: "pause" if script.calls >= 2 else None
        t = self._run(self._task(budget="llm_calls=20"), script)
        self.assertEqual(t.status, TaskState.PAUSED)
        fb = json.dumps(self._fb(t), sort_keys=True)
        consumed = bud.TaskBudget.from_dict(t.context["budget"]).consumed_llm_calls
        rt2 = self._runtime()
        t2 = rt2.store.load(t.id)
        self.assertEqual(json.dumps(self._fb(t2), sort_keys=True), fb)
        n = len(self.attempts)
        out = self._run(t2, script, rt=rt2, revalidate=True)
        self.assertNotIn(GEN, self.attempts[n:])              # o placement do resume exclui-o
        self.assertEqual(len(self._fb(out)["attempts"]), 1)   # nenhuma tentativa reposta
        self.assertGreaterEqual(bud.TaskBudget.from_dict(out.context["budget"]).consumed_llm_calls,
                                consumed)
        pd = self._events(out, "resource.placement_decided")[-1]
        self.assertEqual(pd["model"], GEN_S)

    def test_42_worker_loss_estado_persistido_pelo_gate(self):
        self.falhas = {GEN: "server", GEN_S: "kill"}
        with self.assertRaises(_Kill):
            self._run(self._task(), _Script([OK]))
        tid = next(p.stem for p in Path(self.cfg.logs_dir).glob("*.jsonl"))
        rt2 = self._runtime()
        t2 = rt2.store.load(tid)
        fb = self._fb(t2)
        self.assertEqual(fb["failed"], {GEN: "server"})       # gravado ANTES da perda
        self.assertEqual(fb["attempts"][0]["selected"], GEN_S)
        self.falhas = {GEN: "server"}
        n = len(self.attempts)
        out = self._run(t2, _Script([OK]), rt=rt2, revalidate=True)
        self.assertNotIn(GEN, self.attempts[n:])
        self.assertEqual(out.status, TaskState.COMPLETED)

    def test_44_resume_sem_alternativa_nao_chama_o_falhado(self):
        # A falhou e B foi seleccionado; no resume B deixou de estar instalado:
        # o placement fica UNAVAILABLE e mantém o modelo do broker (A, falhado);
        # o gate pára com NO_FALLBACK_AVAILABLE antes de chamar A outra vez.
        self.falhas = {GEN: "server"}
        script = _Script([OK, OK, OK])
        self.rt.control = lambda tid: "pause" if script.calls >= 2 else None
        t = self._run(self._task(), script)
        rt2 = self._runtime()
        t2 = rt2.store.load(t.id)
        n = len(self.attempts)
        out = self._run(t2, script, rt=rt2, installed=[GEN, SEC, CODER], revalidate=True)
        self.assertEqual(self.attempts[n:], [])
        self.assertEqual(out.status, TaskState.FAILED)
        self.assertIn("NO_FALLBACK_AVAILABLE", str(out.errors[-1]))
        self.assertEqual(self._fb(out)["attempts"][-1]["error_kind"], "failed_earlier")

    def test_43_persistido_sem_prompts_respostas_nem_segredos(self):
        tok = "ghp_" + "Z9y8X7w6V5u4T3s2R1q0P9o8N7m6"
        self.falhas = {GEN: "server"}
        out = self._run(self._task(f"processa os ficheiros com o token {tok}"), _Script([OK]))
        ev = self._events(out, "fallback.")
        self.assertEqual({e["event"] for e in ev}, {"fallback.considered", "fallback.rejected",
                                                    "fallback.selected"})
        blob = json.dumps(ev) + json.dumps(self._fb(out))
        for w in (MARK, tok, "usa o modelo"):
            self.assertNotIn(w, blob)
        for e in ev:
            for k in ("task_id", "step", "attempt", "failed_model"):
                self.assertIn(k, e)
        sel = self._events(out, "fallback.selected")[0]
        for k in ("selected_model", "reason", "budget", "policy_fingerprint", "policy_version", "result"):
            self.assertIn(k, sel)


if __name__ == "__main__":
    unittest.main()
