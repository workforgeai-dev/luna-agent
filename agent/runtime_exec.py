"""P1-C Fase 1: executor central fail-closed.

Este módulo é o único ponto novo que pode criar processos não confiáveis.
Reutiliza a root mínima e a fronteira bwrap do MCP/P0-B (env allowlist,
RLIMIT, mounts explícitos) e acrescenta um contrato explícito para que media,
docling e jobs não voltem a chamar `subprocess` directamente.

Não é uma segunda autoridade: a policy/scope decide e emite uma
`ExecutionLease` opaca para perfis privilegiados (rede/worker/sectool). O
executor verifica a lease e o isolamento antes de qualquer preparação; sem
lease válida ou sem bwrap devolve `SANDBOX_REFUSED` e não arranca processo.
"""
from __future__ import annotations

import os
import secrets
import shlex
import signal
import subprocess
import tempfile
import threading
import contextvars
import hashlib
import json
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping, Optional

from . import state_boundary
from .workspace_guard import WorkspaceError, roots_from_env, validate_workspace

_ALLOWED_NETWORK = frozenset({"none", "proxy"})
# Credenciais e configuração pessoal nunca são montadas só porque uma tool as
# pediu como root de leitura. As excepções internas (venv, cache do docling)
# não passam por estes prefixos.
_FORBIDDEN_READ_ROOTS = tuple(
    Path.home() / x for x in (
        ".ssh", ".aws", ".gnupg", ".config", ".codex", ".claude", ".kube",
        ".docker", ".password-store")) + (
    Path("/root"), Path("/etc"), Path("/proc"), Path("/sys"), Path("/dev"),
    Path("/run"))


def _under(path: Path, roots) -> bool:
    return any(path == r or r in path.parents for r in roots)


@dataclass(frozen=True)
class ExecutionLease:
    """Autorização opaca, emitida pelo controlador central.

    Não é uma segunda policy: é a prova de que a decisão já foi tomada. O
    registry é process-local; um caller externo não constrói um lease válido.
    """
    lease_id: str
    task_id: str
    tool: str
    network: str          # "none" | "proxy"
    privileged: bool
    expires_at: float
    args_hash: str = ""
    workspace: str = ""
    egress_hosts: tuple[str, ...] = ()
    egress_ports: tuple[int, ...] = ()
    allow_loopback: bool = False
    writable_roots: tuple[str, ...] = ()
    readonly_roots: tuple[str, ...] = ()
    request_hash: str = ""
    revoked: bool = False
    used: bool = False
    uses_left: int = 1


_LEASES: dict[str, ExecutionLease] = {}
_LEASES_LOCK = threading.Lock()
_CURRENT_LEASE: contextvars.ContextVar[str] = contextvars.ContextVar(
    "luna_execution_lease", default="")
_CURRENT_TASK: contextvars.ContextVar[str] = contextvars.ContextVar(
    "luna_execution_task", default="")
_CURRENT_TOOL: contextvars.ContextVar[str] = contextvars.ContextVar(
    "luna_execution_tool", default="")
_TEST_LEASE_MODE = False


def issue_lease(*, task_id: str = "", tool: str = "", network: str = "none",
                privileged: bool = False, ttl: float = 300.0,
                args_hash: str = "", workspace: str = "",
                egress_hosts: tuple[str, ...] = (),
                egress_ports: tuple[int, ...] = (),
                allow_loopback: bool = False,
                writable_roots: tuple[str, ...] = (),
                readonly_roots: tuple[str, ...] = (),
                max_uses: int = 1) -> str:
    if network not in _ALLOWED_NETWORK:
        raise ValueError(f"network inválido para lease: {network!r}")
    token = secrets.token_urlsafe(24)
    lease = ExecutionLease(
        lease_id=token, task_id=task_id or "*", tool=tool or "*",
        network=network, privileged=bool(privileged),
        expires_at=time.monotonic() + max(1.0, ttl),
        args_hash=args_hash, workspace=workspace,
        egress_hosts=tuple(egress_hosts), egress_ports=tuple(egress_ports),
        allow_loopback=bool(allow_loopback),
        writable_roots=tuple(writable_roots),
        readonly_roots=tuple(readonly_roots),
        uses_left=max(1, int(max_uses)))
    with _LEASES_LOCK:
        _LEASES[token] = lease
    return token


def args_hash(args) -> str:
    """Hash estável dos argumentos autorizados (não substitui a policy)."""
    try:
        raw = json.dumps(args, sort_keys=True, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        raw = repr(args)
    return hashlib.sha256(raw.encode("utf-8", "replace")).hexdigest()


def request_fingerprint(req: "ExecutionRequest") -> str:
    """Identidade canónica da execução efectiva, não do pedido declarado."""
    def paths(values):
        out = []
        for value in values:
            try:
                out.append(str(Path(value).expanduser().resolve()))
            except (OSError, ValueError):
                out.append(str(value))
        return tuple(sorted(out))
    return args_hash({
        "cwd": str(Path(req.cwd).expanduser().resolve()),
        "argv": list(req.argv), "command": req.command,
        "params": dict(req.params),
        "workspace": req.workspace,
        "workspace_roots": paths(req.workspace_roots),
        "state_roots": paths(req.state_roots),
        "protected": paths(req.protected),
        "writable_roots": paths(req.writable_roots),
        "readonly_roots": paths(req.readonly_roots),
        "network": req.network, "tool": req.tool, "task_id": req.task_id,
        "mode": req.mode, "purpose": req.purpose,
        "egress_hosts": list(req.egress_hosts),
        "egress_ports": list(req.egress_ports),
        "allow_loopback": req.allow_loopback,
    })


def bind_lease_request(lease_id: str, req: "ExecutionRequest") -> str:
    """Liga a lease aos campos efectivos antes da execução.

    O primeiro binding é feito pelo executor; bindings posteriores só podem
    repetir a mesma identidade. O chamador nunca fornece este hash.
    """
    if not lease_id:
        return "lease de execução ausente"
    fingerprint = request_fingerprint(req)
    with _LEASES_LOCK:
        lease = _LEASES.get(lease_id)
        if lease is None:
            return "lease de execução inválida"
        if lease.revoked:
            return "lease revogada"
        # Sem args_hash a lease não tem contrato de argumentos (ex.: leases
        # internas de validação); continua limitada por task/tool/workspace.
        if not lease.args_hash:
            return ""
        if lease.request_hash and lease.request_hash != fingerprint:
            return "lease de execução diferente"
        _LEASES[lease_id] = ExecutionLease(
            **{**lease.__dict__, "request_hash": fingerprint})
    return ""


def current_lease() -> str:
    return _CURRENT_LEASE.get()


def current_task() -> str:
    return _CURRENT_TASK.get()


def current_tool() -> str:
    return _CURRENT_TOOL.get()


def _enable_test_leases() -> None:
    """Só testes: fallback explícito, nunca ativado por pytest/sys.modules."""
    global _TEST_LEASE_MODE
    _TEST_LEASE_MODE = True


def _disable_test_leases() -> None:
    global _TEST_LEASE_MODE
    _TEST_LEASE_MODE = False


def _test_lease_mode() -> bool:
    return _TEST_LEASE_MODE


def check_current_lease(*, tool: str = "") -> str:
    """Valida a lease ambiente sem a consumir (para spawns externos ao
    RuntimeExecutor, como MCP). Devolve motivo de recusa ou ""."""
    lid = current_lease()
    if not lid:
        return "lease de execução ausente"
    with _LEASES_LOCK:
        lease = _LEASES.get(lid)
    if lease is None:
        return "lease de execução inválida"
    if lease.revoked:
        return "lease revogada"
    if lease.expires_at < time.monotonic():
        return "lease expirada"
    if tool and lease.tool not in ("*", tool):
        return "lease de outra tool"
    return ""


def consume_current_lease(*, tool: Optional[str] = None,
                          task_id: Optional[str] = None,
                          network: str = "none", args_hash: str = "",
                          workspace: str = "") -> str:
    """Valida e consome a lease ambiente atomicamente.

    Usado por caminhos que não passam pelo RuntimeExecutor (MCP). A utilização
    é consumida ANTES do spawn; uma falha de spawn não devolve a autorização.
    """
    lid = current_lease()
    if not lid:
        return "lease de execução ausente"
    with _LEASES_LOCK:
        lease = _LEASES.get(lid)
        if lease is None:
            return "lease de execução inválida"
        if lease.revoked:
            return "lease revogada"
        if lease.expires_at < time.monotonic():
            return "lease expirada"
        if lease.uses_left <= 0:
            return "lease reutilizada"
        rank = {"none": 0, "proxy": 2}
        if rank.get(lease.network, 99) < rank.get(network, 99):
            return "lease com perfil de rede diferente"
        if network != "none" and not lease.privileged:
            return "lease não autoriza perfil privilegiado"
        effective_task = current_task() if task_id is None else task_id
        effective_tool = current_tool() if tool is None else tool
        if lease.task_id != "*" and (not effective_task or lease.task_id != effective_task):
            return "lease de outra task"
        if lease.tool != "*" and (not effective_tool or lease.tool != effective_tool):
            return "lease de outra tool"
        if lease.workspace and lease.workspace != workspace:
            return "lease de outro workspace"
        if lease.args_hash:
            if not args_hash:
                return "lease sem argumentos vinculados"
            if lease.args_hash != args_hash:
                return "lease com argumentos diferentes"
        _LEASES[lid] = ExecutionLease(
            **{**lease.__dict__, "uses_left": lease.uses_left - 1,
               "used": True})
    return ""


class lease_context:
    """Contexto explícito e local ao thread para leases de tools/validação.

    Não é prova de autorização: o executor volta a validar o registry. Serve
    para propagar a lease emitida pelo runtime até ao ponto de execução.
    """

    def __init__(self, lease_id: str, *, task_id: str = "", tool: str = ""):
        self.lease_id = lease_id
        self.task_id = task_id
        self.tool = tool
        self._token = self._task_token = self._tool_token = None

    def __enter__(self):
        self._token = _CURRENT_LEASE.set(self.lease_id)
        self._task_token = _CURRENT_TASK.set(self.task_id)
        self._tool_token = _CURRENT_TOOL.set(self.tool)
        return self

    def __exit__(self, *exc):
        if self._token is not None:
            _CURRENT_LEASE.reset(self._token)
        if self._task_token is not None:
            _CURRENT_TASK.reset(self._task_token)
        if self._tool_token is not None:
            _CURRENT_TOOL.reset(self._tool_token)


def revoke_lease(lease_id: str) -> None:
    with _LEASES_LOCK:
        old = _LEASES.get(lease_id)
        if old is not None:
            _LEASES[lease_id] = ExecutionLease(
                **{**old.__dict__, "revoked": True})


def _verify_lease(req: "ExecutionRequest") -> str:
    if not req.lease_id:
        return "lease de execução ausente"
    with _LEASES_LOCK:
        lease = _LEASES.get(req.lease_id)
    if lease is None:
        return "lease de execução inválida"
    if lease.revoked:
        return "lease revogada"
    if lease.expires_at < time.monotonic():
        return "lease expirada"
    if lease.request_hash and lease.request_hash != request_fingerprint(req):
        return "lease de execução diferente"
    # A lease pode ser mais restritiva do que o pedido? Não: o pedido não
    # pode exceder a lease. Uma lease proxy serve um pedido sem rede; o
    # inverso é recusado.
    rank = {"none": 0, "proxy": 2}
    if req.network == "proxy":
        if lease.network != "proxy":
            return "lease sem perfil proxy"
        if tuple(lease.egress_hosts) != tuple(req.egress_hosts) or                 tuple(lease.egress_ports) != tuple(req.egress_ports):
            return "lease com allowlist de egress diferente"
        if req.allow_loopback and not lease.allow_loopback:
            return "lease sem loopback autorizado"
    if rank.get(lease.network, 99) < rank.get(req.network, 99):
        return "lease com perfil de rede diferente"
    if (req.network != "none" or req.mode in ("worker", "sectool")) and not lease.privileged:
        return "lease não autoriza perfil privilegiado"
    if lease.task_id != "*" and (not req.task_id or lease.task_id != req.task_id):
        return "lease de outra task"
    if lease.tool != "*" and (not req.tool or lease.tool != req.tool):
        return "lease de outra tool"
    actual_workspace = str(Path(req.cwd).resolve())
    if req.workspace and str(Path(req.workspace).expanduser().resolve()) != actual_workspace:
        return "workspace declarado diferente do cwd"
    if lease.workspace:
        lease_ws = Path(lease.workspace).expanduser().resolve()
        actual = Path(actual_workspace).resolve()
        if actual != lease_ws and lease_ws not in actual.parents:
            return "lease de outro workspace"
    if lease.writable_roots or lease.readonly_roots:
        req_w = tuple(sorted(str(Path(p).resolve()) for p in req.writable_roots))
        req_r = tuple(sorted(str(Path(p).resolve()) for p in req.readonly_roots))
        if tuple(sorted(lease.writable_roots)) != req_w or tuple(sorted(lease.readonly_roots)) != req_r:
            return "lease de roots diferentes"
    if lease.args_hash:
        if req.args_hash and req.args_hash != lease.args_hash:
            return "lease com argumentos diferentes"
        if not req.params:
            return "lease sem argumentos vinculados"
        if args_hash(dict(req.params)) != lease.args_hash:
            return "lease com argumentos diferentes"
        if req.tool == "run":
            cmd = req.params.get("command")
            actual = req.command
            if not actual and len(req.argv) >= 3 and req.argv[0].rsplit("/", 1)[-1] in ("bash", "sh") \
                    and req.argv[1] == "-c":
                actual = req.argv[2]
            if not isinstance(cmd, str) or actual != cmd:
                return "lease com comando diferente"
    with _LEASES_LOCK:
        cur = _LEASES.get(req.lease_id)
        if cur is None or cur.revoked:
            return "lease revogada"
        if cur.uses_left <= 0:
            return "lease reutilizada"
        _LEASES[req.lease_id] = ExecutionLease(
            **{**cur.__dict__, "uses_left": cur.uses_left - 1,
               "used": True})
    return ""


@dataclass(frozen=True)
class ExecutionRequest:
    """Pedido tipado. `argv` e `command` são mutuamente exclusivos.

    `network` não é um booleano: "none" é o default; "proxy" é P1-B com
    allowlist explícita. O antigo perfil `loopback` directo foi removido.
    """

    cwd: Path
    argv: tuple[str, ...] = ()
    command: str = ""
    params: Mapping = field(default_factory=dict)
    env: Mapping[str, str] = field(default_factory=dict)
    env_is_complete: bool = False   # True: não volta a herdar os.environ
    network: str = "none"
    protected: tuple[Path, ...] = ()
    writable_roots: tuple[Path, ...] = ()
    readonly_roots: tuple[Path, ...] = ()
    read_only_workspace: bool = False
    timeout: int = 120
    memory_mb: int = 0
    mode: str = "minimal"          # "minimal" | "worker"
    detached: bool = False
    purpose: str = ""
    task_id: str = ""
    tool: str = ""
    run_mark: str = ""          # prefixo lógico (task id) para recuperação P0-B
    no_run_mark: bool = False    # worker de job: cgroup/kill é a autoridade
    lease_id: str = ""           # emitido pela autoridade central
    args_hash: str = ""
    workspace: str = ""
    workspace_roots: tuple[Path, ...] = ()
    state_roots: tuple[Path, ...] = ()
    egress_hosts: tuple[str, ...] = ()
    egress_ports: tuple[int, ...] = ()
    allow_loopback: bool = False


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
    workspace_conflicts: tuple[str, ...] = ()
    workspace_conflict_root: str = ""
    started_at: float = 0.0
    ended_at: float = 0.0

    @property
    def ok(self) -> bool:
        return self.state == "OK"


def _map_workspace_args(argv, cwd: Path, writable_roots=()) -> list[str]:
    """Reescreve caminhos absolutos sob o workspace para /workspace.

    A root mínima monta o cwd em /workspace; sem isto, uma ferramenta que
    recebe o caminho host (media/docling/grep) não o vê dentro do sandbox.

    Excepção deliberada: um ``writable_root`` filho do cwd (o output temporário
    do Docling) fica no caminho host, onde o mount RW explícito o torna
    escrevível. Mapeá-lo para /workspace apontava para a cópia read-only e
    produzia ``Read-only file system``. O próprio cwd continua a ser mapeado.
    """
    base = Path(cwd).resolve()
    writable = tuple(Path(r).resolve() for r in writable_roots)
    out = []
    for a in argv:
        try:
            p = Path(a)
            if p.is_absolute() and (p == base or base in p.parents):
                # Um root RW estritamente filho do workspace é montado no
                # caminho host; não o redireccionar para a cópia RO.
                if any(w != base and (p == w or w in p.parents) for w in writable):
                    out.append(a)
                    continue
                out.append("/workspace" if p == base else "/workspace/" + str(p.relative_to(base)))
            else:
                out.append(a)
        except (OSError, ValueError):
            out.append(a)
    return out


def _tail(f, limit: int) -> str:
    size = f.seek(0, os.SEEK_END)
    f.seek(max(0, size - limit))
    return f.read().decode("utf-8", "replace")


def _is_under_path(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def _allowed_read_roots(req: ExecutionRequest) -> tuple[Path, ...]:
    """Allowlist exacta de mounts RO internos (AUD-04)."""
    repo = Path(__file__).resolve().parents[1]
    home = Path.home().resolve()
    out = [
        repo,
        home / ".venv",
        home / "ai" / ".venv",
        home / ".local" / "share" / "uv" / "tools" / "docling",
        home / ".cache" / "huggingface" / "hub",
    ]
    # Raízes de workspace explicitamente autorizadas (jobs, testes de perfil).
    out.extend(Path(p).resolve() for p in (req.workspace_roots or roots_from_env()))
    # Runtime dirs já estão na root base; não precisam de Mount explícito.
    out.extend(Path(p) for p in ("/usr", "/bin", "/lib", "/lib64", "/sbin",
                                 "/usr/local"))
    return tuple(dict.fromkeys(p for p in out if p.exists()))


def _allowed_write_roots(req: ExecutionRequest) -> tuple[Path, ...]:
    """Allowlist de mounts RW. State e workspace autorizado; o output do
    docling é o único temporário adicional, identificado pelo propósito."""
    roots = []
    for p in (req.workspace_roots or roots_from_env()):
        roots.append(Path(p).resolve())
    td = Path(tempfile.gettempdir()).resolve()
    return tuple(dict.fromkeys(r for r in roots if r.exists()))


def _validate_mount_roots(req: ExecutionRequest) -> str:
    allowed_ro = _allowed_read_roots(req)
    allowed_rw = _allowed_write_roots(req)
    td = Path(tempfile.gettempdir()).resolve()
    for raw in req.readonly_roots:
        p = Path(raw).expanduser()
        if not p.is_absolute() or not p.exists() or not p.is_dir():
            return f"readonly_root inválido: {p}"
        rp = p.resolve()
        tmp = Path(tempfile.gettempdir()).resolve()
        state_root = (Path(req.state_roots[0]).resolve() if req.state_roots else
                      Path(os.environ.get("AI_STATE", str(Path.home() / "ai" / "state"))).resolve())
        state_ro_worker = (req.mode == "worker" and req.purpose == "job-worker"
                           and rp == state_root)
        if (rp == tmp or any(part.lower() == "state" for part in rp.parts)) and not state_ro_worker:
            return f"readonly_root em caminho sensível: {rp}"
        if not any(_is_under_path(rp, r) for r in allowed_ro):
            return f"readonly_root fora da allowlist: {rp}"
    for raw in req.writable_roots:
        p = Path(raw).expanduser()
        if not p.is_absolute() or not p.exists() or not p.is_dir():
            return f"writable_root inválido: {p}"
        rp = p.resolve()
        if rp == Path(tempfile.gettempdir()).resolve():
            return f"writable_root /tmp não autorizado: {rp}"
        if not any(_is_under_path(rp, r) for r in allowed_rw):
            return f"writable_root fora da allowlist: {rp}"
        # docling só pode escrever no diretório de output criado para ele.
        # O output pode ficar num temp_root autorizado (não necessariamente
        # dentro do cwd, que é read-only); tem de ser um único diretório com
        # prefixo fixo sob uma workspace root autorizada, nunca o state root.
        if str(req.purpose).startswith("docling"):
            if not (rp.name.startswith("luna-docling-")
                    and any(_is_under_path(rp.parent, r) for r in allowed_rw)):
                return f"writable_root de docling inválido: {rp}"
    return ""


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
    if req.network == "proxy":
        if not req.argv or not req.egress_hosts or not req.egress_ports:
            return "network=proxy exige argv e allowlist hosts/ports"
    if req.mode not in ("minimal", "worker", "sectool"):
        return f"mode inválido: {req.mode!r}"
    cwd = Path(req.cwd)
    if not cwd.is_absolute() or not cwd.is_dir():
        return f"cwd inválido: {cwd}"
    try:
        validate_workspace(cwd, roots=(req.workspace_roots or None),
                           state_roots=req.state_roots or None)
    except WorkspaceError as e:
        return f"workspace recusado: {e}"
    mount_err = _validate_mount_roots(req)
    if mount_err:
        return mount_err
    if not req.detached and req.timeout <= 0:
        return "timeout deve ser positivo"
    return ""


def _runtime_venv_mounts(req: ExecutionRequest) -> tuple:
    """Mount read-only do venv do próprio LUNA, só para o `run`.

    O `run` executa texto de shell que pode citar `sys.executable` (um path do
    host sob o venv do repositório), invisível na root mínima: rc=127 e nenhum
    guard exercitado. Monta-se APENAS a raiz do venv em execução (nunca o
    repositório nem a HOME), em ro e no mesmo path (pyvenv.cfg e site-packages
    mantêm a semântica de venv). Fail-closed: fora do venv, fora da allowlist
    interna (venv do repo ou ~/.venv, ~/ai/.venv), sob estado protegido, sob um
    `state` ou sob credenciais, não monta nada e o comando continua a falhar."""
    import sys
    from .mcp.sandbox import Mount
    if req.purpose != "run" or sys.prefix == sys.base_prefix:
        return ()
    venv = Path(sys.prefix).resolve()
    home = Path.home().resolve()
    internos = (Path(__file__).resolve().parents[1], home / ".venv", home / "ai" / ".venv")
    if not venv.is_dir() or not any(_is_under_path(venv, r) for r in internos):
        return ()
    if any(part.lower() == "state" for part in venv.parts) or _under(venv, _FORBIDDEN_READ_ROOTS):
        return ()
    if any(_is_under_path(venv, Path(p).resolve()) or _is_under_path(Path(p).resolve(), venv)
           for p in req.protected):
        return ()
    return (Mount(venv, str(venv), "ro"),)


def _sandbox(req: ExecutionRequest, cmd: str, workspace_source: Optional[Path] = None) -> tuple[Optional[list[str]], str]:
    """Constrói o argv do bwrap. Nunca devolve um argv sem isolamento."""
    from . import tools

    if not tools._sandbox_disponivel():
        return None, (f"isolamento indisponível ({tools._SANDBOX_PROBE_REASON}); "
                      f"execução recusada (fail-closed)")
    try:
        cwd = validate_workspace(req.cwd, roots=(req.workspace_roots or None),
                                 state_roots=req.state_roots or None)
    except WorkspaceError as e:
        return None, f"workspace recusado: {e}"
    protected = tuple(Path(p).resolve() for p in req.protected)
    writable = tuple(Path(p).resolve() for p in req.writable_roots)
    readonly = tuple(Path(p).resolve() for p in req.readonly_roots)
    if tools._is_protected(cwd, protected):
        return None, f"cwd dentro de estado protegido: {cwd}"
    for p in protected:
        if cwd in p.parents and not (cwd / p.relative_to(cwd).parts[0]).exists():
            return None, f"estado protegido ainda inexistente sob {cwd}"
    for r in readonly + writable:
        if tools._is_protected(r, protected):
            return None, f"raiz dentro de estado protegido: {r}"
    mount_err = _validate_mount_roots(req)
    if mount_err:
        return None, mount_err
    # Sem rede directa: o caminho não-proxy corre com `--unshare-net` e só o
    # P1-B, montado em `_run_proxy`, recebe o socket de egress.
    from .mcp.sandbox import Mount, build_argv
    try:
        mounts = tuple(Mount(p, str(p), "ro") for p in readonly) + tuple(
            Mount(p, str(p), "rw") for p in writable) + _runtime_venv_mounts(req)
        argv = (["/bin/bash", "-c", cmd] if req.command
                else _map_workspace_args(list(req.argv), cwd, req.writable_roots))
        sbox = build_argv(
            argv, cwd=cwd,
            workspace_mode=_workspace_mode(req),
            mounts=mounts, egress_socket=None, network=False,
            protected=protected, die_with_parent=not req.detached,
            auto_mount_args=False,
            isolate_net=True,
            workspace_source=workspace_source,
            allow_state_mounts=(req.mode == "worker"))
    except Exception as e:  # noqa: BLE001
        return None, f"root mínima indisponível: {e}"
    return sbox, ""



def _workspace_mode(req: ExecutionRequest) -> str:
    if req.read_only_workspace:
        return "ro"
    # Perfis que não devem persistir alterações acidentais.
    if req.purpose in ("docling", "tool:grep", "tool:find",
                       "tool:duckdb"):
        return "ro"
    # A validação precisa de um scratch RW (o probe de comportamento lê e
    # remove o ficheiro de segredo); o write-back é desligado separadamente.
    return "rw"


def _create_workspace(req: ExecutionRequest):
    """Cria a cópia privada P1-A2 usada como /workspace."""
    from .mcp.workspace import (WorkspaceError, WorkspaceSandbox,
                                gc_workspaces)
    # F1.2: roots centrais e explícitos são sempre excluídos da cópia,
    # independentemente de `protected` ou `state_roots` do chamador.
    protected = state_boundary.protected_roots(
        (*req.protected, *(req.state_roots or ())))
    try:
        # Recuperação de cópias abandonadas por crashes; locks activos são
        # respeitados pelo gc e nunca removidos.
        gc_workspaces(limit=20)
    except Exception:
        pass
    # Usar o caminho resolvido que passou a allowlist, não o nome fornecido:
    # um symlink trocado entre a validação e a cópia não pode mudar a origem.
    source = validate_workspace(req.cwd, roots=(req.workspace_roots or None),
                                state_roots=req.state_roots or None)
    try:
        return WorkspaceSandbox.create(
            source, _workspace_mode(req), exclude=protected,
            roots=(req.workspace_roots or None), state_roots=req.state_roots or None)
    except (OSError, WorkspaceError) as e:
        raise WorkspaceError(f"workspace privado recusado: {e}") from e


def _finish_workspace(ws, res: ExecutionResult,
                     *, sync: bool, writeback: bool = True) -> ExecutionResult:
    if getattr(ws, "mode", "rw") != "rw" or not writeback:
        sync = False
    conflicts = ws.close(sync=sync, preserve_on_conflict=True)
    if conflicts:
        res.workspace_conflicts = tuple(conflicts)
        if ws.root.exists():
            res.workspace_conflict_root = str(ws.root)
            try:
                (ws.root / ".luna-conflict").write_text("conflict\n")
            except OSError:
                pass
        res.stderr = (res.stderr + "\nworkspace conflicts: " +
                      "; ".join(conflicts))[-4000:]
        if res.state == "OK":
            res.state = "EXIT_NONZERO"
    return res


def _run_proxy(req: ExecutionRequest, started: float,
               workspace_source: Optional[Path] = None) -> ExecutionResult:
    """Executa argv dentro de bwrap com o relay P1-B e proxy allowlist."""
    from . import tools
    from .mcp.egress import EgressPolicy, EgressProxy
    from .mcp.sandbox import Mount, build_argv, env_for_sandbox

    if any(tools._is_protected(Path(p).resolve(), req.protected)
           for p in (req.cwd,)):
        return ExecutionResult(state="SANDBOX_REFUSED",
                               refusal_reason="workspace em área protegida",
                               network=req.network, started_at=started,
                               ended_at=time.monotonic())
    proxy = None
    try:
        policy = EgressPolicy(tuple(req.egress_hosts), tuple(req.egress_ports),
                              allow_loopback=bool(req.allow_loopback))
        proxy = EgressProxy(policy, server_id=req.tool or "exec")
        sock = proxy.start()
        # mounts ro ancestrais primeiro; writable children depois (state
        # dentro de repo não pode ser duplicado)
        mounts = tuple(Mount(Path(r).resolve(), str(Path(r).resolve()), "ro")
                       for r in req.readonly_roots) + tuple(
            Mount(Path(r).resolve(), str(Path(r).resolve()), "rw")
            for r in req.writable_roots) + _runtime_venv_mounts(req)
        try:
            sbox = build_argv(
                _map_workspace_args(list(req.argv), Path(req.cwd).resolve(),
                                    req.writable_roots),
                cwd=Path(req.cwd).resolve(),
                workspace_mode=_workspace_mode(req),
                mounts=mounts, egress_socket=sock, network=True,
                protected=tuple(Path(p).resolve() for p in req.protected),
                die_with_parent=not req.detached, auto_mount_args=False,
                workspace_source=workspace_source,
                allow_state_mounts=(req.mode == "worker"))
        except Exception as e:  # noqa: BLE001
            proxy.stop()
            return ExecutionResult(state="SANDBOX_REFUSED",
                                   refusal_reason=f"proxy sandbox: {e}",
                                   network=req.network, started_at=started,
                                   ended_at=time.monotonic())
        base = (dict(req.env) if req.env_is_complete
                else {**os.environ, **dict(req.env)})
        base.update(env_for_sandbox(True, True))
        base["LUNA_MCP_ARGV"] = json.dumps(list(req.argv))
        env = tools._sandbox_env(base, minimal=True)
        # O filtro minimal remove também as variáveis internas do relay; só
        # estas (geradas pelo próprio executor) voltam a entrar.
        env.update(env_for_sandbox(True, True))
        env["LUNA_MCP_ARGV"] = json.dumps(list(req.argv))
        if req.mode in ("worker", "sectool"):
            # Variáveis internas do supervisor/worker, geradas pelo control
            # plane; não vêm do modelo e são necessárias ao arranque do CLI.
            for key in ("AI_STATE", "AI_LLM_ENDPOINT", "AI_RAG", "AI_MEMORY",
                        "AI_DOCUMENTS", "AI_MCP", "AI_GOV_PRIORITY",
                        "LUNA_JOB_SUPERVISOR", "LUNA_JOB_UNIT", "LUNA_JOB_LOCK",
                        "LUNA_WORKER_HOST_CWD"):
                if key in base:
                    env[key] = base[key]
        env["PATH"] = "/usr/local/bin:/usr/bin:/bin"
        env["HOME"] = "/home/luna"
        env["TMPDIR"] = "/tmp"
        env["XDG_RUNTIME_DIR"] = "/run/luna"
        timeout = req.timeout if req.timeout > 0 else 86400
        limites = tools._limites_do_passo(timeout, req.memory_mb)
        marker = ("" if req.no_run_mark else
                  f"{(req.run_mark or req.task_id).strip() or 'luna-exec'}/{uuid.uuid4().hex}")
        if marker:
            env["LUNA_RUN"] = marker
        preexec = tools._preexec_run(
            limites["nproc"], timeout=timeout,
            mem_bytes=limites["mem_bytes"],
            fsize_bytes=limites["fsize_bytes"],
            cpu_seconds=limites["cpu_seconds"], pdeathsig=True)
        with tempfile.TemporaryFile() as fout, tempfile.TemporaryFile() as ferr:
            p = subprocess.Popen(
                sbox, cwd=str(workspace_source or Path(req.cwd).resolve()), env=env,
                stdin=subprocess.DEVNULL, stdout=fout, stderr=ferr,
                close_fds=True, preexec_fn=preexec, start_new_session=True)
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
                if marker:
                    tools._mata_marcados(marker)
                try:
                    p.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    pass
            out = _tail(fout, 8000)
            err = _tail(ferr, 4000)
        state = "TIMEOUT" if timed_out else ("OK" if p.returncode == 0 else "EXIT_NONZERO")
        return ExecutionResult(
            state=state, exit_code=p.returncode, stdout=out, stderr=err,
            isolation="bwrap-egress", network=req.network,
            started_at=started, ended_at=time.monotonic())
    except Exception as e:  # noqa: BLE001
        return ExecutionResult(state="SPAWN_ERROR",
                               refusal_reason=f"{type(e).__name__}: {e}",
                               network=req.network, started_at=started,
                               ended_at=time.monotonic())
    finally:
        if proxy is not None:
            proxy.stop()


def execute(req: ExecutionRequest) -> ExecutionResult:
    """Executa uma spec validada; recusa sem sandbox antes de qualquer spawn."""
    started = time.monotonic()
    invalid = _validate(req)
    if invalid:
        return ExecutionResult(state="INVALID", refusal_reason=invalid,
                               network=req.network, started_at=started,
                               ended_at=time.monotonic())
    bound_err = bind_lease_request(req.lease_id, req)
    if bound_err:
        return ExecutionResult(state="SANDBOX_REFUSED", refusal_reason=bound_err,
                               network=req.network, started_at=started,
                               ended_at=time.monotonic())
    lease_err = _verify_lease(req)
    if lease_err:
        return ExecutionResult(state="SANDBOX_REFUSED", refusal_reason=lease_err,
                               network=req.network, started_at=started,
                               ended_at=time.monotonic())
    workspace = None
    try:
        try:
            workspace = _create_workspace(req)
        except Exception as e:  # noqa: BLE001
            return ExecutionResult(state="SANDBOX_REFUSED",
                                   refusal_reason=f"workspace privado indisponível: {e}",
                                   network=req.network, started_at=started,
                                   ended_at=time.monotonic())
        if req.network == "proxy":
            res = _run_proxy(req, started, workspace.root)
            return _finish_workspace(
                workspace, res, sync=res.state in ("OK", "EXIT_NONZERO"),
                writeback=req.purpose not in (
                    "validation", "validation:ffprobe", "docling",
                    "tool:grep", "tool:find", "tool:duckdb"))
        cmd = req.command or shlex.join(req.argv)
        sbox, recusa = _sandbox(req, cmd, workspace.root)
        if recusa or sbox is None:
            return _finish_workspace(
                workspace,
                ExecutionResult(state="SANDBOX_REFUSED",
                                refusal_reason=recusa or "sem sandbox",
                                network=req.network, started_at=started,
                                ended_at=time.monotonic()),
                sync=False)
        from . import tools

        cwd = Path(workspace.root)
        logical = (req.run_mark or req.task_id).strip()
        marker = ("" if req.no_run_mark else
                  (f"{logical}/{uuid.uuid4().hex}" if logical
                   else f"luna-exec/{uuid.uuid4().hex}"))
        timeout = req.timeout if req.timeout > 0 else 86400
        limites = tools._limites_do_passo(timeout, req.memory_mb)
        base = (dict(req.env) if req.env_is_complete
                else {**os.environ, **dict(req.env)})
        if marker:
            base["LUNA_RUN"] = marker
        if req.mode in ("worker", "sectool"):
            env = tools._sandbox_env(base, minimal=False)
        else:
            env = tools._sandbox_env(base, minimal=True)
        if marker:
            env["LUNA_RUN"] = marker
        env["PATH"] = "/usr/local/bin:/usr/bin:/bin"
        env["HOME"] = "/home/luna"
        env["TMPDIR"] = "/tmp"
        env["XDG_RUNTIME_DIR"] = "/run/luna"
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
                return _finish_workspace(
                    workspace,
                    ExecutionResult(
                        state="STARTED", pid=p.pid, isolation=tools._sandbox_reason(),
                        network=req.network, started_at=started,
                        ended_at=time.monotonic()),
                    sync=False)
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
                    if marker:
                        tools._mata_marcados(marker)
                    try:
                        p.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        pass
                out = _tail(fout, 8000)
                err = _tail(ferr, 4000)
                if timed_out:
                    return _finish_workspace(
                        workspace,
                        ExecutionResult(
                            state="TIMEOUT", exit_code=p.returncode, stdout=out,
                            stderr=err, isolation=tools._sandbox_reason(),
                            network=req.network, started_at=started,
                            ended_at=time.monotonic()),
                        sync=False)
                state = "OK" if p.returncode == 0 else "EXIT_NONZERO"
                return _finish_workspace(
                    workspace,
                    ExecutionResult(
                        state=state, exit_code=p.returncode, stdout=out, stderr=err,
                        isolation=tools._sandbox_reason(), network=req.network,
                        started_at=started, ended_at=time.monotonic()),
                    sync=(state in ("OK", "EXIT_NONZERO")),
                    writeback=req.purpose not in (
                        "validation", "docling", "tool:grep", "tool:find",
                        "tool:duckdb"))
        except (OSError, subprocess.SubprocessError) as e:
            return _finish_workspace(
                workspace,
                ExecutionResult(
                    state="SPAWN_ERROR", refusal_reason=f"{type(e).__name__}: {e}",
                    isolation=tools._sandbox_reason(), network=req.network,
                    started_at=started, ended_at=time.monotonic()),
                sync=False)
    finally:
        # Se uma excepção inesperada ocorreu antes de _finish_workspace, a cópia
        # privada não pode ficar viva sem supervisão.
        if workspace is not None and workspace.root.exists() and workspace.lock_fd >= 0:
            try:
                workspace.close(sync=False)
            except Exception:
                pass
