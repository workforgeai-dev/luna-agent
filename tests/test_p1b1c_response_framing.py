"""P1-B.1c: framing estrito de respostas HTTP e response smuggling."""
import inspect
import socket
import threading
import time

from agent.mcp.egress import EgressPolicy, EgressProxy


class _Upstream:
    def __init__(self, response: bytes, *, fragments=(), hold=0.0):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(1)
        self.sock.settimeout(2.0)
        self.port = self.sock.getsockname()[1]
        self.response = response
        self.fragments = fragments
        self.hold = hold
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        try:
            conn, _ = self.sock.accept()
        except (OSError, socket.timeout):
            return
        with conn:
            try:
                conn.settimeout(1.0)
                conn.recv(65536)
                if self.fragments:
                    for part in self.fragments:
                        conn.sendall(part)
                        time.sleep(0.01)
                else:
                    conn.sendall(self.response)
                if self.hold:
                    time.sleep(self.hold)
            except OSError:
                pass

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass
        self.thread.join(2)


def _proxy(port, *, max_body=1024, response_timeout=30.0):
    params = inspect.signature(EgressProxy).parameters
    kwargs = {"server_id": "p1b1c", "connect_timeout": 1.0}
    if "max_body" in params:
        kwargs["max_body"] = max_body
    if "response_timeout" in params:
        kwargs["response_timeout"] = response_timeout
    p = EgressProxy(EgressPolicy(("localhost",), (port,), allow_private=True),
                    **kwargs)
    return p, p.start()


def _request(path, port, method="GET"):
    raw = (f"{method} http://localhost:{port}/ HTTP/1.1\r\n"
           f"Host: localhost:{port}\r\nConnection: close\r\n\r\n").encode()
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(3)
    try:
        s.connect(str(path))
        s.sendall(raw)
        try: s.shutdown(socket.SHUT_WR)
        except OSError: pass
        out = b""
        while True:
            try:
                chunk = s.recv(65536)
            except (socket.timeout, ConnectionResetError, BrokenPipeError):
                break
            if not chunk:
                break
            out += chunk
        return out
    finally:
        s.close()


def _run(response, *, request_method="GET", max_body=1024,
         response_timeout=30.0, fragments=(), hold=0.0):
    up = _Upstream(response, fragments=fragments, hold=hold)
    p, path = _proxy(up.port, max_body=max_body,
                     response_timeout=response_timeout)
    try:
        return _request(path, up.port, request_method), up
    finally:
        p.stop(); up.close()


def test_content_length_valido_reconstruido():
    out, _ = _run(b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\nhello")
    assert out.startswith(b"HTTP/1.1 200 OK\r\n")
    assert b"Content-Length: 5\r\n" in out
    assert out.endswith(b"hello")


def test_content_length_duplicado_e_invalido_rejeitados():
    for response in (
        b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\nContent-Length: 5\r\n\r\nhello",
        b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\nContent-Length: 4\r\n\r\nhello",
        b"HTTP/1.1 200 OK\r\nContent-Length: +5\r\n\r\nhello",
        b"HTTP/1.1 200 OK\r\nContent-Length: 999999999999999999999999\r\n\r\nx",
    ):
        out, _ = _run(response)
        assert b"502" in out and b"hello" not in out


def test_corpo_incompleto_ou_excedente_rejeitado():
    for response in (
        b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\nabc",
        b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nokEXTRA",
        b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nokHTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n",
    ):
        out, _ = _run(response)
        assert b"502" in out and b"EXTRA" not in out


def test_sem_framing_ou_delimitado_por_fecho_rejeitado():
    out, _ = _run(b"HTTP/1.1 200 OK\r\n\r\nhello")
    assert b"502" in out and b"hello" not in out


def test_transfer_encoding_chunked_valido_desfeito():
    response = b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n5\r\nhello\r\n0\r\n\r\n"
    out, _ = _run(response)
    assert b"200" in out
    assert b"Transfer-Encoding:" not in out
    assert b"Content-Length: 5\r\n" in out
    assert out.endswith(b"hello")


def test_transfer_encoding_ambiguo_invalido_e_com_cl_rejeitados():
    for response in (
        b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n",
        b"HTTP/1.1 200 OK\r\nTransfer-Encoding: gzip, chunked\r\n\r\n0\r\n\r\n",
        b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\nContent-Length: 0\r\n\r\n0\r\n\r\n",
    ):
        out, _ = _run(response)
        assert b"502" in out


def test_chunked_incompleto_invalido_extensao_e_trailer_rejeitados():
    for body in (b"zz\r\nhello\r\n0\r\n\r\n", b"5\r\nhello\r\n0\r\n",
                 b"5;x=1\r\nhello\r\n0\r\n\r\n",
                 b"5\r\nhello\r\n0\r\nX-T: y\r\n\r\n"):
        response = (b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n" + body)
        out, _ = _run(response)
        assert b"502" in out and b"hello" not in out, body


def test_hop_by_hop_e_connection_tokens_da_resposta_nao_passam():
    response = (b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n"
                b"Connection: keep-alive, X-Hop\r\nX-Hop: secreto\r\n"
                b"Proxy-Connection: keep-alive\r\nKeep-Alive: timeout=5\r\n"
                b"TE: trailers\r\nTrailer: X-T\r\nUpgrade: websocket\r\n"
                b"\r\nok")
    out, _ = _run(response)
    low = out.lower()
    assert b"200" in out and out.endswith(b"ok")
    assert b"x-hop:" not in low
    assert b"proxy-connection:" not in low
    assert b"keep-alive:" not in low
    assert b"te:" not in low
    assert b"trailer:" not in low
    assert b"upgrade:" not in low
    assert b"connection: close" in low


def test_respostas_sem_corpo_head_204_304():
    for method, response, code in (
        ("HEAD", b"HTTP/1.1 200 OK\r\nContent-Length: 99\r\n\r\n", b"200"),
        ("GET", b"HTTP/1.1 204 No Content\r\n\r\n", b"204"),
        ("GET", b"HTTP/1.1 304 Not Modified\r\nContent-Length: 9\r\n\r\n", b"304"),
    ):
        out, _ = _run(response, request_method=method)
        assert code in out
        assert b"Content-Length:" not in out


def test_respostas_1xx_e_101_rejeitadas():
    for code in (b"100 Continue", b"101 Switching Protocols", b"103 Early Hints"):
        out, _ = _run(b"HTTP/1.1 " + code + b"\r\nContent-Length: 0\r\n\r\n")
        assert b"502" in out


def test_resposta_sem_corpo_com_bytes_extra_rejeitada():
    for response in (
        b"HTTP/1.1 204 No Content\r\n\r\nX",
        b"HTTP/1.1 304 Not Modified\r\n\r\nX",
    ):
        out, _ = _run(response)
        assert b"502" in out and b"X" not in out.split(b"\r\n\r\n", 1)[-1]


def test_status_line_malformada_e_headers_duplicados_rejeitados():
    for response in (
        b"HTTP/1.1 20 Bad\r\nContent-Length: 0\r\n\r\n",
        b"HTTP/1.1 abc Bad\r\nContent-Length: 0\r\n\r\n",
        b"FTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n",
        b"HTTP/1.1 200 OK\r\nX-Test: a\r\nX-Test: b\r\n\r\n",
    ):
        out, _ = _run(response)
        assert b"502" in out


def test_http_10_com_framing_valido_e_aceite():
    out, _ = _run(b"HTTP/1.0 200 OK\r\nContent-Length: 2\r\n\r\nok")
    assert out.startswith(b"HTTP/1.0 200 OK\r\n")
    assert out.endswith(b"ok")


def test_fragmentacao_de_headers_e_corpo():
    response = b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\nhello"
    out, _ = _run(response, fragments=(response[:3], response[3:12],
                                        response[12:30], response[30:]))
    assert b"200" in out and out.endswith(b"hello")


def test_timeout_de_corpo_incompleto_falha_fechado():
    response = b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\nabc"
    out, _ = _run(response, response_timeout=0.1, hold=1.0)
    assert b"502" in out and b"abc" not in out.split(b"\r\n\r\n", 1)[-1]


def test_corpo_acima_do_limite_rejeitado():
    out, _ = _run(b"HTTP/1.1 200 OK\r\nContent-Length: 20\r\n\r\n" + b"x" * 20,
                  max_body=8)
    assert b"502" in out


def test_connection_nomeando_framing_na_resposta_rejeitada():
    out, _ = _run(b"HTTP/1.1 200 OK\r\nConnection: Content-Length\r\n"
                  b"Content-Length: 0\r\n\r\n")
    assert b"502" in out


def test_head_com_corpo_do_upstream_rejeitado():
    out, _ = _run(b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\nhello",
                  request_method="HEAD")
    assert b"502" in out and b"hello" not in out


def test_set_cookie_duplicado_e_permitido():
    response = (b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n"
                b"Set-Cookie: a=1\r\nSet-Cookie: b=2\r\n\r\nok")
    out, _ = _run(response)
    assert b"200" in out and out.endswith(b"ok")
    assert out.count(b"Set-Cookie:") == 2
