"""CONTINUUM — trabalho contínuo supervisionado (LUNA 3.0, incremento 1).

Camada de COMPOSIÇÃO sobre o que já existe (mesma regra da missions.py, §10):
um supervisor de LONGA DURAÇÃO que consome uma fila de missões e executa cada
uma PELO CAMINHO EXISTENTE — `JobManager` (que é o TaskManager + worker
desanexado sob supervisor host, com policy/validação/checkpoints intactos).
Não há segundo scheduler, segundo policy engine nem segunda execução: o
continuum não executa tarefas, apenas decide QUANDO submeter a próxima e
registra o que aconteceu.

Propriedades (invariantes):

  - **Uma fila persistente**: `state/continuum/queue.json` sob `flock`; cada
    entrada tem id monotónico, pedido, wd/project/flags e estado próprio
    (PENDING/RUNNING/DONE/FAILED/CANCELLED/BLOCKED). O ficheiro é reescrito
    inteiro sob lock (escala pessoal: dezenas de entradas).
  - **Ledger append-only**: `state/continuum/ledger.jsonl` — eventos
    observáveis de ponta a ponta (o EventLog por task já existe; este ledger
    é o ciclo ENTRE missões).
  - **Zero bypass de política**: cada missão é um Job normal; confirmações
    `human_only` ficam WAITING_CONFIRMATION e o continuum NUNCA aprova —
    marca a entrada BLOCKED (precisa de operador) e passa à seguinte.
    `AI_JOB_APPROVE` nunca existe no ambiente do daemon.
  - **Recuperação**: no arranque e a cada iteração, jobs RUNNING cujo worker
    morreu são resolvidos pelo `_resolve_if_worker_lost` do JobManager
    (M7/M37.2, já existente); entradas RUNNING cujo job fechou terminal
    herdam o desfecho. Uma entrada RUNNING com fila morta (daemon morto)
    não perde o registo — volta a ser avaliada no arranque seguinte.
  - **Paragem limpa**: SIGTERM/SIGINT pedem paragem entre missões (a missão
    corrente termina ou fica no estado em que está, persistida); o lock do
    daemon garante UM só daemon por state root.
  - **Kill-switch**: `AI_CONTINUUM=0` recusa arrancar/submitir (mesmo padrão
    de AI_MISSIONS). O daemon não é Rei: é um agendador que também pergunta.

Limites declarados do incremento 1 (não escondidos): sem paralelismo entre
missões (sequencial de propósito — os recursos são locais), sem calendário
cron (o loop dorme entre missões), sem orçamento inter-missões agregado (o
orçamento POR task já existe e é o que vale; um tecto diário do daemon é
incremento 2), sem UI (o `ai continuum status` é a versão mínima).
stdlib-only.
"""
from __future__ import annotations

import fcntl
import json
import os
import signal
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .config import AgentConfig
from .contracts import Task, TaskState

KILL_VALUES = frozenset({"0", "false", "no", "off", "nao", "não"})

ENTRY_STATUSES = ("PENDING", "RUNNING", "DONE", "FAILED", "CANCELLED", "BLOCKED")

# termina um job WAITING_CONFIRMATION/NÃO-terminal destas classes como
# "precisa de operador" — o continuum não aprova nunca.
_BLOCKING_STATUSES = {TaskState.WAITING_CONFIRMATION, TaskState.PAUSED}

POLL_SECONDS = 5.0


def continuum_enabled() -> bool:
    return os.environ.get("AI_CONTINUUM", "").strip().lower() not in KILL_VALUES


class ContinuumError(RuntimeError):
    pass


class DaemonAlreadyRunning(ContinuumError):
    pass


@dataclass
class Entry:
    """Uma missão na fila. Estado próprio distinto do estado da task: a fila
    sobrevive a compactação do store e é a fonte do CLI entre corridas."""
    entry_id: int
    request: str
    working_directory: str
    project: str = ""
    team_mode: bool = True
    team_force: bool = False
    forced_cap: str = ""
    status: str = "PENDING"          # PENDING/RUNNING/DONE/FAILED/CANCELLED/BLOCKED
    job_id: str = ""
    submitted_at: float = 0.0
    finished_at: float = 0.0
    outcome: str = ""                # estado final do job (veredicto observado)
    note: str = ""

    def to_dict(self) -> dict:
        d = self.__dict__.copy()
        return d

    @staticmethod
    def from_dict(d: dict) -> "Entry":
        known = {"entry_id", "request", "working_directory", "project", "team_mode",
                 "team_force", "forced_cap", "status", "job_id", "submitted_at",
                 "finished_at", "outcome", "note"}
        e = Entry(0, "", working_directory="")
        for k in known:
            if k in d:
                setattr(e, k, d[k])
        return e


class ContinuumManager:
    """Fila + ledger + máquina de estados entre missões. A execução é SEMPRE
    do JobManager; aqui só há agendamento sequencial e observabilidade."""

    def __init__(self, config: AgentConfig, job_manager=None):
        self.config = config
        self.root = Path(config.state_root) / "continuum"
        self.root.mkdir(parents=True, exist_ok=True)
        self.queue_path = self.root / "queue.json"
        self.ledger_path = self.root / "ledger.jsonl"
        self.daemon_lock = self.root / "daemon.lock"
        self._jm = job_manager

    @property
    def jm(self):
        """JobManager preguiçoso: importar cedo seria carregar o runtime todo
        em comandos de fila (`status`) que só precisam de JSON."""
        if self._jm is None:
            from .jobs import JobManager
            self._jm = JobManager(self.config)
        return self._jm

    # -- fila (flock; reescrita inteira) ------------------------------------
    def _read_queue(self) -> list[Entry]:
        if not self.queue_path.exists():
            return []
        raw = self.queue_path.read_text(encoding="utf-8")
        if not raw.strip():
            return []
        data = json.loads(raw)
        return [Entry.from_dict(d) for d in data.get("entries", [])]

    def _write_queue(self, entries: list[Entry]) -> None:
        tmp = self.queue_path.with_suffix(".tmp")
        with open(self.queue_path, "a+") as fq:
            fcntl.flock(fq, fcntl.LOCK_EX)
            try:
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump({"v": 1, "entries": [e.to_dict() for e in entries]},
                              f, ensure_ascii=False, indent=1)
                os.replace(tmp, self.queue_path)
            finally:
                fcntl.flock(fq, fcntl.LOCK_UN)

    def _mutate(self, fn) -> list[Entry]:
        """Transação de fila: lê sob lock, aplica fn(entries), escreve sob o
        MESMO lock (read-modify-write atómico entre processos)."""
        with open(self.queue_path, "a+") as fq:
            fcntl.flock(fq, fcntl.LOCK_EX)
            try:
                raw = self.queue_path.read_text(encoding="utf-8")
                entries = [Entry.from_dict(d) for d in
                           (json.loads(raw).get("entries", []) if raw.strip() else [])]
                entries = fn(entries)
                tmp = self.queue_path.with_suffix(".tmp")
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump({"v": 1, "entries": [e.to_dict() for e in entries]},
                              f, ensure_ascii=False, indent=1)
                os.replace(tmp, self.queue_path)
            finally:
                fcntl.flock(fq, fcntl.LOCK_UN)
        return entries

    # -- ledger ---------------------------------------------------------------
    def _ledger(self, event: str, **fields) -> None:
        rec = {"ts": time.time(), "event": event, **fields}
        with open(self.ledger_path, "a", encoding="utf-8") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            try:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            finally:
                fcntl.flock(f, fcntl.LOCK_UN)

    # -- fila: submissão e consulta ------------------------------------------
    def submit(self, request: str, *, working_directory: str, project: str = "",
               team_mode: bool = True, team_force: bool = False,
               forced_cap: str = "") -> Entry:
        if not continuum_enabled():
            raise ContinuumError("AI_CONTINUUM=0: continuum desligado (kill-switch)")
        if not request.strip():
            raise ContinuumError("pedido vazio")
        state: dict = {}

        def _add(entries: list[Entry]) -> list[Entry]:
            eid = (max((e.entry_id for e in entries), default=0) + 1)
            e = Entry(eid, request.strip(), working_directory=working_directory,
                      project=project, team_mode=team_mode, team_force=team_force,
                      forced_cap=forced_cap, submitted_at=time.time())
            state["entry"] = e
            return entries + [e]

        self._mutate(_add)
        e = state["entry"]
        self._ledger("mission_submitted", entry_id=e.entry_id, request=request[:200],
                     wd=working_directory, project=project)
        return e

    def entries(self, *, status: Optional[str] = None) -> list[Entry]:
        es = self._read_queue()
        if status:
            es = [e for e in es if e.status == status]
        return sorted(es, key=lambda e: e.entry_id)

    def cancel(self, entry_id: int) -> Optional[Entry]:
        out: dict = {}

        def _cancel(entries: list[Entry]) -> list[Entry]:
            for e in entries:
                if e.entry_id == entry_id and e.status in ("PENDING", "BLOCKED"):
                    e.status = "CANCELLED"
                    e.finished_at = time.time()
                    out["entry"] = e
                    break
                if e.entry_id == entry_id and e.status == "RUNNING":
                    # cancelar a entrada NÃO mata o job (cancelamento do job é
                    # `ai job cancel`, que tem o caminho cooperativo próprio);
                    # marca a entrada para não lançar nada depois.
                    e.status = "CANCELLED"
                    e.note = "job a correr deixado ao seu ciclo; ver ai job show"
                    e.finished_at = time.time()
                    out["entry"] = e
                    break
            return entries

        self._mutate(_cancel)
        e = out.get("entry")
        if e is not None:
            self._ledger("mission_cancelled", entry_id=e.entry_id, job_id=e.job_id)
        return e

    # -- daemon ---------------------------------------------------------------
    def daemon_alive(self) -> Optional[int]:
        """PID do daemon vivo ou None. Lock com identidade PID:starttime
        (mesmo padrão dos jobs: PID recicla-se, starttime não)."""
        try:
            raw = self.daemon_lock.read_text().strip()
        except OSError:
            return None
        pid_s = raw.split(":")[0]
        if not pid_s.isdigit():
            return None
        pid = int(pid_s)
        try:
            from .jobs import _proc_start_identity
            ident = _proc_start_identity(pid)
        except Exception:
            ident = None
        if ident is None:
            return None
        want = raw.split(":")[1] if ":" in raw else None
        if want is not None and want != ident:
            return None
        return pid

    def _acquire_daemon_lock(self) -> None:
        from .jobs import _proc_start_identity
        if self.daemon_alive() is not None:
            raise DaemonAlreadyRunning(
                f"daemon já corre (pid {self.daemon_alive()}); um só continuum por state root")
        ident = _proc_start_identity(os.getpid()) or str(time.time_ns())
        self.daemon_lock.write_text(f"{os.getpid()}:{ident}")

    # -- um passo da máquina de estados --------------------------------------
    def run_once(self) -> Optional[Entry]:
        """No máximo UMA transição. Devolve a entrada tocada (ou None).
        É a unidade testável: o daemon é um loop disto com sleep."""
        # 1) sincronizar entradas RUNNING com os jobs reais (recuperação +
        #    herança de desfecho — _resolve_if_worker_lost cobre worker morto)
        self._sync_running()
        # 2) paragem pedida? nada novo arranca
        if self._stop_requested():
            return None
        # 3) já há missão a correr? sequencial de propósito
        if any(e.status == "RUNNING" for e in self._read_queue()):
            return None
        # 4) próxima PENDING
        pending = [e for e in self._read_queue() if e.status == "PENDING"]
        if not pending:
            return None
        e = pending[0]

        def _start(entries: list[Entry]) -> list[Entry]:
            for x in entries:
                if x.entry_id == e.entry_id and x.status == "PENDING":
                    x.status = "RUNNING"
                    return entries
            return entries

        # submeter ANTES de marcar RUNNING: se o submit falhar, a entrada
        # fica PENDING (não RUNNING órfã) e o erro fica no ledger.
        try:
            task = self.jm.submit(
                e.request, working_directory=e.working_directory,
                project=e.project or None, surface="ai",
                forced_cap=e.forced_cap, team_mode=e.team_mode,
                team_force=e.team_force)
        except Exception as exc:  # infra-estrutura: fica PENDING, não perde a missão
            self._ledger("mission_submit_failed", entry_id=e.entry_id,
                         error=str(exc)[:300])
            return None
        self._mutate(_start)

        def _bind(entries: list[Entry]) -> list[Entry]:
            for x in entries:
                if x.entry_id == e.entry_id:
                    x.job_id = task.id
            return entries

        self._mutate(_bind)
        e.job_id = task.id            # o devolvido é cópia para o chamador; a fila já tem o id
        e.status = "RUNNING"
        self._ledger("mission_started", entry_id=e.entry_id, job_id=task.id)
        return e

    def _sync_running(self) -> None:
        for e in self._read_queue():
            if e.status != "RUNNING" or not e.job_id:
                continue
            tasks = [t for t in self.jm.list() if t.id == e.job_id]
            if not tasks:
                continue                      # job ainda não visível; próxima volta
            t = tasks[0]
            if t.status in (TaskState.COMPLETED, TaskState.FAILED,
                            TaskState.CANCELLED, TaskState.INCOMPLETE):
                def _close(entries: list[Entry], _e=e, _t=t) -> list[Entry]:
                    for x in entries:
                        if x.entry_id == _e.entry_id and x.status == "RUNNING":
                            # mapeamento fora da atribuição: a autoridade única de
                            # conclusão (M36.1) proíbe TaskState.COMPLETED dentro
                            # de qualquer `.status =` — e com razão.
                            novo = "DONE"
                            if _t.status is not TaskState.COMPLETED:
                                novo = "BLOCKED" if _t.status is TaskState.INCOMPLETE else "FAILED"
                            x.status = novo
                            x.finished_at = time.time()
                            x.outcome = _t.status.value
                    return entries
                self._mutate(_close)
                self._ledger("mission_finished", entry_id=e.entry_id,
                             job_id=e.job_id, outcome=t.status.value)
            elif t.status in _BLOCKING_STATUSES:
                def _block(entries: list[Entry], _e=e, _t=t) -> list[Entry]:
                    for x in entries:
                        if x.entry_id == _e.entry_id and x.status == "RUNNING":
                            x.status = "BLOCKED"
                            x.note = f"precisa de operador: job {_t.status.value} (ai job approve)"
                            x.finished_at = time.time()
                            x.outcome = _t.status.value
                    return entries
                self._mutate(_block)
                self._ledger("mission_blocked", entry_id=e.entry_id, job_id=e.job_id,
                             outcome=t.status.value)
            # RUNNING/PLANNING/VALIDATING/QUEUED: ainda a trabalhar

    # -- loop -----------------------------------------------------------------
    def run_forever(self, *, poll: float = POLL_SECONDS,
                    max_missions: Optional[int] = None) -> int:
        """Bloqueia até paragem pedida (SIGTERM/SIGINT) ou max_missions atingido.
        Devolve o nº de missões submetidas nesta activação."""
        if not continuum_enabled():
            raise ContinuumError("AI_CONTINUUM=0: continuum desligado (kill-switch)")
        self._acquire_daemon_lock()
        stop = {"flag": False}

        def _handler(signum, frame):
            stop["flag"] = True

        old_term, old_int = signal.signal(signal.SIGTERM, _handler), signal.signal(signal.SIGINT, _handler)
        submitted = 0
        self._ledger("daemon_started", pid=os.getpid(), max_missions=max_missions)
        try:
            while not stop["flag"]:
                if max_missions is not None and submitted >= max_missions:
                    # orçamento atingido: fecha o ciclo corrente (sincroniza
                    # desfechos) sem submeter mais ninguém, e sai.
                    try:
                        self._sync_running()
                    except Exception as exc:
                        self._ledger("daemon_iteration_error", error=str(exc)[:300])
                    break
                touched = None
                try:
                    touched = self.run_once()
                except Exception as exc:      # o daemon não morre por uma iteração
                    self._ledger("daemon_iteration_error", error=str(exc)[:300])
                if touched is not None:
                    submitted += 1
                # stop entre iterações; missão corrente não é interrompida
                if stop["flag"]:
                    break
                time.sleep(poll)
        finally:
            signal.signal(signal.SIGTERM, old_term)
            signal.signal(signal.SIGINT, old_int)
            try:
                self.daemon_lock.unlink()
            except OSError:
                pass
            self._ledger("daemon_stopped", pid=os.getpid(), submitted=submitted)
        return submitted

    def _stop_requested(self) -> bool:
        return False

    # -- status ----------------------------------------------------------------
    def status(self) -> dict:
        es = self._read_queue()
        counts: dict[str, int] = {}
        for e in es:
            counts[e.status] = counts.get(e.status, 0) + 1
        alive = self.daemon_alive()
        return {"daemon_pid": alive, "entries": len(es), "by_status": counts,
                "queue": self.root.as_posix()}


# ---------------------------------------------------------------------------
# CLI `ai continuum ...`
# ---------------------------------------------------------------------------
def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help", "help"):
        print("uso: ai continuum submit [--cap DOMAIN] [--project P] \"<objetivo>\" "
              "| run [--max-missions N] | status | list | cancel <id>")
        return 2
    config = AgentConfig().ensure()
    cm = ContinuumManager(config)
    cmd, rest = argv[0], argv[1:]

    if cmd == "submit":
        cap, project = "", ""
        team_force, single = False, False
        while rest[:1] in (["--cap"], ["--project"], ["--team"], ["--single"]):
            if rest[0] == "--cap":
                if len(rest) < 2:
                    print("uso: ai continuum submit --cap DOMAIN \"<objetivo>\"", file=__import__("sys").stderr)
                    return 2
                cap, rest = rest[1], rest[2:]
            elif rest[0] == "--project":
                if len(rest) < 2:
                    print("uso: ai continuum submit --project P \"<objetivo>\"", file=__import__("sys").stderr)
                    return 2
                project, rest = rest[1], rest[2:]
            elif rest[0] == "--team":
                team_force, rest = True, rest[1:]
            else:
                single, rest = True, rest[1:]
        if team_force and single:
            print("--team e --single são mutuamente exclusivos", file=__import__("sys").stderr)
            return 2
        req = " ".join(rest).strip()
        if not req:
            print("uso: ai continuum submit \"<objetivo>\"", file=__import__("sys").stderr)
            return 2
        e = cm.submit(req, working_directory=os.getcwd(), project=project,
                      team_mode=not single, team_force=team_force,
                      forced_cap=cap.upper())
        print(f"MISSÃO {e.entry_id} em fila — o daemon continuum executa-a em sequência.")
        print(f"  estado: ai continuum status | cancelar: ai continuum cancel {e.entry_id}")
        return 0

    if cmd == "run":
        max_missions = None
        if rest and rest[0] == "--max-missions":
            if len(rest) < 2 or not rest[1].isdigit():
                print("uso: ai continuum run --max-missions N", file=__import__("sys").stderr)
                return 2
            max_missions = int(rest[1])
        n = cm.run_forever(max_missions=max_missions)
        print(f"continuum terminou; {n} missão(ões) submetidas nesta activação.")
        return 0

    if cmd == "status":
        s = cm.status()
        alive = s["daemon_pid"]
        print(f"daemon: {'corre (pid ' + str(alive) + ')' if alive else 'parado'}"
              f" · fila: {s['entries']} entradas · {s['by_status']}")
        return 0

    if cmd == "list":
        es = cm.entries()
        if not es:
            print("(sem missões em fila)")
            return 0
        for e in es:
            print(f"{e.entry_id:>4}  {e.status:8} {e.job_id or '-':12} {e.request[:56]}")
        return 0

    if cmd == "cancel":
        if not rest or not rest[0].isdigit():
            print("uso: ai continuum cancel <entry_id>", file=__import__("sys").stderr)
            return 2
        e = cm.cancel(int(rest[0]))
        if e is None:
            print(f"entrada {rest[0]} não existe ou já fechou", file=__import__("sys").stderr)
            return 1
        print(f"MISSÃO {e.entry_id} cancelada.")
        return 0

    print(f"comando desconhecido: {cmd}", file=__import__("sys").stderr)
    return 2
