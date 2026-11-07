"""Camada de conhecimento (KnowledgeProvider). O agent runtime NÃO sabe que existe
Qdrant, nem portas, nem serviço de embeddings/rerank — só conhece esta interface.

Realidade auditada no UM790 (2026-09-15):
  - embeddings densos: Ollama `bge-m3` (1024), LOCAL no portátil (offline, sem túnel).
  - Qdrant `kb_hybrid`: vetor denso "dense" (1024) + sparse "sparse" (BM25/idf).
  - sparse: http://127.0.0.1:8092  POST {query} -> {indices,values}
  - rerank: http://127.0.0.1:8091  POST {query,documents} -> {scores}
  - Qdrant/sparse/rerank vivem no UM790, só acessíveis com o túnel aberto
    (`um790 tunnel`). Se indisponíveis, o provider degrada para vazio, nunca inventa.

Isolamento de projeto: GLOBAL (partilhado) / PROJECT (do projeto) / PRIVATE (não
reutilizável fora do scope). Numa colecção *scoped* o filtro é imposto em Qdrant;
`kb_hybrid` não é scoped -> tudo é GLOBAL. stdlib-only (urllib/json).
"""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Optional

from .embeddings import EmbeddingError, EmbeddingProvider, EmbeddingRequest, validate_batch


# ---------------------------------------------------------------------------
# Scopes e unidade de conhecimento
# ---------------------------------------------------------------------------
class Scope:
    GLOBAL = "GLOBAL"     # conhecimento explicitamente partilhado
    PROJECT = "PROJECT"   # pertence ao projeto
    PRIVATE = "PRIVATE"   # não reutilizável fora do respetivo scope
    ALL = (GLOBAL, PROJECT, PRIVATE)


@dataclass
class Chunk:
    text: str
    source: str = ""                 # src/path/id de origem (para proveniência)
    score: float = 0.0               # score final (rerank quando disponível)
    scope: str = Scope.GLOBAL
    project_id: str = ""
    collection: str = ""
    doc_id: str = ""
    chunk_id: str = ""
    title: str = ""
    trust: str = "reference"
    confidence: str = ""             # missão M12: CONFIRMED|USER_STATED|INFERRED|MODEL_INFERRED
                                      # quando vem de agent/memory.py (MemoryItem.confidence);
                                      # vazio para RAG/documentos, que não têm este conceito
    content_type: str = "text"
    tags: list = field(default_factory=list)
    # proveniência documental (documentos ingeridos): página/secção/caminho/ficheiro
    page: Optional[int] = None
    section: str = ""
    source_path: str = ""
    filename: str = ""
    content_hash: str = ""
    version_id: str = ""
    # M14: campos de MemoryItem (agent/memory.py) necessários para calcular
    # freshness() de fora do MemoryStore (agent/executive.py::recall_memory())
    # — mesmo padrão da correção da M12 para `confidence` (escrito no payload,
    # agora também lido de volta). Vazio/None para RAG/documentos, que não têm
    # este conceito.
    created_at: float = 0.0
    expires_at: Optional[float] = None
    valid_from: Optional[float] = None
    valid_until: Optional[float] = None
    last_verified_at: Optional[float] = None
    mem_status: str = ""

    def provenance(self) -> dict:
        p = {"source": self.source, "scope": self.scope, "project_id": self.project_id,
             "collection": self.collection, "title": self.title, "trust": self.trust,
             "score": round(self.score, 4)}
        # só declara localização quando existe mesmo (não inventar)
        for k, v in (("source_path", self.source_path), ("filename", self.filename),
                     ("section", self.section), ("chunk_id", self.chunk_id),
                     ("content_hash", self.content_hash),
                     ("version_id", self.version_id),
                     ("confidence", self.confidence), ("mem_status", self.mem_status)):
            if v:
                p[k] = v
        if self.page is not None:
            p["page"] = self.page
        if self.created_at:
            p["created_at"] = self.created_at
        if self.expires_at is not None:
            p["expires_at"] = self.expires_at
        if self.valid_from is not None:
            p["valid_from"] = self.valid_from
        if self.valid_until is not None:
            p["valid_until"] = self.valid_until
        if self.last_verified_at is not None:
            p["last_verified_at"] = self.last_verified_at
        return p


# ---------------------------------------------------------------------------
# Filtro de conteúdo tipo-segredo (nunca guardar/reemitir credenciais)
# ---------------------------------------------------------------------------
# identificador pontuado sem ambiguidade (verifier r6): em `[A-Za-z_]+(?:[._][A-Za-z_]+)+`
# o `_` é letra e separador e «a_b_…_c» falhado era exponencial (25 segmentos ≈ 100 s).
# Mesma linguagem: começa e acaba em [A-Za-z_], sem «..», com um [._] interior
# (fuzz contra a forma antiga: 2M textos, todas as posições, 0 diferenças)
_EXPR = (r'(?![A-Za-z_][\w.]*[(\[]|(?=[A-Za-z_][A-Za-z]*+(?:_+\.?|\.)[A-Za-z_])'
         r'[A-Za-z_](?:[A-Za-z_]|\.(?=[A-Za-z_]))*+\s*(?:[,)}\]]|$))')
# O nome do ramo de atribuição acaba sempre no fim da sequência `[\w.-]` (o que
# vem a seguir, espaço/aspa/`:`/`=`, não é `[\w.-]`) e a cauda não depende de
# onde está a palavra-chave: este lookahead possessivo é condição necessária,
# não muda nenhum match, e sem ele «password»×N tentava cada palavra-chave até
# ao fim da sequência, O(n²) (100 KB ≈ 30 s; sec-review 2026-10-13)
# Nome NÃO vazio e espaços possessivos (verifier r4): com `[\w.-]*+\s*…\s*` o
# lookahead corria em cada espaço e repartia as sequências de espaços, O(n³).
# `\S{6}` e não `\S{6,}` (verifier r5): o guloso corria até ao espaço seguinte
# em cada `nome=` (JS minificado de 200 KB: 4,5 s); a condição é a mesma
_CAUDA_DE_ATRIBUICAO = r'(?=[\w.-]++\s*+[\'"]?\s*+[:=]\s*' + _EXPR + r'[\'"]?\S{6})'
_SECRET = re.compile(
    # bloco PEM inteiro (o cabeçalho sozinho deixava o corpo da chave); sem END
    # (saída truncada) redige até ao fim
    r'(?s:-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z))'
    r'|\bAKIA[0-9A-Z]{16}\b'                         # AWS access key id
    r'|\bgh[pousr]_[0-9A-Za-z]{20,}\b'               # GitHub PAT / OAuth / app / refresh
    r'|\bgithub_pat_[0-9A-Za-z_]{20,}\b'             # GitHub fine-grained PAT
    r'|\bhf_[0-9A-Za-z]{20,}\b'                      # Hugging Face
    r'|\bpassword\s+(?=\S*\d)\S{6,}'                  # .netrc: password <valor>
    r'|^[^\s:#]+:(?:\d+|\*):[^\s:]+:[^\s:]+:\S+$'      # .pgpass host:port:db:user:pass
    r'|"auth"\s*:\s*"[A-Za-z0-9+/=]{16,}"'           # docker config.json
    r'|\bglpat-[0-9A-Za-z_-]{16,}\b'                 # GitLab PAT
    r'|\bxox[baprs]-[0-9A-Za-z-]{10,}\b'             # Slack token
    r'|\b[rs]k_live_[0-9A-Za-z]{10,}\b'             # Stripe live key
    r'|\bsk-ant-[0-9A-Za-z-]{20,}\b'                 # Anthropic (sk-ant-api03-...)
    r'|\bsk-[0-9A-Za-z]{20,}\b'                      # OpenAI-style
    r'|\b[a-z][a-z0-9+.\-]*://[^\s:/@]+:[^\s:/@]+@'  # connection string user:pass@host
    r'|\beyJ[0-9A-Za-z_-]{10,}\.[0-9A-Za-z_-]{10,}\.[0-9A-Za-z_-]{10,}\b'  # JWT
    r'|\bbearer\b[\s:=]+[0-9A-Za-z._\-]{8,}'         # Authorization: Bearer / bearer: / bearer= <opaco>
    # atribuição a variável cujo NOME contém a palavra-chave (snake_case/UPPER_SNAKE
    # incluídos: DB_PASSWORD=, client_secret:, access_token=, SECRET_KEY = '...')
    # Closeout §7: valor que é EXPRESSÃO de código (chamada, subscrição,
    # identificador pontuado/snake sem dígitos) não é credencial: `token =
    # get_token()`, `api_key = os.environ["API_KEY"]` e `max_tokens=max_tokens`
    # faziam o write_file recusar código e redigiam-no na leitura.
    r'|' + _CAUDA_DE_ATRIBUICAO + r'[\w.-]*(?:password|passwd|secret|api[_-]?key|token)[\w-]*\s*[\'"]?\s*[:=]\s*'
    + _EXPR + r'[\'"]?\S{6,}'
    # HARDENING (missão production): PROSA com palavra-chave + valor — cobre o gap
    # conhecido de segredos em linguagem natural (PT/EN) sem '=' ou ':':
    #   "o token de acesso é abc123def456", "a password é SuperSecret99"
    # Valor: 8+ chars com letra E dígito (evita falso-positivo em frases normais
    # como "a password é obrigatória"), keyword e valor no mesmo período.
    # Closeout final: o critério acima não estava aplicado, e «If the password
    # is incorrect» fazia o write_file recusar um README. Com `:`/`=` o valor
    # conta sempre; com conector verbal (é/e/is) exige dígito, maiúscula
    # interna (CorrectHorseBattery) ou 16+ chars. Perda aceite: «senha é
    # palavrapasse» (minúsculas, <16) deixa de ser apanhada.
    # «chave» sozinha não: «a chave primária é user_id2» é documentação
    r'|(?:password|passwd|senha|secret|segredo|token|api\s*key|chave\s+de\s+acesso'
    r'|palavra[\s-]?passe|chave\s+(?:privada|secreta)|credencia(?:l|is))'
    r'[^.\n]{0,40}?\s(?:[:=]\s' + _EXPR + r'[\'"]?|(?:é|e|is)\s[\'"]?'
    # símbolos contam como parte do valor: «a minha password é Xk9#mq2Lr» parava
    # no `#` e ia para a memória em claro (opevo 2026-10-06). Os 16+ chars
    # sem dígito nem maiúscula interna não atravessam símbolos: «the secret is
    # happiness#nofilter» é uma hashtag (verifier 2026-10-06)
    r'(?=[A-Za-z0-9/_+#!@$%^&*~-]*(?:\d|(?-i:[a-z][A-Z]))|[A-Za-z0-9/_+-]{16,}))'
    r'([A-Za-z0-9][A-Za-z0-9/_+#!@$%^&*~-]{7,})'
    # env-var UPPERCASE genérica com valor credencial-like (contém dígito e tem 10+):
    #   DB_PASS=..., API_KEY_V2=..., STAGING_TOKEN=... (KEY= sozinho NÃO conta)
    # (mesmo lookahead: o nome acaba no fim da sequência `[A-Z0-9_]`, com re.I)
    r'|\b[A-Z](?=[A-Z0-9_]*+\s*+=\s*' + _EXPR + r'[\'"]?\S{8})'
    r'[A-Z0-9_]{2,}(?:PASS|PASSWORD|TOKEN|SECRET|KEY)[A-Z0-9_]*\s*=\s*' + _EXPR + r'[\'"]?\S{8,}'
    # par (user, password) em texto estruturado: "user: admin / password: hunter2"
    r'|\b(?:login|user|utilizador)\s*[:=]\s*\S+\s*[/,;]\s*(?:password|pass|senha)\s*[:=]\s*\S{6,}',
    re.I | re.M)


# O ramo «nome com palavra-chave = valor» começa por `[\w.-]*`: sem âncora, cada
# carácter de uma sequência longa sem espaços era um início e o guloso
# percorria o resto dela, O(n²) (8 KB = 0,7 s por chamada, ~50 chamadas por
# task). Fora da posição onde a procura recomeça, esse ramo só pode começar no
# início de uma sequência: se casa a meio, casa também uma posição antes (o
# `[\w.-]*` absorve-a), e o motor teria parado lá. Por isso `_procura` tenta a
# regex inteira na posição de recomeço e, a partir da seguinte, a versão com
# `(?<![\w.-])` nesse ramo: o mesmo `Match` que `_SECRET.search`.
_RAMO_ATRIBUICAO = "|" + _CAUDA_DE_ATRIBUICAO + "[\\w.-]*(?:password|passwd|secret|api[_-]?key|token)"
assert _SECRET.pattern.count(_RAMO_ATRIBUICAO) == 1
_SECRET_DEPOIS = re.compile(_SECRET.pattern.replace(_RAMO_ATRIBUICAO, "|(?<![\\w.-])" + _RAMO_ATRIBUICAO[1:]),
                            _SECRET.flags)


def _procura(text: str, pos: int = 0):
    return _SECRET.match(text, pos) or _SECRET_DEPOIS.search(text, pos + 1)


def looks_secret(text: str) -> bool:
    return bool(_procura(text or ""))


# atribuição `NOME=valor` / `nome: valor`: redige só o valor e mantém o nome
# (`API_TOKEN=«[redigido]»`), que diz QUE credencial estava ali sem a expor
_NOME_ATRIBUIDO = re.compile(
    r"[\w.-]*(?:pass|secret|api[_-]?key|token|key)[\w.-]*\s*[:=]\s*", re.I)


def _redige(m: re.Match) -> str:
    nome = _NOME_ATRIBUIDO.match(m.group(0))
    return (nome.group(0) if nome else "") + "«[redigido]»"


def redact_secrets(text: str) -> str:
    """`_SECRET.sub(_redige, text)`, com a procura de `_procura` (nenhum ramo
    de `_SECRET` casa vazio, por isso o recomeço é sempre o fim do anterior)."""
    text, partes, pos = text or "", [], 0
    while m := _procura(text, pos):
        partes += [text[pos:m.start()], _redige(m)]
        pos = m.end()
    return "".join(partes) + text[pos:]


# ---------------------------------------------------------------------------
# HTTP mínimo e robusto (timeout + 1 retry), stdlib
# ---------------------------------------------------------------------------
class KnowledgeUnavailable(RuntimeError):
    pass


_MAX_RESPOSTA = 8 * 1024 * 1024


def _post(url: str, body: dict, timeout: float, retries: int = 1) -> dict:
    data = json.dumps(body).encode()
    last: Optional[Exception] = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, data=data,
                                         headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                # Tecto de leitura: `resp.read()` sem argumento acredita no
                # servidor. Um serviço avariado (ou substituído por quem ocupe o
                # porto) que devolva GiB esgotava a memória do agente, e o retry
                # tentava segunda vez. 8 MiB é 200x a maior resposta real.
                return json.loads(resp.read(_MAX_RESPOSTA).decode())
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as e:
            last = e
            if attempt < retries:
                time.sleep(0.3)
    raise KnowledgeUnavailable(f"{url}: {last}")


def _get(url: str, timeout: float) -> dict:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return json.loads(resp.read(_MAX_RESPOSTA).decode())   # mesmo tecto do _post
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as e:
        raise KnowledgeUnavailable(f"{url}: {e}")


# ---------------------------------------------------------------------------
# Interface
# ---------------------------------------------------------------------------
class KnowledgeProvider:
    """Interface estável. Trocar Qdrant/embeddings/reranker não deve mexer no runtime."""
    name = "null"

    def health(self) -> dict:
        return {"provider": self.name, "available": False}

    def search(self, query: str, *, project_id: str = "", scopes=None,
               top_k: Optional[int] = None, rerank_k: Optional[int] = None) -> list[Chunk]:
        return []

    def recall(self, query: str, *, project_id: str = "", top_k: int = 5) -> list[Chunk]:
        return []

    def remember(self, text: str, *, project_id: str = "", scope: str = Scope.PROJECT,
                 metadata: Optional[dict] = None) -> bool:
        return False


class NullKnowledge(KnowledgeProvider):
    """RAG desligado. Interface honesta que devolve vazio."""
    name = "null"


# ---------------------------------------------------------------------------
# Provider real: Qdrant híbrido + rerank, embeddings locais bge-m3
# ---------------------------------------------------------------------------
class QdrantKnowledge(KnowledgeProvider):
    name = "qdrant"

    def __init__(self, *, qdrant_url: str, collection: str, embed_endpoint: str,
                 embed_model: str, sparse_url: str = "", rerank_url: str = "",
                 vector_mode: str = "hybrid", scoped: bool = False,
                 top_k: int = 6, rerank_k: int = 24, timeout: float = 8.0,
                 max_context_chars: int = 4000,
                 embedding_provider: Optional[EmbeddingProvider] = None):
        self.qdrant_url = qdrant_url.rstrip("/")
        self.collection = collection
        self.embed_endpoint = embed_endpoint
        self.embed_model = embed_model
        self.sparse_url = sparse_url
        self.rerank_url = rerank_url
        self.vector_mode = vector_mode            # "hybrid" | "single"
        self.scoped = scoped                      # colecção com project_id/scope no payload
        self.top_k = top_k
        self.rerank_k = rerank_k
        self.timeout = timeout
        self.max_context_chars = max_context_chars
        self.embedding_provider = embedding_provider

    # -- blocos ------------------------------------------------------------
    def _embed(self, text: str) -> list[float]:
        if self.embedding_provider is None:
            d = _post(self.embed_endpoint,
                      {"model": self.embed_model, "input": text}, self.timeout)
            return d["embeddings"][0]
        try:
            batch = self.embedding_provider.embed(EmbeddingRequest(
                texts=(text,), timeout_s=self.timeout))
            batch = validate_batch(batch, identity=batch.identity,
                                   expected_count=1)
            return list(batch.vectors[0])
        except EmbeddingError as e:
            raise KnowledgeUnavailable(f"embedding provider: {e}") from e

    def _sparse(self, text: str) -> Optional[dict]:
        """Degradar para denso puro é o contrato; derrubar a pesquisa não é.

        Sem validar tipos, `indices`/`values` corrompidos iam direitos ao corpo
        da query do Qdrant, que devolvia 400, e `_query_points` RE-LEVANTA
        quando a colecção existe: uma resposta sparse malformada derrubava a
        pesquisa toda em vez de degradar.
        """
        if not self.sparse_url:
            return None
        try:
            s = _post(self.sparse_url, {"query": text}, self.timeout)
            idx, val = s["indices"], s["values"]
        except (KnowledgeUnavailable, KeyError):
            return None  # degrada para denso puro
        if not isinstance(idx, list) or not isinstance(val, list) or len(idx) != len(val):
            return None
        if not all(isinstance(i, int) and not isinstance(i, bool) for i in idx):
            return None
        if not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in val):
            return None
        return {"indices": idx, "values": [float(v) for v in val]}

    def _rerank(self, query: str, docs: list[str]) -> Optional[list[float]]:
        """`search` faz `float(s)` sobre o que vier daqui: `{"scores": "abcd"}`
        com o comprimento certo passava o teste de comprimento e levantava
        ValueError fora de qualquer except, e `[{"x": 1}]` dava TypeError.
        """
        if not self.rerank_url or not docs:
            return None
        try:
            s = _post(self.rerank_url, {"query": query, "documents": docs}, self.timeout)["scores"]
        except (KnowledgeUnavailable, KeyError):
            return None
        if not isinstance(s, list):
            return None
        if not all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in s):
            return None
        return [float(x) for x in s]

    def _filter(self, project_id: str, scopes, extra_must=None) -> Optional[dict]:
        """Filtro Qdrant que impõe isolamento numa colecção scoped.
        Permitido: scope==GLOBAL OU project_id==dado. Nunca PRIVATE de outro projeto.
        `extra_must`: condições adicionais obrigatórias (ex.: status==ACTIVE)."""
        if not self.scoped:
            # colecção não-scoped (kb_hybrid): sem isolamento, mas ainda pode haver extra_must
            return {"must": list(extra_must)} if extra_must else None
        allowed = set(scopes or Scope.ALL)
        should = []
        if Scope.GLOBAL in allowed:
            should.append({"key": "scope", "match": {"value": Scope.GLOBAL}})
        if project_id and ({Scope.PROJECT, Scope.PRIVATE} & allowed):
            should.append({"must": [
                {"key": "project_id", "match": {"value": project_id}},
                {"key": "scope", "match": {"any": list({Scope.PROJECT, Scope.PRIVATE} & allowed)}},
            ]})
        flt: dict = {"should": should} if should else {"must": [{"key": "scope", "match": {"value": "__none__"}}]}
        if extra_must:
            # combinar (extend), nunca substituir: senão apagaria a cláusula de
            # negação/isolamento quando `should` está vazio e o filtro deixaria de isolar.
            flt.setdefault("must", []).extend(extra_must)
        return flt

    def _query_points(self, dense, sparse, flt, limit) -> list[dict]:
        if self.vector_mode == "hybrid" and sparse is not None:
            body = {"prefetch": [
                        {"query": dense, "using": "dense", "limit": limit},
                        {"query": sparse, "using": "sparse", "limit": limit}],
                    "query": {"fusion": "rrf"}, "limit": limit, "with_payload": True}
        elif self.vector_mode == "hybrid":
            body = {"query": dense, "using": "dense", "limit": limit, "with_payload": True}
        else:  # single: vetor não-nomeado (kb, colecções de teste/projeto)
            body = {"query": dense, "limit": limit, "with_payload": True}
        if flt:
            body["filter"] = flt
        try:
            res = _post(f"{self.qdrant_url}/collections/{self.collection}/points/query",
                        body, self.timeout)
        except KnowledgeUnavailable:
            # M34: mesma distinção do `scroll` em qstore.py — uma colecção que
            # ainda não foi escrita está VAZIA, e um projecto novo não pode
            # parecer infraestrutura em baixo. Só devolve vazio depois de
            # confirmar que o servidor responde e a colecção não existe.
            if self._collection_missing():
                return []
            raise
        return res["result"]["points"]

    def _collection_missing(self) -> bool:
        try:
            _get(f"{self.qdrant_url}/collections/{self.collection}", self.timeout)
            return False
        except KnowledgeUnavailable:
            pass
        try:
            _get(f"{self.qdrant_url}/collections", self.timeout)
            return True          # servidor vivo, colecção é que não existe
        except KnowledgeUnavailable:
            return False         # servidor em baixo: isso é indisponibilidade

    # -- API ---------------------------------------------------------------
    def health(self) -> dict:
        try:
            d = _get(f"{self.qdrant_url}/collections/{self.collection}", self.timeout)
            pts = d["result"].get("points_count")
            return {"provider": self.name, "available": True, "collection": self.collection,
                    "points": pts, "sparse": bool(self.sparse_url), "rerank": bool(self.rerank_url)}
        except (KnowledgeUnavailable, KeyError) as e:
            return {"provider": self.name, "available": False, "error": str(e)[:120]}

    def search(self, query: str, *, project_id: str = "", scopes=None,
               top_k: Optional[int] = None, rerank_k: Optional[int] = None,
               extra_must=None) -> list[Chunk]:
        top_k = top_k or self.top_k
        rerank_k = rerank_k or self.rerank_k
        dense = self._embed(query)                       # local; se falhar, propaga (runtime trata)
        sparse = self._sparse(query)
        flt = self._filter(project_id, scopes, extra_must)
        points = self._query_points(dense, sparse, flt, rerank_k)
        chunks: list[Chunk] = []
        for p in points:
            pl = p.get("payload", {}) or {}
            text = pl.get("text", "")
            if not text:
                continue
            chunks.append(Chunk(
                text=text,
                source=(pl.get("src", "") or pl.get("source_path", "") or pl.get("path", "")
                        or pl.get("filename", "") or str(p.get("id", ""))),
                score=float(p.get("score", 0.0)),
                scope=pl.get("scope", Scope.GLOBAL if not self.scoped else Scope.PROJECT),
                project_id=pl.get("project_id", ""), collection=self.collection,
                doc_id=str(pl.get("doc_id", "") or pl.get("document_id", "") or p.get("id", "")),
                chunk_id=str(pl.get("chunk_id", "")), title=pl.get("title", ""),
                trust=pl.get("trust", "reference"), confidence=pl.get("confidence", "") or "",
                content_type=pl.get("content_type", "text"),
                tags=pl.get("tags", []) or [],
                page=pl.get("page"), section=pl.get("section", "") or "",
                source_path=pl.get("source_path", "") or "", filename=pl.get("filename", "") or "",
                content_hash=pl.get("content_hash", "") or pl.get("hash", "") or "",
                version_id=str(pl.get("version_id", "") or ""),
                created_at=float(pl.get("created_at") or 0.0), expires_at=pl.get("expires_at"),
                valid_from=pl.get("valid_from"), valid_until=pl.get("valid_until"),
                last_verified_at=pl.get("last_verified_at"),
                mem_status=pl.get("status", "") or ""))
        # Defesa: numa colecção NÃO-scoped não há filtro Qdrant; se algum ponto
        # declarar scope não-GLOBAL (ingestão errada, reuso futuro), descarta-o em
        # código em vez de depender só da disciplina operacional.
        if not self.scoped:
            chunks = [c for c in chunks if c.scope == Scope.GLOBAL]
        # rerank (reordena; score do cross-encoder substitui o de fusão)
        scores = self._rerank(query, [c.text for c in chunks])
        if scores and len(scores) == len(chunks):
            for c, s in zip(chunks, scores):
                c.score = float(s)
            chunks.sort(key=lambda c: c.score, reverse=True)
        return chunks[:top_k]

    def recall(self, query: str, *, project_id: str = "", top_k: int = 5) -> list[Chunk]:
        return self.search(query, project_id=project_id,
                           scopes=(Scope.PROJECT, Scope.PRIVATE), top_k=top_k)

    def remember(self, text: str, *, project_id: str = "", scope: str = Scope.PROJECT,
                 metadata: Optional[dict] = None) -> bool:
        # Interface estável; ingestão autónoma fica para fase futura. Nunca guardar segredos.
        if looks_secret(text):
            return False
        return False


# ---------------------------------------------------------------------------
# Provider em memória: testes determinísticos + isolamento (sem rede)
# ---------------------------------------------------------------------------
class InMemoryKnowledge(KnowledgeProvider):
    name = "memory"

    def __init__(self, chunks: Optional[list[Chunk]] = None):
        self._chunks = list(chunks or [])

    def health(self) -> dict:
        return {"provider": self.name, "available": True, "points": len(self._chunks)}

    def add(self, chunk: Chunk):
        if not looks_secret(chunk.text):
            self._chunks.append(chunk)

    def _allowed(self, c: Chunk, project_id: str, scopes) -> bool:
        allowed = set(scopes or Scope.ALL)
        if c.scope == Scope.GLOBAL:
            return Scope.GLOBAL in allowed
        # PROJECT/PRIVATE: só do próprio projeto e nunca cruza scope privado de outro
        return c.scope in allowed and bool(project_id) and c.project_id == project_id

    def search(self, query: str, *, project_id: str = "", scopes=None,
               top_k: Optional[int] = None, rerank_k: Optional[int] = None) -> list[Chunk]:
        q = set(re.findall(r"\w+", query.lower()))
        scored = []
        for c in self._chunks:
            if not self._allowed(c, project_id, scopes):
                continue
            overlap = len(q & set(re.findall(r"\w+", c.text.lower())))
            if overlap:
                out = Chunk(**{**c.__dict__})
                out.score = float(overlap)
                scored.append(out)
        scored.sort(key=lambda c: c.score, reverse=True)
        return scored[: (top_k or 6)]

    def recall(self, query: str, *, project_id: str = "", top_k: int = 5) -> list[Chunk]:
        return self.search(query, project_id=project_id,
                           scopes=(Scope.PROJECT, Scope.PRIVATE), top_k=top_k)

    def remember(self, text: str, *, project_id: str = "", scope: str = Scope.PROJECT,
                 metadata: Optional[dict] = None) -> bool:
        if looks_secret(text):
            return False
        self._chunks.append(Chunk(text=text, project_id=project_id, scope=scope,
                                  source=(metadata or {}).get("source", "memory")))
        return True


# ---------------------------------------------------------------------------
# Seleção/compactação de contexto (evita context stuffing) + proveniência
# ---------------------------------------------------------------------------
def select_context(chunks: list[Chunk], *, max_chars: int = 4000,
                   max_chunks: int = 6) -> tuple[str, list[dict]]:
    """Compacta os chunks num bloco de contexto com origem, respeitando limites.
    Devolve (bloco_texto, retrieved_sources)."""
    parts: list[str] = []
    sources: list[dict] = []
    used = 0
    for c in chunks[:max_chunks]:
        body = redact_secrets(c.text).strip()
        header = f"[{c.scope} | {c.source or c.collection} | score={round(c.score, 3)}]"
        entry = f"{header}\n{body}"
        if used + len(entry) > max_chars and parts:
            break
        parts.append(entry)
        sources.append(c.provenance())
        used += len(entry)
    return "\n\n".join(parts), sources


# ---------------------------------------------------------------------------
# Factory a partir da config (o runtime só chama isto)
# ---------------------------------------------------------------------------
def build_knowledge(config) -> KnowledgeProvider:
    if not getattr(config, "rag_enabled", False):
        return NullKnowledge()
    from .embeddings import build_ollama_embedding_provider
    return QdrantKnowledge(
        qdrant_url=config.qdrant_url, collection=config.rag_collection,
        embedding_provider=build_ollama_embedding_provider(config),
        embed_endpoint=config.embed_endpoint, embed_model=config.embed_model,
        sparse_url=config.sparse_url, rerank_url=config.rerank_url,
        vector_mode=getattr(config, "rag_vector_mode", "hybrid"),
        scoped=getattr(config, "rag_scoped", False),
        top_k=config.rag_top_k, rerank_k=config.rag_rerank_k,
        timeout=config.rag_timeout, max_context_chars=config.rag_max_context_chars)
