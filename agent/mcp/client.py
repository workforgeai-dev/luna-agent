"""Transporte MCP stdio real (JSON-RPC 2.0, delimitado por newline).

Protocolo MCP verdadeiro, não uma aproximação:
  stdout  -> EXCLUSIVAMENTE mensagens do protocolo (uma por linha)
  stderr  -> logs do servidor (nunca misturados com o protocolo)

Segurança do spawn: argv sem shell (nunca shell=True, sem concatenação de
strings), env controlado (allowlist, definido pelo chamador), cwd controlado,
grupo de processos próprio (start_new_session) para matar descendentes.

Ciclo de vida: start -> initialize -> (tools/list, tools/call)* -> stop.
Timeouts: startup / initialize / request / shutdown. Sem retry aqui — a decisão
de repetir (só quando semanticamente seguro) é do chamador. stdlib-only.
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import threading
import time
from typing import Callable, Optional

PROTOCOL_VERSION = "2024-11-05"

# Prefixo de isolamento por namespace PID (rootless). Matar o PID 1 do namespace
# (o unshare, via --kill-child) mata TODA a árvore, incluindo netos que façam
# setsid/duplo-fork — coisa que o os.killpg sozinho não garante.
# P0-B.1: `--net` é acrescentado por omissão (rede negada); o opt-in explícito
# por servidor omite-o. `--` é acrescentado no start, depois das flags.
_UNSHARE = None
if shutil.which("unshare"):
    _UNSHARE = ["unshare", "--user", "--map-root-user", "--mount", "--pid",
                "--fork", "--kill-child"]

# P0-B.1: o netns sozinho não basta. Sem mount namespace, um servidor MCP
# alcançava /run/user/$UID/systemd/private (systemd --user) e conseguia lançar
# uma unit fora do netns = rede do host. O wrapper (corre DENTRO do unshare)
# monta tmpfs sobre /run e sobre os diretórios de socket conhecidos de /tmp.
# NÃO mascara /tmp inteiro: fixtures e scratch legítimos continuam legíveis.
_MOUNT_MASK = (
    "mount -t tmpfs none /run 2>/dev/null || exit 71\n"
    "for d in /tmp/.X11-unix /tmp/.ICE-unix /tmp/.XIM-unix /tmp/.font-unix; do\n"
    "  [ -d \"$d\" ] || continue\n"
    "  mount -t tmpfs none \"$d\" 2>/dev/null || exit 72\n"
    "done\n"
    "command -v setpriv >/dev/null 2>&1 || exit 73\n"
    "exec setpriv --bounding-set=-all --inh-caps=-all --ambient-caps=-all \"$@\"\n"
)


def _probe_rede_negada() -> tuple[bool, str]:
    """Sonda REAL do netns: arranca o MESMO `unshare` com `--net` e verifica no
    kernel que não há rotas (e que a tabela de interfaces só tem loopback down).
    Não envia pacotes para fora. Devolve (ok, motivo)."""
    if _UNSHARE is None:
        return False, "unshare indisponível"
    codigo = (
        "import sys\n"
        "try:\n"
        "    linhas = open('/proc/net/route').read().splitlines()[1:]\n"
        "    rotas = [l for l in linhas if l.strip()]\n"
        "except OSError:\n"
        "    sys.exit(4)\n"
        "if rotas:\n"
        "    sys.exit(3)\n"
        "try:\n"
        "    linhas = open('/proc/net/dev').read().splitlines()[2:]\n"
        "    nomes = [l.split(':', 1)[0].strip() for l in linhas if ':' in l]\n"
        "except OSError:\n"
        "    sys.exit(5)\n"
        "if any(n != 'lo' for n in nomes):\n"
        "    sys.exit(5)\n"
        "print('LUNA_NETNS_DENIED')\n"
        "sys.exit(0)\n")
    try:
        r = subprocess.run(_UNSHARE + ["--net", "--", "python3", "-c", codigo],
                           capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError) as e:
        return False, f"sonda netns não arrancou: {type(e).__name__}"
    if r.returncode == 0 and "LUNA_NETNS_DENIED" in (r.stdout or ""):
        return True, "netns sem rotas e sem interfaces externas"
    return False, f"sonda netns falhou (rc={r.returncode}); rede pode não estar negada"


class McpError(RuntimeError):
    pass


class McpTimeout(McpError):
    pass


class McpProcessDied(McpError):
    pass


class StdioClient:
    def __init__(self, argv: list[str], *, env: dict, cwd: Optional[str] = None,
                 stderr_cb: Optional[Callable[[str], None]] = None, isolate: bool = False,
                 network: bool = False,
                 startup_timeout: float = 10.0, init_timeout: float = 30.0,
                 request_timeout: float = 60.0, shutdown_timeout: float = 5.0):
        if not argv:
            raise McpError("argv vazio")
        self.argv = list(argv)                 # lista, nunca string -> sem shell expansion
        # P0-B: `isolate=True` é uma exigência, não uma preferência. Se o
        # mecanismo não existe ou falha no arranque, `start()` recusa (fail-
        # closed); nunca há spawn silencioso no host. `isolate=False` continua
        # a ser o opt-out explícito do operador (AI_MCP_ISOLATE=0), mas o
        # McpManager de produção recusa-o (P0-B.1).
        self.isolate = bool(isolate)
        # P0-B.1: rede do servidor. False = --net (netns sem rotas); True =
        # excepção explícita autorizada por servidor no overlay. Este valor
        # NUNCA vem de argumentos de tools, requests MCP ou conteúdo.
        self.network = bool(network)
        self.isolation = ("unshare-net" if self.isolate and not self.network
                          else "unshare-hostnet" if self.isolate else "host")
        self.isolated = False                  # ficou mesmo isolado?
        self.env = dict(env)
        self.cwd = cwd
        self.stderr_cb = stderr_cb or (lambda line: None)
        self.startup_timeout = startup_timeout
        self.init_timeout = init_timeout
        self.request_timeout = request_timeout
        self.shutdown_timeout = shutdown_timeout

        self.proc: Optional[subprocess.Popen] = None
        self._pgid: Optional[int] = None       # grupo de processos, para varrer descendentes
        self._id = 0
        self._pending: dict[int, dict] = {}    # id -> {"event":Event, "result":.., "error":..}
        self._notifications: list[dict] = []
        self._lock = threading.Lock()          # serializa escrita no stdin + _id
        self._alive = False
        self._reader: Optional[threading.Thread] = None
        self._errthread: Optional[threading.Thread] = None
        self.server_info: dict = {}
        self.capabilities: dict = {}

    # -- ciclo de vida -----------------------------------------------------
    def _spawn(self, argv) -> subprocess.Popen:
        return subprocess.Popen(
            argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, cwd=self.cwd, env=self.env,
            text=True, encoding="utf-8", bufsize=1,
            start_new_session=True,            # grupo próprio: base para matar descendentes
            close_fds=True)

    def start(self) -> None:
        if self.isolate and _UNSHARE is None:
            raise McpProcessDied(
                "isolamento MCP pedido mas `unshare` indisponível (fail-closed)")
        if self.isolate and not self.network:
            ok, motivo = _probe_rede_negada()
            if not ok:
                raise McpProcessDied(f"isolamento de rede MCP não demonstrado: {motivo}")
        if self.isolate:
            flags = list(_UNSHARE)
            if not self.network:
                flags.append("--net")
            argv = flags + ["--", "/bin/sh", "-c", _MOUNT_MASK, "luna-mcp-mount",
                            *self.argv]
        else:
            argv = self.argv
        try:
            self.proc = self._spawn(argv)
        except (OSError, ValueError) as e:
            raise McpProcessDied(f"falhou o spawn de {self.argv[0]}: {e}") from e
        self.isolated = self.isolate
        # confirma que não morreu no arranque. Se estava isolado e o userns
        # falhou, NÃO há fallback para spawn normal (P0-B): o servidor não
        # arranca e o operador decide explicitamente desligar o isolamento.
        deadline = time.time() + self.startup_timeout
        while time.time() < deadline:
            rc = self.proc.poll()
            if rc is not None:
                if self.isolated:
                    raise McpProcessDied(
                        f"isolamento MCP falhou no arranque (rc={rc}); "
                        f"spawn não isolado recusado")
                raise McpProcessDied(f"processo saiu no arranque (rc={rc})")
            if self.proc.stdout and self.proc.stdin:
                # estabilização curta: um `unshare` que falha sai antes de o
                # protocolo começar. Sem esta janela, os pipes já abertos
                # faziam o arranque passar por bom e o fallback silencioso
                # (agora removido) nunca era detetado.
                try:
                    rc = self.proc.wait(timeout=0.1)
                except subprocess.TimeoutExpired:
                    break
                if rc is not None:
                    if self.isolated:
                        raise McpProcessDied(
                            f"isolamento MCP falhou no arranque (rc={rc}); "
                            f"spawn não isolado recusado")
                    raise McpProcessDied(f"processo saiu no arranque (rc={rc})")
                break
            time.sleep(0.02)
        try:
            self._pgid = os.getpgid(self.proc.pid)
        except OSError:
            self._pgid = self.proc.pid
        self._alive = True
        self._reader = threading.Thread(target=self._read_stdout, daemon=True)
        self._reader.start()
        self._errthread = threading.Thread(target=self._read_stderr, daemon=True)
        self._errthread.start()

    def initialize(self, client_name: str = "ai-agent") -> dict:
        params = {"protocolVersion": PROTOCOL_VERSION,
                  "capabilities": {"tools": {}},
                  "clientInfo": {"name": client_name, "version": "1.0"}}
        res = self.request("initialize", params, timeout=self.init_timeout)
        self.server_info = res.get("serverInfo", {}) if isinstance(res, dict) else {}
        self.capabilities = res.get("capabilities", {}) if isinstance(res, dict) else {}
        # notificação obrigatória pós-initialize
        self.notify("notifications/initialized", {})
        return res

    def list_tools(self) -> list[dict]:
        res = self.request("tools/list", {}, timeout=self.request_timeout)
        tools = res.get("tools", []) if isinstance(res, dict) else []
        return tools if isinstance(tools, list) else []

    def call_tool(self, name: str, arguments: dict, timeout: Optional[float] = None) -> dict:
        res = self.request("tools/call", {"name": name, "arguments": arguments or {}},
                           timeout=timeout or self.request_timeout)
        return res if isinstance(res, dict) else {"content": [], "isError": True}

    def stop(self) -> None:
        """Graceful: fecha stdin -> grace -> SIGTERM ao grupo -> SIGKILL -> varre o grupo.
        O killpg apanha o líder e os filhos no mesmo grupo; um descendente que faça
        setsid/duplo-fork SÓ é garantidamente morto quando `isolate=True` (namespace
        PID via unshare --kill-child mata toda a árvore). Ver `mcp_isolate`."""
        self._alive = False
        p = self.proc
        if not p:
            return
        try:
            if p.stdin and not p.stdin.closed:
                p.stdin.close()
        except OSError:
            pass
        try:
            p.wait(timeout=self.shutdown_timeout)
        except subprocess.TimeoutExpired:
            self._signal_group(signal.SIGTERM)
            try:
                p.wait(timeout=self.shutdown_timeout)
            except subprocess.TimeoutExpired:
                self._signal_group(signal.SIGKILL)
                try:
                    p.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    pass
        # varre SEMPRE o grupo: mesmo que o líder tenha saído limpo, pode ter
        # deixado descendentes vivos (evita órfãos).
        self._sweep_group()
        # acorda pendentes com erro (processo morreu)
        with self._lock:
            for slot in self._pending.values():
                slot.setdefault("error", {"message": "processo MCP terminado"})
                slot["event"].set()
            self._pending.clear()

    def _signal_group(self, sig) -> None:
        if self._pgid is not None:
            try:
                os.killpg(self._pgid, sig)
                return
            except (ProcessLookupError, PermissionError, OSError):
                pass
        p = self.proc
        if p and p.poll() is None:
            try:
                p.send_signal(sig)
            except OSError:
                pass

    def _sweep_group(self) -> None:
        """SIGTERM->grace->SIGKILL ao grupo, para apanhar descendentes que o
        servidor tenha deixado vivos mesmo depois de o líder sair."""
        if self._pgid is None:
            return
        try:
            os.killpg(self._pgid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError, OSError):
            return                 # grupo já vazio
        time.sleep(0.2)
        try:
            os.killpg(self._pgid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            pass

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *exc):
        self.stop()

    # -- RPC ----------------------------------------------------------------
    def request(self, method: str, params: dict, timeout: float) -> dict:
        if not self.proc or self.proc.poll() is not None:
            raise McpProcessDied(f"processo MCP não está vivo (method={method})")
        with self._lock:
            self._id += 1
            rid = self._id
            slot = {"event": threading.Event(), "result": None, "error": None}
            self._pending[rid] = slot
            msg = {"jsonrpc": "2.0", "id": rid, "method": method, "params": params}
            self._write(msg)
        if not slot["event"].wait(timeout):
            with self._lock:
                self._pending.pop(rid, None)
            if self.proc and self.proc.poll() is not None:
                raise McpProcessDied(f"processo MCP morreu durante {method}")
            raise McpTimeout(f"timeout ({timeout}s) em {method}")
        if slot["error"] is not None:
            msg = slot["error"].get("message", slot["error"]) if isinstance(slot["error"], dict) else slot["error"]
            if self.proc and self.proc.poll() is not None:
                raise McpProcessDied(f"processo MCP morreu ({method}): {msg}")
            raise McpError(f"erro RPC em {method}: {msg}")
        return slot["result"] if slot["result"] is not None else {}

    def notify(self, method: str, params: dict) -> None:
        with self._lock:
            self._write({"jsonrpc": "2.0", "method": method, "params": params})

    def _write(self, msg: dict) -> None:
        # chamado sempre com _lock. json.dumps não produz newlines internos.
        p = self.proc
        if not p or not p.stdin or p.stdin.closed:
            raise McpProcessDied("stdin do MCP fechado")
        try:
            p.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
            p.stdin.flush()
        except (BrokenPipeError, OSError) as e:
            raise McpProcessDied(f"escrita falhou: {e}") from e

    # -- leitores ----------------------------------------------------------
    def _read_stdout(self) -> None:
        p = self.proc
        if not p or not p.stdout:
            return
        for line in p.stdout:               # itera até EOF (processo fecha stdout)
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                # stdout deve ser SÓ protocolo; lixo não-JSON é sinalizado como log, não parseado
                self.stderr_cb(f"[stdout não-protocolo ignorado] {line[:200]}")
                continue
            self._dispatch(msg)
        # EOF: acorda pendentes
        with self._lock:
            for slot in self._pending.values():
                if slot["error"] is None and slot["result"] is None:
                    slot["error"] = {"message": "stdout fechado (EOF)"}
                    slot["event"].set()

    def _dispatch(self, msg: dict) -> None:
        if not isinstance(msg, dict):
            return
        if "id" in msg and ("result" in msg or "error" in msg):
            rid = msg.get("id")
            with self._lock:
                slot = self._pending.pop(rid, None) if isinstance(rid, int) else None
            if slot is None:
                # resposta sem pedido correspondente (request mismatch) -> descarta com nota
                self.stderr_cb(f"[resposta sem pedido id={rid} ignorada]")
                return
            if "error" in msg:
                slot["error"] = msg["error"]
            else:
                slot["result"] = msg["result"]
            slot["event"].set()
        elif "method" in msg:
            # notificação/request do servidor (não suportamos server->client requests)
            self._notifications.append(msg)

    def _read_stderr(self) -> None:
        p = self.proc
        if not p or not p.stderr:
            return
        for line in p.stderr:
            line = line.rstrip("\n")
            if line:
                self.stderr_cb(line[:500])
