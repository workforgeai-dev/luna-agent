"""P1-C Fase 1: executor central fail-closed.

Estes testes fixam a fronteira nova: media/docling/jobs não podem criar
subprocessos directos no host, e uma recusa de isolamento nunca executa nada.
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest

from agent import tools
from agent.tools import ToolContext
from agent import runtime_exec


def _lease(task="t", tool="run"):
    return runtime_exec.issue_lease(task_id=task, tool=tool, network="none",
                                    privileged=False, ttl=60)


@pytest.fixture()
def no_sandbox(monkeypatch):
    monkeypatch.setattr(tools, "_SANDBOX_PROBE", False)
    monkeypatch.setattr(tools, "_SANDBOX_PROBE_REASON", "teste: sem sandbox")


def test_executor_recusa_sem_sandbox_e_nao_executa(no_sandbox, tmp_path):
    from agent import runtime_exec

    canary = tmp_path / "canary"
    req = runtime_exec.ExecutionRequest(
        argv=("/bin/sh", "-c", f"touch {canary}"),
        cwd=tmp_path,
        purpose="test",
        tool="run",
        lease_id=_lease(tool="run"),
    )
    res = runtime_exec.execute(req)
    assert res.state == "SANDBOX_REFUSED"
    assert not canary.exists()
    assert "isolamento" in res.refusal_reason.lower()


def test_executor_executa_argv_isolado(tmp_path):
    from agent import runtime_exec

    res = runtime_exec.execute(runtime_exec.ExecutionRequest(
        argv=("/bin/sh", "-c", "echo ok; pwd"), cwd=tmp_path, timeout=20,
        tool="run", lease_id=_lease()))
    assert res.state == "OK", res.refusal_reason
    assert "ok" in res.stdout
    assert str(tmp_path.resolve()) in res.stdout


def test_executor_rejeita_rede_nao_tipificada(no_sandbox, tmp_path):
    from agent import runtime_exec

    req = runtime_exec.ExecutionRequest(
        argv=("/bin/true",), cwd=tmp_path, network="host", tool="run")
    res = runtime_exec.execute(req)
    assert res.state == "INVALID"
    assert "network" in res.refusal_reason.lower()


def test_executor_nao_aceita_comando_e_argv_juntos(tmp_path):
    from agent import runtime_exec

    req = runtime_exec.ExecutionRequest(
        argv=("/bin/true",), command="true", cwd=tmp_path, tool="run")
    res = runtime_exec.execute(req)
    assert res.state == "INVALID"


def test_run_externo_com_network_recusa_antes_de_arrancar(tmp_path, monkeypatch):
    # A excepção de rede deixou de ser universal: loopback explícito continua
    # testado; um comando arbitrário para a Internet não pode obter host netns.
    ctx = ToolContext(tmp_path.resolve(), timeout=5, network=True)
    ok, out, err = tools._run({"command": "curl https://example.com"}, ctx)
    assert not ok
    assert "rede" in err.lower()


def test_media_probe_usa_executor_ou_recusa(no_sandbox, tmp_path):
    from agent import mediatools

    p = tmp_path / "a.mp3"
    p.write_bytes(b"nao-e-media")
    ctx = ToolContext(tmp_path.resolve(), timeout=5)
    ok, _info, err = mediatools._probe_json(p, ctx)
    assert not ok
    assert "isolamento" in err.lower() or "sandbox" in err.lower()


def test_scan_subprocess_fora_do_executor():
    # Caminhos aprovados: o executor; o probe de isolamento e o MCP já isolado;
    # o launcher/CLI é plano de controlo, não execução de task; strings de
    # code_behavior_qa não são chamadas.
    permitidos = {"runtime_exec.py", "tools.py", "client.py", "sandbox.py",
                  "launcher.py", "launcher_cli.py", "code_behavior_qa.py",
                  "jobs.py", "job_supervisor.py", "cgroup_supervisor.py"}
    raiz = Path(__file__).resolve().parents[1] / "agent"
    maus = []
    for p in raiz.rglob("*.py"):
        if p.name in permitidos:
            continue
        texto = p.read_text(errors="replace")
        if ("subprocess.run(" in texto or "subprocess.Popen(" in texto
                or "os.system(" in texto or "os.execv" in texto):
            maus.append(str(p.relative_to(raiz)))
    assert not maus, f"subprocess fora do executor central: {maus}"


def test_docling_recusa_sem_sandbox(no_sandbox, tmp_path):
    from agent.documents import DoclingParser, DocParseError

    p = tmp_path / "a.pdf"
    p.write_bytes(b"%PDF-1.4\n")
    with pytest.raises(DocParseError, match="recusado|isolamento"):
        DoclingParser(timeout=5).parse(p)


def test_jobs_spawn_usa_supervisor_host(monkeypatch, tmp_path):
    from agent import jobs

    captured = {}

    class FakeProc:
        pid = 4321

    def fake_start(argv, *, unit, env, cwd, log_path):
        captured["argv"] = argv
        captured["unit"] = unit
        captured["env"] = env
        return FakeProc()

    tasks = tmp_path / "state" / "tasks"
    tasks.mkdir(parents=True)
    cfg = type("Cfg", (), {
        "state_root": tmp_path / "state",
        "logs_dir": tmp_path / "state" / "logs",
        "tasks_dir": tasks,
    })()
    jm = jobs.JobManager.__new__(jobs.JobManager)
    jm.config = cfg
    monkeypatch.setattr(jobs.cg, "available", lambda: (True, "teste"))
    monkeypatch.setattr(jobs.cg, "unit_for", lambda tid: "luna-job-t1.scope")
    monkeypatch.setattr(jobs.cg, "start_supervisor", fake_start)
    monkeypatch.setattr(jobs, "_proc_start_identity", lambda pid: "1")
    monkeypatch.setattr(jobs, "_worker_alive", lambda pid, ident, **kw: False)
    assert jm._spawn_worker_env("t1", {}) is True
    assert captured["argv"][-2:] == ["t1", "luna-job-t1.scope"]
    assert "agent.job_supervisor" in captured["argv"]
    assert captured["env"]["LUNA_JOB_SUPERVISOR"] == "1"
    assert (tasks / "t1.worker").read_text().startswith("4321:1:supervisor:luna-job-t1.scope")
