"""Persistência de estado de task (checkpoint atómico + resume). Adaptado de
fase4b/workbench/persistence.py::InvestigationStore.
"""
from __future__ import annotations

import errno
import fcntl
import hmac
import json
import os
import secrets
import tempfile
import threading
import warnings
from pathlib import Path

from . import checkpoint as cp
from .contracts import Task, valid_task_id

SCHEMA_VERSION = 1
_SAVE_LOCK = threading.Lock()     # revisão = cabeça em disco + 1: leitura+escrita indivisíveis

# errno com que o fsync de um directório diz "não suportado" (FUSE, alguns FS de
# rede). Só estes degradam; EIO, ENOSPC, etc. propagam como falha de gravação.
_DIR_FSYNC_UNSUPPORTED = {errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP}


class DurabilityUnavailable(RuntimeWarning):
    """O rename ficou feito mas o FS não permite fsync do directório: a gravação
    sobrevive a morte do processo, não está garantida contra falha de energia."""


class TaskStore:
    def __init__(self, tasks_dir: Path):
        self.dir = tasks_dir
        self.dir.mkdir(parents=True, exist_ok=True)
        # False quando o FS recusou fsync do directório (ver DurabilityUnavailable).
        self.dir_durable = True

    def _path(self, task_id: str) -> Path:
        return self.dir / f"{valid_task_id(task_id)}.json"

    def _key(self, create: bool = True) -> bytes | None:
        """Chave local do selo (0600, no próprio diretório de estado; nunca no JSON).
        Criada de forma atómica (tmp + link): nenhum processo lê uma chave parcial.
        Com create=False (leituras) uma chave em falta devolve None e não cria nada;
        uma chave que não tem 32 bytes nunca é aceite (nem substituída em silêncio)."""
        p = self.dir / ".checkpoint.key"
        try:
            return self._valid_key(p.read_bytes())
        except FileNotFoundError:
            if not create:
                return None
        fd, tmp = tempfile.mkstemp(dir=str(self.dir), suffix=".keytmp")
        try:
            with os.fdopen(fd, "wb") as fh:
                os.fchmod(fh.fileno(), 0o600)
                fh.write(secrets.token_bytes(32))
                fh.flush()
                os.fsync(fh.fileno())
            try:
                os.link(tmp, str(p))
            except FileExistsError:
                pass
        finally:
            os.unlink(tmp)
        return self._valid_key(p.read_bytes())

    @staticmethod
    def _valid_key(k: bytes) -> bytes:
        if len(k) != 32:
            raise ValueError("chave de checkpoint inválida (tamanho != 32): recusado")
        return k

    def _head_path(self, task_id: str) -> Path:
        return self.dir / f"{valid_task_id(task_id)}.head"

    def _head_revision(self, task_id: str, key: bytes) -> int:
        """Última revisão provada pela cabeça; 0 se não existe; -1 se existe mas não verifica
        (cabeça estragada/forjada nunca equivale a «sem cabeça»)."""
        if key is None or not self._head_path(task_id).exists():
            return 0 if not self._head_path(task_id).exists() else -1
        try:
            h = json.loads(self._head_path(task_id).read_text())
            rev = h["revision"]
            if isinstance(rev, int) and hmac.compare_digest(
                    str(h.get("mac", "")), cp.head_mac(key, task_id, rev)):
                return rev
        except (ValueError, OSError, KeyError, TypeError):
            pass
        return -1

    def save(self, task: Task) -> None:
        key = self._key()
        lfd = os.open(self.dir / ".save.lock", os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        with _SAVE_LOCK, os.fdopen(lfd, "w") as lk:
            fcntl.flock(lk, fcntl.LOCK_EX)          # entre processos (o worker e o CLI)
            rev = max(self._head_revision(task.id, key), 0)
            try:   # a cabeça pode ter ficado atrás do ficheiro (morte entre rename e cabeça)
                r = json.loads(self._path(task.id).read_text())["checkpoint"]["revision"]
                if isinstance(r, int) and not isinstance(r, bool):
                    rev = max(rev, r)
            except (ValueError, OSError, KeyError, TypeError):
                pass
            rev += 1
            body = task.to_dict()
            payload = {"schema": SCHEMA_VERSION, "task": body,
                       "checkpoint": cp.seal(key, task.id, rev, body)}
            fd, tmp = tempfile.mkstemp(dir=str(self.dir), suffix=".tmp")
            try:
                with os.fdopen(fd, "w") as fh:
                    json.dump(payload, fh, ensure_ascii=False, indent=2)
                    fh.flush()
                    os.fsync(fh.fileno())     # dados no disco ANTES de o nome apontar para eles
                os.replace(tmp, self._path(task.id))
            finally:
                if os.path.exists(tmp):
                    os.unlink(tmp)
            self._fsync_dir()                 # torna o rename durável
            # cabeça DEPOIS do rename: ficheiro mais novo que a cabeça é aceite,
            # mais antigo (reposto) não
            ht = self._head_path(task.id)
            hfd, tmph = tempfile.mkstemp(dir=str(self.dir), suffix=".tmp")
            try:
                with os.fdopen(hfd, "w") as fh:
                    fh.write(json.dumps({"revision": rev, "mac": cp.head_mac(key, task.id, rev)}))
                    fh.flush()
                    os.fsync(fh.fileno())     # cabeça perdida = anti-replay desligado até ao save seguinte
                os.replace(tmph, ht)
            finally:
                if os.path.exists(tmph):
                    os.unlink(tmph)
            self._fsync_dir()

    def _fsync_dir(self) -> None:
        dfd = os.open(str(self.dir), os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(dfd)
        except OSError as e:
            if e.errno not in _DIR_FSYNC_UNSUPPORTED:
                raise
            if self.dir_durable:
                warnings.warn(f"fsync de directório não suportado em {self.dir}: "
                              "gravações sem garantia contra falha de energia",
                              DurabilityUnavailable, stacklevel=3)
            self.dir_durable = False
        finally:
            os.close(dfd)

    def load_checked(self, task_id: str, path: Path | None = None) -> tuple[Task | None, str]:
        """Carrega e valida o checkpoint. Só OK/LEGACY devolvem a task; qualquer
        outro veredicto devolve None (nunca se aceita estado sem prova)."""
        p = path or self._path(task_id)
        if not p.exists():
            return None, cp.MISSING
        # A cabeça lê-se ANTES do ficheiro: `save` escreve-a depois do rename, logo um
        # save concorrente só pode deixar o ficheiro à frente da cabeça lida (OK),
        # nunca atrás (falso STALE). Um ficheiro reposto continua com rev < cabeça.
        key = self._key(create=False)
        head = self._head_revision(task_id, key)
        try:
            payload = json.loads(p.read_text())
            # JSON absurdamente profundo é CORRUPT, não crash: pode passar no loads e
            # rebentar só no digest (json.dumps canónico) ou no from_dict
            verdict = cp.verify(key, task_id, payload, head)
            if verdict not in cp.ACCEPTED:
                return None, verdict
            return Task.from_dict(payload["task"]), verdict
        except (KeyError, TypeError, ValueError, OSError, RecursionError):
            return None, cp.CORRUPT

    def revision(self, task_id: str) -> int:
        return self._head_revision(task_id, self._key(create=False))

    def load(self, task_id: str) -> Task | None:
        return self.load_checked(task_id)[0]

    def list_ids(self) -> list[str]:
        return sorted(p.stem for p in self.dir.glob("*.json"))
