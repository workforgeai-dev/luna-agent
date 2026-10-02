"""L6: selo de integridade dos checkpoints de task (puro; sem I/O de tarefas).

O checkpoint de uma task é o próprio ficheiro que `TaskStore` grava. Isto acrescenta
três coisas verificáveis, sem criar estado paralelo:

* identidade: o `task.id` do conteúdo tem de ser o do nome do ficheiro;
* integridade: `digest` (sha256 do conteúdo canónico) coberto por HMAC com a chave
  local do store, ligado a `task_id` e `revision`;
* frescura: `revision` monotónica, com cabeça (`<id>.head`) gravada depois do rename;
  ficheiro com revisão inferior à da cabeça é STALE (checkpoint antigo reposto).

Limite assumido (UNPROVABLE): quem tem a chave local e escrita no diretório forja
um checkpoint válido; remover o selo E a cabeça cai em LEGACY (aceite, selado no
próximo save).
"""
from __future__ import annotations

import hashlib
import hmac
import json

OK, LEGACY = "OK", "LEGACY"
CORRUPT, TAMPERED, IDENTITY_MISMATCH, STALE = "CORRUPT", "TAMPERED", "IDENTITY_MISMATCH", "STALE"
MISSING = "MISSING"
ACCEPTED = frozenset({OK, LEGACY})


class CheckpointRejected(ValueError):
    """Checkpoint não aceite: a task não é retomada nem reescrita (sem prova → UNKNOWN)."""

    def __init__(self, task_id: str, verdict: str):
        super().__init__(f"checkpoint da task {task_id} rejeitado: {verdict}")
        self.task_id, self.verdict = task_id, verdict


def digest(task: dict) -> str:
    raw = json.dumps(task, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()


def _mac(key: bytes, task_id: str, revision: int, dig: str) -> str:
    return hmac.new(key, f"{task_id}|{revision}|{dig}".encode(), hashlib.sha256).hexdigest()


def seal(key: bytes, task_id: str, revision: int, task: dict) -> dict:
    d = digest(task)
    return {"revision": revision, "task_id": task_id, "digest": d, "mac": _mac(key, task_id, revision, d)}


def head_mac(key: bytes, task_id: str, revision: int) -> str:
    return _mac(key, task_id, revision, "head")


def verify(key: bytes | None, task_id: str, payload: object, head_revision: int = 0) -> str:
    """Veredicto sobre um payload já lido (JSON válido). `head_revision` = última
    revisão provada pela cabeça (0 se não existe/não verificável)."""
    if not isinstance(payload, dict) or not isinstance(payload.get("task"), dict):
        return CORRUPT
    task = payload["task"]
    if task.get("id") != task_id:
        return IDENTITY_MISMATCH
    cp = payload.get("checkpoint")
    if cp is None:
        return LEGACY if head_revision == 0 else TAMPERED   # selo removido depois de selado
    if key is None or head_revision < 0:
        return TAMPERED       # sem chave, ou cabeça presente que não verifica: nunca se aceita
    if not isinstance(cp, dict) or not isinstance(cp.get("revision"), int):
        return TAMPERED
    if cp.get("task_id") != task_id:
        return IDENTITY_MISMATCH
    d = digest(task)
    if cp.get("digest") != d or not hmac.compare_digest(
            str(cp.get("mac", "")), _mac(key, task_id, cp["revision"], d)):
        return TAMPERED
    return STALE if cp["revision"] < head_revision else OK


LEDGER_CAP = 50


def ledger_add(context: dict, entry: dict) -> None:
    """Registo append-only (limitado) do que cada resume reconciliou, em
    `task.context["recovery"]`. Só leitura de prova: não decide nada."""
    led = context.setdefault("recovery", [])
    led.append(entry)
    del led[:-LEDGER_CAP]
