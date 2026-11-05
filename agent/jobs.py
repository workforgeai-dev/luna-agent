"""Fila local de BACKGROUND JOBS (missão §23/§24): media/batch de longa duração
sem bloquear o chat. Fila LOCAL SIMPLES — não é uma plataforma distribuída.

  ai job submit "gera um vídeo de ..."   -> job_id imediato, chat livre
  ai job list                            -> fila
  ai job show <id> / ai job logs <id>    -> status/progress/artefactos
  ai job cancel <id>                     -> cancelamento cooperativo

Design:
  - Um Job é um Task do TaskManager existente (UNA task system, §10) com
    context['job']=1 e execução DEFERIDA. O worker é o MESMO AgentRuntime
    (policy/validação/checkpoints intactos) invocado por um processo desanexado
    (`ai job _run <task_id>` via executor central/bwrap) — nenhuma lógica de
    execução duplicada e nenhum Popen directo no host.
  - Estado = o próprio ficheiro JSON da task (zero segunda fonte de verdade);
    progress = nº de passos DONE/max_steps; logs = event log existente.
  - O worker corre sob um supervisor HOST (agent/job_supervisor.py) que
    detém o lock `PID:starttime:supervisor`; o PID é do host, não do PID
    namespace do bwrap. Cancel usa sinal cooperativo e, para locks
    supervisionados, termina o supervisor/worker e confirma a ausência.
    Se o worker já morreu (crash/kill -9/timeout), cancel resolve para
    FAILED(worker_lost) — missão M7, ver _resolve_if_worker_lost.
  - Confirmações de policy: em job desanexado não há TTY -> ConfirmationDeferred
    -> task fica WAITING_CONFIRMATION e sobrevive (mecanismo existente);
    `ai job approve <id>` retoma com --yes (aprovada explicitamente pelo dono).
  - Sem secrets por defeito: herda a redacção/segredos do runtime; o worker
    corre como o MESMO utilizador, sem env adicional além do AI_STATE.
  - Worker identity (missão M7 §3): o lock `<task_id>.worker` guarda
    `PID:starttime` (não só PID, que o SO recicla). list/show/cancel/resume/
    approve resolvem automaticamente um lock cujo dono já não está vivo —
    nunca fica RUNNING para sempre nem finge sucesso. Sem heartbeat activo:
    o próprio `store.save()` (já chamado a cada passo) É o heartbeat — `job
    show` usa a mtime da task para avisar de falta de progresso (sem agir
    sozinho: só reporta).
stdlib-only.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Optional

from . import cgroup_supervisor as cg
from .checkpoint import CheckpointRejected
from .config import AgentConfig
from .contracts import StepStatus, Task, TaskState
from .logging import EventLog
from .taskmanager import TaskBusy, TaskManager

JOB_STATUSES = ("QUEUED", "PLANNING", "RUNNING", "WAITING_CONFIRMATION",
                "PAUSED", "VALIDATING", "COMPLETED", "FAILED", "CANCELLED")

# tempo sem `store.save()` (mtime da task) a partir do qual um RUNNING com
# worker CONFIRMADO vivo é sinalizado como "sem progresso" em `job show` —
# nunca falha a task sozinho (heurística informativa, não gatilho de acção).
# Generoso de propósito: RAG+LLM DEEP observados a demorar 7-30s por passo em
# smoke tests reais; um passo pesado isolado pode legitimamente levar minutos.
STALE_PROGRESS_WARN_S = 600


def _proc_start_identity(pid: int) -> Optional[str]:
    """Identidade do processo ALÉM do PID (que o SO recicla): starttime do
    kernel — campo 22 de /proc/<pid>/stat, ticks desde o boot; estável enquanto
    o processo existir, nunca repetido por outro processo com o mesmo PID.
    Linux-only (plataforma alvo, missão M7 §3); sem /proc ou campo ilegível,
    devolve None e quem chama cai no comportamento anterior (só PID)."""
    try:
        raw = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return None
    try:
        # comm (campo 2) pode conter espaços/parênteses — corta no último ')'.
        # A partir daí os campos são 3..N; starttime é o campo 22 => índice 19.
        return raw.rsplit(")", 1)[1].split()[19]
    except (IndexError, ValueError):
        return None


def _lock_is_supervised(lock: Path) -> bool:
    try:
        return ":supervisor" in lock.read_text()
    except OSError:
        return False


def _read_unit(lock: Path) -> str:
    return _parse_lock(lock)[2]


def _read_lock(lock: Path) -> tuple[int, Optional[str]]:
    pid, identity, _ = _parse_lock(lock)
    return pid, identity


def _worker_alive(pid: int, identity: Optional[str], *, unit: str = "") -> bool:
    """Fail-safe SEMPRE para o lado de 'vivo': qualquer incerteza (sem
    permissão para sondar, sem /proc, identidade não confirmável) nunca conclui
    morto — um falso-morto duplicaria a execução do job (missão M7 §17); um
    falso-vivo só atrasa a recuperação (degradação segura)."""
    if unit:
        if cg.active(unit):
            return True
        return False
    if pid <= 0:
        return False
    # P1-C P0: um lock de um worker de Phase 1 podia conter o PID 2 do PID
    # namespace (kthreadd no host, uid 0). Nunca é um worker nosso.
    try:
        if Path(f"/proc/{pid}").stat().st_uid != os.getuid():
            return False
    except OSError:
        pass
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False                          # processo definitivamente ausente
    except PermissionError:
        return True                           # existe mas não é nosso: trata como vivo
    if identity is None:
        return True                           # lock sem identidade (antigo/sem /proc): só PID, como antes
    # Um zombie já não executa; sem isto, um supervisor morto mas ainda não
    # reaped mantinha o lock e o cancelamento ficava 5 s à espera.
    try:
        estado = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
        if estado == "Z":
            return False
    except (OSError, IndexError):
        pass
    now = _proc_start_identity(pid)
    if now is None:
        return True                           # não conseguimos confirmar: não arriscar reclamar
    return now == identity                    # PID igual mas processo DIFERENTE (reciclado) -> False


def _rollback_inflight(step) -> bool:
    rb = (step.transaction or {}).get("rollback")
    from .simulation import ROLLBACK_RUNNING
    return isinstance(rb, dict) and rb.get("status") == ROLLBACK_RUNNING


class JobSpawnError(RuntimeError):
    """O supervisor/worker não chegou a arrancar."""


def _parse_lock(lock: Path) -> tuple[int, Optional[str], str]:
    """(pid, starttime, unit). Formato novo: pid:starttime:supervisor:<unit>."""
    try:
        raw = lock.read_text().strip()
    except OSError:
        return 0, None, ""
    parts = raw.split(":")
    try:
        pid = int(parts[0] or "0")
    except (ValueError, IndexError):
        return 0, None, ""
    identity = parts[1] if len(parts) > 1 and parts[1] else None
    unit = parts[3] if len(parts) > 3 and parts[2] == "supervisor" else ""
    return pid, identity, unit


def _write_worker_lock(lock: Path, pid: int, *, supervised: bool = False,
                       unit: str = "") -> bool:
    """Grava PID HOST + starttime; nunca o PID de um PID namespace."""
    identity = _proc_start_identity(pid) or ""
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        old_pid, old_identity, old_unit = _parse_lock(lock)
        if _worker_alive(old_pid, old_identity, unit=old_unit):
            return False
        try:
            lock.unlink()
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except (OSError, FileExistsError):
            return False
    except OSError:
        return False
    try:
        suffix = ":supervisor" + (f":{unit}" if unit else "") if supervised else ""
        os.write(fd, f"{pid}:{identity}{suffix}".encode())
    finally:
        os.close(fd)
    return True


def _acquire_worker_lock(lock: Path) -> bool:
    """Um worker por job. Guarda `PID:starttime`: se o dono do lock já morreu
    (crash, kill -9, reboot) OU o PID foi reciclado por outro processo, o lock
    é reclamado — nunca deixa um job preso para sempre nem duplica execução."""
    my_identity = _proc_start_identity(os.getpid()) or ""
    payload = f"{os.getpid()}:{my_identity}".encode()
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        pid, identity = _read_lock(lock)
        unit = _read_unit(lock)
        if _worker_alive(pid, identity, unit=unit):
            return False                      # worker vivo: não duplicar
        try:
            lock.unlink()
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except (OSError, FileExistsError):
            return False
    except OSError:
        return True                           # sem lock possível: não bloquear o job
    os.write(fd, payload)
    os.close(fd)
    return True


def _setsid_available() -> bool:
    return bool(__import__("shutil").which("setsid"))


class JobManager:
    """Fachada de jobs sobre o TaskManager (uma só infraestrutura, §10)."""

    def __init__(self, config: AgentConfig):
        self.config = config
        self.tm = TaskManager(config)

    # -- submissão ----------------------------------------------------------
    def submit(self, request: str, *, working_directory: str,
               project: Optional[str] = None, surface: str = "ai",
               autonomy: str = "standard", forced_cap: str = "",
               team_mode: bool = False, team_force: bool = False) -> Task:
        """Cria a task com execução DEFERIDA e lança o worker desanexado.
        Devolve imediatamente (job_id = task.id) — o chat continua livre.
        `forced_cap` é a MESMA chave de contexto que o caminho síncrono da CLI
        já escreve (agent/cli.py) e que AgentRuntime.run() já lê (runtime.py) —
        sem isto, um job de uma surface com capability forçada (hack->SECURITY,
        osint->OSINT) perderia essa força ao ir para background.
        `team_mode` (missão M8): mesma chave `context['team_mode']` que activa
        o TeamCoordinator no caminho síncrono — um job de equipa é só um Job
        normal cuja task tem team_mode=1, sem segunda infraestrutura.
        `team_force` (missão M9 Fase 10): AUTO por omissão (`team_mode=True,
        team_force=False`) deixa decide_team() decidir o tamanho; `team_force`
        pede equipa completa mesmo em pedidos triviais."""
        from .contracts import Autonomy
        task = self.tm.create(request, working_directory=working_directory,
                              project=project, autonomy=Autonomy(autonomy),
                              mode="agent",
                              context={"surface": surface, "job": 1,
                                      "forced_cap": forced_cap,
                                      "team_mode": 1 if team_mode else 0,
                                      "team_force": 1 if team_force else 0})
        if self._spawn_worker(task.id) is False:
            task = self.tm.get(task.id) or task
            task.record_error("infrastructure", "job worker não iniciou")
            task.status = TaskState.FAILED
            task.finished_at = task.updated_at = time.time()
            self.tm.store.save(task)
            EventLog(self.config.logs_dir, task.id).emit(
                "job.spawn_failed", reason="job worker não iniciou")
            return task
        EventLog(self.config.logs_dir, task.id).emit(
            "job.submitted", job_id=task.id, surface=surface, forced_cap=forced_cap,
            team_mode=1 if team_mode else 0, team_force=1 if team_force else 0)
        return task

    def _spawn_worker(self, task_id: str, env_extra: Optional[dict] = None) -> bool:
        """Lança o supervisor host; devolve False se não arrancou."""
        try:
            return self._spawn_worker_env(task_id, env_extra or {})
        except JobSpawnError as e:
            EventLog(self.config.logs_dir, task_id).emit(
                "job.spawn_failed", reason=str(e)[:300])
            return False

    # -- lifecycle / recuperação (missão M7) --------------------------------
    def _resolve_if_worker_lost(self, task: Task) -> Task:
        """Invariante: um `.worker` lock só deve existir enquanto o processo que
        o criou está vivo. Se a task não é terminal mas o lock aponta para um
        dono morto (ou reciclado — PID+starttime não bate certo), a execução
        foi interrompida sem passar pelo `finally` do worker (kill -9, OOM,
        timeout externo): marca FAILED com causa distinguível (`worker_lost`,
        nunca CANCELLED — não foi um cancel que a operação observou) e liberta
        o lock. Chamada em list/show/cancel/resume/approve: nenhum caminho de
        leitura ou controlo depende de um processo externo para recuperar."""
        if task.status.terminal:
            return task
        lock = self.config.tasks_dir / f"{task.id}.worker"
        if not lock.is_file():
            return task
        pid, identity = _read_lock(lock)
        unit = _read_unit(lock)
        alive = (_worker_alive(pid, identity, unit=unit) if unit
                 else _worker_alive(pid, identity))
        if alive:
            return task
        # C3: a morte do worker só é inferida sob o .run.lock e sobre uma releitura.
        # Lock ocupado = há um executor vivo (ex.: `ai --resume` manual): o estado
        # é dele, metadata stale do worker não o sobrepõe.
        try:
            with self.tm._exclusive(task.id):
                return self._mark_worker_lost(task, lock, pid)
        except TaskBusy:
            return task

    def _mark_worker_lost(self, task: Task, lock: Path, pid: int) -> Task:
        cur = self.tm.get(task.id)
        if cur is None or cur.status.terminal or _read_lock(lock)[0] != pid:
            return cur or task
        task = cur
        # C3: PAUSED/WAITING_CONFIRMATION sem passo nem compensação em voo foram
        # gravados num ponto controlado do loop: o estado é verdadeiro e
        # retomável; o `.worker` stale é só metadata e solta-se sem mutar a task.
        if (task.status in (TaskState.PAUSED, TaskState.WAITING_CONFIRMATION)
                and not any(s.status == StepStatus.RUNNING or _rollback_inflight(s)
                            for s in task.steps)):
            lock.unlink(missing_ok=True)
            EventLog(self.config.logs_dir, task.id).emit(
                "job.worker_lock_stale", pid=pid, status=task.status.value)
            return task
        task.record_error("infrastructure",
                          f"worker_lost: processo {pid or '?'} do worker já não "
                          "existe (crash/kill -9/timeout); task marcada FAILED e "
                          "lock libertado. Efeitos parciais desconhecidos — não "
                          "retomar automaticamente; reveja e resubmeta se for seguro.")
        # W5: FAILED fica por compatibilidade do TaskState público (terminal,
        # não retomável automaticamente), mas o DESFECHO é desconhecido: a
        # morte do worker não é evidência de que o objectivo falhou. O
        # marcador estruturado é o que conclusão e aprendizagem lêem.
        agora = time.time()
        if isinstance(task.context, dict):
            task.context["execution_outcome"] = {
                "state": "UNKNOWN", "cause": "worker_lost", "pid": pid, "at": agora}
            ex = task.context.get("executive")
            if isinstance(ex, dict):
                ex["completion_state"] = "UNCERTAIN"
                ex["verification_reason"] = "worker perdido: desfecho da execução desconhecido"
        # Um passo em voo não se reclassifica aqui (sem registo de tools nem
        # workspace para as verificações de M18): fecha terminal com efeito
        # UNKNOWN, nunca NOT_APPLIED, e nunca volta a correr.
        for step in task.steps:
            if step.status == StepStatus.RUNNING:
                step.status = StepStatus.FAILED
                step.ok = False
                step.finished_at = step.finished_at or agora
                step.recovery = {"effect": "UNKNOWN", "verified_by": "none",
                                 "inflight": True, "detail": "worker perdido a meio do passo"}
                step.error = ("[RECOVERY:UNKNOWN] worker perdido antes de registar "
                              "resultado")[:2000]
        # M37.2 (resíduo W5): uma compensação em voo fecha já, pelo MESMO
        # `reconcile_rollback` do resume, observando o alvo no workspace da
        # task. CONFIRMED só com o estado esperado observado; senão UNKNOWN.
        # Nunca repete a compensação. Corre depois de fechar a task e soltar o
        # `.worker`: uma falha aqui deixa o rollback RUNNING (o resume trata),
        # nunca a task presa.
        task.status = TaskState.FAILED
        task.finished_at = task.updated_at = agora
        self.tm.store.save(task)
        lock.unlink(missing_ok=True)
        log = EventLog(self.config.logs_dir, task.id)
        log.emit("job.worker_lost", pid=pid)
        from . import simulation as sim
        from .tools import ToolContext
        tctx = ToolContext(Path(task.working_directory).resolve(), self.config.tool_timeout,
                           state_roots=(self.config.state_root,))
        for step in task.steps:
            rb = sim.reconcile_rollback(step, tctx)
            if rb is None:
                continue
            self.tm.store.save(task)
            log.emit("recovery.inflight_rollback", n=step.n, tool=step.tool, state=rb["status"],
                     verified_by=rb["verified_by"], detail=rb["detail"][:200], cause="worker_lost")
        return task

    # -- observação ----------------------------------------------------------
    def list(self, *, status: Optional[str] = None) -> list[Task]:
        out = []
        for t in self.tm.list():
            if isinstance(t.context, dict) and t.context.get("job"):
                t = self._resolve_if_worker_lost(t)
                if status and t.status.value != status:
                    continue
                out.append(t)
        return sorted(out, key=lambda t: t.created_at, reverse=True)

    def show(self, job_id: str) -> Optional[dict]:
        t = self.tm.get(job_id)
        if not t or not (isinstance(t.context, dict) and t.context.get("job")):
            return None
        t = self._resolve_if_worker_lost(t)
        done = len([s for s in t.steps if s.status.value == "DONE"])
        worker_lost = t.worker_lost()
        stale_s = None
        if t.status.value in ("RUNNING", "PLANNING") and not worker_lost:
            task_path = self.config.tasks_dir / f"{t.id}.json"
            if task_path.is_file():
                age = time.time() - task_path.stat().st_mtime
                if age > STALE_PROGRESS_WARN_S:
                    stale_s = int(age)
        return {"job_id": t.id, "status": t.status.value,
                "progress": f"{done}/{max(1, self.config.max_steps)} passos",
                "steps_done": done, "title": t.title,
                "steps": [{"n": s.n, "description": s.description, "status": s.status.value}
                         for s in t.steps],
                "artifacts": list(t.artifacts), "artifact_ids": list(t.artifact_ids),
                "result": t.result, "errors": t.errors[:3],
                "validation": (t.validation or {}).get("verdict", ""),
                "validation_checks": (t.validation or {}).get("checks", []),
                "pending": t.pending_confirmation,
                "worker_lost": worker_lost, "stale_seconds": stale_s}

    def logs(self, job_id: str, *, tail: int = 40) -> list[dict]:
        return self.tm.events(job_id)[-tail:]

    # -- controlo ------------------------------------------------------------
    def _terminate_worker(self, task_id: str, wait: float = 5.0) -> bool:
        """Termina o supervisor/worker pelo PID HOST e confirma a ausência.

        Só locks marcados `:supervisor` são terminados à força. Um worker
        antigo/cooperativo mantém o contrato M7 (cancel() só grava o sinal).
        """
        lock = self.config.tasks_dir / f"{task_id}.worker"
        if not _lock_is_supervised(lock):
            return True
        unit = _read_unit(lock)
        if unit:
            ok, _ = cg.kill(unit)
            if ok:
                lock.unlink(missing_ok=True)
            return ok
        pid, identity = _read_lock(lock) if lock.is_file() else (0, None)
        if pid <= 0 or not _worker_alive(pid, identity):
            return True
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            return True
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            if not _worker_alive(pid, identity):
                lock.unlink(missing_ok=True)
                return True
            time.sleep(0.1)
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            return True
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            if not _worker_alive(pid, identity):
                lock.unlink(missing_ok=True)
                return True
            time.sleep(0.1)
        return False

    def cancel(self, job_id: str) -> Optional[Task]:
        t = self.tm.get(job_id)
        if t is None:
            return None
        t = self._resolve_if_worker_lost(t)
        if t.status.terminal:
            return t                          # worker_lost já resolveu; não é um CANCELLED
        lock = self.config.tasks_dir / f"{job_id}.worker"
        if not _lock_is_supervised(lock):
            return self.tm.cancel(job_id)
        self.tm.cancel(job_id)
        ok = self._terminate_worker(job_id)
        t = self.tm.get(job_id)
        if t is not None and not t.status.terminal and ok:
            t.status = TaskState.CANCELLED
            t.finished_at = t.updated_at = time.time()
            self.tm.store.save(t)
            EventLog(self.config.logs_dir, job_id).emit(
                "job.cancelled", termination="confirmed")
        elif t is not None:
            EventLog(self.config.logs_dir, job_id).emit(
                "job.cancel_unconfirmed", reason="processo ainda vivo")
        return self.tm.get(job_id)

    def pause(self, job_id: str) -> Optional[Task]:
        return self.tm.pause(job_id)

    def resume(self, job_id: str) -> Optional[Task]:
        """Retoma um job PAUSED (§21). Relança o worker desanexado; é o worker que
        passa pelo TaskManager.resume() existente (limpa o sinal de pausa e revalida
        a confirmação pendente). Sem lógica de retoma nova."""
        t = self.tm.get(job_id)
        if t is None:
            return None
        t = self._resolve_if_worker_lost(t)
        if t.status != TaskState.PAUSED:
            return t
        self._spawn_worker(job_id)
        EventLog(self.config.logs_dir, job_id).emit("job.resumed", job_id=job_id)
        return t

    def approve(self, job_id: str) -> Optional[Task]:
        """Aprova a confirmação pendente (o dono decidui: equivale a responder
        's' ao prompt) e relança o worker com AI_JOB_APPROVE=1 — o confirm() do
        worker aprova então UMA vez, com o fingerprint revalidado pelo resume
        existente do TaskManager (staleness guard intacto)."""
        t = self.tm.get(job_id)
        if t is None:
            return None
        t = self._resolve_if_worker_lost(t)
        if t.status != TaskState.WAITING_CONFIRMATION:
            return t
        env_extra = {"AI_JOB_APPROVE": "1"}
        self._spawn_worker(job_id, env_extra)
        return t

    def _spawn_worker_env(self, task_id: str, env_extra: dict) -> bool:
        from . import tools
        if not tools._sandbox_disponivel():
            return False
        env = dict(os.environ)
        env.pop("AI_JOB_APPROVE", None)        # só vai quando explicitamente pedido
        env["AI_STATE"] = str(self.config.state_root)
        if getattr(self.config, "llm_endpoint", None):
            env["AI_LLM_ENDPOINT"] = str(self.config.llm_endpoint)
        env["AI_RAG"] = "1" if getattr(self.config, "rag_enabled", True) else "0"
        env["AI_MEMORY"] = "1" if getattr(self.config, "memory_enabled", True) else "0"
        _repo = str(Path(__file__).resolve().parents[1])
        env["PYTHONPATH"] = (str(self.config.state_root.parent) + os.pathsep
                              + _repo + os.pathsep + env.get("PYTHONPATH", ""))
        env.update(env_extra)
        env["AI_GOV_PRIORITY"] = "background"
        # O supervisor é host, mas não precisa de credenciais do agente; o
        # mesmo filtro de ambiente das sectools remove segredos por nome.
        env = tools._sandbox_env(env, minimal=False)
        # O supervisor é um processo de controlo no HOST. É ele que detém o
        # lock/identidade; o worker bwrap corre depois, sem rede e com o
        # supervisor como pai (`--die-with-parent`).
        state = Path(self.config.state_root).resolve()
        lock = self.config.tasks_dir / f"{task_id}.worker"
        if lock.is_file():
            old_pid, old_identity = _read_lock(lock)
            if _worker_alive(old_pid, old_identity):
                raise JobSpawnError("já existe supervisor/worker vivo para este job")
        env["LUNA_JOB_SUPERVISOR"] = "1"
        env["LUNA_JOB_LOCK"] = str(lock)
        cg_ok, cg_why = cg.available()
        if not cg_ok:
            return False
        unit = cg.unit_for(task_id)
        env["LUNA_JOB_UNIT"] = unit
        log_path = self.config.logs_dir / f"{task_id}.supervisor.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            p = cg.start_supervisor(
                [sys.executable, "-m", "agent.job_supervisor", task_id, unit],
                unit=unit, env=env, cwd=Path(__file__).resolve().parents[1],
                log_path=log_path)
        except cg.CgroupError:
            return False
        if not _write_worker_lock(lock, p.pid, supervised=True, unit=unit):
            cg.kill(unit)
            return False

        supervisor_pid = p.pid
        supervisor_identity = _proc_start_identity(supervisor_pid) or ""

        def _reaper():
            # Se o supervisor morrer antes de entrar no seu finally (import
            # partido, OOM, sinal), o lock não pode ficar a fingir worker vivo.
            try:
                p.wait()
            except Exception:
                return
            try:
                # A unit é lida DEPOIS do wait, mas só pode ser limpa se o lock
                # ainda pertence ao supervisor que acabou. Um resume pode ter
                # reescrito o lock com um scope novo; matar esse scope seria
                # uma corrida TOCTOU mesmo dentro do mesmo job.
                lock_pid, lock_identity, lock_unit = (
                    _parse_lock(lock) if lock.is_file() else (0, None, ""))
                owns_lock = (lock_pid == supervisor_pid
                             and (not supervisor_identity
                                  or lock_identity == supervisor_identity))
                unit = lock_unit if owns_lock else ""
                if unit and cg.active(unit):
                    ok_cleanup, evidence = cg.kill(unit, timeout=5.0)
                    EventLog(self.config.logs_dir, task_id).emit(
                        "job.scope_cleanup", unit=unit, ok=ok_cleanup,
                        **{k: v for k, v in evidence.items() if k != "unit"})
                if owns_lock:
                    lock.unlink(missing_ok=True)
                    # Se o worker chegou a arrancar, o estado é do worker/
                    # worker_lost; o reaper não pode sobrepor-lhe FAILED.
                    logp = self.config.logs_dir / f"{task_id}.jsonl"
                    try:
                        started = "job.worker_started" in logp.read_text()
                    except OSError:
                        started = False
                    task = self.tm.get(task_id)
                    if not started and task is not None and not task.status.terminal:
                        task.record_error("infrastructure",
                                          "supervisor terminou sem worker activo")
                        task.status = TaskState.FAILED
                        task.finished_at = task.updated_at = time.time()
                        self.tm.store.save(task)
                        EventLog(self.config.logs_dir, task_id).emit(
                            "job.supervisor_exited", pid=p.pid)
            except Exception:
                pass

        threading.Thread(target=_reaper, daemon=True).start()
        return True

    # -- worker ---------------------------------------------------------------
    def run_worker(self, task_id: str) -> int:
        """Corre a task com o runtime EXISTENTE. Chamado por `ai job _run <id>`
        (processo desanexado). Sem TTY: confirmações ficam suspensas (mecanismo
        existente) e o worker termina; o dono aprova/retoma depois."""
        from .logging import EventLog
        task = self.tm.get(task_id)
        if task is None:
            return 1
        log = EventLog(self.config.logs_dir, task_id)
        if task.status.terminal:
            return 0

        supervised = os.environ.get("LUNA_JOB_SUPERVISOR") == "1"
        lock = self.config.tasks_dir / f"{task_id}.worker"
        if not supervised and not _acquire_worker_lock(lock):
            log.emit("job.worker_skipped", reason="já existe worker vivo para este job")
            return 0

        # Aprovação pontual: vale UMA vez e SÓ para a acção exacta que ficou
        # pendente. Sem isto, um `ai job approve` dava carta-branca a todos os
        # passos seguintes do job (incluindo os que o modelo inventasse depois).
        pend = dict(task.pending_confirmation or {})
        approve_left = 1 if os.environ.get("AI_JOB_APPROVE") == "1" else 0
        # a flag não pode sobreviver neste ambiente: tudo o que o job executar
        # herdaria o ambiente do worker e nasceria a auto-aprovar.
        os.environ.pop("AI_JOB_APPROVE", None)
        if approve_left and pend:
            from .runtime import AgentRuntime
            fp_now = AgentRuntime._confirm_fingerprint(
                Path(task.working_directory).resolve(),
                pend.get("tool", ""), pend.get("args", {}))
            if fp_now != pend.get("fingerprint"):
                approve_left = 0             # contexto mudou: exige confirmação fresca
                log.emit("job.approval_stale", tool=pend.get("tool"))

        def confirm(step, decision):
            # worker desanexado sem aprovação explícita -> difere (a task sobrevive
            # em WAITING_CONFIRMATION). Com `ai job approve <id>` aprova UMA vez, e
            # só se a acção for exactamente a que o dono viu.
            nonlocal approve_left
            if (approve_left <= 0 or step.tool != pend.get("tool")
                    or step.args != pend.get("args") or not pend.get("args_sha")
                    or getattr(step, "args_sha", None) != pend.get("args_sha")):
                from .runtime import ConfirmationDeferred
                raise ConfirmationDeferred()
            approve_left -= 1
            EventLog(self.config.logs_dir, task_id).emit(
                "job.confirmation_approved", tool=step.tool, risk=decision.risk.value)
            return True

        # PAUSED e WAITING_CONFIRMATION entram ambos pelo resume() do TaskManager:
        # é lá que o sinal de pausa é limpo e o fingerprint da confirmação revalidado.
        retomado = task.status in (TaskState.PAUSED, TaskState.WAITING_CONFIRMATION)
        log.emit("job.worker_started", pid=os.getpid(), resumed=retomado,
                 supervisor=supervised)
        try:
            if retomado:
                task = self.tm.resume(task_id, confirm=confirm,
                                      progress=lambda *a, **k: None) or task
            else:
                task = self.tm.run(task, confirm=confirm, progress=lambda *a, **k: None)
        except CheckpointRejected as e:     # L6: sem prova do estado não se escreve nada
            log.emit("job.worker_failed", error=str(e)[:300], checkpoint=e.verdict)
            return 1
        except TaskBusy as e:               # L6: outro processo corre-a; o estado é dele, não se toca
            log.emit("job.worker_failed", error=str(e)[:300], busy=True)
            return 1
        except Exception as e:  # noqa: BLE001 - worker nunca morre sem estado
            # `task` é a leitura ANTERIOR ao resume: gravá-la apagaria os passos e
            # efeitos já registados. Relê-se o último checkpoint sob o .run.lock;
            # se outro executor a tem, ou o checkpoint não prova, não se toca.
            try:
                with self.tm._exclusive(task_id):
                    cur = self.tm.get(task_id)
                    if cur is not None:
                        cur.record_error("infrastructure", f"worker: {e}")
                        cur.status = TaskState.FAILED
                        self.tm.store.save(cur)
            except TaskBusy:
                pass
            log.emit("job.worker_failed", error=str(e)[:300])
            return 1
        finally:
            if not supervised:
                lock.unlink(missing_ok=True)
        log.emit("job.worker_finished", status=task.status.value)
        return 0 if task.status in (TaskState.COMPLETED, TaskState.WAITING_CONFIRMATION,
                                    TaskState.PAUSED) else 1


_STEP_MARK = {"DONE": "✓", "FAILED": "✗", "RUNNING": "…", "SKIPPED": "(skip)",
              "BLOCKED": "⛔", "PENDING": "pending"}


def _render(job: dict) -> str:
    mark = {"COMPLETED": "✓", "FAILED": "✗", "CANCELLED": "⨯"}.get(job["status"], "…")
    status_line = job["status"]
    if job.get("worker_lost"):
        status_line += "  (WORKER LOST — processo do worker morreu sem terminar a task)"
    lines = [f"{mark} {status_line}  {job['job_id']}  {job.get('title','')}",
             f"  progresso: {job.get('progress','')}"]
    if job.get("stale_seconds"):
        lines.append(f"  ⚠ sem progresso há {job['stale_seconds']//60}min "
                     "(worker confirmado vivo — pode ser um passo legitimamente longo)")
    steps = job.get("steps") or []
    if steps:
        total = len(steps)
        for s in steps:
            m = _STEP_MARK.get(s["status"], s["status"])
            lines.append(f"  [{s['n']}/{total}] {s['description'][:60]:<60} {m}")
    if job.get("artifacts"):
        lines.append(f"  artefactos: {', '.join(job['artifacts'][:5])}")
    if job.get("result"):
        lines.append(f"  resultado: {job['result'][:160]}")
    if job.get("pending"):
        pc = job["pending"]
        lines.append(f"  À ESPERA DE APROVAÇÃO: {pc.get('tool')} {pc.get('args')} "
                     f"[{pc.get('risk')}] — aprovar: ai job approve {job['job_id']}")
    if job.get("validation"):
        from .validation import proof_note
        nota = proof_note(job["validation"], job.get("validation_checks") or [])
        lines.append(f"  validação: {job['validation']}{nota}")
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    """CLI `ai job ...` — fina; toda a lógica vive aqui e no TaskManager."""
    if not argv or argv[0] in ("-h", "--help", "help"):
        print("uso: ai job submit [--cap DOMAIN] [--team|--single] \"<pedido>\" | list | show <id> | logs <id> "
              "| cancel <id> | pause <id> | resume <id> | approve <id> | _run <id>")
        return 2
    config = AgentConfig().ensure()
    jm = JobManager(config)
    cmd, rest = argv[0], argv[1:]
    if cmd == "submit":
        cap = ""
        team_force = False
        single = False
        while rest[:1] == ["--cap"] or rest[:1] == ["--team"] or rest[:1] == ["--single"]:
            if rest[0] == "--cap":
                if len(rest) < 2:
                    print("uso: ai job submit --cap DOMAIN \"<pedido>\"", file=sys.stderr)
                    return 2
                cap, rest = rest[1], rest[2:]
                from .routing import CAPABILITIES, CAPABILITY_ALIASES
                valid = {c.lower() for c in CAPABILITIES} | {a.lower() for a in CAPABILITY_ALIASES}
                if cap.lower() not in valid:
                    print(f"--cap desconhecido: {cap!r} (válidos: {', '.join(sorted(valid))})",
                          file=sys.stderr)
                    return 2
            elif rest[0] == "--team":
                team_force, rest = True, rest[1:]
            else:
                single, rest = True, rest[1:]
        if team_force and single:
            print("--team e --single são mutuamente exclusivos", file=sys.stderr)
            return 2
        req = " ".join(rest).strip()
        if not req:
            print("uso: ai job submit \"<pedido>\"", file=sys.stderr)
            return 2
        surface = os.environ.get("AI_SURFACE", "ai").strip().lower() or "ai"
        # missão M9 Fase 9/10: AUTO por omissão (team_mode=True, decide_team()
        # decide o tamanho); --single desliga o Team Kernel; --team força
        # equipa completa mesmo em pedidos triviais.
        t = jm.submit(req, working_directory=os.getcwd(), surface=surface,
                     forced_cap=cap.upper(), team_mode=not single, team_force=team_force)
        print(f"JOB {t.id} submetido (background) — o chat continua utilizável.")
        print(f"  estado: ai job show {t.id}")
        return 0
    if cmd == "list":
        jobs = jm.list()
        if not jobs:
            print("(sem jobs)")
            return 0
        for t in jobs:
            done = len([s for s in t.steps if s.status.value == "DONE"])
            print(f"{t.id}  {t.status.value:22} {done:2} passos  {t.title[:48]}")
        return 0
    if cmd == "show":
        if not rest:
            print("uso: ai job show <id>", file=sys.stderr)
            return 2
        j = jm.show(rest[0])
        if not j:
            print(f"job {rest[0]} não encontrado", file=sys.stderr)
            return 1
        print(_render(j))
        return 0
    if cmd == "logs":
        if not rest:
            print("uso: ai job logs <id>", file=sys.stderr)
            return 2
        for e in jm.logs(rest[0]):
            print(json.dumps(e, ensure_ascii=False)[:200])
        return 0
    if cmd in ("cancel", "pause", "resume", "approve"):
        if not rest:
            print(f"uso: ai job {cmd} <id>", file=sys.stderr)
            return 2
        t = {"cancel": jm.cancel, "pause": jm.pause,
             "resume": jm.resume, "approve": jm.approve}[cmd](rest[0])
        if not t:
            print("não encontrado", file=sys.stderr)
            return 1
        # só há worker relançado quando resume/approve encontram o estado que
        # o relança (PAUSED / WAITING_CONFIRMATION); nos restantes nada foi iniciado
        lancado = {"resume": TaskState.PAUSED,
                   "approve": TaskState.WAITING_CONFIRMATION}.get(cmd) == t.status
        if lancado:
            nota = " (worker relançado)"
        elif cmd in ("resume", "approve") and t.worker_lost():
            nota = (" (worker NÃO relançado: worker_lost, efeitos parciais "
                    "desconhecidos; reveja e resubmeta)")
        elif cmd in ("resume", "approve"):
            nota = " (worker não relançado: estado não retomável)"
        else:
            nota = ""
        print(f"{cmd}: {t.id} -> {t.status.value}{nota}")
        return 0
    if cmd == "_run":
        return jm.run_worker(rest[0]) if rest else 1
    print(f"subcomando desconhecido: {cmd}", file=sys.stderr)
    return 2
