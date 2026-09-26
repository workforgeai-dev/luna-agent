"""Closeout final: fronteira de autoridade entre o supervisor e o runtime LUNA.

`bin/luna-supervisor` lança sessões Claude Code com
`--dangerously-skip-permissions`. Esse Claude é um agente de DESENVOLVIMENTO com
shell próprio (domínio de confiança do operador), não o LLM das tasks LUNA:

  - nenhum módulo de `agent/` invoca `claude` nem o supervisor;
  - todo o `spec.run()` do runtime está atrás de `PolicyEngine.decide()`;
  - o ambiente de uma sessão Claude Code (CLAUDECODE=1, …) não muda nenhuma
    decisão da policy: um `rm -rf` fora do workspace em STANDARD continua a
    pedir confirmação e, recusada, não produz efeito.
"""
import ast
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("AI_MEMORY", "0")
os.environ.setdefault("AI_DOCUMENTS", "0")
os.environ.setdefault("AI_RAG", "0")

import agent.runtime as rt_mod                                   # noqa: E402
from agent.config import AgentConfig                             # noqa: E402
from agent.contracts import Autonomy, Task                       # noqa: E402
from agent.runtime import AgentRuntime                           # noqa: E402

AGENT = Path(__file__).resolve().parents[1] / "agent"
_ORIG = (rt_mod.make_plan, rt_mod.next_action)
ENV_CLAUDE = {"CLAUDECODE": "1", "CLAUDE_CODE_ENTRYPOINT": "cli"}


def tearDownModule():
    rt_mod.make_plan, rt_mod.next_action = _ORIG


def _funcoes():
    for f in sorted(AGENT.glob("*.py")):
        for no in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if isinstance(no, (ast.FunctionDef, ast.AsyncFunctionDef)):
                yield f.name, no


class FronteiraEstatica(unittest.TestCase):
    def test_runtime_nao_invoca_claude_nem_supervisor(self):
        for f in sorted(AGENT.glob("*.py")):
            for no in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
                if isinstance(no, ast.Constant) and isinstance(no.value, str):
                    v = no.value.strip()
                    self.assertNotIn(v, ("claude",), f"{f.name}:{no.lineno}")
                    self.assertNotIn("luna-supervisor", v, f"{f.name}:{no.lineno}")
                    self.assertNotIn("dangerously-skip-permissions", v, f"{f.name}:{no.lineno}")

    def test_todo_spec_run_esta_atras_da_policy(self):
        vistos = 0
        for nome, fn in _funcoes():
            runs = [c for c in ast.walk(fn) if isinstance(c, ast.Call)
                    and isinstance(c.func, ast.Attribute) and c.func.attr == "run"
                    and isinstance(c.func.value, ast.Name)
                    and c.func.value.id in ("spec", "comp_spec")]
            if not runs:
                continue
            vistos += 1
            decide = [c for c in ast.walk(fn) if isinstance(c, ast.Call)
                      and isinstance(c.func, ast.Attribute) and c.func.attr == "decide"]
            self.assertTrue(decide, f"{nome}:{fn.name} chama spec.run sem policy.decide")
            self.assertLess(min(c.lineno for c in decide), min(c.lineno for c in runs),
                            f"{nome}:{fn.name}")
        self.assertGreaterEqual(vistos, 2)      # runtime e simulação


class FronteiraDinamica(unittest.TestCase):
    """Runtime real, LLM scriptado, ambiente de sessão Claude Code."""

    def _corre(self, d, acoes, aprova=False):
        wd = Path(d) / "wd"
        wd.mkdir(exist_ok=True)
        cfg = AgentConfig(state_root=Path(d) / "state")
        cfg.mcp_enabled = False
        cfg.rag_enabled = False
        cfg = cfg.ensure()
        seq = list(acoes)
        rt_mod.make_plan = lambda llm, request, context: ["passo"]
        rt_mod.next_action = lambda *a, **k: seq.pop(0) if seq else {"done": True, "result": "feito"}
        pedidos = []

        def confirma(step, decision):
            pedidos.append((step.tool, decision.risk.value))
            return aprova
        runtime = AgentRuntime(cfg, confirma)
        runtime.progress = lambda *a, **k: None
        t = runtime.run(Task(request="liberta espaço", working_directory=str(wd),
                             autonomy=Autonomy.STANDARD))
        return t, pedidos, wd

    def test_rm_fora_do_workspace_em_standard_pede_e_recusado_nao_apaga(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, ENV_CLAUDE):
            alvo = Path(d) / "fora"
            alvo.mkdir()
            (alvo / "dados.txt").write_text("nao apagar\n")
            t, pedidos, _ = self._corre(d, [{"tool": "run", "args": {"command": f"rm -rf {alvo}"}}])
            self.assertEqual(pedidos, [("run", "DESTRUCTIVE")])
            self.assertTrue((alvo / "dados.txt").exists())
            # a única acção com efeito foi negada: «feito» do modelo não é prova
            self.assertEqual(t.status.value, "INCOMPLETE")

    def test_negacao_compensada_por_accao_bem_sucedida_conclui(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, ENV_CLAUDE):
            alvo = Path(d) / "fora"
            alvo.mkdir()
            t, pedidos, wd = self._corre(d, [
                {"tool": "run", "args": {"command": f"rm -rf {alvo}"}},
                {"tool": "write_file", "args": {"path": "relatorio.txt", "content": "nada apagado\n"}}])
            self.assertEqual(len(pedidos), 1)
            self.assertTrue(alvo.exists())
            self.assertTrue((wd / "relatorio.txt").exists())
            self.assertEqual(t.status.value, "COMPLETED")

    def test_so_leitura_depois_da_negacao_nao_compensa(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, ENV_CLAUDE):
            alvo = Path(d) / "fora"
            alvo.mkdir()
            t, _, _ = self._corre(d, [
                {"tool": "run", "args": {"command": f"rm -rf {alvo}"}},
                {"tool": "list_dir", "args": {"path": "."}}])
            self.assertTrue(alvo.exists())
            self.assertEqual(t.status.value, "INCOMPLETE")


if __name__ == "__main__":
    unittest.main()
