"""Missão M37.2 (CE-1): serialização de efeitos mutantes por alvo resolvido.

Dois escritores internos (papéis de equipa em threads, ou jobs em processos
distintos) podiam preparar a transacção a partir do MESMO `previous_sha256`;
um escrevia e o outro morria antes de executar, e a reconciliação desse passo
ficava a olhar para conteúdo de outro escritor (UNKNOWN por corrida interna).

O lock cobre classificação + preparação da transacção + `spec.run()` +
commit/verificação. Só `write_file`/`delete` com caminho resolúvel levam lock;
alvos diferentes nunca se esperam uns aos outros.

Duas camadas, ambas necessárias:
- mutex em processo por alvo (threads do mesmo worker);
- `flock` exclusivo num ficheiro por alvo em `<state_root>/locks/effects/`
  (processos diferentes). O kernel liberta o `flock` quando o processo morre,
  por isso um SIGKILL nunca deixa o alvo preso.
"""
from __future__ import annotations

import fcntl
import hashlib
import os
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Optional

MUTATING_TOOLS = frozenset({"write_file", "delete"})

_registry_lock = threading.Lock()
_mutexes: dict[str, threading.Lock] = {}
# alvos já trancados pela thread corrente: reentrar (ex.: compensação pedida
# dentro da janela do próprio passo) não pode esperar por si mesma.
_held = threading.local()


def lock_dir(config) -> Path:
    return Path(config.state_root) / "locks" / "effects"


def effect_target(tool_name: str, args: dict, ctx) -> Optional[str]:
    """Caminho canónico (symlinks resolvidos, dentro do workspace) de um efeito
    mutante, ou None quando a tool não é mutante ou o caminho é irresolúvel
    (a própria tool falha nesse caso, sem efeito)."""
    from .tools import ToolError
    if tool_name not in MUTATING_TOOLS:
        return None
    try:
        return str(ctx.resolve(str((args or {}).get("path", ""))))
    except ToolError:
        return None


@contextmanager
def effect_lock(directory: Path, tool_name: str, args: dict, ctx) -> Iterator[Optional[str]]:
    """Exclusão mútua (threads e processos) sobre o alvo de um efeito mutante.
    Devolve o alvo trancado, ou None quando não há nada a trancar."""
    target = effect_target(tool_name, args, ctx)
    if target is None:
        yield None
        return
    key = hashlib.sha256(target.encode("utf-8", "surrogatepass")).hexdigest()
    held = _held.__dict__.setdefault("keys", set())
    if key in held:
        yield target
        return
    with _registry_lock:
        mutex = _mutexes.setdefault(key, threading.Lock())
    with mutex:
        directory.mkdir(parents=True, exist_ok=True)
        # O_CLOEXEC: um subprocesso lançado por outra thread não pode herdar o
        # descritor e manter o lock depois de o fecharmos.
        fd = os.open(directory / f"{key}.lock", os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            held.add(key)
            try:
                yield target
            finally:
                held.discard(key)
        finally:
            os.close(fd)   # fechar liberta o flock
