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
import selectors
import socket
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

_MAX_HEADER = 64 * 1024
_MAX_HEADER_LINE = 8 * 1024
_MAX_HEADERS = 100
_MAX_CHUNKS = 10000
_HOP_BY_HOP = frozenset({
    "connection", "proxy-connection", "keep-alive", "te", "trailer",
    "transfer-encoding", "upgrade",
})
_HOST_RX = re.compile(r"^(?:\*\.)?[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?$")
_HEADER_NAME_RX = re.compile(r"^[!#$%&'*+.^_`|~0-9A-Za-z-]+$")


class EgressError(RuntimeError):
    pass


@dataclass(frozen=True)
class EgressPolicy:
    hosts: tuple[str, ...]
    ports: tuple[int, ...]
    allow_private: bool = False       # SÓ testes; nunca vem do overlay
    allow_loopback: bool = False      # excepção local explícita (jobs/sectools)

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


def _ip_ok(ip, allow_private: bool, allow_loopback: bool = False) -> bool:
    if ip.is_unspecified or ip.is_multicast or ip.is_link_local:
        return False
    if any(ip in n for n in _NAT64 if ip.version == 6):
        return False
    # metadata endpoint explícito
    if str(ip) == "169.254.169.254":
        return False
    if ip.is_global:
        return True
    # allow_private é apenas para testes; não alarga a política de produção.
    if allow_loopback and ip.is_loopback:
        return True
    if allow_private and (ip.is_private or ip.is_loopback):
        return True
    if ip.is_reserved:
        return False
    return False


def _split_host_port(target: str, default_port: int) -> tuple[str, int]:
    if target.startswith("["):                    # [::1]:443
        host, _, rest = target[1:].partition("]")
        return host, int(rest[1:]) if rest.startswith(":") else default_port
    if target.count(":") == 1:
        host, p = target.rsplit(":", 1)
        return host, int(p)
    return target, default_port


def _parse_connect_authority(target: str) -> tuple[str, int]:
    """CONNECT exige host:porta explícito; IPv6 exige brackets."""
    if not target or any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7f
                         for ch in target) or "@" in target:
        raise ValueError("authority CONNECT inválida")
    if target.startswith("["):
        end = target.find("]")
        if end < 0:
            raise ValueError("IPv6 CONNECT sem fecho")
        host_raw = target[1:end]
        rest = target[end + 1:]
        if not rest.startswith(":"):
            raise ValueError("porta CONNECT obrigatória")
        port = _parse_port(rest[1:])
    else:
        if target.count(":") != 1:
            raise ValueError("CONNECT exige host:porta")
        host_raw, p = target.rsplit(":", 1)
        port = _parse_port(p)
    return _canonical_host(host_raw), port


def _canonical_host(value: str) -> str:
    """Normaliza um hostname/IP para comparar URL e Host de forma exacta."""
    if not isinstance(value, str):
        raise ValueError("host não textual")
    h = value.strip()
    if h.startswith("[") and h.endswith("]"):
        h = h[1:-1]
    if not h or any(ch.isspace() for ch in h) or "\x00" in h:
        raise ValueError("host vazio ou com espaços")
    h = h.lower()
    if h.endswith("."):
        h = h[:-1]
    if not h or h.endswith("."):
        raise ValueError("host com pontos finais ambíguos")
    try:
        return str(ipaddress.ip_address(h))
    except ValueError:
        pass
    try:
        h = h.encode("idna").decode("ascii").lower()
    except UnicodeError as e:
        raise ValueError("host IDNA inválido") from e
    if not h or "*" in h or ".." in h or not _HOST_RX.fullmatch(h):
        raise ValueError("host inválido")
    return h


def _parse_port(value: str) -> int:
    if not value or not value.isdigit():
        raise ValueError("porta inválida")
    port = int(value)
    if not 1 <= port <= 65535:
        raise ValueError("porta fora do intervalo")
    return port


def _parse_host_header(value: str, default_port: int) -> tuple[str, int]:
    """Interpreta Host de forma estrita; sem IPv6 sem brackets ou listas."""
    v = value.strip()
    if not v or "," in v or any(ch.isspace() for ch in v):
        raise ValueError("Host ambíguo")
    if v.startswith("["):
        end = v.find("]")
        if end < 0:
            raise ValueError("IPv6 sem fecho")
        host = v[1:end]
        rest = v[end + 1:]
        if rest:
            if not rest.startswith(":"):
                raise ValueError("resto de authority inválido")
            port = _parse_port(rest[1:])
        else:
            port = default_port
    elif v.count(":") == 1:
        host, p = v.rsplit(":", 1)
        port = _parse_port(p)
    elif ":" in v:
        raise ValueError("IPv6 Host sem brackets")
    else:
        host, port = v, default_port
    return _canonical_host(host), port


def _authority(host: str, port: int, scheme: str) -> str:
    default = 443 if scheme == "https" else 80
    h = f"[{host}]" if ":" in host else host
    return h if port == default else f"{h}:{port}"


def _read_head(conn: socket.socket, max_header: int = _MAX_HEADER) -> tuple[bytes, bytes]:
    buf = b""
    while True:
        chunk = conn.recv(4096)
        if not chunk:
            raise ValueError("ligação fechada antes dos headers")
        buf += chunk
        idx = buf.find(b"\r\n\r\n")
        if idx >= 0:
            head, rest = buf[:idx], buf[idx + 4:]
            if len(head) > max_header:
                raise ValueError("headers demasiado grandes")
            return head, rest
        if len(buf) > max_header:
            raise ValueError("headers demasiado grandes")


def _parse_headers(lines: list[bytes], *,
                   max_headers: int = _MAX_HEADERS,
                   max_line: int = _MAX_HEADER_LINE,
                   require_host: bool = True,
                   allow_duplicates: frozenset[str] = frozenset()) -> tuple[bytes | None, list[tuple[str, bytes, bytes]]]:
    """Valida headers estritos; devolve Host e headers não-Host duplicados."""
    if len(lines) > max_headers:
        raise ValueError("demasiados headers")
    host: bytes | None = None
    out: list[tuple[str, bytes, bytes]] = []
    seen: set[str] = set()
    for raw in lines:
        if not raw or len(raw) > max_line or raw[:1] in (b" ", b"\t"):
            raise ValueError("linha de header inválida")
        name_b, sep, value_b = raw.partition(b":")
        if not sep:
            raise ValueError("header sem dois pontos")
        try:
            name = name_b.decode("ascii")
        except UnicodeDecodeError as e:
            raise ValueError("nome de header não ASCII") from e
        if not _HEADER_NAME_RX.fullmatch(name):
            raise ValueError("nome de header inválido")
        lower = name.lower()
        if lower in seen and lower not in allow_duplicates:
            raise ValueError("header duplicado")
        seen.add(lower)
        value = value_b.strip(b" \t")
        if any(c < 0x20 or c == 0x7f for c in value):
            raise ValueError("valor de header com controlo")
        if lower == "host":
            host = value
        else:
            out.append((lower, raw, value))
    if host is None and require_host:
        raise ValueError("Host ausente")
    return host, out


def _parse_content_length(value: bytes, max_body: int) -> int:
    v = value.strip(b" \t")
    if not v or any(c < 0x30 or c > 0x39 for c in v):
        raise ValueError("Content-Length inválido")
    try:
        n = int(v)
    except ValueError as e:
        raise ValueError("Content-Length inválido") from e
    if n > max_body:
        raise ValueError("Content-Length acima do limite")
    return n


def _read_exact(conn: socket.socket, buf: bytes, n: int) -> tuple[bytes, bytes]:
    while len(buf) < n:
        chunk = conn.recv(max(65536, n - len(buf)))
        if not chunk:
            raise ValueError("corpo incompleto")
        buf += chunk
    return buf[:n], buf[n:]


def _read_line(conn: socket.socket, buf: bytes, *, max_line: int = _MAX_HEADER_LINE) -> tuple[bytes, bytes]:
    while b"\r\n" not in buf:
        if len(buf) > max_line:
            raise ValueError("linha de chunk demasiado longa")
        chunk = conn.recv(4096)
        if not chunk:
            raise ValueError("chunk incompleto")
        buf += chunk
    line, rest = buf.split(b"\r\n", 1)
    if len(line) > max_line:
        raise ValueError("linha de chunk demasiado longa")
    return line, rest


def _read_chunked(conn: socket.socket, buf: bytes, max_body: int) -> tuple[bytes, bytes]:
    body = bytearray()
    for _ in range(_MAX_CHUNKS + 1):
        line, buf = _read_line(conn, buf)
        if not line or not re.fullmatch(rb"[0-9A-Fa-f]+", line):
            raise ValueError("tamanho de chunk inválido")
        size = int(line, 16)
        if size > max_body - len(body):
            raise ValueError("corpo acima do limite")
        if size:
            data, buf = _read_exact(conn, buf, size + 2)
            if data[-2:] != b"\r\n":
                raise ValueError("chunk sem CRLF")
            body += data[:-2]
            continue
        # strict subset: trailers não são suportados; exigir o CRLF final
        trailer, buf = _read_line(conn, buf)
        if trailer:
            raise ValueError("trailers não suportados")
        return bytes(body), buf
    raise ValueError("demasiados chunks")


def _parse_body(headers: list[tuple[str, bytes, bytes]], conn: socket.socket,
                rest: bytes, max_body: int) -> tuple[str, bytes, bytes]:
    cl = [v for name, _raw, v in headers if name == "content-length"]
    te = [v for name, _raw, v in headers if name == "transfer-encoding"]
    if te:
        if len(te) != 1 or te[0].strip(b" \t").lower() != b"chunked":
            raise ValueError("Transfer-Encoding não suportado")
        if cl:
            raise ValueError("Content-Length e Transfer-Encoding simultâneos")
        body, rest = _read_chunked(conn, rest, max_body)
        framing = "chunked"
    elif cl:
        if len(cl) != 1:
            raise ValueError("Content-Length duplicado")
        n = _parse_content_length(cl[0], max_body)
        body, rest = _read_exact(conn, rest, n)
        framing = "length"
    else:
        body, framing = b"", "none"
    if rest:
        raise ValueError("bytes excedentes após o corpo")
    return framing, body, rest


def _connection_tokens(headers: list[tuple[str, bytes, bytes]]) -> set[str]:
    tokens: set[str] = set()
    for lower, _raw, value in headers:
        if lower != "connection":
            continue
        for item in value.split(b","):
            token = item.strip().lower()
            if not token or not _HEADER_NAME_RX.fullmatch(token.decode("ascii")):
                raise ValueError("Connection inválido")
            name = token.decode("ascii")
            if name in ("host", "content-length", "transfer-encoding",
                        "connection"):
                raise ValueError("Connection nomeia header protegido")
            tokens.add(name)
    return tokens




def _read_response_head(up: socket.socket, *, max_header: int = _MAX_HEADER,
                        max_headers: int = _MAX_HEADERS,
                        max_line: int = _MAX_HEADER_LINE):
    head, rest = _read_head(up, max_header)
    lines = head.split(b"\r\n")
    if not lines or any(b"\r" in line or b"\n" in line for line in lines):
        raise ValueError("CR/LF na resposta")
    if len(lines[0]) > max_line or b"\t" in lines[0]:
        raise ValueError("status-line inválida")
    parts = lines[0].split(b" ", 2)
    if len(parts) not in (2, 3):
        raise ValueError("status-line inválida")
    version = parts[0]
    if version not in (b"HTTP/1.0", b"HTTP/1.1"):
        raise ValueError("versão de resposta não suportada")
    code_b = parts[1]
    if len(code_b) != 3 or not code_b.isdigit():
        raise ValueError("status-code inválido")
    code = int(code_b)
    if not 100 <= code <= 599:
        raise ValueError("status-code fora do intervalo")
    reason = parts[2] if len(parts) == 3 else b""
    if any(c < 0x20 or c == 0x7f for c in reason):
        raise ValueError("reason phrase inválida")
    _host, headers = _parse_headers(
        lines[1:], max_headers=max_headers, max_line=max_line,
        require_host=False, allow_duplicates=frozenset({"set-cookie"}))
    return version, code, reason, headers, rest


def _read_response_body(code: int, method: str,
                        headers: list[tuple[str, bytes, bytes]],
                        up: socket.socket, rest: bytes,
                        max_body: int) -> tuple[bytes, str]:
    if 100 <= code < 200:
        raise ValueError("respostas 1xx não suportadas")
    no_body = method == "HEAD" or code in (204, 304)
    if no_body:
        if rest:
            raise ValueError("corpo numa resposta sem corpo")
        return b"", "none"
    cl = [v for name, _raw, v in headers if name == "content-length"]
    te = [v for name, _raw, v in headers if name == "transfer-encoding"]
    if te:
        if len(te) != 1 or te[0].strip(b" \t").lower() != b"chunked":
            raise ValueError("Transfer-Encoding de resposta inválido")
        if cl:
            raise ValueError("CL e TE simultâneos na resposta")
        body, rest = _read_chunked(up, rest, max_body)
        framing = "chunked"
    elif cl:
        if len(cl) != 1:
            raise ValueError("Content-Length de resposta duplicado")
        n = _parse_content_length(cl[0], max_body)
        body, rest = _read_exact(up, rest, n)
        framing = "length"
    else:
        raise ValueError("resposta sem framing")
    if rest:
        raise ValueError("bytes excedentes após resposta")
    return body, framing


def _response_out(version: bytes, code: int, reason: bytes,
                  headers: list[tuple[str, bytes, bytes]], body: bytes,
                  framing: str) -> bytes:
    connection_tokens = _connection_tokens(headers)
    forwarded: list[bytes] = []
    for name, raw, _value in headers:
        if name in _HOP_BY_HOP or name in connection_tokens:
            continue
        if name in ("content-length", "transfer-encoding", "host"):
            continue
        forwarded.append(raw)
    if any(name == "expect" for name, _raw, _value in headers):
        raise ValueError("Expect na resposta não suportado")
    reason_part = (b" " + reason) if reason else b""
    out = version + b" " + f"{code:03d}".encode() + reason_part + b"\r\n" \
          b"Connection: close\r\n"
    if framing != "none":
        out += f"Content-Length: {len(body)}\r\n".encode("ascii")
    for raw in forwarded:
        out += raw + b"\r\n"
    out += b"\r\n" + body
    return out


class EgressProxy:
    def __init__(self, policy: EgressPolicy, *, server_id: str = "", log=None,
                 connect_timeout: float = 5.0, max_conns: int = 64,
                 max_body: int = 8 * 1024 * 1024,
                 max_header: int = _MAX_HEADER,
                 max_headers: int = _MAX_HEADERS,
                 max_header_line: int = _MAX_HEADER_LINE,
                 request_timeout: float = 30.0,
                 response_timeout: float = 30.0,
                 tunnel_max_seconds: float = 300.0,
                 tunnel_idle_timeout: float = 30.0,
                 tunnel_max_bytes: int = 64 * 1024 * 1024):
        self.policy = policy
        self.server_id = server_id
        self.log = log
        self.connect_timeout = connect_timeout
        self.max_body = max_body
        self.max_header = max_header
        self.max_headers = max_headers
        self.max_header_line = max_header_line
        self.request_timeout = request_timeout
        self.response_timeout = response_timeout
        self.tunnel_max_seconds = tunnel_max_seconds
        self.tunnel_idle_timeout = tunnel_idle_timeout
        self.tunnel_max_bytes = tunnel_max_bytes
        self._active: set[socket.socket] = set()
        self._active_lock = threading.Lock()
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
        with self._active_lock:
            active = list(self._active)
        for s in active:
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                s.close()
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

    def _track(self, s: socket.socket) -> None:
        with self._active_lock:
            self._active.add(s)

    def _untrack(self, s: socket.socket) -> None:
        with self._active_lock:
            self._active.discard(s)

    def _handle_guarded(self, conn: socket.socket) -> None:
        self._track(conn)
        try:
            self._handle(conn)
        finally:
            self._untrack(conn)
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
            if not _ip_ok(ip, self.policy.allow_private, self.policy.allow_loopback):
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
        for fam, st, proto, sa in infos:
            sock = None
            try:
                sock = socket.socket(fam, st, proto)
                sock.settimeout(self.connect_timeout)
                sock.connect(sa)
                return sock
            except OSError as e:
                last = e
                if sock is not None:
                    try:
                        sock.close()
                    except OSError:
                        pass
        raise EgressError(f"connect falhou: {type(last).__name__ if last else 'sem endereço'}")

    def _handle(self, conn: socket.socket) -> None:
        conn.settimeout(self.request_timeout)
        try:
            head, rest = _read_head(conn, self.max_header)
            lines = head.split(b"\r\n")
            if any(b"\r" in line or b"\n" in line for line in lines):
                raise ValueError("CR/LF isolado nos headers")
            if len(lines[0]) > _MAX_HEADER_LINE or b"\t" in lines[0]:
                raise ValueError("request-line inválida")
            head_parts = lines[0].split(b" ")
            if len(head_parts) != 3:
                raise ValueError("request-line com campos inválidos")
            head_method, head_target, head_version = head_parts
            if head_method.upper() == b"CONNECT":
                if head_version not in (b"HTTP/1.1", b"HTTP/1.0"):
                    raise ValueError("versão CONNECT não suportada")
                target = head_target.decode("latin1")
                host, port = _parse_connect_authority(target)
                host_value, headers = _parse_headers(
                    lines[1:], max_headers=self.max_headers,
                    max_line=self.max_header_line, require_host=False)
                if host_value is not None:
                    h_host, h_port = _parse_host_header(
                        host_value.decode("latin1"), 443)
                    if (h_host, h_port) != (host, port):
                        raise ValueError("Host CONNECT divergente")
                for name, _raw, _value in headers:
                    if name in ("content-length", "transfer-encoding", "expect"):
                        raise ValueError("CONNECT com framing/corpo")
                if not self.policy.allows(host, port):
                    self._deny(conn, host, port, "host/porta fora da allowlist"); return
                try:
                    infos = self._resolve(host, port)
                    up = self._connect(infos)
                except (OSError, EgressError) as e:
                    self._deny(conn, host, port, str(e)); return
                self._emit("mcp.egress_allowed", host=host, port=port,
                           method="CONNECT")
                try:
                    conn.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                except OSError:
                    up.close(); return
                self._relay_tunnel(conn, up, rest)
                return

            # HTTP absolute-form estrito: uma única interpretação.
            if len(lines[0]) > _MAX_HEADER_LINE or b"\t" in lines[0]:
                raise ValueError("request-line inválida")
            parts = lines[0].split(b" ")
            if len(parts) != 3 or parts[2] != b"HTTP/1.1":
                raise ValueError("request-line/versão não suportada")
            method_b, target_b, _version = parts
            try:
                method = method_b.decode("ascii").upper()
                target = target_b.decode("latin1")
            except UnicodeDecodeError as e:
                raise ValueError("request-line não ASCII") from e
            if not _HEADER_NAME_RX.fullmatch(method):
                raise ValueError("método inválido")

            u = urlsplit(target)
            if u.scheme not in ("http", "https") or not u.hostname:
                raise ValueError("URL não suportado")
            if u.username is not None or u.password is not None or u.fragment:
                raise ValueError("userinfo/fragmento não suportado")
            host = _canonical_host(u.hostname)
            port = u.port or (443 if u.scheme == "https" else 80)
            default_port = 443 if u.scheme == "https" else 80
            if not 1 <= port <= 65535:
                raise ValueError("porta inválida")
            host_value, headers = _parse_headers(
                lines[1:], max_headers=self.max_headers,
                max_line=self.max_header_line)
            h_host, h_port = _parse_host_header(
                host_value.decode("latin1"), default_port)
            if (h_host, h_port) != (host, port):
                raise ValueError("Host divergente do URL")
            path = u.path or "/"
            if not path.startswith("/"):
                raise ValueError("request-target inválido")
            if u.query:
                path += "?" + u.query
            if any(ord(ch) < 0x20 or ord(ch) == 0x7f for ch in path):
                raise ValueError("request-target com controlo")
            authority = _authority(host, port, u.scheme)

            if not self.policy.allows(host, port):
                self._deny(conn, host, port, "host/porta fora da allowlist"); return
            connection_tokens = _connection_tokens(headers)
            if any(name == "expect" for name, _raw, _value in headers):
                raise ValueError("Expect não suportado")
            framing, body, _rest = _parse_body(headers, conn, rest, self.max_body)

            forwarded: list[bytes] = []
            for name, raw, _value in headers:
                if name in _HOP_BY_HOP or name in connection_tokens:
                    continue
                if name == "content-length":
                    continue
                forwarded.append(raw)
            try:
                out = f"{method} {path} HTTP/1.1\r\nHost: {authority}\r\n" \
                      f"Connection: close\r\n".encode("latin1")
                if framing != "none":
                    out += f"Content-Length: {len(body)}\r\n".encode("ascii")
                for raw in forwarded:
                    out += raw + b"\r\n"
                out += b"\r\n" + body
            except UnicodeEncodeError:
                self._deny(conn, "", 0, "request-target não representável"); return
            try:
                infos = self._resolve(host, port)
                up = self._connect(infos)
            except (OSError, EgressError) as e:
                self._deny(conn, host, port, str(e)); return
            try:
                up.sendall(out)
            except OSError:
                up.close(); self._deny(conn, host, port, "envio falhou"); return
            self._emit("mcp.egress_allowed", host=host, port=port, method=method)
            self._relay_response(conn, up, method)
        except (OSError, ValueError) as e:
            self._deny(conn, "", 0, f"erro de protocolo: {type(e).__name__}")
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def _relay_response(self, client: socket.socket, up: socket.socket,
                        method: str) -> None:
        """Valida/reconstroi uma resposta; não encaminha bytes cegamente."""
        self._track(up)
        try:
            up.settimeout(self.response_timeout)
            version, code, reason, headers, rest = _read_response_head(
                up, max_header=self.max_header, max_headers=self.max_headers,
                max_line=self.max_header_line)
            body, framing = _read_response_body(
                code, method, headers, up, rest, self.max_body)
            out = _response_out(version, code, reason, headers, body, framing)
        except (OSError, ValueError) as e:
            self._emit("mcp.egress_response_rejected",
                       reason=f"{type(e).__name__}: {e}")
            try:
                client.sendall(b"HTTP/1.1 502 Bad Gateway\r\n"
                               b"Content-Length: 0\r\n"
                               b"Connection: close\r\n\r\n")
            except OSError:
                pass
        else:
            try:
                client.sendall(out)
                self._emit("mcp.egress_response", status=code,
                           body_bytes=len(body))
            except OSError:
                # Se o cliente caiu a meio do envio, NÃO escrever um 502 por
                # cima dos bytes parciais; apenas fechar.
                self._emit("mcp.egress_response_client_gone")
        finally:
            self._untrack(up)
            try:
                up.close()
            except OSError:
                pass

    def _relay_tunnel(self, client: socket.socket, up: socket.socket,
                      initial: bytes = b"") -> None:
        """Relay opaco selectors, com half-close, idle/total/byte limits."""
        to_up = bytearray(initial)
        to_client = bytearray()
        read_client = True
        read_up = True
        client_eof = False
        up_eof = False
        client_shut = False
        up_shut = False
        total = len(initial)
        start = last = time.monotonic()
        self._track(up)
        for s in (client, up):
            try:
                s.setblocking(False)
            except OSError:
                pass
        sel = selectors.DefaultSelector()
        try:
            sel.register(client, selectors.EVENT_READ, "client")
            sel.register(up, selectors.EVENT_READ, "up")
            while True:
                now = time.monotonic()
                if self._stop.is_set():
                    return
                buffered = len(to_up) + len(to_client)
                if total > self.tunnel_max_bytes or buffered > self.tunnel_max_bytes \
                        or total + buffered > self.tunnel_max_bytes:
                    return
                if now - start >= self.tunnel_max_seconds:
                    return
                if now - last >= self.tunnel_idle_timeout:
                    return
                if client_eof and up_eof and not to_up and not to_client:
                    return
                # actualizar máscaras
                cmask = (selectors.EVENT_READ if read_client else 0) | \
                        (selectors.EVENT_WRITE if to_up else 0)
                umask = (selectors.EVENT_READ if read_up else 0) | \
                        (selectors.EVENT_WRITE if to_client else 0)
                if cmask:
                    sel.modify(client, cmask, "client")
                elif client in [k.fileobj for k in sel.get_map().values()]:
                    sel.unregister(client)
                if umask:
                    sel.modify(up, umask, "up")
                elif up in [k.fileobj for k in sel.get_map().values()]:
                    sel.unregister(up)
                timeout = min(0.5, max(0.0, self.tunnel_idle_timeout -
                                       (now - last)),
                              max(0.0, self.tunnel_max_seconds - (now - start)))
                events = sel.select(timeout)
                for key, mask in events:
                    if key.data == "client":
                        if mask & selectors.EVENT_READ and read_client:
                            try:
                                data = client.recv(65536)
                            except BlockingIOError:
                                data = None
                            except OSError:
                                return
                            if data:
                                room = self.tunnel_max_bytes - total - len(to_up) - len(to_client)
                                if len(data) > max(0, room):
                                    return
                                to_up.extend(data)
                                last = time.monotonic()
                            elif data is not None:
                                client_eof = True
                                read_client = False
                        if mask & selectors.EVENT_WRITE and to_up:
                            try:
                                n = up.send(to_up)
                            except BlockingIOError:
                                n = 0
                            except OSError:
                                return
                            if n:
                                del to_up[:n]
                                total += n
                                last = time.monotonic()
                    else:
                        if mask & selectors.EVENT_READ and read_up:
                            try:
                                data = up.recv(65536)
                            except BlockingIOError:
                                data = None
                            except OSError:
                                return
                            if data:
                                room = self.tunnel_max_bytes - total - len(to_up) - len(to_client)
                                if len(data) > max(0, room):
                                    return
                                to_client.extend(data)
                                last = time.monotonic()
                            elif data is not None:
                                up_eof = True
                                read_up = False
                        if mask & selectors.EVENT_WRITE and to_client:
                            try:
                                n = client.send(to_client)
                            except BlockingIOError:
                                n = 0
                            except OSError:
                                return
                            if n:
                                del to_client[:n]
                                total += n
                                last = time.monotonic()
                if client_eof and not to_up and not up_shut:
                    try:
                        up.shutdown(socket.SHUT_WR)
                    except OSError:
                        pass
                    up_shut = True
                if up_eof and not to_client and not client_shut:
                    try:
                        client.shutdown(socket.SHUT_WR)
                    except OSError:
                        pass
                    client_shut = True
        except (OSError, ValueError):
            return
        finally:
            try:
                sel.close()
            except OSError:
                pass
            self._untrack(up)
            for s in (client, up):
                try:
                    s.close()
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
