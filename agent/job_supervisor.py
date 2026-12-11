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
from urllib.parse import urlsplit
from pathlib import Path

from . import runtime_exec
from .config import AgentConfig
from . import cgroup_supervisor as cg
from .jobs import _read_lock, _read_unit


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
    if len(args) not in (1, 2):
        print("uso: python -m agent.job_supervisor <task_id> [unit]", file=sys.stderr)
        return 2
    task_id = args[0]
    unit = args[1] if len(args) == 2 else os.environ.get("LUNA_JOB_UNIT", "")
    config = AgentConfig().ensure()
    lock = config.tasks_dir / f"{task_id}.worker"
    pid = os.getpid()
    # O JobManager escreve o lock depois de o scope ficar activo; o
    # supervisor pode acordar primeiro. Espera curta pela unit certa.
    for _ in range(600):
        if lock.is_file() and _read_unit(lock) == (unit or ""):
            break
        time.sleep(0.05)
    else:
        _log(config, task_id, "job.supervisor_failed", reason="lock ausente")
        return 1
    # O lock é escrito com o PID do cliente systemd-run e a unit do scope.
    # A identidade autoritativa é a unit/cgroup, não o PID interno.
    if unit:
        if not cg.active(unit) or cg.control_group(unit) is None:
            _log(config, task_id, "job.supervisor_failed",
                 reason="scope inactivo ou não verificável", unit=unit)
            return 1
        lock_unit = _read_unit(lock)
        if lock_unit != unit:
            _log(config, task_id, "job.supervisor_failed",
                 reason="lock não aponta para este scope", unit=unit,
                 lock_unit=lock_unit)
            return 1
    else:
        _log(config, task_id, "job.supervisor_failed",
             reason="sem unit/cgroup; supervisor recusado")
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
    # P1-A2: dentro do sandbox o workspace é a cópia em /workspace; o worker
    # precisa do mapeamento para resolver os caminhos da task (ver
    # runtime._worker_workspace_base). A task persistida mantém o original.
    env["LUNA_WORKER_HOST_CWD"] = str(cwd)
    env["PYTHONPATH"] = str(state.parent) + os.pathsep + env.get("PYTHONPATH", "")
    # Egress P1-B: o worker só recebe o endpoint do LLM. Endpoint local exige
    # allow_loopback explícito; endpoint externo exige allow_external. Sem isso,
    # o worker continua network=none.
    egress_hosts: tuple[str, ...] = ()
    egress_ports: tuple[int, ...] = ()
    allow_loopback = False
    try:
        u = urlsplit(config.llm_endpoint)
        host = (u.hostname or "").lower().rstrip(".")
        port = u.port or (443 if (u.scheme or "http").lower() == "https" else 80)
        loop = host in ("localhost", "127.0.0.1", "::1")
        if host and (loop or config.allow_external):
            egress_hosts, egress_ports = (host,), (port,)
            allow_loopback = loop
    except (ValueError, TypeError):
        pass
    network = "proxy" if egress_hosts else "none"
    # O worker é um processo de controlo: precisa do state root para ler
    # configuração/autorização, mas só escreve nos subdiretórios do lifecycle.
    state_rw_names = ("tasks", "logs", "checkpoints", "control", "locks",
                      "governor", "workspace-snapshots", "edit-snapshots",
                      "documents", "missions", "world", "policies", "evolution",
                      "experiments", "research", "watches", "projects")
    for name in state_rw_names:
        (state / name).mkdir(parents=True, exist_ok=True)
    writable_state = tuple(state / name for name in state_rw_names
                           if (state / name).is_dir())
    readonly_state = (state,)
    readonly_roots = (Path(__file__).resolve().parents[1], *readonly_state)
    started = time.monotonic()
    args_payload = {
        "task_id": task_id, "cwd": str(cwd), "network": network,
        "writable_roots": [str(p) for p in writable_state],
        "readonly_roots": [str(p) for p in readonly_roots],
    }
    args_hash = runtime_exec.args_hash(args_payload)
    lease_id = runtime_exec.issue_lease(
        task_id=task_id, tool="jobs", network=network, privileged=True,
        ttl=7 * 24 * 3600, max_uses=1, workspace=str(cwd),
        args_hash=args_hash, writable_roots=tuple(str(p) for p in writable_state),
        readonly_roots=tuple(str(p) for p in readonly_roots),
        egress_hosts=egress_hosts, egress_ports=egress_ports,
        allow_loopback=allow_loopback)
    try:
        _log(config, task_id, "job.worker_launching", network=network,
             cwd=str(cwd), unit=unit)
        res = runtime_exec.execute(runtime_exec.ExecutionRequest(
            argv=(sys.executable, "-m", "agent.cli", "job", "_run", task_id),
            cwd=cwd, env=env, env_is_complete=True,
            network=network, mode="worker",
            writable_roots=writable_state,
            readonly_roots=readonly_roots,
            egress_hosts=egress_hosts, egress_ports=egress_ports,
            allow_loopback=allow_loopback,
            timeout=7 * 24 * 3600,
            task_id=task_id, tool="jobs", purpose="job-worker",
            no_run_mark=True, workspace=str(cwd), args_hash=args_hash,
            params=args_payload, state_roots=(state,),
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
        runtime_exec.revoke_lease(lease_id)
        lock.unlink(missing_ok=True)


if __name__ == "__main__":
    raise SystemExit(main())
