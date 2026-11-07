"""§23 AUTONOMOUS BUDGET: eixos `writes` e `network_requests` (net). Aplicados
POR ACÇÃO sobre o risco que a POLICY deu (nunca o que o LLM declara): esgotado
o eixo, a próxima acção desse tipo não corre e a task pára em INCOMPLETE; as
leituras não gastam o eixo. Assinaturas de budgets sem estes eixos continuam
válidas, e o agente não tem via para subir o limite."""
import os
import shutil
import tempfile
import time
import unittest
from unittest import mock
from pathlib import Path

# Hermeticidade local: não mutar os.environ global no import — essa mutação
# contaminava testes de factories 5B.5 na suite combinada. Cada teste que
# precisa desliga RAG/memória na sua própria configuração.

import agent.runtime as rt_mod                                         # noqa: E402
from agent import budget as bud                                       # noqa: E402
from agent.config import AgentConfig                                  # noqa: E402
from agent.contracts import RiskLevel, Step, StepStatus, Task, TaskState  # noqa: E402
from agent.runtime import AgentRuntime                                # noqa: E402

_ORIG = (rt_mod.make_plan, rt_mod.next_action)


def tearDownModule():
    rt_mod.make_plan, rt_mod.next_action = _ORIG


def _cfg():
    d = tempfile.mkdtemp(prefix="luna-b23-", dir=str(Path(__file__).parent))
    cfg = AgentConfig(state_root=Path(d).with_name(Path(d).name + "-state"))
    cfg.mcp_enabled = False
    cfg.rag_enabled = False
    return cfg.ensure()


def _step(n, risk, started=True):
    s = Step(n=n, description="p", tool="x", args={})
    s.risk = risk
    s.status = StepStatus.DONE
    if started:
        s.started_at = s.finished_at = time.time()
    return s


class Spec(unittest.TestCase):
    def setUp(self):
        self.cfg = _cfg()
        self.addCleanup(shutil.rmtree, self.cfg.state_root, True)

    def test_parse_writes_e_net(self):
        p = bud.parse_budget_spec("writes=2;net=1")
        self.assertEqual((p["writes"], p["net"]), (2, 1))
        b = bud.build_from_cli("writes=2;net=1", task_id="t", config=self.cfg)
        self.assertEqual(b.limits()["writes"], 2)
        self.assertEqual(b.limits()["network_requests"], 1)
        self.assertTrue(b.verify(bud.authorization.scope_key(self.cfg), task_id="t")[0])

    def test_round_trip_e_adulteracao(self):
        b = bud.build_from_cli("writes=1", task_id="t", config=self.cfg)
        d = b.to_dict()
        key = bud.authorization.scope_key(self.cfg)
        self.assertTrue(bud.TaskBudget.from_dict(d).verify(key)[0])
        d["max_writes"] = 99                         # o agente a subir o próprio limite
        self.assertFalse(bud.TaskBudget.from_dict(d).verify(key)[0])
        d["max_writes"] = None                       # ou a apagá-lo
        self.assertFalse(bud.TaskBudget.from_dict(d).verify(key)[0])

    def test_net_sem_writes_recusado(self):
        # rede por `run` que a policy não classifica EXTERNAL conta em writes
        with self.assertRaises(bud.BudgetError):
            bud.parse_budget_spec("net=1")

    def test_budget_antigo_sem_eixos_continua_valido(self):
        b = bud.build_from_cli("steps=3", task_id="t", config=self.cfg)
        self.assertNotIn(b"max_writes", b._content())
        d = b.to_dict()
        d.pop("max_writes"), d.pop("max_network_requests")   # ledger gravado antes do §23
        self.assertTrue(bud.TaskBudget.from_dict(d).verify(bud.authorization.scope_key(self.cfg))[0])


class Tracker(unittest.TestCase):
    def setUp(self):
        self.cfg = _cfg()
        self.addCleanup(shutil.rmtree, self.cfg.state_root, True)

    def _trk(self, spec):
        return bud.BudgetTracker(bud.build_from_cli(spec, task_id="t", config=self.cfg), self.cfg)

    def test_eixo_pelo_risco_da_policy(self):
        self.assertEqual(bud.effect_dimensions(RiskLevel.EXTERNAL, "web_fetch"), ("network_requests",))
        for r in (RiskLevel.SAFE_WRITE, RiskLevel.PRIVILEGED, RiskLevel.DESTRUCTIVE, "SAFE_WRITE"):
            self.assertEqual(bud.effect_dimensions(r, "run"), ("writes",))
        self.assertEqual(bud.effect_dimensions(RiskLevel.READ_ONLY, "run"), ())
        self.assertEqual(bud.effect_dimensions(None, "x"), ())

    def test_run_external_conta_nos_dois_eixos(self):
        # `curl -o f URL` é EXTERNAL na policy mas também escreve localmente
        trk = self._trk("writes=1;net=5")
        t = Task(request="x", working_directory="/tmp")
        s = _step(1, RiskLevel.EXTERNAL)
        s.tool = "run"
        t.steps = [s]
        self.assertEqual(trk.effect_refused(t, RiskLevel.EXTERNAL, "run"), "writes")
        self.assertEqual(trk.effect_refused(t, RiskLevel.SAFE_WRITE, "write_file"), "writes")
        self.assertIsNone(trk.effect_refused(t, RiskLevel.EXTERNAL, "web_fetch"))

    def test_recusa_so_o_eixo_esgotado(self):
        trk = self._trk("writes=1;net=1")
        t = Task(request="x", working_directory="/tmp")
        t.steps = [_step(1, RiskLevel.SAFE_WRITE), _step(2, RiskLevel.READ_ONLY)]
        self.assertEqual(trk.effect_refused(t, RiskLevel.DESTRUCTIVE, "delete"), "writes")
        self.assertIsNone(trk.effect_refused(t, RiskLevel.READ_ONLY, "read_file"))
        self.assertIsNone(trk.effect_refused(t, RiskLevel.EXTERNAL, "web_fetch"))
        # check() do topo do loop não pára a task por estes eixos
        self.assertIsNone(trk.check(t, None))

    def test_so_contam_accoes_iniciadas(self):
        trk = self._trk("writes=1")
        t = Task(request="x", working_directory="/tmp")
        t.steps = [_step(1, RiskLevel.SAFE_WRITE, started=False)]   # DENY/simulação recusada
        self.assertIsNone(trk.effect_refused(t, RiskLevel.SAFE_WRITE, "x"))
        em_voo = _step(2, RiskLevel.SAFE_WRITE)
        em_voo.status, em_voo.finished_at = StepStatus.RUNNING, None  # papel paralelo em voo
        t.steps.append(em_voo)
        self.assertEqual(trk.effect_refused(t, RiskLevel.SAFE_WRITE, "x"), "writes")

    def test_observe_mostra_eixos_declarados(self):
        trk = self._trk("writes=5;net=2")
        t = Task(request="x", working_directory="/tmp")
        t.steps = [_step(1, RiskLevel.EXTERNAL)]
        self.assertEqual(trk.observe(t, None)["network_requests"],
                         {"consumed": 1, "limit": 2, "available": True})


class _Seq:
    def __init__(self, actions):
        self.actions = list(actions)

    def __call__(self, llm, request, plan_, registry, history, knowledge="", task_type="planning"):
        return self.actions.pop(0) if self.actions else {"done": True, "result": "fim"}


def _write(name):
    return {"thought": "escrever", "tool": "write_file", "args": {"path": name, "content": "ok\n"}}


class E2E(unittest.TestCase):
    def setUp(self):
        self.cfg = _cfg()
        self.addCleanup(shutil.rmtree, self.cfg.state_root, True)
        self.ws = self.cfg.state_root.with_name(self.cfg.state_root.name + "-workspace")
        self.ws.mkdir(parents=True, exist_ok=True)
        self.addCleanup(shutil.rmtree, self.ws, True)
        rt_mod.make_plan = lambda llm, request, context: ["passo"]
        self.rt = AgentRuntime(self.cfg, lambda step, decision: True)
        self.rt.progress = lambda *a, **k: None

    def _run(self, spec, actions):
        t = Task(request="escreve ficheiros", working_directory=str(self.ws))
        t.context["budget"] = bud.build_from_cli(spec, task_id=t.id, config=self.cfg).to_dict()
        rt_mod.next_action = _Seq(actions)
        return self.rt.run(t)

    def test_segunda_escrita_nao_corre_e_task_fica_incomplete(self):
        out = self._run("writes=1", [_write("a.txt"), _write("b.txt")])
        self.assertTrue((self.ws / "a.txt").exists())
        self.assertFalse((self.ws / "b.txt").exists())
        self.assertEqual(out.status, TaskState.INCOMPLETE)
        self.assertIn("writes", out.result)

    def test_pytest_de_validacao_sem_rede_com_eixos_de_efeito(self):
        # o pytest da validação corre código do agente fora dos eixos contados:
        # com writes/net no budget, o teste escrito não chega ao loopback do host
        import socket
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        self.addCleanup(srv.close)
        port = srv.getsockname()[1]
        teste = ("import socket\n"
                 "def test_rede():\n"
                 f"    assert socket.socket().connect_ex(('127.0.0.1', {port})) == 0\n")
        acc = {"thought": "t", "tool": "write_file", "args": {"path": "test_net.py", "content": teste}}
        from agent import tools
        if not tools._sandbox_disponivel():
            self.skipTest("bwrap indisponível")
        out = self._run("writes=2", [acc])
        chk = [c for c in (out.validation or {}).get("checks", []) if c.get("check") == "pytest"]
        self.assertEqual([c["ok"] for c in chk], [False])

    def test_leituras_continuam_com_escritas_esgotadas(self):
        ler = {"thought": "ver", "tool": "list_dir", "args": {"path": "."}}
        out = self._run("writes=1", [_write("a.txt"), ler])
        self.assertEqual([s.tool for s in out.steps], ["write_file", "list_dir"])
        self.assertTrue(all(s.finished_at for s in out.steps))
        self.assertNotIn("budget esgotado", out.result or "")


if __name__ == "__main__":
    unittest.main()
