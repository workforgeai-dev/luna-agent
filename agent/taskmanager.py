"""TaskManager: API central de gestão de tasks como unidades de trabalho persistentes.

Separa ARMAZENAMENTO (TaskStore/EventLog/ArtifactStore/Workspace) da EXECUÇÃO
(AgentRuntime). O runtime continua responsável por PLAN/EXECUTE/VALIDATE; a
TaskManager trata de create/get/list/resume/pause/cancel/archive/search + artefactos
+ workspaces + sinais de controlo cooperativos (pause/cancel entre passos).

`ai agent` passa a criar a Task aqui e a executá-la pelo mesmo caminho (sem duplicar
a lógica de execução). stdlib-only.
"""
from __future__ import annotations

import fcntl
import os
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Optional

from . import checkpoint as ckpt
from .artifacts import ArtifactStatus, ArtifactStore, validate_artifact
from .config import AgentConfig
from .context import default_project_id
from .contracts import (Autonomy, Task, TaskState, check_request_size, is_valid_task_id,
                        valid_task_id)
from .logging import EventLog
from .persistence import TaskStore
from .runtime import AgentRuntime, ConfirmFn, ProgressFn
from . import missions
from .workspace import Workspace, WorkspaceManager
from .workspace_guard import WorkspaceError, validate_workspace

_CONTROL = {"pause", "cancel"}


def _title_from(request: str) -> str:
    line = (request or "").strip().splitlines()[0] if request.strip() else ""
    return (line[:60] + "…") if len(line) > 60 else line


class TaskBusy(RuntimeError):
    """L6: outro processo já executa esta task. Nunca se duplica a execução: quem
    chega depois sai sem tocar no estado (que pertence a quem a está a correr)."""

    def __init__(self, task_id: str, why: str = "já está a ser executada por outro processo"):
        super().__init__(f"task {task_id} {why}")
        self.task_id = task_id


class TaskManager:
    def __init__(self, config: AgentConfig):
        self.config = config.ensure()
        self.store = TaskStore(config.tasks_dir)
        self._held: set[tuple[str, int]] = set()   # (task, thread) com o lock de execução já tido
        self.workspaces = WorkspaceManager(config.projects_dir)
        self.control_dir = config.state_root / "control"
        self.control_dir.mkdir(parents=True, exist_ok=True)
        self.archive_dir = config.archive_dir
        self.archive_dir.mkdir(parents=True, exist_ok=True)

    # -- sinais de controlo (ficheiro por task; lido pelo runtime entre passos) --
    def _control_path(self, task_id: str) -> Path:
        return self.control_dir / f"{valid_task_id(task_id)}.ctrl"

    def signal(self, task_id: str, sig: str) -> None:
        if sig not in _CONTROL:
            raise ValueError(f"sinal inválido: {sig}")
        self._control_path(task_id).write_text(sig)

    def read_control(self, task_id: str) -> Optional[str]:
        p = self._control_path(task_id)
        if p.is_file():
            v = p.read_text().strip()
            return v if v in _CONTROL else None
        return None

    def clear_control(self, task_id: str) -> None:
        try:
            self._control_path(task_id).unlink(missing_ok=True)
        except OSError:
            pass

    def _clear_unless_cancel(self, task_id: str) -> None:
        # C2: um cancel pedido antes de a execução arrancar nunca se apaga antes
        # de ser cumprido (o loop do runtime lê-o e fecha CANCELLED sem efeitos)
        if self.read_control(task_id) != "cancel":
            self.clear_control(task_id)

    # -- workspace / artefactos -------------------------------------------
    def workspace(self, project_id: str) -> Workspace:
        return self.workspaces.ensure(project_id)

    def artifact_store(self, project_id: str) -> ArtifactStore:
        return self.workspace(project_id).artifact_store()

    def artifacts(self, task_id: str) -> list:
        task = self.get(task_id)
        if not task:
            return []
        return self.artifact_store(task.project).by_task(task_id)

    # -- CRUD --------------------------------------------------------------
    def create(self, request: str, *, working_directory: str, project: Optional[str] = None,
               autonomy: Autonomy = Autonomy.STANDARD, mode: str = "agent",
               title: Optional[str] = None, context: Optional[dict] = None) -> Task:
        check_request_size(request)                  # antes de criar ou guardar seja o que for
        try:
            wd = validate_workspace(working_directory, roots=self.config.workspace_roots,
                                    state_roots=(self.config.state_root,))
            state_root = Path(self.config.state_root).resolve()
            if (wd == state_root or wd in state_root.parents or
                    (state_root in wd.parents and
                     (len(wd.relative_to(state_root).parts) < 2 or
                      wd.relative_to(state_root).parts[0] != "projects"))):
                raise WorkspaceError(f"working_directory dentro ou acima do state root: {wd}")
        except WorkspaceError as e:
            raise ValueError(f"working_directory recusado: {e}") from e
        project_id = project or default_project_id(wd)
        self.workspaces.ensure(project_id)
        task = Task(request=request, working_directory=str(wd), project=project_id,
                    workspace_id=project_id, title=title or _title_from(request),
                    autonomy=autonomy, mode=mode, status=TaskState.QUEUED,
                    context=dict(context or {}))
        # A missão activa fica ligada à task NESTE instante (missão assinada no
        # checkpoint); trocá-la depois não altera a autoridade desta task.
        # Um contexto importado/retomado com binding explícito é preservado.
        if not task.context.get("mission_bound"):
            missions.bind_task(task, self.config)
        self.store.save(task)
        EventLog(self.config.logs_dir, task.id).emit(
            "task.created", request=request[:200], project=project_id, wd=str(wd),
            autonomy=autonomy.value, title=task.title)
        return task

    def get(self, task_id: str) -> Optional[Task]:
        if not is_valid_task_id(task_id):            # id malicioso nunca compõe caminho
            return None
        t, verdict = self.store.load_checked(task_id)
        if t is not None:
            return t
        if verdict not in (ckpt.MISSING,):           # L6: rejeitado ≠ inexistente, e fica registado
            EventLog(self.config.logs_dir, task_id).emit("checkpoint.rejected", verdict=verdict)
            return None
        # arquivo: mesma prova que o ativo (selo + identidade + cabeça); sem prova não se aceita
        ap = self.archive_dir / f"{task_id}.json"
        t, verdict = self.store.load_checked(task_id, path=ap)
        if t is None and verdict != ckpt.MISSING:
            EventLog(self.config.logs_dir, task_id).emit("checkpoint.rejected", verdict=verdict,
                                                          on="archive")
        return t

    def list(self, *, project: Optional[str] = None, status: Optional[str] = None,
             include_archived: bool = False) -> list[Task]:
        tasks = []
        for tid in self.store.list_ids():
            t, verdict = self.store.load_checked(tid)
            if t is not None:
                tasks.append(t)
            elif verdict != ckpt.MISSING:            # L6: omitida da lista, nunca em silêncio
                EventLog(self.config.logs_dir, tid).emit("checkpoint.rejected", verdict=verdict,
                                                         on="list")
        if include_archived:
            for ap in self.archive_dir.glob("*.json"):
                t = self.store.load_checked(ap.stem, path=ap)[0] if is_valid_task_id(ap.stem) else None
                if t is not None:
                    tasks.append(t)
        if project:
            tasks = [t for t in tasks if t.project == project]
        if status:
            tasks = [t for t in tasks if t.status.value == status]
        return sorted(tasks, key=lambda t: t.created_at, reverse=True)

    def events(self, task_id: str) -> list[dict]:
        if not is_valid_task_id(task_id):
            return []
        return EventLog(self.config.logs_dir, task_id).read()

    def search(self, query: str) -> list[Task]:
        q = query.lower().strip()
        out = []
        for t in self.list(include_archived=True):
            hay = " ".join([t.title, t.request, t.project, t.status.value,
                            " ".join(a.name for a in self.artifact_store(t.project).by_task(t.id))]).lower()
            if q in hay:
                out.append(t)
        return out

    # -- execução (mesmo caminho para `ai agent` e para resume) -----------
    @contextmanager
    def _exclusive(self, task_id: str):
        """L6: uma execução por task em toda a máquina. `flock` em `<id>.run.lock`
        (o kernel liberta-o se o processo morrer: nunca fica preso, nunca precisa
        de PID); reentrante só na mesma instância E na mesma thread (resume -> run):
        outra thread da mesma instância é outro executor, trava como outro processo."""
        me = (task_id, threading.get_ident())
        if me in self._held:
            yield
            return
        # O_NONBLOCK: um FIFO plantado no lugar do lock não bloqueia o open para sempre
        fd = os.open(self.store.dir / f"{valid_task_id(task_id)}.run.lock",
                     os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            raise TaskBusy(task_id) from None
        except OSError:                      # ENOLCK etc.: sem lock não se executa, sem fd a vazar
            os.close(fd)
            raise
        self._held.add(me)
        try:
            yield
        finally:
            self._held.discard(me)
            os.close(fd)

    def run(self, task: Task, confirm: ConfirmFn, progress: Optional[ProgressFn] = None,
            *, revalidate: bool = False) -> Task:
        with self._exclusive(task.id):
            # o objecto veio de uma leitura ANTERIOR ao lock: se entretanto outro
            # executor a correu (estado gravado mudou), executar por cima duplicaria
            cur = self.store.load(task.id)
            if cur is not None and cur.status != task.status:
                raise TaskBusy(task.id, f"mudou para {cur.status.value} desde a leitura; relê antes de correr")
            return self._run(task, confirm, progress, revalidate=revalidate)

    def _run(self, task: Task, confirm: ConfirmFn, progress: Optional[ProgressFn] = None,
             *, revalidate: bool = False) -> Task:
        self._clear_unless_cancel(task.id)
        store = self.artifact_store(task.project)

        def on_artifact(path: str, tk: Task, *, derived_from: str = "",
                        derivation: str = "", source: str = "task:write_file",
                        reuse: bool = False) -> Optional[str]:
            wd = Path(tk.working_directory).resolve()
            p = (wd / path).resolve() if not os.path.isabs(path) else Path(path).resolve()
            if wd != p and wd not in p.parents:      # produzido fora do cwd -> não regista
                return None
            if not p.is_file():
                return None
            # M26.1: `reuse` serve a ponte multimodal, que vê o mesmo ficheiro
            # em vários passos (probe -> frames -> OCR de cada frame). Registar
            # de novo copiava os bytes e dava duas identidades ao mesmo
            # material. A identidade é (caminho de origem, conteúdo): é isso que
            # faz o OCR de `frames/frame_02.png` reencontrar o artefacto que o
            # `media_frames` já criou, com o instante certo, em vez de criar uma
            # raiz nova sem linhagem. `write_file` continua a versionar como
            # sempre (reuse=False).
            if reuse:
                import hashlib
                existente = store.find_by_origin(
                    source, hashlib.sha256(p.read_bytes()).hexdigest())
                if existente is not None:
                    return existente.id
            art = store.register_file(p, task_id=tk.id, source=source,
                                      derived_from=derived_from, derivation=derivation)
            return art.id

        runtime = AgentRuntime(self.config, confirm, progress,
                               control=self.read_control, on_artifact=on_artifact,
                               artifact_store_for=lambda tk: self.artifact_store(tk.project))
        # surface (ai/hack/osint) da task é a MESMA decisão do broker na CLI:
        # uma fonte só — a decisão mostrada ao utilizador é a que o runtime aplica.
        surface = task.context.get("surface", "ai") if isinstance(task.context, dict) else "ai"
        task = runtime.run(task, surface=surface, revalidate=revalidate)
        self._finalize_artifacts(task, store)
        self._note_proactive_writes(task)
        self._note_world_model(task, store)
        if task.status.terminal:
            self.clear_control(task.id)
        else:
            self._clear_unless_cancel(task.id)
        return task

    def _note_world_model(self, task: Task, store: ArtifactStore) -> None:
        """M27: o que esta task estabeleceu de ESTRUTURAL — o projeto existe,
        estes artefactos existem e pertencem-lhe, e estas ferramentas foram
        mesmo usadas com sucesso. Nada de texto: o texto continua a ser da
        memória governada (M14) e dos chunks.

        A linhagem dos artefactos NÃO é copiada para cá: fica no ArtifactStore
        e lê-se com entities.lineage_of(). Duas cópias de "isto derivou
        daquilo" seriam duas respostas possíveis à pergunta de independência
        de fontes, e M26 fechou essa porta.

        Nunca derruba uma task (mesmo contrato de _note_proactive_writes)."""
        try:
            from . import entities as wm
            from .project import ProjectIdentity
            wstore = wm.store_for(self.config)
            wm.entity_from_project(
                wstore, ProjectIdentity(project_id=task.project,
                                        root=task.working_directory or ""))
            for aid in task.artifact_ids or []:
                art = store.get(aid)
                if art is not None:
                    wm.entity_from_artifact(wstore, art)
            record = ((task.context.get("learning") or {}).get("record") or {}) \
                if isinstance(task.context, dict) else {}
            if record:
                for nome in dict.fromkeys(task.tools or []):
                    wm.entity_from_tool(wstore, nome, {"source": "task"})
                wm.relations_from_outcome(wstore, record, project_id=task.project,
                                          tools=list(task.tools or []))
        except Exception as e:  # noqa: BLE001
            EventLog(self.config.logs_dir, task.id).emit(
                "world_model.note_failed", error=f"{type(e).__name__}: {e}")

    def _note_proactive_writes(self, task: Task) -> None:
        """M24: se esta task nasceu de um watch, regista no watch os ficheiros
        que ela escreveu. É isto que impede o ciclo `watch -> task -> task
        altera o alvo -> watch dispara outra vez`. No-op (e nunca derruba a
        task) para as tasks normais, que são a esmagadora maioria."""
        ctx = task.context if isinstance(task.context, dict) else {}
        if not (ctx.get("proactive") or {}).get("watch_id"):
            return
        try:
            from . import watch as watch_mod
            watch_mod.note_task_writes(self.config, task)
        except Exception as e:  # noqa: BLE001 - contabilidade de watch nunca falha uma task
            EventLog(self.config.logs_dir, task.id).emit(
                "watch.note_failed", error=f"{type(e).__name__}: {e}")

    def _finalize_artifacts(self, task: Task, store: ArtifactStore) -> None:
        log = EventLog(self.config.logs_dir, task.id)
        task_passed = (task.status == TaskState.COMPLETED and
                       (task.validation or {}).get("verdict") == "PASS")
        for aid in task.artifact_ids:
            art = store.get(aid)
            if not art or art.status in (ArtifactStatus.VALIDATED.value,
                                         ArtifactStatus.FINAL.value, ArtifactStatus.DELETED.value):
                continue
            path = store.path_of(aid)
            v = validate_artifact(art, path) if path else {"ok": False, "verdict": "FAIL",
                                                           "checks": [{"check": "ficheiro", "ok": False}]}
            if v["ok"]:
                status = ArtifactStatus.FINAL.value if task_passed else ArtifactStatus.VALIDATED.value
                store.set_status(aid, status, v)
                log.emit("artifact.validated", artifact_id=aid, status=status, verdict=v["verdict"])
            else:
                store.set_status(aid, ArtifactStatus.FAILED.value, v)
                log.emit("artifact.failed", artifact_id=aid, verdict=v["verdict"])

    def resume(self, task_id: str, confirm: ConfirmFn, progress: Optional[ProgressFn] = None) -> Optional[Task]:
        if not is_valid_task_id(task_id):
            return None
        _, verdict = self.store.load_checked(task_id)
        if verdict not in ckpt.ACCEPTED and verdict != ckpt.MISSING:
            # sem prova do estado não se retoma nem se reescreve: UNKNOWN, nunca "continua"
            EventLog(self.config.logs_dir, task_id).emit("checkpoint.rejected", verdict=verdict,
                                                          on="resume")
            raise ckpt.CheckpointRejected(task_id, verdict)
        # L6: o lock cobre a leitura do estado E a execução: dois resumes do mesmo
        # checkpoint nunca correm os dois (o segundo sai com TaskBusy, sem escrever).
        with self._exclusive(task_id):
            return self._resume(task_id, confirm, progress)

    def _resume(self, task_id: str, confirm: ConfirmFn, progress: Optional[ProgressFn]) -> Optional[Task]:
        task = self.get(task_id)
        if task is None:
            return None
        log = EventLog(self.config.logs_dir, task.id)
        if task.status.terminal:
            log.emit("task.resumed", from_status=task.status.value, note="terminal; nada a retomar")
            return task
        # consistência: workspace tem de existir
        self.workspaces.ensure(task.project)
        # staleness da confirmação pendente: nunca assumir válida se o contexto mudou
        if task.pending_confirmation:
            fp_now = AgentRuntime._confirm_fingerprint(
                Path(task.working_directory).resolve(),
                task.pending_confirmation.get("tool", ""), task.pending_confirmation.get("args", {}))
            if fp_now != task.pending_confirmation.get("fingerprint"):
                log.emit("task.needs_review", reason="contexto mudou desde a confirmação pendente",
                         tool=task.pending_confirmation.get("tool"))
            task.pending_confirmation = None      # força re-confirmação fresca
        # missão M17: suposições obsoletas — ficheiro escrito por um passo
        # DONE que já não existe, ou capability que a task já exigiu e deixou
        # de ter provider — DETECTADAS aqui (determinístico, sem LLM), nunca
        # corrigidas sozinhas (nada de rollback automático nem de repetir um
        # passo com side effects): só alimentam o replaneamento real que
        # AgentRuntime.run() já faz ao ser invocado com planning pré-existente.
        # CE-3: a revalidação corre dentro de `AgentRuntime.run()`, DEPOIS de
        # `_reconcile_inflight()` fechar os passos em RUNNING — o reconcile
        # precisa do registo combinado da task, que só existe lá. Aqui ela
        # veria um RUNNING que o reconcile vai fechar logo a seguir.
        self._clear_unless_cancel(task.id)
        log.emit("task.resumed", from_status=task.status.value)
        ckpt.ledger_add(task.context, {"at": time.time(), "event": "resume",
                                       "from_status": task.status.value,
                                       "revision": self.store.revision(task.id)})
        task.status = TaskState.RUNNING
        self.store.save(task)
        return self.run(task, confirm, progress, revalidate=True)

    # -- ciclo de vida -----------------------------------------------------
    def pause(self, task_id: str) -> Optional[Task]:
        task = self.get(task_id)
        if task is None or task.status.terminal:
            return task
        log = EventLog(self.config.logs_dir, task_id)
        if self.read_control(task_id) == "cancel":
            return task                     # C2: um pause nunca rebaixa um cancel pendente
        self.signal(task_id, "pause")
        log.emit("task.pause_requested")
        # se não há runtime ativo a poder captar o sinal, transita já. C2: sob o
        # .run.lock e sobre uma releitura; com executor vivo (TaskBusy) é ele que
        # cumpre o sinal, uma gravação daqui seria uma escrita perdida.
        try:
            with self._exclusive(task_id):
                task = self.get(task_id)
                if task is not None and task.status in (
                        TaskState.QUEUED, TaskState.WAITING_CONFIRMATION, TaskState.PLANNING):
                    task.status = TaskState.PAUSED
                    task.updated_at = time.time()
                    self.store.save(task)
                    log.emit("task.paused", after_steps=task.current_step)
        except TaskBusy:
            pass
        return self.get(task_id)

    def cancel(self, task_id: str) -> Optional[Task]:
        task = self.get(task_id)
        if task is None or task.status.terminal:
            return task
        log = EventLog(self.config.logs_dir, task_id)
        self.signal(task_id, "cancel")
        log.emit("task.cancel_requested")
        # tasks inativas (sem loop a correr) transitam já; artefactos e logs preservados.
        # C2: idem pause(), releitura sob o .run.lock; com executor vivo o sinal basta.
        try:
            with self._exclusive(task_id):
                task = self.get(task_id)
                if task is not None and task.status in (
                        TaskState.QUEUED, TaskState.WAITING_CONFIRMATION,
                        TaskState.PAUSED, TaskState.PLANNING):
                    task.status = TaskState.CANCELLED
                    task.finished_at = task.updated_at = time.time()
                    self.store.save(task)
                    log.emit("task.cancelled", after_steps=task.current_step)
        except TaskBusy:
            pass
        return self.get(task_id)

    def archive(self, task_id: str) -> bool:
        if not is_valid_task_id(task_id):
            return False
        src = self.config.tasks_dir / f"{task_id}.json"
        if not src.is_file():
            return False
        os.replace(src, self.archive_dir / f"{task_id}.json")
        EventLog(self.config.logs_dir, task_id).emit("task.archived")
        return True

    def delete(self, task_id: str, *, keep_artifacts: bool = True) -> bool:
        """Remove o estado da task. Por omissão PRESERVA artefactos e logs (não apaga
        resultados já produzidos). Com keep_artifacts=False, apaga também os artefactos
        DESTA task (lê o estado ANTES de o remover para saber o workspace)."""
        if not is_valid_task_id(task_id):
            return False
        # captura project + artefactos antes de apagar o estado (senão perde-se a referência)
        removed_artifacts = []
        if not keep_artifacts:
            task = self.get(task_id)
            if task is not None:
                store = self.artifact_store(task.project)
                for art in store.by_task(task_id):
                    if store.remove(art.id):
                        removed_artifacts.append(art.id)
        removed = False
        for p in (self.config.tasks_dir / f"{task_id}.json", self.archive_dir / f"{task_id}.json"):
            if p.is_file():
                p.unlink()
                removed = True
        if removed_artifacts:
            EventLog(self.config.logs_dir, task_id).emit(
                "artifact.deleted", artifacts=removed_artifacts)
        return removed
