"""P1-C Fase 1: executor central fail-closed.

Este módulo é o único ponto novo que pode criar processos não confiáveis.
Reutiliza a fronteira já provada do P0-B (`tools._confine`, bwrap, env
allowlist, RLIMIT) e acrescenta um contrato explícito para que media,
docling e jobs não voltem a chamar `subprocess` directamente.

Não é uma segunda autoridade: quem chama já validou policy/scope. O executor
só aceita a execução se o isolamento estiver verificado; caso contrário devolve
`SANDBOX_REFUSED` e não arranca processo nenhum.
"""
from __future__ import annotations

import os
import shlex
import shutil
import signal
import subprocess
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping, Optional

_ALLOWED_NETWORK = frozenset({"none", "loopback", "trusted_worker", "sectool"})
_FORBIDDEN_WRITE_ROOTS = (Path("/"), Path("/etc"), Path("/proc"), Path("/sys"),
                          Path("/dev"), Path("/run"), Path("/home"))


@dataclass(frozen=True)
class ExecutionRequest:
    """Pedido tipado. `argv` e `command` são mutuamente exclusivos.

    `network` não é um booleano: "none" é o default; "loopback" é a excepção
    local já existente; "trusted_worker" é reservado ao worker de jobs, que é
    código de controlo do LUNA e não execução arbitrária de uma task.
    """

    cwd: Path
    argv: tuple[str, ...] = ()
    command: str = ""
    env: Mapping[str, str] = field(default_factory=dict)
    env_is_complete: bool = False   # True: não volta a herdar os.environ
    network: str = "none"
    protected: tuple[Path, ...] = ()
    writable_roots: tuple[Path, ...] = ()
    timeout: int = 120
    memory_mb: int = 0
    mode: str = "minimal"          # "minimal" | "worker"
    detached: bool = False
    purpose: str = ""
    task_id: str = ""
    tool: str = ""


@dataclass
class ExecutionResult:
    state: str                     # OK | EXIT_NONZERO | TIMEOUT | INVALID |
                                   # SANDBOX_REFUSED | SPAWN_ERROR | STARTED
    exit_code: Optional[int] = None
    signal: Optional[int] = None
    stdout: str = ""
    stderr: str = ""
    pid: Optional[int] = None
    refusal_reason: str = ""
    isolation: str = "none"
    network: str = "none"
    started_at: float = 0.0
    ended_at: float = 0.0

    @property
    def ok(self) -> bool:
        return self.state == "OK"


def _tail(f, limit: int) -> str:
    size = f.seek(0, os.SEEK_END)
    f.seek(max(0, size - limit))
    return f.read().decode("utf-8", "replace")


def _validate(req: ExecutionRequest) -> str:
    if bool(req.argv) == bool(req.command):
        return "exactamente um de argv/command é obrigatório"
    if req.argv and (not all(isinstance(a, str) and a for a in req.argv)
                     or "\x00" in "".join(req.argv)):
        return "argv inválido"
    if req.command and "\x00" in req.command:
        return "command inválido"
    if req.network not in _ALLOWED_NETWORK:
        return f"network inválido: {req.network!r}"
    if req.network == "trusted_worker" and req.mode != "worker":
        return "network=trusted_worker exige mode=worker"
    if req.network == "sectool" and req.mode != "sectool":
        return "network=sectool exige mode=sectool"
    if req.mode not in ("minimal", "worker", "sectool"):
        return f"mode inválido: {req.mode!r}"
    cwd = Path(req.cwd)
    if not cwd.is_absolute() or not cwd.is_dir():
        return f"cwd inválido: {cwd}"
    if cwd == Path("/"):
        return "cwd não pode ser a raiz"
    for root in req.writable_roots:
        r = Path(root)
        if not r.is_absolute() or not r.exists() or not r.is_dir():
            return f"writable_root inválido: {r}"
        if r in _FORBIDDEN_WRITE_ROOTS:
            return f"writable_root proibido: {r}"
        if r == Path.home():
            return "writable_root não pode ser HOME"
    if not req.detached and req.timeout <= 0:
        return "timeout deve ser positivo"
    return ""


def _sandbox(req: ExecutionRequest, cmd: str) -> tuple[Optional[list[str]], str]:
    """Constrói o argv do bwrap. Nunca devolve um argv sem isolamento."""
    from . import tools

    if not tools._sandbox_disponivel():
        return None, (f"isolamento indisponível ({tools._SANDBOX_PROBE_REASON}); "
                      f"execução recusada (fail-closed)")
    cwd = Path(req.cwd)
    protected = tuple(Path(p) for p in req.protected)
    writable = tuple(Path(p) for p in req.writable_roots)
    # Sem writable_roots extra, reutiliza a fronteira P0-B já provada.
    if not writable:
        return tools._confine(cmd, cwd, protected,
                              network=req.network in ("loopback", "trusted_worker",
                                                      "sectool"))
    exe = shutil.which("bwrap")
    if not exe:
        return None, "bwrap indisponível; execução recusada (fail-closed)"
    network = req.network in ("loopback", "trusted_worker", "sectool")
    flags = tools._bwrap_base(exe, network=network)
    if req.detached:
        # O worker de jobs tem de sobreviver ao processo que o lança; o
        # --die-with-parent do run não se aplica.
        try:
            flags.remove("--die-with-parent")
        except ValueError:
            pass
    # Root é ro; só os roots explicitamente autorizados são rw. O cwd é sempre
    # rw para a ferramenta poder escrever no workspace.
    mounted = set()
    for root in writable + (cwd,):
        if root in mounted:
            continue
        mounted.add(root)
        flags += ["--bind", str(root), str(root)]
    flags += tools._protect_flags(cwd, protected)
    flags += tools._cred_blanks()
    flags += ["--chdir", str(cwd)]
    if req.command:
        flags += ["/bin/bash", "-c", req.command]
    else:
        flags += list(req.argv)
    return flags, ""


def execute(req: ExecutionRequest) -> ExecutionResult:
    """Executa uma spec validada; recusa sem sandbox antes de qualquer spawn."""
    started = time.monotonic()
    invalid = _validate(req)
    if invalid:
        return ExecutionResult(state="INVALID", refusal_reason=invalid,
                               network=req.network, started_at=started,
                               ended_at=time.monotonic())
    cmd = req.command or shlex.join(req.argv)
    sbox, recusa = _sandbox(req, cmd)
    if recusa or sbox is None:
        return ExecutionResult(state="SANDBOX_REFUSED",
                               refusal_reason=recusa or "sem sandbox",
                               network=req.network, started_at=started,
                               ended_at=time.monotonic())
    from . import tools

    cwd = Path(req.cwd)
    marker = f"luna-exec/{uuid.uuid4().hex}"
    timeout = req.timeout if req.timeout > 0 else 86400
    limites = tools._limites_do_passo(timeout, req.memory_mb)
    base = (dict(req.env) if req.env_is_complete
            else {**os.environ, **dict(req.env)})
    base["LUNA_RUN"] = marker
    if req.mode in ("worker", "sectool"):
        env = tools._sandbox_env(base, minimal=False)
    else:
        env = tools._sandbox_env(base, minimal=True)
    env["LUNA_RUN"] = marker
    env.setdefault("PATH", os.defpath)
    if req.mode != "worker":
        env["TMPDIR"] = str(cwd)
    preexec = tools._preexec_run(
        limites["nproc"], timeout=timeout,
        mem_bytes=limites["mem_bytes"],
        fsize_bytes=limites["fsize_bytes"],
        cpu_seconds=limites["cpu_seconds"],
        pdeathsig=not req.detached)
    try:
        if req.detached:
            p = subprocess.Popen(
                sbox, cwd=str(cwd), env=env, stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                close_fds=True, preexec_fn=preexec, start_new_session=True)
            return ExecutionResult(
                state="STARTED", pid=p.pid, isolation=tools._sandbox_reason(),
                network=req.network, started_at=started,
                ended_at=time.monotonic())
        with tempfile.TemporaryFile() as fout, tempfile.TemporaryFile() as ferr:
            p = subprocess.Popen(
                sbox, cwd=str(cwd), env=env, stdin=subprocess.DEVNULL,
                stdout=fout, stderr=ferr, close_fds=True,
                preexec_fn=preexec, start_new_session=True)
            limite = time.monotonic() + timeout
            timed_out = False
            try:
                while True:
                    restante = max(0.0, limite - time.monotonic())
                    try:
                        p.wait(timeout=min(0.2, restante))
                        break
                    except subprocess.TimeoutExpired:
                        if time.monotonic() >= limite:
                            timed_out = True
                            break
            finally:
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                tools._mata_marcados(marker)
                try:
                    p.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    pass
            out = _tail(fout, 8000)
            err = _tail(ferr, 4000)
            if timed_out:
                return ExecutionResult(
                    state="TIMEOUT", exit_code=p.returncode, stdout=out,
                    stderr=err, isolation=tools._sandbox_reason(),
                    network=req.network, started_at=started,
                    ended_at=time.monotonic())
            state = "OK" if p.returncode == 0 else "EXIT_NONZERO"
            return ExecutionResult(
                state=state, exit_code=p.returncode, stdout=out, stderr=err,
                isolation=tools._sandbox_reason(), network=req.network,
                started_at=started, ended_at=time.monotonic())
    except (OSError, subprocess.SubprocessError) as e:
        return ExecutionResult(
            state="SPAWN_ERROR", refusal_reason=f"{type(e).__name__}: {e}",
            isolation=tools._sandbox_reason(), network=req.network,
            started_at=started, ended_at=time.monotonic())
