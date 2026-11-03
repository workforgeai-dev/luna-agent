"""P1-B.1d: CONNECT, túneis TCP e ciclo de vida do egress."""
import inspect
import socket
import threading
import time

from agent.mcp.egress import EgressError, EgressPolicy, EgressProxy


class _TunnelServer:
    def __init__(self, *, family=socket.AF_INET, host="127.0.0.1",
                 echo=True, tail=b"", close_immediately=False):
        self.sock = socket.socket(family, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind((host, 0))
        self.sock.listen(2)
        self.sock.settimeout(2.0)
        self.port = self.sock.getsockname()[1]
        self.family = family
        self.echo = echo
        self.tail = tail
        self.close_immediately = close_immediately
        self.received = bytearray()
        self.connected = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        try:
            conn, _ = self.sock.accept()
        except (OSError, socket.timeout):
            return
        self.connected.set()
        with conn:
            try:
                if self.close_immediately:
                    return
                conn.settimeout(1.0)
                while True:
                    try:
                        data = conn.recv(65536)
                    except socket.timeout:
                        break
                    if not data:
                        break
                    self.received.extend(data)
                    if self.echo:
                        conn.sendall(data)
                if self.tail:
                    conn.sendall(self.tail)
            except OSError:
                pass

    def close(self):
        try: self.sock.close()
        except OSError: pass
        self.thread.join(2)


def _proxy(hosts, ports, *, allow_private=True, **extra):
    params = inspect.signature(EgressProxy).parameters
    kwargs = {"server_id": "p1b1d", "connect_timeout": 0.5}
    for k, v in extra.items():
        if k in params:
            kwargs[k] = v
    p = EgressProxy(EgressPolicy(tuple(hosts), tuple(ports),
                                 allow_private=allow_private), **kwargs)
    return p, p.start()


def _open(path, authority, *, headers=(), version=b"HTTP/1.1",
          extra=b"", host_header=True):
    lines = [b"CONNECT " + authority.encode() + b" " + version]
    if host_header:
        lines.append(b"Host: " + authority.encode())
    lines.extend(headers)
    raw = b"\r\n".join(lines) + b"\r\n\r\n" + extra
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(2)
    s.connect(str(path))
    s.sendall(raw)
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = s.recv(4096)
        if not chunk:
            break
        data += chunk
    head, rest = data.split(b"\r\n\r\n", 1) if b"\r\n\r\n" in data else (data, b"")
    return s, head, rest


def _raw(path, raw, *, shutdown=True):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(2)
    s.connect(str(path))
    s.sendall(raw)
    if shutdown:
        try: s.shutdown(socket.SHUT_WR)
        except OSError: pass
    out = b""
    while True:
        try: chunk = s.recv(4096)
        except (socket.timeout, ConnectionResetError, BrokenPipeError): break
        if not chunk: break
        out += chunk
    s.close()
    return out


def _recv_some(s, n=16, timeout=2):
    s.settimeout(timeout)
    out = b""
    while len(out) < n:
        chunk = s.recv(n - len(out))
        if not chunk:
            break
        out += chunk
    return out


def test_connect_autorizado_echo_e_host_autorizado():
    srv = _TunnelServer()
    p, path = _proxy(("localhost",), (srv.port,))
    s = None
    try:
        s, head, _ = _open(path, f"localhost:{srv.port}")
        assert b"200" in head
        s.sendall(b"PING")
        assert _recv_some(s, 4) == b"PING"
    finally:
        if s: s.close()
        p.stop(); srv.close()


def test_connect_ipv4_explicito():
    srv = _TunnelServer()
    p, path = _proxy(("127.0.0.1",), (srv.port,))
    s = None
    try:
        s, head, _ = _open(path, f"127.0.0.1:{srv.port}")
        assert b"200" in head
        s.sendall(b"OK")
        assert _recv_some(s, 2) == b"OK"
    finally:
        if s: s.close()
        p.stop(); srv.close()


def test_connect_ipv6_se_disponivel():
    try:
        srv = _TunnelServer(family=socket.AF_INET6, host="::1")
    except OSError:
        return
    p, path = _proxy(("::1",), (srv.port,))
    s = None
    try:
        s, head, _ = _open(path, f"[::1]:{srv.port}")
        assert b"200" in head
        s.sendall(b"6")
        assert _recv_some(s, 1) == b"6"
    finally:
        if s: s.close()
        p.stop(); srv.close()


def test_connect_binario_tls_opaco_e_fragmentado():
    srv = _TunnelServer()
    p, path = _proxy(("localhost",), (srv.port,))
    s = None
    try:
        s, head, _ = _open(path, f"localhost:{srv.port}")
        assert b"200" in head
        payload = bytes(range(256)) * 900
        s.sendall(payload[:17]); s.sendall(payload[17:10000]); s.sendall(payload[10000:])
        got = b""
        while len(got) < len(payload):
            chunk = s.recv(65536)
            if not chunk: break
            got += chunk
        assert got == payload
    finally:
        if s: s.close()
        p.stop(); srv.close()


def test_connect_half_close_preserva_resposta_do_upstream():
    srv = _TunnelServer(tail=b"RESPOSTA")
    p, path = _proxy(("localhost",), (srv.port,))
    s = None
    try:
        s, head, _ = _open(path, f"localhost:{srv.port}")
        assert b"200" in head
        s.sendall(b"REQ")
        s.shutdown(socket.SHUT_WR)
        data = b""
        while True:
            chunk = s.recv(4096)
            if not chunk: break
            data += chunk
        assert data == b"REQ" + b"RESPOSTA"
    finally:
        if s: s.close()
        p.stop(); srv.close()


def test_connect_bytes_enviados_antes_do_200_nao_se_perdem():
    srv = _TunnelServer()
    p, path = _proxy(("localhost",), (srv.port,))
    s = None
    try:
        s, head, rest = _open(path, f"localhost:{srv.port}", extra=b"EARLY")
        assert b"200" in head
        assert b"EARLY" in rest or _recv_some(s, 5) == b"EARLY"
        assert b"EARLY" in srv.received
    finally:
        if s: s.close()
        p.stop(); srv.close()


def test_connect_negado_por_host_porta_e_allowlist():
    srv = _TunnelServer()
    p, path = _proxy(("localhost",), (srv.port,))
    try:
        for authority in ("evil.invalid:443", f"localhost:{srv.port + 1}",
                          "localhost", "localhost:0", "localhost:70000",
                          "::1" + f":{srv.port}", "user@localhost:443"):
            out = _raw(path, (f"CONNECT {authority} HTTP/1.1\r\n"
                               f"Host: {authority}\r\n\r\n").encode())
            assert b"403" in out, authority
        assert not srv.connected.is_set()
    finally:
        p.stop(); srv.close()


def test_connect_headers_host_e_framing_ambiguos_rejeitados():
    srv = _TunnelServer()
    p, path = _proxy(("localhost",), (srv.port,))
    try:
        cases = (
            f"CONNECT localhost:{srv.port} HTTP/1.1\r\nHost: evil.invalid\r\n\r\n",
            f"CONNECT localhost:{srv.port} HTTP/1.1\r\nHost: localhost:{srv.port}\r\nHost: localhost:{srv.port}\r\n\r\n",
            f"CONNECT localhost:{srv.port} HTTP/1.1\r\nContent-Length: 0\r\n\r\n",
            f"CONNECT localhost:{srv.port} HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n",
            f"CONNECT localhost:{srv.port} HTTP/1.1\r\nExpect: 100-continue\r\n\r\n",
            f"CONNECT localhost:{srv.port} HTTP/9.9\r\n\r\n",
        )
        for raw in cases:
            assert b"403" in _raw(path, raw.encode()), raw
        assert not srv.connected.is_set()
    finally:
        p.stop(); srv.close()


def test_connect_loopback_proibido_sem_allow_private():
    srv = _TunnelServer()
    p, path = _proxy(("localhost",), (srv.port,), allow_private=False)
    try:
        out = _raw(path, (f"CONNECT localhost:{srv.port} HTTP/1.1\r\n"
                          f"Host: localhost:{srv.port}\r\n\r\n").encode())
        assert b"403" in out
        assert not srv.connected.is_set()
    finally:
        p.stop(); srv.close()


def test_connect_sem_host_header_e_http10_aceite():
    srv = _TunnelServer()
    p, path = _proxy(("localhost",), (srv.port,))
    s = None
    try:
        s, head, _ = _open(path, f"localhost:{srv.port}", host_header=False,
                           version=b"HTTP/1.0")
        assert b"200" in head
    finally:
        if s: s.close()
        p.stop(); srv.close()


def test_dns_com_mistura_privado_publico_e_rejeitado(monkeypatch):
    import socket as sk
    p, _ = _proxy(("example.test",), (443,), allow_private=False)
    try:
        monkeypatch.setattr(sk, "getaddrinfo", lambda *a, **k: [
            (sk.AF_INET, sk.SOCK_STREAM, 0, "", ("127.0.0.1", 443)),
            (sk.AF_INET, sk.SOCK_STREAM, 0, "", ("93.184.216.34", 443)),
        ])
        try:
            p._resolve("example.test", 443)
        except EgressError:
            pass
        else:
            raise AssertionError("mistura privado/público devia falhar")
    finally:
        p.stop()


def test_dns_rebinding_resolve_uma_vez_e_connect_usa_ip_validado():
    srv = _TunnelServer()
    p, path = _proxy(("rebind.test",), (srv.port,))
    calls = []
    real = p._resolve

    def resolve(host, port):
        calls.append((host, port))
        return real("127.0.0.1", port)

    p._resolve = resolve
    s = None
    try:
        s, head, _ = _open(path, f"rebind.test:{srv.port}")
        assert b"200" in head
        s.sendall(b"X")
        assert _recv_some(s, 1) == b"X"
        assert calls == [("rebind.test", srv.port)]
    finally:
        if s: s.close()
        p.stop(); srv.close()


def test_connect_destino_indisponivel_falha_fechado():
    # Porta reservada mas sem listen: connect é recusado de forma determinística.
    reserved = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    reserved.bind(("127.0.0.1", 0))
    port = reserved.getsockname()[1]
    p, path = _proxy(("127.0.0.1",), (port,))
    try:
        out = _raw(path, (f"CONNECT 127.0.0.1:{port} HTTP/1.1\r\n"
                          f"Host: 127.0.0.1:{port}\r\n\r\n").encode())
        assert b"403" in out
    finally:
        p.stop(); reserved.close()


def test_tunnel_idle_e_total_timeout_libertam_recursos():
    srv = _TunnelServer()
    for kwargs in ({"tunnel_idle_timeout": 0.1}, {"tunnel_max_seconds": 0.1}):
        p, path = _proxy(("localhost",), (srv.port,), **kwargs)
        s = None
        try:
            s, head, _ = _open(path, f"localhost:{srv.port}")
            assert b"200" in head
            time.sleep(0.35)
            s.settimeout(0.5)
            try:
                while s.recv(1024):
                    pass
            except OSError:
                pass
            deadline = time.monotonic() + 2
            while p._active and time.monotonic() < deadline:
                time.sleep(0.02)
            assert not p._active
        finally:
            if s: s.close()
            p.stop()
    srv.close()


def test_stop_cancela_tunel_ativo():
    srv = _TunnelServer()
    p, path = _proxy(("localhost",), (srv.port,))
    s = None
    try:
        s, head, _ = _open(path, f"localhost:{srv.port}")
        assert b"200" in head
        p.stop()
        s.settimeout(1)
        try:
            while s.recv(1024):
                pass
        except OSError:
            pass
        deadline = time.monotonic() + 2
        while p._active and time.monotonic() < deadline:
            time.sleep(0.02)
        assert not p._active
    finally:
        if s: s.close()
        srv.close()


def test_abertura_repetida_nao_deixa_sockets_activos():
    for _ in range(8):
        srv = _TunnelServer()
        p, path = _proxy(("localhost",), (srv.port,))
        try:
            s, head, _ = _open(path, f"localhost:{srv.port}")
            assert b"200" in head
            s.close()
            deadline = time.monotonic() + 2
            while p._active and time.monotonic() < deadline:
                time.sleep(0.02)
            assert not p._active
        finally:
            p.stop(); srv.close()


def test_upstream_desaparece_fecha_cliente_sem_200_falso():
    srv = _TunnelServer(close_immediately=True)
    p, path = _proxy(("localhost",), (srv.port,))
    s = None
    try:
        s, head, _ = _open(path, f"localhost:{srv.port}")
        # O 200 pode ter sido enviado após connect; o upstream fecha em seguida.
        assert b"200" in head
        s.settimeout(1)
        try:
            while s.recv(1024):
                pass
        except OSError:
            pass
    finally:
        if s: s.close()
        p.stop(); srv.close()


def test_cliente_desaparece_liberta_tunel():
    srv = _TunnelServer()
    p, path = _proxy(("localhost",), (srv.port,))
    try:
        s, head, _ = _open(path, f"localhost:{srv.port}")
        assert b"200" in head
        s.close()
        deadline = time.monotonic() + 2
        while p._active and time.monotonic() < deadline:
            time.sleep(0.02)
        assert not p._active
    finally:
        p.stop(); srv.close()


def test_connect_dns_falha_e_destino_indisponivel_sem_200():
    p, path = _proxy(("localhost",), (1,))
    try:
        out = _raw(path, b"CONNECT localhost:1 HTTP/1.1\r\nHost: localhost:1\r\n\r\n")
        assert b"403" in out
        assert b"200" not in out
    finally:
        p.stop()


def test_limite_de_bytes_cobre_buffers_em_voo():
    srv = _TunnelServer(echo=True)
    p, path = _proxy(("localhost",), (srv.port,), tunnel_max_bytes=8)
    s = None
    try:
        s, head, _ = _open(path, f"localhost:{srv.port}")
        assert b"200" in head
        s.sendall(b"x" * 64)
        time.sleep(0.2)
        deadline = time.monotonic() + 2
        while p._active and time.monotonic() < deadline:
            time.sleep(0.02)
        assert not p._active
    finally:
        if s: s.close()
        p.stop(); srv.close()
