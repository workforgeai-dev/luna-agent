"""P1-B.1a: autoridade HTTP (URL validado vs Host encaminhado)."""
import socket
import threading
import time

from agent.mcp.egress import EgressPolicy, EgressProxy


class _Server:
    def __init__(self, family=socket.AF_INET, host="127.0.0.1"):
        self.sock = socket.socket(family, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind((host, 0))
        self.sock.listen(1)
        self.sock.settimeout(2.0)
        self.host = host
        self.port = self.sock.getsockname()[1]
        self.requests = []
        self.response = b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok"
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        try:
            conn, _ = self.sock.accept()
        except (OSError, socket.timeout):
            return
        with conn:
            data = b""
            try:
                while b"\r\n\r\n" not in data and len(data) < 65536:
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    data += chunk
                self.requests.append(data)
                conn.sendall(self.response)
            except OSError:
                pass

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass
        self.thread.join(2)


def _request(path, raw: bytes) -> bytes:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(3)
    try:
        s.connect(str(path))
        s.sendall(raw)
        out = b""
        while True:
            try:
                chunk = s.recv(4096)
            except socket.timeout:
                break
            if not chunk:
                break
            out += chunk
        return out
    finally:
        s.close()


def _proxy(hosts, ports, *, allow_private=True):
    p = EgressProxy(EgressPolicy(tuple(hosts), tuple(ports), allow_private=allow_private),
                    server_id="p1b1a", connect_timeout=1.0)
    return p, p.start()


def _raw(url, host=None, extra=b"", method=b"GET"):
    lines = [method + b" " + url.encode("latin1") + b" HTTP/1.1"]
    if host is not None:
        lines.append(b"Host: " + host.encode("latin1"))
    if extra:
        lines.append(extra)
    return b"\r\n".join(lines) + b"\r\n\r\n"


def test_host_divergente_nao_selecciona_virtual_host():
    srv = _Server()
    p, path = _proxy(["localhost"], [srv.port])
    try:
        out = _request(path, _raw(f"http://localhost:{srv.port}/", "internal.invalid"))
        assert b"403" in out
        time.sleep(0.05)
        assert srv.requests == []
    finally:
        p.stop(); srv.close()


def test_host_ausente_e_rejeitado():
    srv = _Server()
    p, path = _proxy(["localhost"], [srv.port])
    try:
        out = _request(path, _raw(f"http://localhost:{srv.port}/", None))
        assert b"403" in out
        time.sleep(0.05)
        assert srv.requests == []
    finally:
        p.stop(); srv.close()


def test_host_duplicado_e_rejeitado_mesmo_igual():
    srv = _Server()
    p, path = _proxy(["localhost"], [srv.port])
    try:
        raw = (f"GET http://localhost:{srv.port}/ HTTP/1.1\r\n"
               f"Host: localhost:{srv.port}\r\nHost: localhost:{srv.port}\r\n\r\n").encode()
        out = _request(path, raw)
        assert b"403" in out
        time.sleep(0.05)
        assert srv.requests == []
    finally:
        p.stop(); srv.close()


def test_host_malformado_e_rejeitado():
    srv = _Server()
    p, path = _proxy(["localhost"], [srv.port])
    try:
        for bad in (b"", b"localhost:bad", b"localhost:0", b"localhost:70000",
                    b"localhost,other", b"[::1", b"local host"):
            out = _request(path, _raw(f"http://localhost:{srv.port}/", bad.decode("latin1")))
            assert b"403" in out, bad
    finally:
        p.stop(); srv.close()


def test_porta_divergente_e_rejeitada():
    srv = _Server()
    p, path = _proxy(["localhost"], [srv.port])
    try:
        out = _request(path, _raw(f"http://localhost:{srv.port}/", "localhost"))
        assert b"403" in out
        time.sleep(0.05)
        assert srv.requests == []
    finally:
        p.stop(); srv.close()


def test_host_canonico_case_trailing_dot_e_reescrito():
    srv = _Server()
    p, path = _proxy(["localhost"], [srv.port])
    try:
        out = _request(path, _raw(f"http://localhost:{srv.port}/",
                                  f"LOCALHOST.:{srv.port}"))
        assert b"200" in out
        srv.thread.join(2)
        got = srv.requests[0].decode("latin1")
        assert f"Host: localhost:{srv.port}\r\n" in got
    finally:
        p.stop(); srv.close()


def test_url_permitido_host_nao_permitido_nao_chega_ao_servidor():
    srv = _Server()
    p, path = _proxy(["localhost"], [srv.port])
    try:
        out = _request(path, _raw(f"http://localhost:{srv.port}/", "evil.invalid"))
        assert b"403" in out
        time.sleep(0.05)
        assert srv.requests == []
    finally:
        p.stop(); srv.close()


def test_url_nao_permitido_com_host_aparentemente_permitido():
    srv = _Server()
    p, path = _proxy(["localhost"], [srv.port])
    try:
        out = _request(path, _raw("http://evil.invalid/", "localhost"))
        assert b"403" in out
        time.sleep(0.05)
        assert srv.requests == []
    finally:
        p.stop(); srv.close()


def test_absolute_form_contraditorio_e_userinfo_rejeitados():
    srv = _Server()
    p, path = _proxy(["localhost"], [srv.port])
    try:
        for raw in (
            _raw(f"http://localhost:{srv.port}/", "evil.invalid"),
            _raw(f"http://user:pass@localhost:{srv.port}/", f"localhost:{srv.port}"),
            _raw(f"http://localhost:{srv.port}/", f"localhost:{srv.port}",
                 extra=b"Host: evil.invalid"),
        ):
            assert b"403" in _request(path, raw)
        time.sleep(0.05)
        assert srv.requests == []
    finally:
        p.stop(); srv.close()


def test_origin_form_nao_suportado_falha_fechado():
    srv = _Server()
    p, path = _proxy(["localhost"], [srv.port])
    try:
        raw = (f"GET / HTTP/1.1\r\nHost: localhost:{srv.port}\r\n\r\n").encode()
        out = _request(path, raw)
        assert b"403" in out
        time.sleep(0.05)
        assert srv.requests == []
    finally:
        p.stop(); srv.close()


def test_ipv4_real_com_host_canonico():
    srv = _Server()
    p, path = _proxy(["127.0.0.1"], [srv.port])
    try:
        out = _request(path, _raw(f"http://127.0.0.1:{srv.port}/", f"127.0.0.1:{srv.port}"))
        assert b"200" in out
        srv.thread.join(2)
        assert srv.requests
    finally:
        p.stop(); srv.close()


def test_ipv6_representacoes_equivalentes():
    # O bind IPv6 local não é usado aqui: `_ip_ok` existente recusa ::1 mesmo
    # com allow_private=True. O teste isola a canonicalização URL↔Host.
    srv = _Server()
    p, path = _proxy(["::1"], [srv.port])
    real_resolve = p._resolve
    p._resolve = lambda host, port: real_resolve("127.0.0.1", port)
    try:
        out = _request(path, _raw(f"http://[::1]:{srv.port}/",
                                  f"[0:0:0:0:0:0:0:1]:{srv.port}"))
        assert b"200" in out
        srv.thread.join(2)
        assert b"Host: [::1]:" + str(srv.port).encode() in srv.requests[0]
    finally:
        p.stop(); srv.close()


def test_idna_host_e_normalizado():
    srv = _Server()
    p, path = _proxy(["xn--bcher-kva.test"], [srv.port])
    real_resolve = p._resolve

    def resolve(host, port):
        assert host == "xn--bcher-kva.test"
        return real_resolve("127.0.0.1", port)

    p._resolve = resolve
    try:
        out = _request(path, _raw(f"http://bücher.test:{srv.port}/",
                                  f"xn--bcher-kva.test:{srv.port}"))
        assert b"200" in out
        srv.thread.join(2)
        assert b"Host: xn--bcher-kva.test:" + str(srv.port).encode() in srv.requests[0]
    finally:
        p.stop(); srv.close()


def test_authority_canonica_portas_default_e_trailing_dot():
    from agent.mcp.egress import _authority, _parse_host_header
    assert _authority("localhost", 80, "http") == "localhost"
    assert _authority("localhost", 8080, "http") == "localhost:8080"
    assert _parse_host_header("LOCALHOST.:80", 80) == ("localhost", 80)
    assert _parse_host_header("[::1]:8080", 80) == ("::1", 8080)
