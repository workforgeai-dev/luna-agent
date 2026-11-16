"""P1-A: root filesystem mínima e sandbox bwrap para servidores MCP.

Não usa `ro-bind / /`. A root é construída com mounts explícitos: runtime
read-only, /etc mínimo, /proc/dev/tmp/run privados, HOME privado, workspace
explícito e mounts do operador. Tudo o que não está na lista não existe dentro
do servidor.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from .. import state_boundary

BWRAP = "bwrap"
RUNTIME_DIRS = ("/usr", "/bin", "/lib", "/lib64", "/sbin", "/usr/local")
ETC_DIRS = ("/etc/ssl", "/etc/ca-certificates")
ETC_FILES = ("/etc/hosts", "/etc/nsswitch.conf", "/etc/passwd", "/etc/group",
             "/etc/ld.so.cache", "/etc/localtime")
RESERVED_DESTS = ("/", "/proc", "/dev", "/tmp", "/run", "/home", "/workspace",
                  "/etc", "/usr", "/bin", "/lib", "/lib64", "/sbin", "/root", "/var")
TRUSTED_COMMAND_ROOTS = (Path.home() / "ai" / "mcp" / "servers",)
_SENSITIVE = tuple(Path.home() / r for r in (
    ".ssh", ".aws", ".gnupg", ".config", ".local", ".codex", ".claude",
    ".kube", ".docker", ".password-store")) + (Path("/etc"), Path("/root"))


class SandboxError(RuntimeError):
    pass


@dataclass(frozen=True)
class Mount:
    source: Path
    dest: str
    mode: str = "ro"          # ro | rw

    def flags(self) -> list[str]:
        if self.mode not in ("ro", "rw"):
            raise SandboxError(f"modo de mount inválido: {self.mode}")
        return ["--ro-bind" if self.mode == "ro" else "--bind",
                str(self.source), self.dest]


def _parents(dest: str) -> list[str]:
    """Diretórios pai de um destino absoluto, do topo para baixo."""
    parts = [p for p in Path(dest).parts if p != "/"]
    return [str(Path("/") / Path(*parts[:i])) for i in range(1, len(parts))]


def _ensure_parents(args: list[str], dest: str, created: set[str]) -> None:
    for d in _parents(dest):
        if d not in created:
            args += ["--dir", d]
            created.add(d)


def _mount_file(args: list[str], p: Path, created: set[str], mode: str = "ro") -> None:
    if not p.is_file():
        raise SandboxError(f"mount de ficheiro inexistente: {p}")
    _ensure_parents(args, str(p), created)
    args += ["--ro-bind" if mode == "ro" else "--bind", str(p), str(p)]


def parse_mounts(raw) -> tuple[Mount, ...]:
    """Valida mounts do overlay. Qualquer ambiguidade é erro de configuração."""
    if not raw:
        return ()
    if not isinstance(raw, list):
        raise SandboxError("mounts deve ser uma lista")
    out: list[Mount] = []
    for i, item in enumerate(raw):
        if not isinstance(item, dict):
            raise SandboxError(f"mounts[{i}] deve ser um objecto")
        src, dst = item.get("source"), item.get("dest")
        mode = item.get("mode", "ro")
        if not isinstance(src, str) or not isinstance(dst, str):
            raise SandboxError(f"mounts[{i}] source/dest devem ser strings")
        if not os.path.isabs(src) or not os.path.isabs(dst):
            raise SandboxError(f"mounts[{i}] source/dest têm de ser absolutos")
        if os.path.normpath(dst) != dst or ".." in Path(dst).parts or dst == "/":
            raise SandboxError(f"mounts[{i}] dest não normalizado: {dst}")
        if os.path.normpath(src) != src or src == "/":
            raise SandboxError(f"mounts[{i}] source inválido: {src}")
        if any(dst == r or dst.startswith(r + "/") for r in RESERVED_DESTS):
            raise SandboxError(f"mounts[{i}] dest reservado: {dst}")
        if mode not in ("ro", "rw"):
            raise SandboxError(f"mounts[{i}] mode inválido: {mode}")
        p = Path(src).resolve()
        if not p.exists():
            raise SandboxError(f"mounts[{i}] source inexistente: {src}")
        if p == Path("/") or any(str(p) == str(r) or str(p).startswith(str(r) + "/") for r in _SENSITIVE):
            raise SandboxError(f"mounts[{i}] source sensível/root recusado: {src}")
        out.append(Mount(p, dst, mode))
    return tuple(out)


def _auto_file_mounts(command: list[str], args: list[str], created: set[str],
                      explicit: set[str] = frozenset(),
                      include_args: bool = True) -> None:
    """Scripts/binários em caminhos privados do host: bind só do ficheiro.

    Nunca se faz bind do directório pai (poderia conter outros ficheiros);
    cria-se a árvore de directórios vazia e monta-se o ficheiro. O operador
    continua a poder declarar mounts explícitos para dependências.
    """
    tokens = [command[0], *command[1:]] if include_args else [command[0]]
    for token in tokens:
        if not token.startswith("/"):
            continue
        # resolve ANTES de decidir: /trusted/../../.ssh e symlinks contam
        p = Path(token).resolve()
        if not p.is_file():
            continue
        if state_boundary.is_under_state(p):
            raise SandboxError(f"auto-mount de caminho no state root recusado: {p}")
        # Um mount explícito já cobre este caminho (ex.: tool dir do docling).
        # Não confundir com tmpfs base como /tmp: esses NÃO montam ficheiros.
        if any(str(p) == c or str(p).startswith(c + "/") for c in explicit):
            continue
        if any(str(p).startswith(prefix + "/") for prefix in RUNTIME_DIRS):
            continue
        trusted = any(str(p).startswith(str(r) + "/") for r in TRUSTED_COMMAND_ROOTS)
        sensitive = any(str(p).startswith(str(r) + "/") for r in _SENSITIVE)
        if sensitive and not trusted:
            raise SandboxError(f"auto-mount recusado em caminho sensível: {p}")
        _mount_file(args, p, created)


def effective_command(command: list[str], mounts: tuple[Mount, ...] = ()) -> list[str]:
    """O comando que o sandbox executa de facto (cópia; não altera `command`).

    bwrap execvp não segue o symlink /usr/bin/python3 neste root mínimo;
    resolve-se o executável real (ex.: python3.14) antes de o entregar.
    Um executável dentro de um mount explícito (ex.: venv/bin/python) tem de
    conservar o path: resolver o symlink para /usr/bin perdia o pyvenv.cfg
    e, com ele, o site-packages do venv. Usado tanto por `build_argv` como
    pelo wrapper de rede (`LUNA_MCP_ARGV`), para os dois caminhos coincidirem."""
    argv0 = command[0]
    resolved = shutil.which(argv0) or argv0
    explicit_bin = any(
        str(Path(argv0).absolute()) == str(Path(m.source).resolve())
        or str(Path(argv0).absolute()).startswith(str(Path(m.source).resolve()) + "/")
        for m in mounts)
    if not explicit_bin and os.path.isabs(resolved) and Path(resolved).is_file():
        return [str(Path(resolved).resolve()), *command[1:]]
    return list(command)


def build_argv(command: list[str], *, cwd: Path, workspace_mode: str = "rw",
               mounts: tuple[Mount, ...] = (), egress_socket: Optional[Path] = None,
               network: bool = False,
               protected: tuple[Path, ...] = (),
               die_with_parent: bool = True,
               auto_mount_args: bool = True,
               isolate_net: bool = True,
               workspace_source: Optional[Path] = None,
               allow_state_mounts: bool = False) -> list[str]:
    """argv bwrap completo. Levanta SandboxError se não for possível isolar."""
    exe = shutil.which(BWRAP)
    if not exe:
        raise SandboxError("bubblewrap (bwrap) indisponível")
    if not cwd.is_dir():
        raise SandboxError(f"workspace inexistente: {cwd}")
    if workspace_source is None:
        raise SandboxError("workspace_source privado obrigatório; bind direto do cwd recusado")
    ws_source = Path(workspace_source).resolve()
    if not ws_source.is_dir():
        raise SandboxError(f"workspace de execução inexistente: {ws_source}")
    home = Path.home().resolve()
    rcwd = cwd.resolve()
    try:
        state_boundary.assert_allowed(cwd)
        state_boundary.assert_allowed(ws_source)
        # F1.2: mounts explícitos são validados antes de qualquer spawn.
        for m in mounts:
            reason = state_boundary.denial_reason(m.source, allow_projects=False)
            if reason and not allow_state_mounts:
                raise SandboxError(f"mount source no state root recusado: {reason}")
    except state_boundary.StateBoundaryError as e:
        raise SandboxError(f"fronteira de state root: {e}") from e
    if rcwd == Path("/") or rcwd == home or rcwd in home.parents:
        raise SandboxError("workspace não pode ser /, HOME ou seu ascendente")
    command = effective_command(command, mounts)
    if workspace_mode not in ("ro", "rw"):
        raise SandboxError(f"workspace_mode inválido: {workspace_mode}")
    args: list[str] = [exe, "--unshare-user", "--unshare-pid", "--unshare-ipc",
                      "--unshare-uts", "--hostname", "luna-sandbox"]
    if isolate_net:
        args.append("--unshare-net")
    if die_with_parent:
        args.append("--die-with-parent")
    args += [
                      "--new-session", "--proc", "/proc", "--dev", "/dev",
                      "--tmpfs", "/tmp", "--tmpfs", "/run",
                      "--dir", "/home", "--tmpfs", "/home/luna",
                      "--dir", "/run/luna", "--dir", "/etc"]
    created = {"/home", "/home/luna", "/etc", "/run", "/tmp"}
    # runtime read-only
    for d in RUNTIME_DIRS:
        if Path(d).is_dir():
            args += ["--ro-bind", d, d]
    for d in ETC_DIRS:
        if Path(d).is_dir():
            args += ["--ro-bind", d, d]
    for f in ETC_FILES:
        if Path(f).is_file():
            args += ["--ro-bind", f, f]
    # ponto de montagem do workspace; o bind em si vem depois do remount-ro
    args += ["--dir", "/workspace"]
    created.add("/workspace")
    # mounts explícitos do operador
    for m in mounts:
        if m.dest in created or m.dest == "/workspace":
            raise SandboxError(f"mount dest duplicado/reservado: {m.dest}")
        _ensure_parents(args, m.dest, created)
        args += m.flags()
        created.add(m.dest)
    # binários/scripts em caminhos privados (só o ficheiro)
    _auto_file_mounts(command, args, created, {m.dest for m in mounts},
                      include_args=auto_mount_args)
    # A root é read-only; /tmp e /run são tmpfs privados e o workspace é um
    # bind explícito posterior. Sem isto, /etc e a própria root eram graváveis.
    args += ["--remount-ro", "/"]
    args += ["--ro-bind" if workspace_mode == "ro" else "--bind",
             str(ws_source), "/workspace"]
    # Estado interno sob o workspace: nunca remontar o caminho real. A cópia
    # privada (`workspace_source`) já exclui `protected`; sem cópia, um cwd
    # ancestral de protected é recusado em vez de expor o state real (F1).
    created.add("/workspace")
    for p in protected:
        p = Path(p).resolve()
        root = cwd.resolve()
        if p == root or root in p.parents:
            if workspace_source is None or ws_source == root:
                raise SandboxError(
                    "cwd ancestral de caminho protegido sem cópia privada "
                    "distinta; execução recusada")
    # socket do proxy de egress: fica dentro do /run privado
    if egress_socket is not None:
        if not egress_socket.is_socket():
            raise SandboxError(f"socket de egress inexistente: {egress_socket}")
        args += ["--dir", "/run/luna-egress"]
        args += ["--ro-bind", str(egress_socket), "/run/luna-egress/proxy.sock"]
        created.add("/run/luna-egress")
    # setup de rede (loopback) + relay antes do servidor; caps só durante o setup
    if network:
        if egress_socket is None:
            raise SandboxError("network=true sem socket de egress")
        args += ["--uid", "0", "--gid", "0",
                 "--cap-add", "CAP_NET_ADMIN", "--cap-add", "CAP_SETPCAP"]
    args += ["--chdir", "/workspace"]
    if network:
        args += ["/bin/sh", "-c", _NET_WRAPPER, "luna-mcp-net"]
    args += command
    return args


# O wrapper corre como root no userns. Só ele tem CAP_NET_ADMIN/CAP_SETPCAP;
# depois de subir `lo`, `setpriv` larga todas as caps antes do relay/servidor.
_NET_WRAPPER = (
    "ip link set lo up 2>/dev/null || exit 71\n"
    "exec setpriv --bounding-set=-all --inh-caps=-all --ambient-caps=-all "
    "/bin/sh -c 'python3 -c \"$LUNA_RELAY_CODE\" & "
    "i=0; while [ ! -f \"$LUNA_RELAY_READY\" ]; do "
    "i=$((i+1)); [ $i -ge ${LUNA_RELAY_READY_TICKS:-100} ] && exit 72; "
    "sleep 0.05; done; "
    "exec python3 -c \"$LUNA_SERVER_CODE\"'\n"
)

RELAY_CODE = r'''
import json, os, socket, threading
path = os.environ["LUNA_EGRESS_SOCKET"]
port = int(os.environ.get("LUNA_EGRESS_PORT", "18080"))
srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
srv.bind(("127.0.0.1", port)); srv.listen(32)
ready = os.environ.get("LUNA_RELAY_READY", "/run/luna-egress-relay.ready")
with open(ready, "w") as fh:
    fh.write("1")

def pump(src, dst):
    try:
        while True:
            b = src.recv(65536)
            if not b: break
            dst.sendall(b)
    except OSError:
        pass
    finally:
        for s in (src, dst):
            try: s.close()
            except OSError: pass

def handle(c):
    u = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        u.connect(path)
    except OSError:
        c.close(); return
    threading.Thread(target=pump, args=(c, u), daemon=True).start()
    pump(u, c)

while True:
    c, _ = srv.accept()
    threading.Thread(target=handle, args=(c,), daemon=True).start()
'''

SERVER_CODE = (
    "import json,os; a=json.loads(os.environ['LUNA_MCP_ARGV']); "
    "os.execvpe(a[0], a, os.environ)"
)


def env_for_sandbox(network: bool, egress: bool) -> dict:
    env = {"HOME": "/home/luna", "TMPDIR": "/tmp",
           "XDG_RUNTIME_DIR": "/run/luna", "PATH": "/usr/local/bin:/usr/bin:/bin"}
    if network and egress:
        env.update({
            "LUNA_EGRESS_SOCKET": "/run/luna-egress/proxy.sock",
            "LUNA_EGRESS_PORT": "18080",
            "LUNA_RELAY_READY": "/run/luna-egress-relay.ready",
            "LUNA_RELAY_READY_TICKS": "100",
            "LUNA_RELAY_CODE": RELAY_CODE,
            "LUNA_SERVER_CODE": SERVER_CODE,
            "HTTP_PROXY": "http://127.0.0.1:18080",
            "HTTPS_PROXY": "http://127.0.0.1:18080",
            "ALL_PROXY": "http://127.0.0.1:18080",
            "http_proxy": "http://127.0.0.1:18080",
            "https_proxy": "http://127.0.0.1:18080",
            "all_proxy": "http://127.0.0.1:18080",
            "NO_PROXY": "", "no_proxy": "",
        })
    return env


def probe() -> tuple[bool, str]:
    """Sonda real: root sem /etc/shadow e sem /home do host, /proc próprio e
    netns sem rotas. Exige sentinela para não aceitar um bwrap falso."""
    exe = shutil.which(BWRAP)
    if not exe:
        return False, "bubblewrap indisponível"
    code = (
        "import os,sys\n"
        "if os.path.exists('/etc/shadow'): sys.exit(3)\n"
        "if os.path.exists('/home/elromeu'): sys.exit(4)\n"
        "if open('/proc/net/route').read().splitlines()[1:]: sys.exit(5)\n"
        "if os.path.exists('/workspace'): sys.exit(6)\n"
        "print('LUNA_P1A_OK')\n")
    try:
        r = subprocess.run([exe, "--unshare-user", "--unshare-pid", "--unshare-ipc",
                            "--unshare-uts", "--unshare-net", "--die-with-parent",
                            "--new-session", "--proc", "/proc", "--dev", "/dev",
                            "--tmpfs", "/tmp", "--tmpfs", "/run", "--dir", "/home",
                            "--dir", "/etc", "--ro-bind", "/usr", "/usr",
                            "--ro-bind", "/bin", "/bin", "--ro-bind", "/lib", "/lib",
                            "--ro-bind", "/lib64", "/lib64",
                            str(Path(shutil.which("python3") or "/usr/bin/python3").resolve()),
                            "-c", code],
                           capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError) as e:
        return False, f"sonda bwrap não arrancou: {type(e).__name__}"
    if r.returncode == 0 and "LUNA_P1A_OK" in (r.stdout or ""):
        return True, "bwrap root mínima verificada"
    return False, f"sonda bwrap falhou (rc={r.returncode})"
