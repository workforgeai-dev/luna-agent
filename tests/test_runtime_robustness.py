"""Smoke test real (hardening `agent/runtime.py`): confirma, chamando o `main()`
real de `agent/cli.py` (o mesmo caminho que `bin/ai` usa), que uma excepção
inesperada dentro de `next_action()` nunca propaga até ao processo — a task
tem de terminar FAILED, com o erro persistido em disco, e uma task SEGUINTE
no mesmo processo continua a funcionar normalmente.

Determinístico por desenho (missão: "não usar um modelo real só para provocar
um erro aleatório"): a única coisa mockada é `next_action()` — o resto (config,
TaskManager, AgentRuntime, policy, persistência, event log) é o código real,
sem LLM/Qdrant/MCP reais envolvidos (isolados via env).
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent import cli, runtime as runtime_mod  # noqa: E402
from agent.config import AgentConfig  # noqa: E402
from agent.contracts import TaskState  # noqa: E402
from agent.taskmanager import TaskManager  # noqa: E402


def _isolate_env(monkeypatch, tmp_path):
    """Mesmo isolamento de tests/test_taskmanager.py: sem LLM real (next_action
    mockado), sem Qdrant/MCP reais — determinístico em qualquer máquina."""
    monkeypatch.setenv("AI_STATE", str(tmp_path / "state"))
    monkeypatch.setenv("AI_RAG", "0")
    monkeypatch.setenv("AI_MEMORY", "0")
    monkeypatch.setenv("AI_DOCUMENTS", "0")
    monkeypatch.setenv("AI_MCP", "0")


def _boom(llm, req, plan, reg, hist, **kw):
    raise RuntimeError("bug inesperado durante next_action (smoke test determinístico)")


def test_cli_main_nao_propaga_excecao_inesperada_de_next_action(monkeypatch, tmp_path):
    _isolate_env(monkeypatch, tmp_path)
    wd = tmp_path / "proj"
    wd.mkdir()
    monkeypatch.setattr(runtime_mod, "make_plan", lambda llm, req, ctx: ["passo único"])
    monkeypatch.setattr(runtime_mod, "next_action", _boom)

    # --agent força o caminho agêntico (não depende da heurística de wants_chat)
    rc = cli.main(["--agent", "--no-rag", "--cwd", str(wd), "cria um ficheiro de teste"])

    assert isinstance(rc, int)   # main() devolveu normalmente: a excepção NUNCA saiu daqui
    assert rc == 1               # task não completou -> FAILED

    cfg = AgentConfig()
    tasks = TaskManager(cfg).list()
    assert len(tasks) == 1
    t = tasks[0]
    assert t.status == TaskState.FAILED
    assert any("RuntimeError" in e for e in t.errors)
    assert t.finished_at is not None


def test_cli_main_processa_task_seguinte_normalmente_depois_do_crash(monkeypatch, tmp_path):
    """O crash de uma task não deixa resíduo global — a chamada a `main()`
    seguinte (mesmo processo Python) continua a funcionar normalmente."""
    _isolate_env(monkeypatch, tmp_path)
    wd = tmp_path / "proj"
    wd.mkdir()
    monkeypatch.setattr(runtime_mod, "make_plan", lambda llm, req, ctx: ["passo único"])
    monkeypatch.setattr(runtime_mod, "next_action", _boom)

    rc1 = cli.main(["--agent", "--no-rag", "--cwd", str(wd), "primeira tarefa"])
    assert rc1 == 1

    # restaura um next_action funcional: a task seguinte tem de completar bem
    monkeypatch.setattr(runtime_mod, "next_action",
                        lambda llm, req, plan, reg, hist, **kw: {"done": True, "result": "ok"})
    rc2 = cli.main(["--agent", "--no-rag", "--cwd", str(wd), "segunda tarefa"])
    assert rc2 == 0

    cfg = AgentConfig()
    tasks = {t.request: t.status for t in TaskManager(cfg).list()}
    assert tasks["primeira tarefa"] == TaskState.FAILED
    assert tasks["segunda tarefa"] == TaskState.COMPLETED
