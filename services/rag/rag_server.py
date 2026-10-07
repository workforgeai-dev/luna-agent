#!/usr/bin/env python3
"""Serviços RAG locais: vectores sparse (BM25) e rerank cross-encoder.

Substituem os dois serviços que corriam no UM790Pro (8092 e 8091) e que o
`agent/knowledge.py` chama para a pesquisa híbrida. Os contratos HTTP são os
medidos em `docs/UM790-RAG-SERVER-PRESERVATION-2026-10-03.md`:

  sparse  POST {"query": str}                -> {"indices": [int], "values": [float]}
  rerank  POST {"query": str, "documents": [str]} -> {"scores": [float]}

Os modelos são os mesmos revisões preservadas em `~/.cache/fastembed`, por
caminho explícito: os índices do BM25 são hashes do token, logo um modelo ou um
stemmer diferente produziria índices que não casam com os do corpus já
indexado. A fidelidade está provada em `tests/test_rag_services_contract.py`.

Uso: rag_server.py {sparse|rerank} [--port N]
"""
import argparse
import hashlib
import json
import os
import socket
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

CACHE = Path.home() / ".cache" / "fastembed"
# Revisões fixas: ver manifesto SHA256 em ~/backups/um790-rag-server-2026-10-03.
SPARSE_MODEL = "Qdrant/bm25"
SPARSE_PATH = CACHE / "models--Qdrant--bm25/snapshots/22b8d2af71a76161e18dd432d2cee0eefa66e412"
RERANK_MODEL = "jinaai/jina-reranker-v2-base-multilingual"
RERANK_PATH = (CACHE / "models--jinaai--jina-reranker-v2-base-multilingual"
               / "snapshots/9cfeff2df7d40d1b78e75e5e9cebec92a99813c9")
FINGERPRINTS = Path(__file__).resolve().parent / "model-fingerprints.sha256"
MAX_BODY = 4 * 1024 * 1024          # 4 MiB: o maior pedido medido tem 36 KB
# Tectos de trabalho, não de transporte: 4 MiB de corpo são ~8200 documentos e
# ~5 min de CPU saturado por pedido (medido: 37 ms/documento), accionáveis por
# qualquer página web visitada, porque um POST `text/plain` não leva preflight.
MAX_DOCS = 256                      # pedido real do knowledge.py: 24
MAX_DOC_CHARS = 400_000             # pedido real: ~36 000
MAX_QUERY = 8_192


class Erro(Exception):
    """Pedido inválido: devolve 400, não 500 — o cliente é que está errado."""


def verifica_modelo(servico: str, raiz: Path) -> None:
    """Recusa arrancar com ficheiros de modelo que não sejam os preservados.

    O cache está em `drwxr-xr-x elromeu`, logo qualquer processo do utilizador
    reescreve o `.onnx` ou o `tokenizer.json`. Trocá-los não dá erro nenhum:
    muda os índices mmh3 do BM25 (pesquisa sparse passa a devolver zero em
    silêncio) e muda os logits do rerank (contra os quais
    `_MATCH_SCORE_THRESHOLD = 0.0` está calibrado). Verificar 23 ficheiros,
    incluindo 1,1 GB de ONNX, custa 0,75 s uma vez por arranque.
    """
    esperado = {}
    for linha in FINGERPRINTS.read_text().splitlines():
        if linha.startswith("#") or not linha.strip():
            continue
        h, alvo = linha.split(None, 1)
        pref, _, rel = alvo.strip().partition("/")
        if pref == servico:
            esperado[rel] = h
    if not esperado:
        sys.exit(f"{FINGERPRINTS} não tem impressões digitais para '{servico}'")
    presentes = {p.relative_to(raiz).as_posix(): p
                 for p in raiz.rglob("*") if p.is_file()}
    if set(presentes) != set(esperado):
        a_mais = sorted(set(presentes) - set(esperado))
        a_menos = sorted(set(esperado) - set(presentes))
        sys.exit(f"modelo {servico} com ficheiros inesperados={a_mais} ausentes={a_menos}")
    for rel, p in sorted(presentes.items()):
        h = hashlib.sha256()
        with p.open("rb") as fh:
            for bloco in iter(lambda: fh.read(1 << 20), b""):
                h.update(bloco)
        if h.hexdigest() != esperado[rel]:
            sys.exit(f"modelo {servico} alterado: {rel} tem sha256 {h.hexdigest()}, "
                     f"esperado {esperado[rel]}")


def carrega_sparse():
    from fastembed import SparseTextEmbedding
    if not SPARSE_PATH.is_dir():
        sys.exit(f"modelo sparse ausente: {SPARSE_PATH}")
    verifica_modelo("sparse", SPARSE_PATH)
    modelo = SparseTextEmbedding(SPARSE_MODEL, specific_model_path=str(SPARSE_PATH))

    def responde(body: dict) -> dict:
        q = body.get("query")
        if not isinstance(q, str):
            raise Erro("campo 'query' obrigatório, tipo string")
        if len(q) > MAX_QUERY:
            raise Erro(f"campo 'query' acima de {MAX_QUERY} caracteres")
        e = next(iter(modelo.query_embed(q)))
        return {"indices": [int(i) for i in e.indices],
                "values": [float(v) for v in e.values]}

    return responde


def carrega_rerank():
    from fastembed.rerank.cross_encoder import TextCrossEncoder
    if not RERANK_PATH.is_dir():
        sys.exit(f"modelo de rerank ausente: {RERANK_PATH}")
    verifica_modelo("rerank", RERANK_PATH)
    modelo = TextCrossEncoder(RERANK_MODEL, specific_model_path=str(RERANK_PATH))

    def responde(body: dict) -> dict:
        q, docs = body.get("query"), body.get("documents")
        if not isinstance(q, str):
            raise Erro("campo 'query' obrigatório, tipo string")
        if len(q) > MAX_QUERY:
            raise Erro(f"campo 'query' acima de {MAX_QUERY} caracteres")
        if not isinstance(docs, list) or any(not isinstance(d, str) for d in docs):
            raise Erro("campo 'documents' obrigatório, lista de strings")
        if len(docs) > MAX_DOCS:
            raise Erro(f"campo 'documents' acima de {MAX_DOCS} itens")
        if sum(map(len, docs)) > MAX_DOC_CHARS:
            raise Erro(f"campo 'documents' acima de {MAX_DOC_CHARS} caracteres")
        if not docs:
            return {"scores": []}        # o modelo não aceita lista vazia
        return {"scores": [float(s) for s in modelo.rerank(q, docs)]}

    return responde


SERVICOS = {"sparse": (8092, carrega_sparse), "rerank": (8091, carrega_rerank)}


def faz_handler(responde):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "luna-rag/1.0"
        sys_version = ""                 # não anunciar a versão exacta do Python
        # `socketserver` chama settimeout() na ligação com este valor. Sem ele,
        # uma ligação aberta sem enviar nada (ou com Content-Length a mentir)
        # fica com uma thread presa para sempre: slowloris de uma linha.
        timeout = 15

        def _recusa(self, codigo: int, mensagem: str):
            # Fechar: o corpo não lido de um pedido recusado seria interpretado
            # como a linha de pedido seguinte na mesma ligação.
            self.close_connection = True
            self._envia(codigo, {"error": mensagem})

        def _envia(self, codigo: int, payload: dict | None, texto: bytes = b""):
            corpo = json.dumps(payload).encode() if payload is not None else texto
            self.send_response(codigo)
            self.send_header("Content-Type",
                             "application/json" if payload is not None else "text/plain")
            self.send_header("Content-Length", str(len(corpo)))
            self.end_headers()
            self.wfile.write(corpo)

        def _host_local(self) -> bool:
            # Defesa contra DNS rebinding: sem isto, uma página web resolve um
            # nome próprio para 127.0.0.1, fica same-origin e passa a falar com
            # o serviço. Normaliza `[::1]:8091` e `127.0.0.1:8091`.
            h = (self.headers.get("Host") or "").strip().lower()  # Host é case-insensitive
            if h.startswith("["):
                h, _, porto = h[1:].partition("]")
                porto = porto[1:] if porto.startswith(":") else porto
            elif h.count(":") == 1:
                h, _, porto = h.partition(":")
            else:
                porto = ""
            # O porto tem de ser um porto: sem isto `localhost:8092@evil` passava,
            # porque a parte depois do `:` era descartada sem ser olhada.
            if porto and not porto.isdigit():
                return False
            return h in ("127.0.0.1", "::1", "localhost")

        def do_GET(self):
            if not self._host_local():
                return self._recusa(421, "Host não é local")
            self._envia(200, None, b"ok")        # health check

        def do_POST(self):
            if not self._host_local():
                return self._recusa(421, "Host não é local")
            # `text/plain` faria deste pedido um CORS simple request: o browser
            # envia-o sem preflight a partir de qualquer site. Exigir
            # `application/json` obriga ao preflight, que morre no 501 do OPTIONS.
            # Comparar a ESSÊNCIA do tipo, não a substring: `in` dava 200 a
            # `Content-Type: text/plain; x=application/json`, cuja essência é
            # `text/plain` e portanto CORS-safelisted — o bypass anulava a defesa
            # toda. `get_content_type()` devolve a essência já em minúsculas e
            # ignora parâmetros como `; charset=utf-8`, que têm de continuar a passar.
            if self.headers.get_content_type() != "application/json":
                return self._recusa(415, "Content-Type tem de ser application/json")
            if self.headers.get("Transfer-Encoding"):
                # Não implementado: sem isto um corpo chunked passava por vazio.
                return self._recusa(501, "Transfer-Encoding não suportado")
            bruto = (self.headers.get("Content-Length") or "0").strip()
            # `int()` fora do try fechava a ligação SEM resposta com
            # `Content-Length: abc`: o ValueError subia a `handle_error` e o
            # cliente queimava um retry sem saber porquê. Negativos também são
            # recusados aqui, e não por acidente no `rfile.read()`.
            if not bruto.isdigit():
                return self._recusa(400, "Content-Length inválido")
            n = int(bruto)
            if n > MAX_BODY:
                return self._recusa(413, f"corpo acima de {MAX_BODY} bytes")
            try:
                body = json.loads(self.rfile.read(n) or b"{}")
                if not isinstance(body, dict):
                    raise Erro("corpo tem de ser um objecto JSON")
                self._envia(200, responde(body))
            except (Erro, json.JSONDecodeError, UnicodeDecodeError) as e:
                # Mensagem com detalhe só porque estes três tipos têm texto
                # estático ou posicional: nenhum inclui caminhos nem corpo.
                self._recusa(400, f"{type(e).__name__}: {e}")
            except Exception as e:                      # noqa: BLE001
                # O modelo levanta tipos de numpy/onnxruntime/tokenizers que não
                # se enumeram. Sem isto a excepção subia a `handle_error`, que
                # fecha a ligação SEM resposta: o cliente queimava um retry e só
                # o journal sabia porquê. A causa fica no journal (local), a
                # resposta é genérica porque estes tipos põem estado interno na
                # mensagem.
                sys.stderr.write(f"erro interno em POST: {type(e).__name__}: {e}\n")
                self._recusa(500, "erro interno")

        def log_message(self, fmt, *args):       # uma linha por pedido, no journal
            sys.stderr.write("%s %s\n" % (self.address_string(), fmt % args))

    return Handler


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("servico", choices=sorted(SERVICOS))
    p.add_argument("--port", type=int)
    a = p.parse_args()
    porto_default, carrega = SERVICOS[a.servico]
    responde = carrega()                 # falha no arranque, não no 1º pedido
    porto = a.port or porto_default
    # Threading: com HTTP/1.1 e keep-alive, um servidor serial deixa o pedido
    # seguinte à espera do fecho da ligação anterior. A sessão ONNX é partilhada
    # e thread-safe; o tokenizer também.
    herdado = _socket_do_systemd()
    if herdado is None:
        srv = ThreadingHTTPServer(("127.0.0.1", porto), faz_handler(responde))
        onde = f"http://127.0.0.1:{porto}/"
    else:
        # Socket activation: o porto é aberto pelo gestor de systemd no namespace
        # de rede do utilizador e passado como fd 3. É isso que permite ao
        # serviço correr com `PrivateNetwork=yes` (sem rota nenhuma para fora,
        # verificado: ENETUNREACH) e continuar alcançável em loopback. Em user
        # units o `IPAddressDeny=` NÃO funciona — precisa de BPF, que só o
        # gestor de sistema instala ("unit configures an IP firewall, but not
        # running as root") — por isso esta é a única forma real de o impor sem
        # pedir root.
        srv = ThreadingHTTPServer(("127.0.0.1", porto), faz_handler(responde),
                                  bind_and_activate=False)
        srv.socket.close()
        srv.socket = herdado
        srv.server_address = herdado.getsockname()
        onde = f"fd 3 do systemd ({srv.server_address[0]}:{srv.server_address[1]})"
    print(f"{a.servico} em {onde}", file=sys.stderr, flush=True)
    srv.serve_forever()


def _socket_do_systemd():
    """Devolve o socket de escuta passado pelo systemd, ou None.

    `LISTEN_PID` tem de ser o nosso: o systemd põe estas variáveis no ambiente
    e elas são herdadas por processos filhos, que não têm o fd.
    """
    if os.environ.get("LISTEN_PID") != str(os.getpid()):
        return None
    if os.environ.get("LISTEN_FDS") != "1":
        return None
    return socket.socket(socket.AF_INET, socket.SOCK_STREAM, fileno=3)


if __name__ == "__main__":
    main()
