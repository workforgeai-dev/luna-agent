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
    (`ai job _run <task_id>` via setsid) — nenhuma lógica de execução duplicada.
  - Estado = o próprio ficheiro JSON da task (zero segunda fonte de verdade);
    progress = nº de passos DONE/max_steps; logs = event log existente.
  - Cancel usa o sinal cooperativo do TaskManager (cancel entre passos).
  - Confirmações de policy: em job desanexado não há TTY -> ConfirmationDeferred
    -> task fica WAITING_CONFIRMATION e sobrevive (mecanismo existente);
    `ai job approve <id>` retoma com --yes (aprovada explicitamente pelo dono).
  - Sem secrets por defeito: herda a redacção/segredos do runtime; o worker
    corre como o MESMO utilizador, sem env adicional além do AI_STATE.
stdlib-only.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional

from .config import AgentConfig
from .contracts import Task, TaskState
from .logging import EventLog
from .taskmanager import TaskManager

JOB_STATUSES = ("QUEUED", "PLANNING", "RUNNING", "WAITING_CONFIRMATION",
                "PAUSED", "VALIDATING", "COMPLETED", "FAILED", "CANCELLED")


def _acquire_worker_lock(lock: Path) -> bool:
    """Um worker por job. Guarda o PID: se o dono do lock já morreu (crash,
    reboot), o lock é reclamado — nunca deixa um job preso para sempre."""
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        try:
            pid = int((lock.read_text().strip() or "0"))
        except (OSError, ValueError):
            pid = 0
        if pid > 0:
            try:
                os.kill(pid, 0)
                return False                  # worker vivo: não duplicar
            except PermissionError:
                return False
            except ProcessLookupError:
                pass
        try:
            lock.unlink()
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except (OSError, FileExistsError):
            return False
    except OSError:
        return True                           # sem lock possível: não bloquear o job
    os.write(fd, str(os.getpid()).encode())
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
               autonomy: str = "standard", forced_cap: str = "") -> Task:
        """Cria a task com execução DEFERIDA e lança o worker desanexado.
        Devolve imediatamente (job_id = task.id) — o chat continua livre.
        `forced_cap` é a MESMA chave de contexto que o caminho síncrono da CLI
        já escreve (agent/cli.py) e que AgentRuntime.run() já lê (runtime.py) —
        sem isto, um job de uma surface com capability forçada (hack->SECURITY,
        osint->OSINT) perderia essa força ao ir para background."""
        from .contracts import Autonomy
        task = self.tm.create(request, working_directory=working_directory,
                              project=project, autonomy=Autonomy(autonomy),
                              mode="agent",
                              context={"surface": surface, "job": 1,
                                      "forced_cap": forced_cap})
        self._spawn_worker(task.id)
        EventLog(self.config.logs_dir, task.id).emit(
            "job.submitted", job_id=task.id, surface=surface, forced_cap=forced_cap)
        return task

    def _spawn_worker(self, task_id: str, env_extra: Optional[dict] = None) -> None:
        """Desanexa o worker (setsid): sobrevive ao fecho da CLI do chat."""
        self._spawn_worker_env(task_id, env_extra or {})

    # -- observação ----------------------------------------------------------
    def list(self, *, status: Optional[str] = None) -> list[Task]:
        out = []
        for t in self.tm.list():
            if isinstance(t.context, dict) and t.context.get("job"):
                if status and t.status.value != status:
                    continue
                out.append(t)
        return sorted(out, key=lambda t: t.created_at, reverse=True)

    def show(self, job_id: str) -> Optional[dict]:
        t = self.tm.get(job_id)
        if not t or not (isinstance(t.context, dict) and t.context.get("job")):
            return None
        done = len([s for s in t.steps if s.status.value == "DONE"])
        return {"job_id": t.id, "status": t.status.value,
                "progress": f"{done}/{max(1, self.config.max_steps)} passos",
                "steps_done": done, "title": t.title,
                "steps": [{"n": s.n, "description": s.description, "status": s.status.value}
                         for s in t.steps],
                "artifacts": list(t.artifacts), "artifact_ids": list(t.artifact_ids),
                "result": t.result, "errors": t.errors[:3],
                "validation": (t.validation or {}).get("verdict", ""),
                "pending": t.pending_confirmation}

    def logs(self, job_id: str, *, tail: int = 40) -> list[dict]:
        return self.tm.events(job_id)[-tail:]

    # -- controlo ------------------------------------------------------------
    def cancel(self, job_id: str) -> Optional[Task]:
        return self.tm.cancel(job_id)

    def pause(self, job_id: str) -> Optional[Task]:
        return self.tm.pause(job_id)

    def resume(self, job_id: str) -> Optional[Task]:
        """Retoma um job PAUSED (§21). Relança o worker desanexado; é o worker que
        passa pelo TaskManager.resume() existente (limpa o sinal de pausa e revalida
        a confirmação pendente). Sem lógica de retoma nova."""
        t = self.tm.get(job_id)
        if t is None or t.status != TaskState.PAUSED:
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
        if not t or t.status != TaskState.WAITING_CONFIRMATION:
            return t
        env_extra = {"AI_JOB_APPROVE": "1"}
        self._spawn_worker_env(job_id, env_extra)
        return t

    def _spawn_worker_env(self, task_id: str, env_extra: dict) -> None:
        env = dict(os.environ)
        env.pop("AI_JOB_APPROVE", None)        # só vai quando for explicitamente pedido
        env.setdefault("AI_STATE", str(self.config.state_root))
        env["PYTHONPATH"] = str(self.config.state_root.parent) + os.pathsep + env.get("PYTHONPATH", "")
        env.update(env_extra)
        cmd = [sys.executable, "-m", "agent.cli", "job", "_run", task_id]
        try:
            if _setsid_available():
                subprocess.Popen(["setsid"] + cmd, env=env, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                                 start_new_session=True)
            else:
                subprocess.Popen(cmd, env=env, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                                 start_new_session=True)
        except OSError:
            pass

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

        lock = self.config.tasks_dir / f"{task_id}.worker"
        if not _acquire_worker_lock(lock):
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
                    or step.args != pend.get("args")):
                from .runtime import ConfirmationDeferred
                raise ConfirmationDeferred()
            approve_left -= 1
            EventLog(self.config.logs_dir, task_id).emit(
                "job.confirmation_approved", tool=step.tool, risk=decision.risk.value)
            return True

        # PAUSED e WAITING_CONFIRMATION entram ambos pelo resume() do TaskManager:
        # é lá que o sinal de pausa é limpo e o fingerprint da confirmação revalidado.
        retomado = task.status in (TaskState.PAUSED, TaskState.WAITING_CONFIRMATION)
        log.emit("job.worker_started", pid=os.getpid(), resumed=retomado)
        try:
            if retomado:
                task = self.tm.resume(task_id, confirm=confirm,
                                      progress=lambda *a, **k: None) or task
            else:
                task = self.tm.run(task, confirm=confirm, progress=lambda *a, **k: None)
        except Exception as e:  # noqa: BLE001 - worker nunca morre sem estado
            task.record_error("infrastructure", f"worker: {e}")
            task.status = TaskState.FAILED
            self.tm.store.save(task)
            log.emit("job.worker_failed", error=str(e)[:300])
            return 1
        finally:
            lock.unlink(missing_ok=True)
        log.emit("job.worker_finished", status=task.status.value)
        return 0 if task.status in (TaskState.COMPLETED, TaskState.WAITING_CONFIRMATION,
                                    TaskState.PAUSED) else 1


_STEP_MARK = {"DONE": "✓", "FAILED": "✗", "RUNNING": "…", "SKIPPED": "(skip)",
              "BLOCKED": "⛔", "PENDING": "pending"}


def _render(job: dict) -> str:
    mark = {"COMPLETED": "✓", "FAILED": "✗", "CANCELLED": "⨯"}.get(job["status"], "…")
    lines = [f"{mark} {job['status']}  {job['job_id']}  {job.get('title','')}",
             f"  progresso: {job.get('progress','')}"]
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
        nota = {"PASS": " (conteúdo verificado)",
                "EXECUTED": " (correu sem erros; conteúdo não verificado)",
                "FAIL": " (verificação falhou: o resultado está errado)",
                "PARTIAL": " (sem verificações aplicáveis)"}.get(job["validation"], "")
        lines.append(f"  validação: {job['validation']}{nota}")
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    """CLI `ai job ...` — fina; toda a lógica vive aqui e no TaskManager."""
    if not argv or argv[0] in ("-h", "--help", "help"):
        print("uso: ai job submit [--cap DOMAIN] \"<pedido>\" | list | show <id> | logs <id> "
              "| cancel <id> | pause <id> | resume <id> | approve <id> | _run <id>")
        return 2
    config = AgentConfig().ensure()
    jm = JobManager(config)
    cmd, rest = argv[0], argv[1:]
    if cmd == "submit":
        cap = ""
        if rest[:1] == ["--cap"]:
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
        req = " ".join(rest).strip()
        if not req:
            print("uso: ai job submit \"<pedido>\"", file=sys.stderr)
            return 2
        surface = os.environ.get("AI_SURFACE", "ai").strip().lower() or "ai"
        t = jm.submit(req, working_directory=os.getcwd(), surface=surface,
                     forced_cap=cap.upper())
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
        nota = " (worker relançado)" if cmd in ("resume", "approve") else ""
        print(f"{cmd}: {t.id} -> {t.status.value}{nota}")
        return 0
    if cmd == "_run":
        return jm.run_worker(rest[0]) if rest else 1
    print(f"subcomando desconhecido: {cmd}", file=sys.stderr)
    return 2
