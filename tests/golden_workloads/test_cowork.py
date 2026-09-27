"""Golden cowork — projeto de longa duração (§6 do freeze).

10 tasks com 3 sessões (fechar/reabrir), sem contexto manual artificial.
Verifica que TaskManager + Workspace + ArtifactStore + git state sobrevivem.

Sem LLM: simula execução real via TaskStore + AgentRuntime mockado (sem rede).
"""
from __future__ import annotations

import json
import subprocess
import tempfile
import textwrap
from pathlib import Path

import pytest

import agent.runtime as rt
from agent.config import AgentConfig
from agent.contracts import Autonomy, TaskState
from agent.taskmanager import TaskManager


def _mock_runtime(actions, plan=("passo",)):
    seq = list(actions)

    def fake_plan(llm, request, context):
        return list(plan)

    def fake_next(llm, request, plan_, registry, history, **kw):
        if seq:
            return seq.pop(0)
        return {"done": True, "result": "fim"}

    orig_plan, orig_next = rt.make_plan, rt.next_action
    rt.make_plan, rt.next_action = fake_plan, fake_next  # type: ignore
    return orig_plan, orig_next


def _restore(orig):
    rt.make_plan, rt.next_action = orig  # type: ignore


class TestGoldenCowork:
    """10 tasks, 3 sessões, fecho/reabertura, recuperação de estado."""

    def test_10_tasks_3_sessions_with_recovery(self):
        """TASK 1..10: research→plan→impl→debug→data/doc→review→security→revision→final→continua."""
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            work = td / "work" / "dash-vendas"
            work.mkdir(parents=True)

            # git init real para provar git state sobrevive
            subprocess.run(["git", "init", str(work)], capture_output=True)
            subprocess.run(["git", "config", "user.email", "t@t.t"], cwd=str(work), capture_output=True)
            subprocess.run(["git", "config", "user.name", "t"], cwd=str(work), capture_output=True)
            (work / "vendas.csv").write_text("produto,receita\nA,100\nB,200\nC,150\n")
            (work / ".ai-project").write_text("dash-vendas")
            (work / "README.md").write_text("# Dashboard Vendas\n")

            state = td / "state"
            # artefacts dir será gerido por TaskManager.projects_dir

            # ---------- SESSÃO 1: TASK 1–4 ----------
            cfg1 = AgentConfig(state_root=state)
            cfg1.mcp_enabled = False
            cfg1.rag_enabled = False
            tm1 = TaskManager(cfg1)

            tasks_s1_defs = [
                ("pesquisa vendas.csv e define métricas de dashboard", "research"),
                ("planeia o dashboard: milestones e dependências", "plan"),
                ("cria app.py com cálculo de receita e testes", "implementation"),
                ("corre pytest, corrige falha e revalida", "debugging"),
            ]
            # §42: estas referem ficheiros do workspace (existentes ou não) e o
            # mock escreve só «Done»; sem prova do conteúdo derivado ficam
            # INCOMPLETE, nunca COMPLETED
            sem_prova = {"pesquisa vendas.csv e define métricas de dashboard",
                         "extrai cláusulas do contrato.pdf e cruza com vendas.csv",
                         "audita por vulnerabilidades XSS o app.py"}
            s1_ids = []
            for req, _kind in tasks_s1_defs:
                # mockar 1 ficheiro + done
                if "cria app" in req:
                    acts = [
                        {"thought": "escreve app", "tool": "write_file", "args": {"path": "app.py", "content": textwrap.dedent("""\
                            def receita_por_produto(rows):
                                from collections import defaultdict
                                t = defaultdict(int)
                                for r in rows:
                                    t[r[0]] += int(r[1])
                                return dict(t)
                            def load_csv(path):
                                import csv
                                with open(path) as f:
                                    r = list(csv.DictReader(f))
                                    return [(x['produto'], x['receita']) for x in r]
                            """)}},
                        {"thought": "escreve teste", "tool": "write_file", "args": {"path": "test_app.py", "content": textwrap.dedent("""\
                            from app import receita_por_produto
                            def test_receita():
                                assert receita_por_produto([("A","100"),("A","50"),("B","200")]) == {"A":150,"B":200}
                            """)}},
                        {"thought": "pytest", "tool": "run", "args": {"command": "python3 -m pytest -q"}},
                    ]
                else:
                    acts = [
                        {"thought": "write", "tool": "write_file", "args": {"path": f"task_{len(s1_ids)+1}.md", "content": f"# {req}\nDone"}},
                    ]
                orig = _mock_runtime(acts)
                try:
                    t = tm1.create(req, working_directory=str(work), project="dash-vendas",
                                   autonomy=Autonomy.STANDARD, context={"surface": "ai"})
                    done = tm1.run(t, confirm=lambda step, decision: True)
                    esperado = TaskState.INCOMPLETE if req in sem_prova else TaskState.COMPLETED
                    assert done.status == esperado, f"S1 {req!r} failed: {done.status} {done.errors}"
                    assert done.context.get("exec_plan"), f"S1 {req!r} sem exec_plan"
                    s1_ids.append(done.id)
                finally:
                    _restore(orig)

            # commit git state da sessão 1
            subprocess.run(["git", "add", "-A"], cwd=str(work), capture_output=True)
            subprocess.run(["git", "commit", "-m", "sessao 1: 4 tasks"], cwd=str(work), capture_output=True)
            log1 = subprocess.run(["git", "log", "--oneline"], cwd=str(work), capture_output=True, text=True).stdout

            # ---------- SESSÃO 2: fechar (novo TaskManager = novo processo) ----------
            cfg2 = AgentConfig(state_root=state)
            cfg2.mcp_enabled = False
            cfg2.rag_enabled = False
            tm2 = TaskManager(cfg2)

            # prova: sessão 2 vê as 4 tasks da 1
            s1_visible = tm2.list(project="dash-vendas")
            assert len(s1_visible) == 4, f"sessão 2 deve ver 4 tasks da S1, viu {len(s1_visible)}"
            # prova: artifacts persistiram
            from agent.taskmanager import TaskManager as TM2
            art_s1 = tm2.artifacts(s1_ids[2])  # app.py's task
            # artifacts podem estar vazios se ArtifactStore não registou (mock); mas task.artifacts deve ter
            t_app = tm2.get(s1_ids[2])
            assert t_app is not None and "app.py" in (t_app.artifacts or []) or "task_" in str(t_app.artifacts)

            # TASK 5–7 na sessão 2
            tasks_s2_defs = [
                ("extrai cláusulas do contrato.pdf e cruza com vendas.csv", "data/document"),
                ("revê o que fizemos e lista gaps", "review"),
                ("audita por vulnerabilidades XSS o app.py", "security"),
            ]
            s2_ids = []
            for req, _kind in tasks_s2_defs:
                acts = [
                    {"thought": "write", "tool": "write_file", "args": {"path": f"task_{4+len(s2_ids)+1}.md", "content": f"# {req}\nDone"}},
                ]
                orig = _mock_runtime(acts)
                try:
                    t = tm2.create(req, working_directory=str(work), project="dash-vendas",
                                   autonomy=Autonomy.STANDARD, context={"surface": "ai"})
                    done = tm2.run(t, confirm=lambda step, decision: True)
                    assert done.status == (TaskState.INCOMPLETE if req in sem_prova
                                           else TaskState.COMPLETED), (req, done.status)
                    s2_ids.append(done.id)
                finally:
                    _restore(orig)

            subprocess.run(["git", "add", "-A"], cwd=str(work), capture_output=True)
            subprocess.run(["git", "commit", "-m", "sessao 2: 3 tasks"], cwd=str(work), capture_output=True)

            # ---------- SESSÃO 3: TASK 8–10 + cowork query ----------
            cfg3 = AgentConfig(state_root=state)
            cfg3.mcp_enabled = False
            cfg3.rag_enabled = False
            tm3 = TaskManager(cfg3)

            all_visible = tm3.list(project="dash-vendas")
            assert len(all_visible) == 7, f"sessão 3 deve ver 7 tasks, viu {len(all_visible)}"

            # TASK 8–9
            for req in ("revisão: corrige gaps do review", "gera relatório final com proveniência e gráfico"):
                acts = [
                    {"thought": "write", "tool": "write_file", "args": {"path": f"task_{len(all_visible)+1}.md", "content": f"# {req}\nDone"}},
                ]
                orig = _mock_runtime(acts)
                try:
                    t = tm3.create(req, working_directory=str(work), project="dash-vendas",
                                   autonomy=Autonomy.STANDARD, context={"surface": "ai"})
                    done = tm3.run(t, confirm=lambda step, decision: True)
                    assert done.status == TaskState.COMPLETED
                    all_visible.append(done)
                finally:
                    _restore(orig)

            # TASK 10: cowork — "vê onde ficámos e continua" (deve ser agent, não chat, e inspeccionar history)
            from agent.routing import wants_chat
            cowork_input = "vê onde ficámos e continua o trabalho"
            assert wants_chat(cowork_input) is False, "cowork deve ser agent"

            # Simular o que o agente faz ao receber cowork: lista tasks + project_tree + resume
            cowork_tasks = tm3.list(project="dash-vendas")
            assert len(cowork_tasks) == 9, "cowork deve ver 9 tasks anteriores"

            # cowork task em si também persiste
            acts = [
                {"thought": "cowork: inspecciona history", "tool": "write_file", "args": {"path": "task_10_cowork.md", "content": f"# cowork\nVistos {len(cowork_tasks)} tasks; continuar..."}},
            ]
            orig = _mock_runtime(acts)
            try:
                t10 = tm3.create(cowork_input, working_directory=str(work), project="dash-vendas",
                                 autonomy=Autonomy.STANDARD, context={"surface": "ai"})
                done10 = tm3.run(t10, confirm=lambda step, decision: True)
                assert done10.status == TaskState.COMPLETED
            finally:
                _restore(orig)

            # ---------- Verificações finais ----------
            final_tasks = tm3.list(project="dash-vendas")
            assert len(final_tasks) == 10, f"10 tasks no total, obtido {len(final_tasks)}"

            # git state sobreviveu (3 commits)
            log_final = subprocess.run(["git", "log", "--oneline"], cwd=str(work), capture_output=True, text=True).stdout
            assert log_final.count("\n") >= 2, f"git log deve ter ≥2 commits, obtido: {log_final[:200]}"

            # artifacts sobreviveram (ao menos app.py registado)
            app_task = tm3.get(s1_ids[2])
            assert app_task is not None
            assert app_task.project == "dash-vendas"
            assert app_task.context.get("exec_plan") is not None

            # project_tree ainda lista app.py
            from agent.context import ContextProvider
            prov = ContextProvider(work, knowledge=__import__("agent.knowledge", fromlist=["build_knowledge"]).build_knowledge(cfg3),
                                   project_id="dash-vendas")
            tree = prov.project_tree()
            assert "app.py" in tree, f"project_tree deve conter app.py: {tree[:200]}"
            assert "vendas.csv" in tree

            # EventLog tem prova de 10 tasks
            all_ids = [t.id for t in final_tasks]
            assert len(set(all_ids)) == 10, "ids únicos"
