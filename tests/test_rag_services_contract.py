"""Os dois serviços RAG locais (sparse :8092, rerank :8091) têm de responder
EXACTAMENTE como os que corriam no UM790Pro, porque o corpus `kb_hybrid` já
está indexado contra eles:

- sparse: os índices são hashes do token stemmed. Outro modelo, outro stemmer
  ou outra lista de stopwords produz índices que não casam com nada do corpus —
  a pesquisa sparse passava a devolver zero resultados, em silêncio.
- rerank: os scores são LOGITS, não similaridades, e `_MATCH_SCORE_THRESHOLD`
  (`agent/skill_governance.py`) está calibrado em 0.0 contra ESTE modelo. Outro
  reranker invalida o limiar.

As impressões digitais abaixo foram medidas no UM790Pro em 2026-10-03 e estão
registadas em `docs/UM790-RAG-SERVER-PRESERVATION-2026-10-03.md`. O teste salta
quando os serviços não estão a correr: é um teste de contrato de integração,
não um teste de unidade.
"""
import http.client
import json
import unittest
import urllib.error
import urllib.parse
import urllib.request

SPARSE = "http://127.0.0.1:8092/"
RERANK = "http://127.0.0.1:8091/"

# UM790Pro, 2026-10-03: query_embed do Bm25 (Qdrant/bm25 rev 22b8d2af…).
_SPARSE_QUERY = "politica de seguranca de rede em ambiente empresarial"
_SPARSE_INDICES = [963494400, 543259558, 349983054, 1470239278, 1640590160,
                   1336442641, 255547610]
# UM790Pro, 2026-10-03: jina-reranker-v2-base-multilingual, ONNX fp32.
_RERANK_QUERY = "como configurar uma firewall nftables num servidor Linux"
_RERANK_DOCS = [
    "Guia passo a passo para configurar nftables num servidor Linux, com tabelas e cadeias.",
    "Receita de bacalhau com natas para oito pessoas.",
    "Introducao as regras de filtragem de pacotes e politicas por omissao em firewalls.",
]
_RERANK_SCORES = [0.7415041923522949, -3.529515266418457, -2.154956817626953]
# fp32 em ONNX: a mesma rede noutra versão do onnxruntime dá a mesma resposta a
# menos de ~1e-05. Acima disso já não é o mesmo modelo.
_TOLERANCIA = 1e-4


def _post(url: str, body: dict, timeout: float = 30.0, headers: dict | None = None):
    h = {"Content-Type": "application/json"}
    h.update(headers or {})
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, json.loads(r.read().decode())


def _codigo(url: str, dados: bytes, headers: dict, timeout: float = 30.0) -> int:
    """Código de resposta cru, sem assumir 2xx nem JSON válido.

    `http.client` em vez de `urllib.request`: o opener levanta `HTTPError` para
    4xx (que é preciso apanhar e fechar à mão) e, sobretudo, não deixa forjar o
    cabeçalho `Host` nem omitir `Content-Length`, que é exactamente o que estes
    testes precisam de fazer.
    """
    p = urllib.parse.urlsplit(url)
    c = http.client.HTTPConnection(p.hostname, p.port, timeout=timeout)
    try:
        c.request("POST", p.path or "/", body=dados, headers=headers)
        r = c.getresponse()
        r.read()
        return r.status
    finally:
        c.close()


def _vivo(url: str) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=2) as r:
            return r.status == 200
    except (urllib.error.URLError, OSError, TimeoutError):
        return False


@unittest.skipUnless(_vivo(SPARSE), "serviço sparse :8092 não está a correr")
class TestContratoSparse(unittest.TestCase):
    def test_impressao_digital_do_bm25(self):
        """Índices iguais aos do UM790 = o corpus indexado continua a casar."""
        st, d = _post(SPARSE, {"query": _SPARSE_QUERY})
        self.assertEqual(st, 200)
        self.assertEqual(sorted(d), ["indices", "values"])
        self.assertEqual(d["indices"], _SPARSE_INDICES)
        self.assertEqual(d["values"], [1.0] * len(_SPARSE_INDICES))

    def test_query_vazia_devolve_vector_vazio(self):
        self.assertEqual(_post(SPARSE, {"query": ""})[1],
                         {"indices": [], "values": []})

    def test_stopwords_inglesas_caem_portuguesas_nao(self):
        """`language="english"` (omissão da fastembed) é parte do contrato: foi
        com ela que o corpus foi indexado."""
        self.assertEqual(_post(SPARSE, {"query": "the and of a an"})[1]["indices"], [])
        self.assertEqual(len(_post(SPARSE, {"query": "de a os um para com"})[1]["indices"]), 5)

    def test_stemming_colapsa_plural(self):
        a = _post(SPARSE, {"query": "firewalls"})[1]["indices"]
        self.assertEqual(a, _post(SPARSE, {"query": "firewall"})[1]["indices"])

    def test_pedido_invalido_e_400_nao_500(self):
        for body in ({}, {"query": 123}):
            with self.subTest(body=body):
                with self.assertRaises(urllib.error.HTTPError) as cm:
                    _post(SPARSE, body)
                self.assertEqual(cm.exception.code, 400)
                cm.exception.close()   # o HTTPError é um ficheiro: ResourceWarning


@unittest.skipUnless(_vivo(RERANK), "serviço de rerank :8091 não está a correr")
class TestContratoRerank(unittest.TestCase):
    def test_impressao_digital_do_cross_encoder(self):
        st, d = _post(RERANK, {"query": _RERANK_QUERY, "documents": _RERANK_DOCS})
        self.assertEqual(st, 200)
        self.assertEqual(list(d), ["scores"])
        for obtido, esperado in zip(d["scores"], _RERANK_SCORES):
            self.assertAlmostEqual(obtido, esperado, delta=_TOLERANCIA)

    def test_ordem_de_entrada_e_preservada(self):
        """O serviço devolve scores, não um ranking: quem reordena é o chamador
        (`QdrantKnowledge.search`). Inverter a entrada inverte a saída."""
        d1 = _post(RERANK, {"query": _RERANK_QUERY, "documents": _RERANK_DOCS})[1]["scores"]
        d2 = _post(RERANK, {"query": _RERANK_QUERY,
                            "documents": list(reversed(_RERANK_DOCS))})[1]["scores"]
        for a, b in zip(d1, reversed(d2)):
            self.assertAlmostEqual(a, b, delta=_TOLERANCIA)

    def test_lista_vazia_devolve_lista_vazia(self):
        self.assertEqual(_post(RERANK, {"query": _RERANK_QUERY, "documents": []})[1],
                         {"scores": []})

    def test_pedido_invalido_e_400_nao_500(self):
        for body in ({"query": "x"}, {"documents": ["a"]},
                     {"query": "x", "documents": [1, 2]}):
            with self.subTest(body=body):
                with self.assertRaises(urllib.error.HTTPError) as cm:
                    _post(RERANK, body)
                self.assertEqual(cm.exception.code, 400)
                cm.exception.close()


@unittest.skipUnless(_vivo(SPARSE) and _vivo(RERANK), "serviços RAG não estão a correr")
class TestDefesasDoHandler(unittest.TestCase):
    """Achados do sec-review de 2026-10-07, todos com vector concreto.

    O que torna um serviço de loopback alcançável de fora não é uma porta
    aberta: é o browser do próprio dono. Um POST `Content-Type: text/plain` é um
    CORS *simple request*, logo qualquer página visitada o envia para
    127.0.0.1:8091 sem preflight; e sem validar `Host` o DNS rebinding põe essa
    página same-origin. Medido antes da correcção: 37 ms por documento, ~5 min
    de CPU saturado por pedido de 4 MiB, repetível.
    """

    def test_host_nao_local_e_recusado(self):
        for url in (SPARSE, RERANK):
            for host in ("evil.example", "attacker.test:8091"):
                with self.subTest(url=url, host=host):
                    self.assertEqual(
                        _codigo(url, b'{"query":"x"}',
                                {"Content-Type": "application/json", "Host": host}), 421)

    def test_host_com_porto_que_nao_e_porto_e_recusado(self):
        # `localhost:8092@evil` passava: a parte depois do `:` era descartada
        # sem ser olhada. E `Host` é case-insensitive, logo `LOCALHOST` passa.
        for host, esperado in (("localhost:8092@evil", 421),
                               ("127.0.0.1:8092x", 421),
                               ("127.0.0.1:", 200),
                               ("LOCALHOST:8092", 200),
                               ("127.0.0.1.evil.com", 421)):
            with self.subTest(host=host):
                self.assertEqual(
                    _codigo(SPARSE, b'{"query":"x"}',
                            {"Content-Type": "application/json", "Host": host}), esperado)

    def test_host_loopback_com_porto_e_aceite(self):
        # A normalização não pode recusar o cliente legítimo, que envia
        # `Host: 127.0.0.1:8092` (urllib põe-no sempre).
        self.assertEqual(_post(SPARSE, {"query": "firewall"})[0], 200)
        self.assertEqual(
            _codigo(SPARSE, b'{"query":"x"}',
                    {"Content-Type": "application/json", "Host": "localhost:8092"}), 200)

    def test_content_type_nao_json_e_recusado(self):
        # Fecha o vector do browser: sem `application/json` não há preflight.
        # `text/plain; x=application/json` é o caso que importa: a primeira
        # versão testava `in` sobre o cabeçalho e dava 200, porque a substring
        # está lá — mas a ESSÊNCIA é `text/plain`, logo CORS-safelisted, logo o
        # bypass era total. Os dois serviços partilham `faz_handler`: testar os dois.
        for url in (SPARSE, RERANK):
            for ct in ("text/plain", "application/x-www-form-urlencoded",
                       "multipart/form-data", "text/plain; x=application/json",
                       "text/plain;charset=application/json", "application/jsonx",
                       "xapplication/json", ""):
                with self.subTest(url=url, ct=ct):
                    self.assertEqual(_codigo(url, b'{"query":"x"}', {"Content-Type": ct}), 415)

    def test_parametros_no_content_type_nao_estorvam(self):
        # `; charset=utf-8` é legítimo e tem de passar; a essência é que conta.
        for ct in ("application/json", "application/json; charset=utf-8",
                   "APPLICATION/JSON", "application/json ;charset=UTF-8"):
            with self.subTest(ct=ct):
                self.assertEqual(
                    _codigo(SPARSE, b'{"query":"firewall"}', {"Content-Type": ct}), 200)

    def test_content_length_invalido_responde_em_vez_de_fechar(self):
        """Com `Content-Length: abc`, `int()` fora do try levantava ValueError que
        subia a `handle_error`: ligação fechada SEM resposta, o cliente a queimar
        um retry sem saber porquê. Tem de ser um 400 visível."""
        for valor in ("abc", "-5", "1e3", " ", "12abc"):
            with self.subTest(valor=valor):
                c = http.client.HTTPConnection("127.0.0.1", 8092, timeout=10)
                try:
                    c.putrequest("POST", "/", skip_accept_encoding=True)
                    c.putheader("Content-Type", "application/json")
                    c.putheader("Content-Length", valor)
                    c.endheaders()
                    c.send(b'{"query":"x"}')
                    r = c.getresponse()
                    r.read()
                    self.assertEqual(r.status, 400)
                finally:
                    c.close()

    def test_transfer_encoding_e_501_nao_corpo_vazio(self):
        # Antes: sem Content-Length lia-se 0 bytes e o corpo chunked passava por
        # vazio, dando um 400 enganador.
        self.assertEqual(
            _codigo(SPARSE, b'{"query":"x"}',
                    {"Content-Type": "application/json", "Transfer-Encoding": "chunked"}), 501)

    def test_query_acima_do_tecto_e_400(self):
        corpo = json.dumps({"query": "a" * 9000, "documents": ["x"]}).encode()
        for url in (SPARSE, RERANK):
            with self.subTest(url=url):
                self.assertEqual(
                    _codigo(url, corpo, {"Content-Type": "application/json"}), 400)

    def test_demasiados_documentos_e_400(self):
        corpo = json.dumps({"query": "x", "documents": ["doc"] * 300}).encode()
        self.assertEqual(_codigo(RERANK, corpo, {"Content-Type": "application/json"}), 400)

    def test_documentos_demasiado_longos_e_400(self):
        # 10 documentos de 50 000 caracteres: passa MAX_DOCS, falha no total.
        corpo = json.dumps({"query": "x", "documents": ["a" * 50_000] * 10}).encode()
        self.assertEqual(_codigo(RERANK, corpo, {"Content-Type": "application/json"}), 400)

    def test_pedido_real_do_knowledge_py_continua_a_passar(self):
        """Os tectos são 10x o pedido real: 24 documentos, ~36 KB. Se esta
        asserção falhar, a defesa passou a estorvar o consumidor."""
        st, d = _post(RERANK, {"query": _RERANK_QUERY, "documents": ["x" * 1500] * 24})
        self.assertEqual(st, 200)
        self.assertEqual(len(d["scores"]), 24)

    def test_banner_nao_revela_a_versao_do_python(self):
        # `version_string()` é `server_version + " " + sys_version`, por isso
        # com `sys_version = ""` fica um espaço à direita. O que importa é não
        # haver `Python/3.14.x` a dizer a um scanner qual o interpretador.
        with urllib.request.urlopen(SPARSE, timeout=5) as r:
            self.assertEqual((r.headers.get("Server") or "").strip(), "luna-rag/1.0")


class TestVerificacaoDeModelo(unittest.TestCase):
    """`verifica_modelo` é o que transforma uma troca silenciosa de modelo em
    recusa de arranque. Sem rede e sem os serviços: só ficheiros."""

    def setUp(self):
        import importlib.util
        import pathlib
        raiz = pathlib.Path(__file__).resolve().parent.parent
        spec = importlib.util.spec_from_file_location(
            "rag_server_sut", raiz / "services" / "rag" / "rag_server.py")
        self.mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.mod)

    def test_ficheiro_de_impressoes_cobre_os_dois_servicos(self):
        texto = self.mod.FINGERPRINTS.read_text()
        linhas = [l for l in texto.splitlines() if l and not l.startswith("#")]
        self.assertEqual(len(linhas), 23)
        self.assertTrue(any(l.split("  ")[1].startswith("sparse/") for l in linhas))
        self.assertTrue(any(l.split("  ")[1] == "rerank/onnx/model.onnx" for l in linhas))

    def test_modelos_instalados_casam_com_as_impressoes(self):
        # Não levanta: é a prova de que o que está no cache é o que foi preservado.
        self.mod.verifica_modelo("sparse", self.mod.SPARSE_PATH)
        self.mod.verifica_modelo("rerank", self.mod.RERANK_PATH)

    def test_ficheiro_alterado_impede_o_arranque(self):
        import shutil
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as td:
            falso = Path(td) / "sparse"
            shutil.copytree(self.mod.SPARSE_PATH, falso, symlinks=False)
            (falso / "english.txt").write_text("the\nand\nof\nSABOTADO\n")
            with self.assertRaises(SystemExit) as cm:
                self.mod.verifica_modelo("sparse", falso)
            self.assertIn("english.txt", str(cm.exception))

    def test_ficheiro_a_mais_impede_o_arranque(self):
        import shutil
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as td:
            falso = Path(td) / "sparse"
            shutil.copytree(self.mod.SPARSE_PATH, falso, symlinks=False)
            (falso / "intruso.txt").write_text("x")
            with self.assertRaises(SystemExit) as cm:
                self.mod.verifica_modelo("sparse", falso)
            self.assertIn("intruso.txt", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
