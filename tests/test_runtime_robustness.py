"""Smoke tests reais (hardening `agent/runtime.py` + `agent/cli.py`): confirmam,
chamando o `main()` real de `agent/cli.py` (o mesmo caminho que `bin/ai` usa),
que uma excepção inesperada NUNCA propaga até ao processo — nem dentro de
`next_action()` (loop agêntico, dentro de uma Task já criada), nem em
`route()`/`resolve_models()`/`decide()` (resolução ANTES de existir Task, só
para imprimir `[rota:.../exec:...]` e decidir job-vs-task síncrono).

Determinístico por desenho (missão: "não usar um modelo real só para provocar
um erro aleatória"): só as funções sob teste são mockadas — o resto (config,
TaskManager, AgentRuntime, policy, persistência, event log) é o código real,
sem LLM/Qdrant/MCP reais envolvidos (isolados via env).
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import agent.broker as broker_mod  # noqa: E402
import agent.catalog as catalog_mod  # noqa: E402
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

    # --agent força o caminho agêntico (não depende da heurística de wants_chat);
    # --single isola o caminho single-agent (M9 Fase 9 tornou o Team Kernel
    # AUTO por omissão — este teste valida especificamente a robustez do
    # runtime.next_action monkeypatched, não do team.py::next_action).
    rc = cli.main(["--agent", "--single", "--no-rag", "--cwd", str(wd), "cria um ficheiro de teste"])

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

    # --single isola o caminho single-agent (M9 Fase 9 tornou o Team Kernel
    # AUTO por omissão) — este teste valida runtime.next_action, não team.py.
    rc1 = cli.main(["--agent", "--single", "--no-rag", "--cwd", str(wd), "primeira tarefa"])
    assert rc1 == 1

    # restaura um next_action funcional: a task seguinte tem de completar bem
    monkeypatch.setattr(runtime_mod, "next_action",
                        lambda llm, req, plan, reg, hist, **kw: {"done": True, "result": "ok"})
    rc2 = cli.main(["--agent", "--single", "--no-rag", "--cwd", str(wd), "segunda tarefa"])
    assert rc2 == 0

    cfg = AgentConfig()
    tasks = {t.request: t.status for t in TaskManager(cfg).list()}
    assert tasks["primeira tarefa"] == TaskState.FAILED
    assert tasks["segunda tarefa"] == TaskState.COMPLETED


# ---------------------------------------------------------------------------
# Hardening da fronteira da CLI: route()/resolve_models()/decide() correm
# ANTES de existir Task (agent/cli.py::main(), linhas ~258-295) — só para
# imprimir [rota:.../exec:...] e decidir job-vs-task síncrono via
# plan.exec_class. Sem Task/AgentRuntime ainda, uma falha aí não tem onde
# marcar FAILED — por isso agent/cli.py agora envolve esse bloco num
# try/except dedicado, sem inventar uma Task artificial.
# ---------------------------------------------------------------------------
def _no_traceback_bruto(text: str) -> bool:
    return "Traceback (most recent call last)" not in text


def test_cli_main_route_falha_antes_da_task_existir(monkeypatch, tmp_path, capsys):
    _isolate_env(monkeypatch, tmp_path)
    wd = tmp_path / "proj"
    wd.mkdir()
    monkeypatch.setattr(cli, "route", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("route partiu")))

    rc = cli.main(["--agent", "--no-rag", "--cwd", str(wd), "qualquer pedido"])
    out = capsys.readouterr()

    assert rc == 1
    assert "[exec:" not in out.out           # nunca apresenta [exec:...] como se tivesse resolvido
    assert _no_traceback_bruto(out.out) and _no_traceback_bruto(out.err)
    assert TaskManager(AgentConfig()).list() == []   # nenhuma Task artificial criada


def test_cli_main_resolve_models_falha_antes_da_task_existir(monkeypatch, tmp_path, capsys):
    _isolate_env(monkeypatch, tmp_path)
    wd = tmp_path / "proj"
    wd.mkdir()
    monkeypatch.setattr(catalog_mod, "resolve_models",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("catálogo ilegível")))

    rc = cli.main(["--agent", "--no-rag", "--cwd", str(wd), "qualquer pedido"])
    out = capsys.readouterr()

    assert rc == 1
    assert "[exec:" not in out.out
    assert _no_traceback_bruto(out.out) and _no_traceback_bruto(out.err)
    assert TaskManager(AgentConfig()).list() == []


def test_cli_main_decide_falha_antes_da_task_existir_e_nao_expoe_secrets(monkeypatch, tmp_path, capsys):
    _isolate_env(monkeypatch, tmp_path)
    wd = tmp_path / "proj"
    wd.mkdir()
    segredo = "sk-ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
    def boom(*a, **k):
        raise RuntimeError(f"broker falhou com api_key={segredo}")
    monkeypatch.setattr(broker_mod, "decide", boom)

    rc = cli.main(["--agent", "--no-rag", "--cwd", str(wd), "qualquer pedido"])
    out = capsys.readouterr()

    assert rc == 1
    assert "[exec:" not in out.out
    assert _no_traceback_bruto(out.out) and _no_traceback_bruto(out.err)
    assert segredo not in out.out and segredo not in out.err   # nunca ao utilizador
    assert TaskManager(AgentConfig()).list() == []

    # log interno (EventLog, não uma Task) mantém o diagnóstico real, redigido
    cfg = AgentConfig()
    log_path = cfg.logs_dir / "cli-errors.jsonl"
    assert log_path.is_file()
    log_text = log_path.read_text()
    assert "RuntimeError" in log_text
    assert segredo not in log_text          # redigido também no log interno


def test_cli_main_caminho_normal_continua_igual(monkeypatch, tmp_path, capsys):
    """Não-regressão: sem nenhuma falha injectada, [exec:...] continua a
    aparecer e a task completa normalmente — a correcção não altera o
    caminho de sucesso."""
    _isolate_env(monkeypatch, tmp_path)
    wd = tmp_path / "proj"
    wd.mkdir()
    monkeypatch.setattr(runtime_mod, "make_plan", lambda llm, req, ctx: ["passo único"])
    monkeypatch.setattr(runtime_mod, "next_action",
                        lambda llm, req, plan, reg, hist, **kw: {"done": True, "result": "ok"})

    rc = cli.main(["--agent", "--no-rag", "--cwd", str(wd), "tarefa normal"])
    out = capsys.readouterr()

    assert rc == 0
    assert "[exec:" in out.out
    t = TaskManager(AgentConfig()).list()[0]
    assert t.status == TaskState.COMPLETED


def test_cli_main_verbose_shows_executive_view(monkeypatch, tmp_path, capsys):
    """Missão M10 Fase 18: --verbose mostra o LUNA EXECUTIVE (goal/fase/
    estratégia/incerteza) — nunca chain-of-thought, só o que já está em
    task.context['executive']."""
    _isolate_env(monkeypatch, tmp_path)
    wd = tmp_path / "proj"
    wd.mkdir()
    monkeypatch.setattr(runtime_mod, "make_plan", lambda llm, req, ctx: ["passo único"])
    monkeypatch.setattr(runtime_mod, "next_action",
                        lambda llm, req, plan, reg, hist, **kw: {"done": True, "result": "ok"})

    rc = cli.main(["--agent", "--single", "--no-rag", "--verbose", "--cwd", str(wd),
                   "corrige o bug X"])
    out = capsys.readouterr().out

    assert rc == 0
    assert "LUNA EXECUTIVE" in out
    assert "Goal:" in out
    assert "corrige o bug X" in out
    assert "Projecto:" in out

    t = TaskManager(AgentConfig()).list()[0]
    assert "world" in t.context and "tools" in t.context["world"], \
        "missão M11 Fase 11: tool_availability() tem de ficar persistido com a task"
    assert t.context["world"]["tools"], "registo combinado nunca deveria vir vazio"


def test_cli_main_sem_verbose_nao_mostra_executive_view(monkeypatch, tmp_path, capsys):
    """Não-regressão: a UX normal (sem --verbose) continua enxuta, sem a
    secção do Executive — a Fase 18 não muda o comportamento por omissão."""
    _isolate_env(monkeypatch, tmp_path)
    wd = tmp_path / "proj"
    wd.mkdir()
    monkeypatch.setattr(runtime_mod, "make_plan", lambda llm, req, ctx: ["passo único"])
    monkeypatch.setattr(runtime_mod, "next_action",
                        lambda llm, req, plan, reg, hist, **kw: {"done": True, "result": "ok"})

    rc = cli.main(["--agent", "--single", "--no-rag", "--cwd", str(wd), "corrige o bug X"])
    out = capsys.readouterr().out

    assert rc == 0
    assert "LUNA EXECUTIVE" not in out


def test_cli_main_verbose_shows_missing_capability_provider(monkeypatch, tmp_path, capsys):
    """Missão M11 Fase 14/16: --verbose acrescenta prontidão de capabilities
    via World Model — só aparece quando há um provider do catálogo NÃO
    instalado (nunca para capabilities sem modelo especializado)."""
    import agent.world as world_mod
    _isolate_env(monkeypatch, tmp_path)
    wd = tmp_path / "proj"
    wd.mkdir()
    monkeypatch.setattr(runtime_mod, "make_plan", lambda llm, req, ctx: ["passo único"])
    monkeypatch.setattr(runtime_mod, "next_action",
                        lambda llm, req, plan, reg, hist, **kw: {"done": True, "result": "ok"})
    fake_snapshot = world_mod.WorldSnapshot(installed_models=[], observed_at=1.0, stale_after=999)
    monkeypatch.setattr(world_mod, "snapshot", lambda config, **kw: fake_snapshot)

    class _FakeCatalog:
        """model_name_for() é chamado também por resolve_models() (ANTES de
        existir Task, para o slot general/security do broker) — tem de
        devolver None em vez de rebentar, para não confundir com o cenário
        sob teste (capability_readiness() só olha para .models)."""
        def __init__(self, *a, **kw):
            self.models = [{"id": "algum-modelo:latest", "node": "LAPTOP", "status": "PRIMARY",
                            "capabilities": ["CODING"]}]

        def model_name_for(self, capability, **kw):
            return None

    monkeypatch.setattr("agent.catalog.ModelCatalog", _FakeCatalog)

    rc = cli.main(["--agent", "--single", "--no-rag", "--verbose", "--cwd", str(wd),
                   "corrige o bug X"])
    out = capsys.readouterr().out

    assert rc == 0
    assert "Capacidades sem provider instalado" in out
    assert "CODING" in out


def test_cli_main_execucao_seguinte_funciona_depois_da_falha_de_resolucao(monkeypatch, tmp_path):
    """#9: depois de decide() falhar antes da Task existir, uma chamada
    seguinte (normal) a `main()` continua a funcionar sem qualquer resíduo."""
    _isolate_env(monkeypatch, tmp_path)
    wd = tmp_path / "proj"
    wd.mkdir()
    original_decide = broker_mod.decide
    monkeypatch.setattr(broker_mod, "decide",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("falha pontual")))
    rc1 = cli.main(["--agent", "--no-rag", "--cwd", str(wd), "primeiro pedido"])
    assert rc1 == 1
    assert TaskManager(AgentConfig()).list() == []

    monkeypatch.setattr(broker_mod, "decide", original_decide)   # restaura o broker real
    monkeypatch.setattr(runtime_mod, "make_plan", lambda llm, req, ctx: ["passo único"])
    monkeypatch.setattr(runtime_mod, "next_action",
                        lambda llm, req, plan, reg, hist, **kw: {"done": True, "result": "ok"})
    rc2 = cli.main(["--agent", "--no-rag", "--cwd", str(wd), "segundo pedido"])
    assert rc2 == 0
    tasks = {t.request: t.status for t in TaskManager(AgentConfig()).list()}
    assert tasks["segundo pedido"] == TaskState.COMPLETED
