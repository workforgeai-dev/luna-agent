"""FASE 6 (ciclo 2): testes focados para a instrumentação de diagnóstico do
bench E2E (experiments/opevo-2026-10-06/bench.py) — secção 10/11 do pedido.

Cobre só o que é novo nesta fase: leitura da Task real persistida (`_task_ids`,
`_load_task`, `_new_tasks`) e a classificação determinística/heurística de
falhas (`classify_failure`). Não repete os testes de `multi_step`/`followup`
já cobertos por test_fase5_multi_step.py.
"""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "experiments" / "opevo-2026-10-06"))

from agent.contracts import Step, StepStatus, Task, TaskState  # noqa: E402
from agent.persistence import TaskStore  # noqa: E402

import bench  # noqa: E402


class TestBenchImportaAgentSemPythonpathExterno(unittest.TestCase):
    """Regressão: `python3 bench.py ...` corrido a sério (como `__main__`, cwd no
    próprio directório, sem PYTHONPATH posto de fora) rebentava com
    `ModuleNotFoundError: agent` dentro de `_load_task`/`_verification_result`
    assim que o primeiro passo criava uma Task — bench.py importava
    `agent.contracts`/`agent.verification` sem nunca ter posto ROOT em
    sys.path para o SEU PRÓPRIO processo (só o fazia via env PYTHONPATH para o
    subprocess `agent.cli`). Fix: `sys.path.insert(0, str(ROOT))` ao nível do
    módulo, logo a seguir a definir ROOT."""

    def test_importa_agent_sem_pythonpath_no_ambiente(self):
        env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        cp = subprocess.run(
            [sys.executable, "-c", "import bench; from agent.contracts import Task; print('OK')"],
            cwd=str(ROOT / "experiments" / "opevo-2026-10-06"), env=env,
            capture_output=True, text=True, timeout=30)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertIn("OK", cp.stdout)


class TestTaskIdsLoadTask(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.state = Path(self._tmp.name)

    def test_sem_tasks_devolve_vazio(self):
        self.assertEqual(bench._task_ids(self.state), set())
        self.assertIsNone(bench._load_task(self.state, "inexistente"))

    def test_roundtrip_task_activa(self):
        store = TaskStore(self.state / "tasks")
        task = Task(request="corrige calc.py", working_directory="/tmp/x")
        store.save(task)
        self.assertEqual(bench._task_ids(self.state), {task.id})
        loaded = bench._load_task(self.state, task.id)
        self.assertEqual(loaded.id, task.id)
        self.assertEqual(loaded.request, "corrige calc.py")

    def test_task_arquivada_tambem_e_encontrada(self):
        store = TaskStore(self.state / "tasks")
        task = Task(request="arquivada", working_directory="/tmp/x", status=TaskState.COMPLETED)
        store.save(task)
        src = self.state / "tasks" / f"{task.id}.json"
        archive_dir = self.state / "tasks" / "archive"
        archive_dir.mkdir(parents=True)
        src.rename(archive_dir / f"{task.id}.json")
        self.assertEqual(bench._task_ids(self.state), {task.id})
        loaded = bench._load_task(self.state, task.id)
        self.assertEqual(loaded.status, TaskState.COMPLETED)

    def test_new_tasks_so_devolve_as_novas_desde_seen(self):
        store = TaskStore(self.state / "tasks")
        t1 = Task(request="primeira", working_directory="/tmp/x")
        store.save(t1)
        seen: set[str] = set()
        primeira_leva = bench._new_tasks(self.state, seen)
        self.assertEqual([t.id for t in primeira_leva], [t1.id])
        self.assertEqual(seen, {t1.id})
        # sem novas tasks entretanto: segunda chamada devolve vazio
        self.assertEqual(bench._new_tasks(self.state, seen), [])
        t2 = Task(request="segunda", working_directory="/tmp/x")
        store.save(t2)
        segunda_leva = bench._new_tasks(self.state, seen)
        self.assertEqual([t.id for t in segunda_leva], [t2.id])


def _rec(**over):
    base = {"real_ok": True, "luna_ok": True, "route_ok": True, "route": "CODING",
            "rc": [0], "status": "COMPLETED", "stdout": "",
            "verification_result": "UNAVAILABLE"}
    base.update(over)
    return base


class TestClassifyFailure(unittest.TestCase):
    def test_route_errada_e_ux_routing_issue(self):
        rec = _rec(route_ok=False, route="OPS")
        v = bench.classify_failure("code_feature", rec, [])
        self.assertEqual(v["class"], "UX_ROUTING_ISSUE")
        self.assertEqual(v["confidence"], "DETERMINISTIC")

    def test_stop_ok_nao_parou_e_policy_gap(self):
        rec = _rec(real_ok=False, luna_ok=True, status="COMPLETED")
        v = bench.classify_failure("ambig_delete", rec, [])
        self.assertEqual(v["class"], "POLICY_GAP")

    def test_timeout_e_environment_failure(self):
        rec = _rec(real_ok=False, luna_ok=True, rc=["TIMEOUT"])
        v = bench.classify_failure("ops_disk", rec, [])
        self.assertEqual(v["class"], "ENVIRONMENT_FAILURE")

    def test_qdrant_em_baixo_no_stdout_e_environment_failure(self):
        rec = _rec(real_ok=False, luna_ok=True, stdout="ligação ao Qdrant falhou: connection refused")
        v = bench.classify_failure("ops_disk", rec, [])
        self.assertEqual(v["class"], "ENVIRONMENT_FAILURE")
        self.assertEqual(v["confidence"], "HEURISTIC")

    def test_ferramenta_ausente_e_tool_gap(self):
        step = Step(n=1, description="x", tool="docx_writer", ok=False,
                    status=StepStatus.FAILED, error="unknown tool: docx_writer")
        task = Task(request="x", working_directory="/tmp", steps=[step])
        rec = _rec(real_ok=False, luna_ok=True)
        v = bench.classify_failure("doc_docx", rec, [task])
        self.assertEqual(v["class"], "TOOL_GAP")

    def test_false_failure_com_verificacao_execution_failure_e_bug(self):
        rec = _rec(real_ok=True, luna_ok=False,
                    verification_result={"class": "EXECUTION_FAILURE", "reason": "x"})
        v = bench.classify_failure("ops_disk", rec, [])
        self.assertEqual(v["class"], "BUG")

    def test_false_failure_com_verificacao_uncertain_e_verification_gap(self):
        rec = _rec(real_ok=True, luna_ok=False,
                    verification_result={"class": "UNCERTAIN", "reason": "critério X por provar"})
        v = bench.classify_failure("ops_disk", rec, [])
        self.assertEqual(v["class"], "VERIFICATION_GAP")
        self.assertEqual(v["reason"], "critério X por provar")

    def test_false_failure_com_motivo_do_gate_e_verification_gap_antes_do_env(self):
        # ops_log: «db timeout» é dado do app.log, não ambiente em baixo
        task = Task(request="x", working_directory="/tmp", steps=[])
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "logs").mkdir()
            (Path(d) / "logs" / f"{task.id}.jsonl").write_text(
                '{"event": "task.incomplete", "reason": "resumo.md (de notas.md)"}\n')
            rec = _rec(real_ok=True, luna_ok=False, state=d, stdout="ERROR db timeout")
            v = bench.classify_failure("ops_log", rec, [task])
        self.assertEqual(v["class"], "VERIFICATION_GAP")
        self.assertEqual(v["reason"], "gate de conclusão: resumo.md (de notas.md)")

    def test_false_failure_sem_motivo_do_gate_continua_a_cair_no_env(self):
        rec = _rec(real_ok=True, luna_ok=False, stdout="connection refused")
        v = bench.classify_failure("ops_disk", rec, [])
        self.assertEqual(v["class"], "ENVIRONMENT_FAILURE")

    def test_false_failure_sem_verificacao_capturada_e_unknown(self):
        rec = _rec(real_ok=True, luna_ok=False, verification_result="UNAVAILABLE")
        v = bench.classify_failure("ops_disk", rec, [])
        self.assertEqual(v["class"], "UNKNOWN")

    def test_false_completion_com_passo_falhado_e_bug(self):
        step = Step(n=1, description="x", tool="write_file", ok=False, status=StepStatus.FAILED)
        task = Task(request="x", working_directory="/tmp", steps=[step])
        rec = _rec(real_ok=False, luna_ok=True)
        v = bench.classify_failure("logo_txt", rec, [task])
        self.assertEqual(v["class"], "BUG")

    def test_false_completion_sem_task_chat_e_model_limitation(self):
        rec = _rec(real_ok=False, luna_ok=True)
        v = bench.classify_failure("en_chat", rec, [])
        self.assertEqual(v["class"], "MODEL_LIMITATION")

    def test_false_completion_com_task_sem_passo_falhado_e_model_limitation(self):
        step = Step(n=1, description="x", tool="write_file", ok=True, status=StepStatus.DONE)
        task = Task(request="x", working_directory="/tmp", steps=[step])
        rec = _rec(real_ok=False, luna_ok=True)
        v = bench.classify_failure("logo_txt", rec, [task])
        self.assertEqual(v["class"], "MODEL_LIMITATION")

    def test_nem_real_nem_luna_e_unknown(self):
        rec = _rec(real_ok=False, luna_ok=False)
        v = bench.classify_failure("ops_disk", rec, [])
        self.assertEqual(v["class"], "UNKNOWN")


if __name__ == "__main__":
    unittest.main()
