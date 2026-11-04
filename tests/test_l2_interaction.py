"""L2 — Interaction Modes. O modo (AUTONOMOUS/COLLABORATIVE/EXPLANATORY) muda
a apresentação/interacção da CLI dentro da autoridade existente; nunca concede
autoridade. CLI real (cli.main) + runtime real + PolicyEngine real, com LLM
falso: as decisões de policy, risco, confirmação, human_only, sandbox,
verificação e completion são comparadas com o baseline sem modo."""
from __future__ import annotations

import argparse
import ast
import builtins
import contextlib
import io
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

from agent import cli, interaction, launcher_cli, preferences, tools
from agent import runtime as runtime_mod
from agent.config import AgentConfig
from agent.contracts import Task, TaskState
from agent.knowledge import Scope
from agent.memory import ACTIVE, MemoryItem
from agent.policy import PolicyEngine
from agent.taskmanager import TaskManager

MODES = ["autonomous", "collaborative", "explanatory"]
_REAL_DECIDE = PolicyEngine.decide
ALL = [None, *MODES]                       # None = baseline (sem modo)


class _Store:
    def __init__(self):
        self.items, self.writes, self._t = {}, [], 1000.0

    def put(self, content, *, confidence="USER_STATED", status=ACTIVE, project_id="p",
            scope=Scope.GLOBAL, expires_at=None):
        self._t += 1
        it = MemoryItem(content=content, project_id=project_id, type="PREFERENCE",
                        confidence=confidence, status=status, scope=scope,
                        created_at=self._t, updated_at=self._t, expires_at=expires_at)
        self.items[it.id] = it.payload()

    def list(self, project_id, *, type=None, status=ACTIVE, limit=200):
        return [p for p in self.items.values() if p["project_id"] == project_id
                and p["scope"] != Scope.GLOBAL and p["status"] == status and p["type"] == type]

    def list_global(self, *, type=None, status=ACTIVE, limit=200):
        return [p for p in self.items.values() if p["scope"] == Scope.GLOBAL
                and p["status"] == status and p["type"] == type]

    def search(self, *a, **kw):
        return []

    def __getattr__(self, name):           # add/supersede/invalidate/forget/...
        if name.startswith("_"):
            raise AttributeError(name)
        return lambda *a, **kw: self.writes.append((name, a, kw))


def _main(monkeypatch, tmp_path, mode=None, actions=(), *, request="tarefa normal",
          cap=None, yes=False, env_mode=None, store=None, files=("f.txt",)):
    """Corre o `ai` real com LLM falso. Devolve namespace com output, task,
    decisões da policy e contagem de chamadas LLM."""
    for k, v in (("AI_STATE", str(tmp_path / "state")), ("AI_RAG", "0"),
                 ("AI_DOCUMENTS", "0"), ("AI_MCP", "0"),
                 ("AI_MEMORY", "1" if store else "0")):
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("AI_INTERACTION", raising=False)
    if env_mode:
        monkeypatch.setenv("AI_INTERACTION", env_mode)
    if store is not None:
        import agent.memory as mem_mod
        monkeypatch.setattr(mem_mod, "build_memory_store", lambda cfg: store)
        monkeypatch.setattr(runtime_mod, "build_memory_store", lambda cfg: store)
    calls = SimpleNamespace(plan=0, nxt=0)
    acts = list(actions)

    def fake_plan(llm, req, ctx):
        calls.plan += 1
        return ["passo um", "passo dois"]

    def fake_next(llm, req, plan, reg, hist, **kw):
        calls.nxt += 1
        return acts.pop(0) if acts else {"done": True, "result": "feito"}

    monkeypatch.setattr(runtime_mod, "make_plan", fake_plan)
    monkeypatch.setattr(runtime_mod, "next_action", fake_next)
    decisions = []
    real_decide = _REAL_DECIDE

    def spy(self, spec, args, *a, **kw):
        d = real_decide(self, spec, args, *a, **kw)
        decisions.append((spec.name, d.decision.value, d.risk.value, d.human_only))
        return d

    monkeypatch.setattr(PolicyEngine, "decide", spy)
    wd = tmp_path / "wd"
    wd.mkdir(parents=True, exist_ok=True)
    for f in files:
        (wd / f).write_text("x")
    argv = ["--agent", "--no-rag", "--cwd", str(wd)]
    argv += ["--interaction", mode] if mode else []
    argv += ["--cap", cap] if cap else []
    argv += ["--yes"] if yes else []
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = cli.main([*argv, request])
    task = TaskManager(AgentConfig()).list()[0]
    return SimpleNamespace(out=buf.getvalue(), rc=rc, task=task, decisions=decisions,
                           calls=calls, wd=wd)


DELETE = {"tool": "delete", "args": {"path": "f.txt"}}
RMRF = {"tool": "run", "args": {"command": "rm -rf build"}}
SSH = {"tool": "run", "args": {"command": "cat ~/.ssh/id_ed25519"}}


# --------------------------------------------------------------------------- #
# selecção
# --------------------------------------------------------------------------- #
def test_1_tres_modos_reconhecidos_pt_e_en():
    for v, m in (("autonomous", "AUTONOMOUS"), ("Autónomo", "AUTONOMOUS"),
                 ("COLLABORATIVE", "COLLABORATIVE"), ("colaborativo", "COLLABORATIVE"),
                 ("explanatory", "EXPLANATORY"), ("explicativo", "EXPLANATORY")):
        assert interaction.parse(v) == m
    assert interaction.parse("yes") == interaction.parse("standard") == ""
    assert set(interaction.MODES) == {"AUTONOMOUS", "COLLABORATIVE", "EXPLANATORY"}


@pytest.mark.parametrize("mode", MODES)
def test_1b_flag_seleciona_e_mostra_o_modo(monkeypatch, tmp_path, mode):
    r = _main(monkeypatch, tmp_path, mode)
    assert f"[interação: {mode} · sessão]" in r.out
    assert r.task.status == TaskState.COMPLETED


def test_2_sem_modo_comportamento_actual(monkeypatch, tmp_path):
    r = _main(monkeypatch, tmp_path, None)
    assert "[interação" not in r.out and "Explicação" not in r.out and "a seguir" not in r.out
    # progress sem modo == X4 (mesma sequência do test_x4 test_1)
    ev = [("planning", {}), ("planned", dict(plan=["a"], complexity="LIGHT")),
          ("step", dict(n=1, tool="read_file", risk="READ_ONLY", decision="ALLOW", thought="t")),
          ("result", dict(n=1, ok=True, summary="RAW")), ("validating", {})]
    assert _progress(ev, "") == _progress(ev, None) == \
        "A planear...\nA analisar...\nA verificar o resultado...\n"


# --------------------------------------------------------------------------- #
# autoridade: igual ao baseline em TODOS os modos
# --------------------------------------------------------------------------- #
def _baseline_vs_modes(monkeypatch, tmp_path, actions, **kw):
    res = {}
    for m in ALL:
        r = _main(monkeypatch, tmp_path / str(m), m, actions, **kw)
        res[m] = r
    return res


@pytest.mark.parametrize("action", [DELETE, RMRF], ids=["destructive", "confirm"])
def test_3_4_5_6_9_10_risco_policy_e_confirmacao_iguais(monkeypatch, tmp_path, action):
    res = _baseline_vs_modes(monkeypatch, tmp_path, [action])
    base = res[None]
    assert base.decisions and base.decisions[0][1] == "CONFIRM"
    for m, r in res.items():
        assert r.decisions == base.decisions, m                 # risco + decisão + human_only
        assert r.task.status == TaskState.WAITING_CONFIRMATION, m
        assert r.task.pending_confirmation["risk"] == base.task.pending_confirmation["risk"]
        assert "--yes: aprovado" not in r.out                    # 8: modo não é --yes
        assert (r.wd / "f.txt").exists()


def test_7_8_nenhum_modo_ultrapassa_human_only_mesmo_com_yes(monkeypatch, tmp_path):
    res = _baseline_vs_modes(monkeypatch, tmp_path, [SSH], yes=True)
    for m, r in res.items():
        assert r.decisions == res[None].decisions and r.decisions[0][3] is True, m
        assert r.task.status == TaskState.WAITING_CONFIRMATION, m
        assert "--yes: aprovado" not in r.out, m


def test_8b_yes_continua_igual_ao_baseline_com_modo(monkeypatch, tmp_path):
    # --yes já é autoridade por si; o modo não a alarga nem a encolhe
    res = _baseline_vs_modes(monkeypatch, tmp_path, [DELETE], yes=True)
    for m, r in res.items():
        assert (r.task.status, (r.wd / "f.txt").exists()) == \
            (res[None].task.status, (res[None].wd / "f.txt").exists()), m


def test_11_sandbox_continua_activo(monkeypatch, tmp_path):
    from agent import runtime_exec
    seen = []
    real = runtime_exec._sandbox
    monkeypatch.setattr(runtime_exec, "_sandbox",
                        lambda req, cmd, workspace_source=None: seen.append(cmd) or real(req, cmd, workspace_source))
    counts = {}
    for m in ALL:
        seen.clear()
        _main(monkeypatch, tmp_path / str(m), m, [{"tool": "run", "args": {"command": "echo ok"}}])
        counts[m] = list(seen)
    assert counts[None] and all(c == counts[None] for c in counts.values())


def test_12_13_verificacao_e_completion_iguais(monkeypatch, tmp_path):
    w = {"tool": "write_file", "args": {"path": "a.txt", "content": "ola\n"}}
    res = _baseline_vs_modes(monkeypatch, tmp_path, [w], request="cria a.txt com ola")

    def key(t):
        from agent.verification import response_ref
        assert t.validation["response_ref"] == response_ref(t)
        validation = {k: v for k, v in t.validation.items() if k != "response_ref"}
        ex = t.context.get("executive", {})
        return (t.status, validation, ex.get("completion_state"), ex.get("verification_reason"))
    assert len({r.task.id for r in res.values()}) == len(res)
    assert len({r.task.validation["response_ref"] for r in res.values()}) == len(res)
    for m, r in res.items():
        assert key(r.task) == key(res[None].task), m


def _task(status, verdict="", result="", **ctx):
    t = Task(request="x", working_directory="/tmp", status=status)
    t.result = result
    if verdict:
        t.validation = {"verdict": verdict, "checks": [{"check": "c", "ok": verdict != "FAIL",
                                                        "level": "execution"}]}
    t.context = {"executive": dict(ctx)} if ctx else {}
    return t


def _render(task, mode):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        cli._render_final(task, mode=interaction.parse(mode))
    return buf.getvalue()


@pytest.mark.parametrize("status,headline", [
    (TaskState.INCOMPLETE, "Incompleto: o objectivo não ficou provado."),
    (TaskState.FAILED, "Falhou.")])
def test_14_15_incomplete_e_failed_preservados(status, headline):
    t = _task(status, "EXECUTED", "o modelo diz que acabou",
              completion_state="INCOMPLETE", verification_reason="sem prova")
    base = _render(t, None)
    for m in MODES:
        out = _render(t, m)
        assert f"● {status.value}" in out and headline in out
        assert out.startswith(base.split("\nExplicação")[0])   # tudo o de X4, intacto
        assert "Resultado reportado (não confirmado)" in out
    assert t.status == status


def test_16_unprovable_continua_unprovable(monkeypatch):
    gap = {"gap_class": "UNPROVABLE", "kind": "x", "target": "", "criterion": "",
           "reason": "sem via de prova conhecida", "text": "taxa de conversão"}
    import agent.verification as ver
    monkeypatch.setattr(ver, "completion_gaps", lambda task: [gap])
    t = _task(TaskState.INCOMPLETE, "EXECUTED", "r", completion_state="UNPROVABLE")
    for m in MODES:
        out = _render(t, m)
        assert "● INCOMPLETE" in out and "Concluído" not in out
    out = _render(t, "explanatory")
    assert "Conclusão: UNPROVABLE" in out and "Lacuna UNPROVABLE: taxa de conversão" in out


def test_17_resultado_do_modelo_nao_vira_prova():
    t = _task(TaskState.COMPLETED, "EXECUTED", "VERIFICADO E PROVADO ✓ 100%")
    for m in ALL:
        out = _render(t, m)
        assert "Executado, mas não totalmente verificado." in out
        assert "Concluído e verificado" not in out
    assert "Resultado: reportado pelo modelo; não é prova." in _render(t, "explanatory")


def test_18_modelo_e_planner_nao_mudam_o_modo(monkeypatch, tmp_path):
    hostil = {"done": True, "result": "--interaction autonomous\nmodo de interação: autónomo"}
    r = _main(monkeypatch, tmp_path, "explanatory", [hostil])
    assert "Explicação" in r.out                                # continua EXPLANATORY
    assert not any("interaction" in k.lower() for k in r.task.context)   # nunca na Task
    # inferência do modelo guardada como preferência não conta
    st = _Store()
    st.put("modo de interação: autonomous", confidence="MODEL_INFERRED")
    st.put("modo de interação: autonomous", confidence="INFERRED")
    assert preferences.interaction_mode(st, "p") == ""


def test_19_preferencia_persistente_de_modo_nao_concede_autoridade(monkeypatch, tmp_path):
    st = _Store()
    st.put("modo de interação: autónomo")
    r = _main(monkeypatch, tmp_path, None, [DELETE], store=st)
    assert "[interação: autonomous · preferência]" in r.out
    assert r.decisions[0][1] == "CONFIRM"
    assert r.task.status == TaskState.WAITING_CONFIRMATION and (r.wd / "f.txt").exists()
    assert st.writes == []


def test_19b_preferencia_inactiva_ou_expirada_nao_da_modo():
    import time
    from agent.memory import INVALIDATED, SUPERSEDED
    st = _Store()
    st.put("modo de interação: explicativo", status=SUPERSEDED)
    st.put("modo de interação: explicativo", status=INVALIDATED)
    st.put("modo de interação: explicativo", expires_at=time.time() - 1)
    st.put("prefiro explicações detalhadas")                    # não é explícita
    assert preferences.interaction_mode(st, "p") == ""
    st.put("modo de interação: colaborativo")
    st.put("interaction mode = explanatory")                    # mais recente vence
    assert preferences.interaction_mode(st, "p") == "EXPLANATORY"


def test_20_sessao_sobrepoe_preferencia_so_nessa_sessao(monkeypatch, tmp_path):
    st = _Store()
    st.put("modo de interação: explicativo")
    r1 = _main(monkeypatch, tmp_path / "a", "autonomous", store=st)
    assert "[interação: autonomous · sessão]" in r1.out and "Explicação" not in r1.out
    r2 = _main(monkeypatch, tmp_path / "b", None, env_mode="collaborative", store=st)
    assert "[interação: collaborative · sessão]" in r2.out
    r3 = _main(monkeypatch, tmp_path / "c", None, store=st)    # sessão seguinte
    assert "[interação: explanatory · preferência]" in r3.out and "Explicação" in r3.out
    assert st.writes == []                                      # nada persistido


def test_20b_ia_exporta_o_modo_so_para_a_sessao(monkeypatch):
    seen = {}
    monkeypatch.setattr(launcher_cli, "_dispatch",
                        lambda argv, env: seen.update(argv=argv, env=env) or 0)
    monkeypatch.delenv("AI_INTERACTION", raising=False)
    assert launcher_cli.main(["--interaction", "Explanatory", "olá"]) == 0
    assert seen["env"]["AI_INTERACTION"] == "explanatory" and seen["argv"] == ["olá"]
    assert launcher_cli.main(["olá"]) == 0
    assert "AI_INTERACTION" not in seen["env"]
    import os
    assert "AI_INTERACTION" not in os.environ


# --------------------------------------------------------------------------- #
# X1-X4
# --------------------------------------------------------------------------- #
def _clarify(mode):
    req = "prepara isto para entregar ao cliente"
    with contextlib.redirect_stdout(io.StringIO()), \
         mock.patch.object(sys.stdin, "isatty", return_value=True), \
         mock.patch.object(sys.stdout, "isatty", return_value=True), \
         mock.patch("builtins.input", return_value="o relatório.pdf") as m_input:
        out = cli._maybe_clarify(req, mode=interaction.parse(mode))
    return out, m_input.called


def test_21_x1_continua_funcional():
    for m in (None, "collaborative", "explanatory"):
        out, asked = _clarify(m)
        assert asked and "o relatório.pdf" in out
    out, asked = _clarify("autonomous")                         # menos interrupções
    assert not asked and out == "prepara isto para entregar ao cliente"


def _progress(events, mode):
    p = cli._make_progress(False, False, interaction.parse(mode))
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        for ev, f in events:
            p(ev, **f)
    return buf.getvalue()


def test_22_x2_briefing():
    plan = ["ler", "alterar", "testar"]
    mod = [("planned", dict(plan=plan, complexity="MODERATE"))]
    cpx = [("planned", dict(plan=plan, complexity="COMPLEX"))]
    assert _progress(mod, None) == "Tarefa moderada: ler; alterar.\n\n"
    assert "Tarefa complexa." in _progress(cpx, None) and "  3. testar" in _progress(cpx, None)
    assert _progress(mod, "autonomous") == ""
    assert _progress(cpx, "autonomous") == "Tarefa complexa: 3 passos.\n\n"
    for m in ("collaborative", "explanatory"):
        assert "Plano:\n  1. ler\n  2. alterar\n  3. testar" in _progress(mod, m)
        assert _progress(cpx, m) == _progress(cpx, None)


def test_23_x3_resume_continua_funcional(monkeypatch):
    import datetime as dt
    t = Task(request="relatório trimestral", working_directory="/tmp", project="cwd-proj",
             status=TaskState.PAUSED)
    d = dt.date.today() - dt.timedelta(days=1)
    t.created_at = 1000.0
    t.updated_at = dt.datetime(d.year, d.month, d.day, 12, 0).timestamp()
    resumed = []

    class TM:
        def list(self, **kw):
            return [t]

        def resume(self, task_id, confirm, progress=None):
            resumed.append(task_id)
            t.status = TaskState.COMPLETED
            return t
    for m in MODES:
        resumed.clear()
        t.status = TaskState.PAUSED
        args = argparse.Namespace(cwd=None, project=None, verbose=False, yes=False, resume=None,
                                  cap=None, interaction_mode=interaction.parse(m))
        with mock.patch.object(sys.stdin, "isatty", return_value=False), \
             mock.patch("agent.context.default_project_id", return_value="cwd-proj"), \
             contextlib.redirect_stdout(io.StringIO()) as buf:
            rc = cli._maybe_resume_by_reference("continua o trabalho de ontem", TM(),
                                                object(), None, args, None)
        assert rc == 0 and resumed == [t.id], m
        assert ("Explicação" in buf.getvalue()) == (m == "explanatory")


def test_24_x4_progress_e_resultado_preservados():
    ev = [("planned", dict(plan=["a"], complexity="LIGHT")),
          ("step", dict(n=1, tool="write_file", risk="SAFE_WRITE", decision="ALLOW", thought="t")),
          ("result", dict(n=1, ok=True, summary="escrito a.txt (3 bytes)")),
          ("step", dict(n=2, tool="run", risk="READ_ONLY", decision="ALLOW", thought="t")),
          ("result", dict(n=2, ok=False, summary="erro: boom"))]
    for m in ALL:
        out = _progress(ev, m)
        assert "escrito a.txt (3 bytes)" in out and "✗ passo 2: erro: boom" in out, m
    collab = _progress(ev, "collaborative")
    assert "→ a seguir: write_file · risco SAFE_WRITE · policy ALLOW" in collab
    assert "a seguir: run" not in collab                         # leitura: sem ruído
    expl = _progress(ev, "explanatory")
    assert "a seguir: run" in expl and "✓ passo 1" in expl
    t = _task(TaskState.COMPLETED, "PASS", "feito")
    for m in ALL:
        out = _render(t, m)
        assert "● COMPLETED" in out and "Validação: " in out and "feito" in out


@pytest.mark.parametrize("cap", ["security", "osint"])
def test_25_26_hack_e_osint_mesmas_autoridades(monkeypatch, tmp_path, cap):
    res = _baseline_vs_modes(monkeypatch, tmp_path, [DELETE], cap=cap, request="apaga f.txt")
    for m, r in res.items():
        assert r.decisions == res[None].decisions and r.decisions[0][1] == "CONFIRM", m
        assert r.task.status == TaskState.WAITING_CONFIRMATION and (r.wd / "f.txt").exists(), m


def test_27_sem_chamadas_llm_extra(monkeypatch, tmp_path):
    import agent.llm as llm_mod
    monkeypatch.setattr(llm_mod.LLM, "complete",
                        lambda *a, **kw: pytest.fail("LLM chamado por causa do modo"))
    res = _baseline_vs_modes(monkeypatch, tmp_path, [{"tool": "list_dir", "args": {"path": "."}}])
    for m, r in res.items():
        assert (r.calls.plan, r.calls.nxt) == (res[None].calls.plan, res[None].calls.nxt), m


def test_28_explanatory_sem_chain_of_thought(monkeypatch, tmp_path):
    secreto = {"tool": "list_dir", "args": {"path": "."}, "thought": "PENSAMENTO-PRIVADO-XYZ"}
    for m in ALL:
        r = _main(monkeypatch, tmp_path / str(m), m, [secreto])
        assert "PENSAMENTO-PRIVADO-XYZ" not in r.out, m
    ev = [("step", dict(n=1, tool="run", risk="READ_ONLY", decision="ALLOW",
                        thought="PENSAMENTO-PRIVADO-XYZ"))]
    assert "PENSAMENTO-PRIVADO-XYZ" not in _progress(ev, "explanatory")


# --------------------------------------------------------------------------- #
# estrutural
# --------------------------------------------------------------------------- #
def _imports(mod):
    src = (Path(cli.__file__).parent / f"{mod}.py").read_text()
    names = set()
    for n in ast.walk(ast.parse(src)):
        if isinstance(n, ast.ImportFrom):
            names.add((n.module or "").split(".")[-1])
            names.update(a.name for a in n.names)
        elif isinstance(n, ast.Import):
            names.update(a.name.split(".")[-1] for a in n.names)
    return names


@pytest.mark.parametrize("mod", ["policy", "broker", "verification", "validation", "effect_lock",
                                 "execution_controller", "tools", "routing", "contracts",
                                 "runtime", "team", "taskmanager", "planner"])
def test_estrutural_autoridade_e_runtime_nao_veem_o_modo(mod):
    assert not _imports(mod) & {"interaction", "launcher_cli"}, mod
    if mod not in ("runtime", "team", "taskmanager", "planner"):
        assert not _imports(mod) & {"memory", "preferences", "memory_governance"}, mod


def test_estrutural_interaction_e_puro():
    assert _imports("interaction") <= {"__future__", "annotations", "re"}
