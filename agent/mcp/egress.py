"""P1-B: proxy de egress HTTP/CONNECT com allowlist, para MCP.

O servidor MCP corre num netns sem rotas. Um relay TCP→Unix socket dentro do
sandbox encaminha para este proxy no host. O proxy valida host/porta, resolve
DNS e rejeita IPs não globais (private/loopback/link-local/metadata). Não há
credenciais de proxy; o socket é 0600 num diretório 0700.
"""
from __future__ import annotations

import ipaddress
import os
import re
import socket
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

_MAX_HEADER = 64 * 1024
_HOST_RX = re.compile(r"^(?:\*\.)?[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?$")


class EgressError(RuntimeError):
    pass


@dataclass(frozen=True)
class EgressPolicy:
    hosts: tuple[str, ...]
    ports: tuple[int, ...]
    allow_private: bool = False       # SÓ testes; nunca vem do overlay

    def allows(self, host: str, port: int) -> bool:
        h = host.lower().rstrip(".")
        if port not in self.ports:
            return False
        for pat in self.hosts:
            if h == pat:
                return True
            if pat.startswith("*.") and h.endswith(pat[1:]) and h != pat[2:]:
                return True
        return False


def parse_egress(raw, *, network: bool) -> EgressPolicy:
    """Valida `egress` do overlay. Config ambígua/inválida => EgressError."""
    if not network:
        if raw:
            raise EgressError("egress só é permitido com network=true")
        return EgressPolicy((), ())
    if not isinstance(raw, dict):
        raise EgressError("network=true exige egress {hosts, ports}")
    hosts, ports = raw.get("hosts"), raw.get("ports")
    if not isinstance(hosts, list) or not hosts or not isinstance(ports, list) or not ports:
        raise EgressError("egress exige hosts e ports não vazios")
    hs: list[str] = []
    for h in hosts:
        if not isinstance(h, str):
            raise EgressError("egress.hosts deve ser lista de strings")
        h = h.strip().lower().rstrip(".")
        if not h or not _HOST_RX.match(h) or ".." in h:
            raise EgressError(f"host inválido: {h!r}")
        try:
            ipaddress.ip_address(h)
        except ValueError:
            pass
        else:
            raise EgressError(f"IP literal não é permitido na allowlist: {h}")
        hs.append(h)
    ps: list[int] = []
    for p in ports:
        if isinstance(p, bool) or not isinstance(p, int) or not 1 <= p <= 65535:
            raise EgressError(f"porta inválida: {p!r}")
        ps.append(p)
    return EgressPolicy(tuple(dict.fromkeys(hs)), tuple(sorted(set(ps))))


_NAT64 = (ipaddress.ip_network("64:ff9b::/96"), ipaddress.ip_network("64:ff9b:1::/48"))


def _ip_ok(ip, allow_private: bool) -> bool:
    if ip.is_unspecified or ip.is_multicast or ip.is_link_local or ip.is_reserved:
        return False
    if any(ip in n for n in _NAT64 if ip.version == 6):
        return False
    # metadata endpoint explícito
    if str(ip) == "169.254.169.254":
        return False
    if ip.is_global:
        return True
    if allow_private and (ip.is_private or ip.is_loopback):
        return True
    return False


def _split_host_port(target: str, default_port: int) -> tuple[str, int]:
    if target.startswith("["):                    # [::1]:443
        host, _, rest = target[1:].partition("]")
        return host, int(rest[1:]) if rest.startswith(":") else default_port
    if target.count(":") == 1:
        host, p = target.rsplit(":", 1)
        return host, int(p)
    return target, default_port


class EgressProxy:
    def __init__(self, policy: EgressPolicy, *, server_id: str = "", log=None,
                 connect_timeout: float = 5.0, max_conns: int = 64):
        self.policy = policy
        self.server_id = server_id
        self.log = log
        self.connect_timeout = connect_timeout
        self._slots = threading.BoundedSemaphore(max_conns)
        self._dir: Path | None = None
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self.path: Path | None = None

    def _emit(self, event: str, **fields) -> None:
        if self.log:
            try:
                self.log.emit(event, mcp_id=self.server_id, **fields)
            except Exception:  # noqa: BLE001 - auditoria nunca derruba o proxy
                pass

    def start(self) -> Path:
        self._dir = Path(tempfile.mkdtemp(prefix="luna-egress-"))
        os.chmod(self._dir, 0o700)
        self.path = self._dir / "proxy.sock"
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.bind(str(self.path))
        os.chmod(self.path, 0o600)
        s.listen(64)
        s.settimeout(0.5)
        self._sock = s
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()
        self._emit("mcp.egress_started",
                   hosts=list(self.policy.hosts), ports=list(self.policy.ports))
        return self.path

    def stop(self) -> None:
        self._stop.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
        if self._thread is not None:
            self._thread.join(timeout=2)
        if self._dir is not None:
            try:
                for p in self._dir.iterdir():
                    p.unlink(missing_ok=True)
                self._dir.rmdir()
            except OSError:
                pass
        self._emit("mcp.egress_stopped")

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            if not self._slots.acquire(blocking=False):
                try: conn.close()
                except OSError: pass
                continue
            threading.Thread(target=self._handle_guarded, args=(conn,), daemon=True).start()

    def _handle_guarded(self, conn: socket.socket) -> None:
        try:
            self._handle(conn)
        finally:
            self._slots.release()

    def _deny(self, conn, host: str, port: int, reason: str) -> None:
        self._emit("mcp.egress_denied", host=host, port=port, reason=reason)
        try:
            conn.sendall(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n"
                         b"Connection: close\r\n\r\n")
        except OSError:
            pass
        try:
            conn.close()
        except OSError:
            pass

    def _resolve(self, host: str, port: int) -> list[tuple]:
        try:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except OSError as e:
            raise EgressError(f"DNS falhou: {type(e).__name__}") from e
        out = []
        denied = []
        for fam, st, proto, _cn, sa in infos:
            try:
                ip = ipaddress.ip_address(sa[0])
            except ValueError:
                denied.append(sa[0])
                continue
            if not _ip_ok(ip, self.policy.allow_private):
                denied.append(str(ip))
                continue
            out.append((fam, st, proto, sa))
        if denied:
            raise EgressError(f"endereço não autorizado: {denied[0]}")
        if not out:
            raise EgressError("DNS sem endereço autorizado")
        return out

    def _connect(self, infos: list[tuple]) -> socket.socket:
        last: Optional[Exception] = None
        for _fam, _st, _proto, sa in infos:
            try:
                return socket.create_connection(sa, timeout=self.connect_timeout)
            except OSError as e:
                last = e
        raise EgressError(f"connect falhou: {type(last).__name__ if last else 'sem endereço'}")

    def _handle(self, conn: socket.socket) -> None:
        conn.settimeout(30)
        try:
            buf = b""
            while b"\r\n\r\n" not in buf:
                chunk = conn.recv(4096)
                if not chunk:
                    conn.close(); return
                buf += chunk
                if len(buf) > _MAX_HEADER:
                    conn.close(); return
            head, rest = buf.split(b"\r\n\r\n", 1)
            lines = head.split(b"\r\n")
            parts = lines[0].decode("latin1").split()
            if len(parts) < 2:
                self._deny(conn, "", 0, "pedido inválido"); return
            method, target = parts[0].upper(), parts[1]
            if method == "CONNECT":
                host, port = _split_host_port(target, 443)
                if not self.policy.allows(host, port):
                    self._deny(conn, host, port, "host/porta fora da allowlist"); return
                try:
                    infos = self._resolve(host, port)
                    up = self._connect(infos)
                except (OSError, EgressError) as e:
                    self._deny(conn, host, port, str(e)); return
                self._emit("mcp.egress_allowed", host=host, port=port, method="CONNECT")
                conn.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                self._relay(conn, up)
                return
            # HTTP absolute-form
            u = urlsplit(target)
            if u.scheme not in ("http", "https") or not u.hostname:
                self._deny(conn, "", 0, "método/URL não suportado"); return
            host = u.hostname
            port = u.port or (443 if u.scheme == "https" else 80)
            if not self.policy.allows(host, port):
                self._deny(conn, host, port, "host/porta fora da allowlist"); return
            try:
                infos = self._resolve(host, port)
                up = self._connect(infos)
            except (OSError, EgressError) as e:
                self._deny(conn, host, port, str(e)); return
            path = u.path or "/"
            if u.query:
                path += "?" + u.query
            out = f"{method} {path} HTTP/1.1\r\n".encode("latin1") + b"\r\n".join(lines[1:]) + b"\r\n\r\n" + rest
            try:
                up.sendall(out)
            except OSError:
                up.close(); self._deny(conn, host, port, "envio falhou"); return
            self._emit("mcp.egress_allowed", host=host, port=port, method=method)
            self._relay(conn, up)
        except (OSError, ValueError) as e:
            self._deny(conn, "", 0, f"erro de protocolo: {type(e).__name__}")
        finally:
            try:
                conn.close()
            except OSError:
                pass

    @staticmethod
    def _relay(a: socket.socket, b: socket.socket) -> None:
        def pump(src, dst):
            try:
                src.settimeout(30)
                while True:
                    data = src.recv(65536)
                    if not data:
                        break
                    dst.sendall(data)
            except OSError:
                pass
            finally:
                try:
                    dst.shutdown(socket.SHUT_WR)
                except OSError:
                    pass
        t = threading.Thread(target=pump, args=(a, b), daemon=True)
        t.start()
        pump(b, a)
        t.join(timeout=2)
        for s in (a, b):
            try:
                s.close()
            except OSError:
                pass
