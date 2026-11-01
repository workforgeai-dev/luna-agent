"""P1-B.1b: framing HTTP/1.1 e isolamento de hop-by-hop."""
import inspect
import socket
import threading
import time

from agent.mcp.egress import EgressPolicy, EgressProxy


class _Server:
    def __init__(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(2)
        self.sock.settimeout(2.0)
        self.port = self.sock.getsockname()[1]
        self.requests = []
        self.response = (b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n"
                         b"Connection: close\r\n\r\nok")
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        try:
            conn, _ = self.sock.accept()
        except (OSError, socket.timeout):
            return
        with conn:
            conn.settimeout(0.4)
            data = b""
            try:
                while True:
                    try:
                        chunk = conn.recv(65536)
                    except socket.timeout:
                        break
                    if not chunk:
                        break
                    data += chunk
                    if b"\r\n\r\n" in data:
                        # pequena janela para o body, sem depender de sleeps
                        time.sleep(0.02)
            except OSError:
                pass
            self.requests.append(data)
            try:
                conn.sendall(self.response)
            except OSError:
                pass

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass
        self.thread.join(2)


def _proxy(port, *, max_body=1024, request_timeout=30.0):
    params = inspect.signature(EgressProxy).parameters
    kwargs = {"server_id": "p1b1b", "connect_timeout": 1.0}
    if "request_timeout" in params:
        kwargs["request_timeout"] = request_timeout
    if "max_body" in params:
        kwargs["max_body"] = max_body
    p = EgressProxy(EgressPolicy(("localhost",), (port,), allow_private=True),
                    **kwargs)
    return p, p.start()


def _request(path, raw, *, shutdown=True):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(3)
    try:
        s.connect(str(path))
        s.sendall(raw)
        if shutdown:
            try:
                s.shutdown(socket.SHUT_WR)
            except OSError:
                pass
        out = b""
        while True:
            try:
                chunk = s.recv(4096)
            except (socket.timeout, ConnectionResetError, BrokenPipeError):
                break
            if not chunk:
                break
            out += chunk
        return out
    finally:
        s.close()


def _raw(port, headers=(), body=b"", method=b"GET", target=None, version=b"HTTP/1.1"):
    target = target or f"http://localhost:{port}/".encode()
    lines = [method + b" " + target + b" " + version,
             f"Host: localhost:{port}".encode()]
    if isinstance(headers, (bytes, bytearray)):
        header_block = bytes(headers)
    else:
        header_block = b"\r\n".join(headers)
    return b"\r\n".join(lines + ([header_block] if header_block else [])) + b"\r\n\r\n" + body


def _denied(raw, *, max_body=1024):
    srv = _Server()
    p, path = _proxy(srv.port, max_body=max_body)
    try:
        out = _request(path, _raw(srv.port, raw))
        time.sleep(0.05)
        assert b"403" in out or out == b"", out
        assert srv.requests == []
    finally:
        p.stop(); srv.close()


def test_content_length_valido_e_corpo_exacto():
    srv = _Server()
    p, path = _proxy(srv.port)
    try:
        raw = _raw(srv.port, [b"Content-Length: 5"], b"hello")
        assert b"200" in _request(path, raw)
        srv.thread.join(2)
        assert srv.requests[0].endswith(b"hello")
    finally:
        p.stop(); srv.close()


def test_content_length_duplicado_igual_e_rejeitado():
    _denied(b"Content-Length: 5\r\nContent-Length: 5")


def test_content_length_duplicado_diferente_e_rejeitado():
    _denied(b"Content-Length: 5\r\nContent-Length: 6")


def test_content_length_invalido_e_rejeitado():
    for value in (b"5, 5", b"+5", b"-1", b" 5 5", b"0x5",
                  b"999999999999999999999999999999"):
        _denied(b"Content-Length: " + value)


def test_content_length_acima_do_limite_e_rejeitado():
    _denied(b"Content-Length: 20", max_body=8)


def test_transfer_encoding_chunked_valido_e_desfeito():
    srv = _Server()
    p, path = _proxy(srv.port)
    try:
        body = b"5\r\nhello\r\n0\r\n\r\n"
        raw = _raw(srv.port, [b"Transfer-Encoding: chunked"], body)
        assert b"200" in _request(path, raw)
        srv.thread.join(2)
        got = srv.requests[0]
        assert got.endswith(b"hello")
        assert b"Transfer-Encoding:" not in got
        assert b"Content-Length: 5\r\n" in got
    finally:
        p.stop(); srv.close()


def test_transfer_encoding_duplicado_ou_adicional_ou_com_cl_e_rejeitado():
    for headers in (
        [b"Transfer-Encoding: chunked", b"Transfer-Encoding: chunked"],
        [b"Transfer-Encoding: gzip, chunked"],
        [b"Transfer-Encoding: chunked", b"Content-Length: 5"],
    ):
        _denied(b"\r\n".join(headers), max_body=1024)


def test_chunked_invalido_incompleto_e_com_trailer_malformado_rejeitado():
    for body in (
        b"zz\r\nhello\r\n0\r\n\r\n",
        b"5\r\nhello\r\n0\r\n",
        b"5\r\nhello\r\n0\r\nX: y\r\n\r\n",
        b"5\r\nhelloX\r\n0\r\n\r\n",
        b"1\r\naX\r\n0\r\n\r\n",
    ):
        srv = _Server()
        p, path = _proxy(srv.port)
        try:
            out = _request(path, _raw(srv.port, [b"Transfer-Encoding: chunked"], body))
            assert b"403" in out, (body, out)
            time.sleep(0.05)
            assert srv.requests == [], body
        finally:
            p.stop(); srv.close()


def test_corpo_incompleto_nao_chega_ao_destino():
    srv = _Server()
    p, path = _proxy(srv.port)
    try:
        raw = _raw(srv.port, [b"Content-Length: 10"], b"abc")
        out = _request(path, raw)
        assert b"403" in out
        time.sleep(0.05)
        assert srv.requests == []
    finally:
        p.stop(); srv.close()


def test_bytes_excedentes_apos_corpo_e_pipelining_rejeitados():
    for make_raw in (
        lambda port: _raw(port, [b"Content-Length: 3"], b"abcEXTRA"),
        lambda port: _raw(port) + _raw(port),
    ):
        srv = _Server()
        p, path = _proxy(srv.port)
        try:
            out = _request(path, make_raw(srv.port))
            assert b"403" in out
            time.sleep(0.05)
            assert srv.requests == []
        finally:
            p.stop(); srv.close()


def test_hop_by_hop_e_connection_tokens_nao_atravessam():
    srv = _Server()
    p, path = _proxy(srv.port)
    try:
        headers = [b"Connection: keep-alive, X-Hop", b"X-Hop: secreto",
                   b"Proxy-Connection: keep-alive", b"Keep-Alive: timeout=5",
                   b"TE: trailers", b"Trailer: X-Trailer", b"Upgrade: websocket"]
        raw = _raw(srv.port, headers)
        assert b"200" in _request(path, raw)
        srv.thread.join(2)
        got = srv.requests[0].lower()
        assert b"x-hop:" not in got
        assert b"proxy-connection:" not in got
        assert b"keep-alive:" not in got
        assert b"te:" not in got
        assert b"trailer:" not in got
        assert b"upgrade:" not in got
        assert b"connection: close" in got
    finally:
        p.stop(); srv.close()


def test_connection_nomeando_host_e_ambiguo_e_rejeitado():
    _denied(b"Connection: Host")


def test_headers_duplicados_linhas_longas_e_controlo_rejeitados():
    _denied(b"X-Test: a\r\nX-Test: b")
    _denied(b"X-Test: " + b"a" * 9000)
    _denied(b"X-Test: a\x01b")
    _denied(b"Bad Header: x")


def test_limite_de_headers_e_rejeitado():
    headers = [f"X-{i}: x".encode() for i in range(130)]
    _denied(b"\r\n".join(headers))


def test_fragmentacao_do_pedido_e_do_corpo_e_aceite():
    srv = _Server()
    p, path = _proxy(srv.port)
    try:
        raw = _raw(srv.port, [b"Content-Length: 5"], b"hello")
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(3); s.connect(str(path))
        for part in (raw[:10], raw[10:40], raw[40:60], raw[60:]):
            s.sendall(part); time.sleep(0.01)
        try: s.shutdown(socket.SHUT_WR)
        except OSError: pass
        out = b""
        while True:
            try: chunk = s.recv(4096)
            except socket.timeout: break
            if not chunk: break
            out += chunk
        s.close()
        assert b"200" in out
        srv.thread.join(2)
        assert srv.requests[0].endswith(b"hello")
    finally:
        p.stop(); srv.close()


def test_host_authority_p1b1a_continua_activa():
    srv = _Server()
    p, path = _proxy(srv.port)
    try:
        out = _request(path, _raw(srv.port, [b"Host: internal.invalid"]))
        assert b"403" in out
        time.sleep(0.05)
        assert srv.requests == []
    finally:
        p.stop(); srv.close()


def test_chunked_multiplo_valido_e_corpo_exacto():
    srv = _Server()
    p, path = _proxy(srv.port)
    try:
        body = b"1\r\na\r\n1\r\nb\r\n0\r\n\r\n"
        raw = _raw(srv.port, [b"Transfer-Encoding: chunked"], body)
        assert b"200" in _request(path, raw)
        srv.thread.join(2)
        got = srv.requests[0]
        assert got.endswith(b"ab")
        assert b"Content-Length: 2\r\n" in got
    finally:
        p.stop(); srv.close()


def test_chunked_acima_do_limite_e_extra_rejeitados():
    for body, max_body in ((b"10\r\n" + b"x" * 16 + b"\r\n0\r\n\r\n", 8),
                           (b"0\r\n\r\nEXTRA", 1024)):
        srv = _Server()
        p, path = _proxy(srv.port, max_body=max_body)
        try:
            out = _request(path, _raw(srv.port, [b"Transfer-Encoding: chunked"], body))
            assert b"403" in out, body
            time.sleep(0.05)
            assert srv.requests == [], body
        finally:
            p.stop(); srv.close()


def test_http_10_linha_com_tab_e_expect_rejeitados():
    for raw in (
        _raw(0, version=b"HTTP/1.0"),
        _raw(0, method=b"GET\t"),
        _raw(0, [b"Expect: 100-continue"]),
    ):
        srv = _Server()
        p, path = _proxy(srv.port)
        try:
            raw2 = raw.replace(b"localhost:0", f"localhost:{srv.port}".encode())
            out = _request(path, raw2)
            assert b"403" in out
            time.sleep(0.05)
            assert srv.requests == []
        finally:
            p.stop(); srv.close()


def test_obs_fold_e_connection_duplicado_rejeitados():
    _denied(b"X-Test: a\r\n b")
    _denied(b"Connection: close\r\nConnection: close")


def test_transfer_encoding_non_chunked_com_content_length_rejeitado():
    _denied(b"Transfer-Encoding: identity\r\nContent-Length: 5")


def test_chunk_extension_e_trailers_nao_suportados():
    for body in (b"5;x=1\r\nhello\r\n0\r\n\r\n",
                 b"5\r\nhello\r\n0\r\nX-T: y\r\n\r\n"):
        srv = _Server()
        p, path = _proxy(srv.port)
        try:
            out = _request(path, _raw(srv.port, [b"Transfer-Encoding: chunked"], body))
            assert b"403" in out, body
            time.sleep(0.05)
            assert srv.requests == [], body
        finally:
            p.stop(); srv.close()


def test_te_trailers_e_hop_by_hop_e_removido_com_content_length():
    srv = _Server()
    p, path = _proxy(srv.port)
    try:
        raw = _raw(srv.port, [b"TE: trailers", b"Content-Length: 3"], b"abc")
        assert b"200" in _request(path, raw)
        srv.thread.join(2)
        got = srv.requests[0].lower()
        assert b"te:" not in got and b"content-length: 3\r\n" in got
    finally:
        p.stop(); srv.close()


def test_connection_nao_pode_nomear_framing():
    for token in (b"content-length", b"transfer-encoding"):
        _denied(b"Connection: " + token)


def test_timeout_de_corpo_incompleto_falha_fechado():
    srv = _Server()
    p, path = _proxy(srv.port, request_timeout=0.1)
    try:
        out = _request(path, _raw(srv.port, [b"Content-Length: 5"], b"a"),
                       shutdown=False)
        assert b"403" in out
        time.sleep(0.05)
        assert srv.requests == []
    finally:
        p.stop(); srv.close()


def test_headers_acima_do_limite_total_rejeitados():
    _denied(b"X-Test: " + b"a" * 70000)
