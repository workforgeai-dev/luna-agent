"""Supervisor host de jobs (P1-C P0, A1/A2).

O worker corre dentro do bwrap com PID namespace próprio. O lock do job tem
de apontar para um processo do HOST, não para o PID interno do namespace.
Este processo é esse supervisor: vive no host, detém o lock, lança o worker
isolado e trata cancelamento/cleanup.

O supervisor é código de controlo do LUNA, não execução de uma task. Não
executa comandos arbitrários da task; só lança `agent.cli job _run <id>` no
executor central, com rede negada.
"""
from __future__ import annotations

import os
import signal
import sys
import time
from pathlib import Path

from . import runtime_exec
from .config import AgentConfig
from .jobs import (_proc_start_identity, _read_lock, _worker_alive)


class SupervisorCancelled(Exception):
    pass


def _log(config: AgentConfig, task_id: str, kind: str, **data) -> None:
    try:
        from .logging import EventLog
        EventLog(config.logs_dir, task_id).emit(kind, **data)
    except Exception:
        pass


def _on_term(signum, frame):
    raise SupervisorCancelled(f"sinal {signum}")


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1:
        print("uso: python -m agent.job_supervisor <task_id>", file=sys.stderr)
        return 2
    task_id = args[0]
    config = AgentConfig().ensure()
    lock = config.tasks_dir / f"{task_id}.worker"
    pid = os.getpid()
    if not lock.is_file():
        _log(config, task_id, "job.supervisor_failed", reason="lock ausente")
        return 1
    # O JobManager escreve o lock imediatamente após o Popen; o supervisor
    # pode acordar primeiro. Espera curta pelo lock que lhe pertence.
    identity = _proc_start_identity(pid) or None
    for _ in range(40):
        lock_pid, lock_identity = _read_lock(lock)
        if lock_pid == pid and lock_identity == identity:
            break
        if lock_pid and lock_pid != pid and _worker_alive(lock_pid, lock_identity):
            _log(config, task_id, "job.supervisor_failed",
                 reason="outro supervisor detém o lock", lock_pid=lock_pid)
            return 1
        time.sleep(0.05)
    else:
        _log(config, task_id, "job.supervisor_failed",
             reason="lock do supervisor não apareceu", pid=pid)
        return 1

    signal.signal(signal.SIGTERM, _on_term)
    signal.signal(signal.SIGINT, _on_term)
    _log(config, task_id, "job.supervisor_started", pid=pid)

    task = None
    try:
        from .taskmanager import TaskManager
        task = TaskManager(config).get(task_id)
    except Exception as e:  # noqa: BLE001
        _log(config, task_id, "job.supervisor_failed", reason=f"task: {e}")
        return 1
    if task is None:
        _log(config, task_id, "job.supervisor_failed", reason="task inexistente")
        lock.unlink(missing_ok=True)
        return 1
    cwd = Path(task.working_directory).resolve()
    state = Path(config.state_root).resolve()
    if not cwd.is_dir():
        cwd = state
    env = {**os.environ,
           "LUNA_JOB_SUPERVISOR": "1",
           "AI_STATE": str(state),
           "AI_GOV_PRIORITY": "background"}
    env["PYTHONPATH"] = str(state.parent) + os.pathsep + env.get("PYTHONPATH", "")
    env.pop("AI_JOB_APPROVE", None)
    started = time.monotonic()
    lease_id = runtime_exec.issue_lease(
        task_id=task_id, tool="jobs", network="none", privileged=True,
        ttl=7 * 24 * 3600)
    try:
        res = runtime_exec.execute(runtime_exec.ExecutionRequest(
            argv=(sys.executable, "-m", "agent.cli", "job", "_run", task_id),
            cwd=cwd, env=env, env_is_complete=True,
            network="none", mode="worker",
            writable_roots=(state,), timeout=7 * 24 * 3600,
            task_id=task_id, tool="jobs", purpose="job-worker",
            lease_id=lease_id))
        if res.state in ("SANDBOX_REFUSED", "INVALID", "SPAWN_ERROR",
                         "TIMEOUT", "EXIT_NONZERO"):
            _log(config, task_id, "job.supervisor_failed",
                 state=res.state, reason=res.refusal_reason or (res.stderr or "")[:300],
                 exit_code=res.exit_code)
        else:
            _log(config, task_id, "job.supervisor_finished", state=res.state,
                 exit_code=res.exit_code,
                 seconds=round(time.monotonic() - started, 2))
        return 0 if res.state == "OK" and res.exit_code in (0, None) else 1
    except SupervisorCancelled as e:
        _log(config, task_id, "job.supervisor_cancelled", reason=str(e))
        return 143
    except BaseException as e:  # noqa: BLE001
        _log(config, task_id, "job.supervisor_failed",
             reason=f"{type(e).__name__}: {e}"[:300])
        return 1
    finally:
        lock.unlink(missing_ok=True)


if __name__ == "__main__":
    raise SystemExit(main())
