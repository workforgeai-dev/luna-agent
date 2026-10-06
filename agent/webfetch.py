"""Recolha HTTP endurecida para investigação web (Objectivo 3).

Uma página web é CONTEÚDO NÃO CONFIÁVEL, e a rede por onde ela chega é
hostil. Este módulo é a única porta por onde a Luna vai à web, e existe para
que o resto do sistema nunca tenha de confiar no que lhe chega:

  - SSRF: o destino é resolvido em DNS e TODOS os endereços resultantes têm
    de ser públicos. Um resultado de pesquisa que aponte a `127.0.0.1`,
    `169.254.169.254` (metadados de cloud), `10.0.0.0/8` ou qualquer gama
    interna é recusado. Cada salto de redireccionamento é re-verificado: um
    302 para um alvo interno é tão perigoso como o pedido inicial.
  - Esquema: só http/https. `file:`, `gopher:`, `ftp:` e afins nunca chegam
    a abrir uma ligação.
  - Tamanho: a leitura pára ao tecto de bytes. Uma resposta sem fim (ou um
    `Content-Length` mentiroso) não esgota a memória.
  - Tipo: só se extrai de conteúdo textual (html/xhtml/plain/json). Um PDF ou
    uma imagem servidos a esta porta são recusados — há tools próprias para
    documentos, que não passam por aqui.
  - Tempo: timeout duro por ligação.

stdlib-only (urllib/http.client/html.parser/ipaddress), sem dependências e sem
segredos. O que sai daqui é texto para ser CITADO; a neutralização de marcas de
instrução (prompt injection) acontece a jusante, em research.sanitise_text, que
é onde todo o conteúdo de fonte já passa.

Limitação assumida (honestidade > falsa segurança): valida-se o conjunto de IPs
que o DNS devolve no momento, não se fixa a ligação ao IP validado. Uma rebind
de DNS cronometrada entre a validação e a ligação é teoricamente possível. Para
uma ferramenta pessoal local, a consultar páginas públicas, está fora do modelo
de ameaça; num serviço multi-inquilino exigiria fixar o IP (pin) por ligação.
"""
from __future__ import annotations

import ipaddress
import socket
import ssl
from dataclasses import dataclass, field
from datetime import datetime, timezone
from html.parser import HTMLParser
from typing import Optional
from urllib.parse import urlsplit
import urllib.error
import urllib.request

# Tipos de conteúdo de onde se extrai texto. Fora disto, recusa: um PDF/imagem
# tem tools próprias (doc_read), não entra por esta porta.
_TEXT_CONTENT_TYPES = ("text/html", "application/xhtml+xml", "text/plain",
                       "application/json", "text/markdown", "application/ld+json")

# Blocos cujo conteúdo é ruído de interface, não texto do documento.
_SKIP_TAGS = frozenset({"script", "style", "noscript", "template", "svg",
                        "head", "nav", "footer", "form", "iframe", "button"})
# Tags que impõem uma quebra de linha ao fechar/abrir, para o texto achatado
# continuar legível e as frases não colarem umas às outras.
_BLOCK_TAGS = frozenset({"p", "div", "br", "li", "tr", "section", "article",
                         "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "pre"})

_DEFAULT_TIMEOUT = 15.0
_DEFAULT_MAX_BYTES = 2_000_000       # 2 MB: uma página de texto não passa disto
_DEFAULT_MAX_REDIRECTS = 4
_UA = "LunaResearch/1.0 (+local; respects robots via operator)"


class WebFetchError(Exception):
    """Recolha recusada ou falhada. Nunca silenciosa: é resultado, não excepção
    engolida — quem chama decide se degrada ou reporta."""


class SsrfError(WebFetchError):
    """O destino resolve para um endereço não-público. Recusado antes de abrir
    qualquer ligação."""


@dataclass
class FetchResult:
    url: str                       # URL final (depois de redireccionamentos)
    content_type: str
    status: int
    title: str = ""
    text: str = ""
    published_at: Optional[float] = None
    redirects: list = field(default_factory=list)
    truncated: bool = False


# ---------------------------------------------------------------------------
# Guarda SSRF
# ---------------------------------------------------------------------------
def _ip_is_public(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    # is_global não cobre tudo em todas as versões; somamos as recusas
    # explícitas que importam a uma guarda SSRF.
    if (addr.is_private or addr.is_loopback or addr.is_link_local
            or addr.is_multicast or addr.is_reserved or addr.is_unspecified):
        return False
    # IPv4 em 0.0.0.0/8 e o /32 de broadcast; metadados de cloud (169.254.169.254)
    # já caem em link_local. Mapeados IPv4-em-IPv6 são desembrulhados.
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        return _ip_is_public(str(addr.ipv4_mapped))
    return addr.is_global


def assert_public_host(host: str) -> list[str]:
    """Resolve `host` e exige que TODOS os endereços sejam públicos. Devolve a
    lista de IPs resolvidos (para registo/proveniência). Recusa com SsrfError à
    primeira gama interna — nunca 'o primeiro IP serve'."""
    if not host:
        raise SsrfError("destino sem host")
    # Um literal IP salta a resolução; um nome resolve-se por getaddrinfo.
    try:
        ipaddress.ip_address(host)
        candidates = [host]
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, None)
        except socket.gaierror as e:
            raise WebFetchError(f"DNS falhou para {host!r}: {e}") from e
        candidates = sorted({i[4][0] for i in infos})
    if not candidates:
        raise WebFetchError(f"sem endereços para {host!r}")
    for ip in candidates:
        if not _ip_is_public(ip):
            raise SsrfError(f"destino interno recusado: {host} -> {ip}")
    return candidates


# Redes de anonimato (Tor/I2P): BLOQUEADAS neste bloco, por decisão, não por
# incapacidade. Alcançá-las em segurança exige um research worker com
# isolamento dedicado (proxy Tor, rede/DNS segregados, política própria) que
# NÃO existe aqui — deixá-las passar pela porta normal daria uma falsa
# sensação de capacidade e misturaria tráfego. Bloqueio explícito e cedo, antes
# de qualquer resolução, e em cada salto de redireccionamento (este é o gate
# não-confiável, chamado por hop em fetch()).
_BLOCKED_TLDS = (".onion", ".i2p")


def _check_url(url: str) -> tuple[str, str]:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise WebFetchError(f"esquema não permitido: {parts.scheme or '(vazio)'}://")
    host = parts.hostname or ""
    if any(host == t[1:] or host.endswith(t) for t in _BLOCKED_TLDS):
        raise WebFetchError(
            f"rede de anonimato bloqueada: {host} (dark web requer research "
            "worker com isolamento dedicado, fora do âmbito deste bloco)")
    assert_public_host(host)
    return parts.scheme, host


# ---------------------------------------------------------------------------
# Extracção de texto — HTMLParser da stdlib, sem dependências
# ---------------------------------------------------------------------------
class _TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._in_title = False
        self.title = ""
        self._parts: list[str] = []
        self.published_raw = ""

    def handle_starttag(self, tag, attrs):
        if tag in _SKIP_TAGS:
            self._skip_depth += 1
            return
        if tag == "title":
            self._in_title = True
        if tag in _BLOCK_TAGS:
            self._parts.append("\n")
        if tag in ("meta", "time"):
            self._capture_date(dict(attrs))

    def handle_endtag(self, tag):
        if tag in _SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
            return
        if tag == "title":
            self._in_title = False
        if tag in _BLOCK_TAGS:
            self._parts.append("\n")

    def handle_data(self, data):
        # o título vive dentro de <head> (um bloco saltado): capta-se sempre,
        # antes do corte de skip, senão perdia-se.
        if self._in_title:
            self.title += data
        if self._skip_depth > 0:
            return
        self._parts.append(data)

    def _capture_date(self, a: dict):
        if self.published_raw:
            return
        prop = (a.get("property") or a.get("name") or "").lower()
        if prop in ("article:published_time", "article:published",
                    "datepublished", "date", "dc.date", "og:updated_time",
                    "pubdate", "publishdate"):
            self.published_raw = (a.get("content") or "").strip()
        elif a.get("datetime"):          # <time datetime="...">
            self.published_raw = a["datetime"].strip()

    def text(self) -> str:
        raw = "".join(self._parts)
        # colapsa espaços dentro de cada linha, remove linhas vazias repetidas
        lines = [" ".join(ln.split()) for ln in raw.splitlines()]
        out, blank = [], False
        for ln in lines:
            if ln:
                out.append(ln)
                blank = False
            elif not blank:
                out.append("")
                blank = True
        return "\n".join(out).strip()


def _parse_date(raw: str) -> Optional[float]:
    """ISO-8601 -> epoch. Desconhecido fica None (nunca inventar data: é assim
    que a falsa actualidade entra)."""
    s = (raw or "").strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    for candidate in (s, s[:19], s[:10]):
        try:
            dt = datetime.fromisoformat(candidate)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.timestamp()
        except ValueError:
            continue
    return None


def extract_text(body: bytes, content_type: str, *, encoding: str = "utf-8"
                 ) -> tuple[str, str, Optional[float]]:
    """(título, texto, data_publicação) a partir do corpo bruto. Para não-HTML
    textual (plain/json/markdown), o corpo É o texto, sem título nem data."""
    text = body.decode(encoding, errors="replace")
    ct = (content_type or "").split(";")[0].strip().lower()
    if ct in ("text/html", "application/xhtml+xml"):
        p = _TextExtractor()
        try:
            p.feed(text)
        except Exception:  # noqa: BLE001 - parser tolerante; markup partido é dado, não erro
            pass
        return (" ".join(p.title.split()), p.text(), _parse_date(p.published_raw))
    # Não-HTML textual (plain/json/markdown): o corpo É o texto. Não colapsar
    # espaços — destruiria formatação de texto e, pior, valores de strings
    # dentro de JSON (um título "a   b" não é "a b"). Só se apara nas pontas.
    return ("", text.strip(), None)


def _charset_of(content_type: str) -> str:
    for part in (content_type or "").split(";")[1:]:
        if "charset=" in part:
            return part.split("charset=", 1)[1].strip().strip('"') or "utf-8"
    return "utf-8"


# ---------------------------------------------------------------------------
# Recolha, com redireccionamentos re-verificados salto-a-salto
# ---------------------------------------------------------------------------
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Não segue redireccionamentos automaticamente: cada salto tem de ser
    re-verificado pela guarda SSRF, e o opener da stdlib seguiria às cegas."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(_NoRedirect())


def fetch(url: str, *, timeout: float = _DEFAULT_TIMEOUT,
          max_bytes: int = _DEFAULT_MAX_BYTES,
          max_redirects: int = _DEFAULT_MAX_REDIRECTS,
          trusted: bool = False) -> FetchResult:
    """Vai buscar `url` com todas as guardas. `trusted=True` salta a guarda
    SSRF — reservado ao endpoint de PESQUISA configurado pelo operador (ex.:
    SearXNG local em 127.0.0.1), nunca a URLs vindas de resultados/conteúdo."""
    opener = _opener()
    seen = []
    current = url
    for _ in range(max_redirects + 1):
        if trusted:
            parts = urlsplit(current)
            if parts.scheme not in ("http", "https"):
                raise WebFetchError(f"esquema não permitido: {parts.scheme or '(vazio)'}://")
        else:
            _check_url(current)
        req = urllib.request.Request(current, headers={
            "User-Agent": _UA, "Accept": "text/html,application/xhtml+xml,"
            "text/plain,application/json;q=0.9,*/*;q=0.1"})
        try:
            resp = opener.open(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            if e.code in (301, 302, 303, 307, 308):
                loc = e.headers.get("Location")
                e.close()
                if not loc:
                    raise WebFetchError(f"redireccionamento {e.code} sem destino") from None
                seen.append(current)
                current = urllib.parse.urljoin(current, loc)
                continue
            raise WebFetchError(f"HTTP {e.code} em {current}") from e
        except urllib.error.URLError as e:
            raise WebFetchError(f"ligação falhou: {e.reason}") from e
        except (TimeoutError, socket.timeout) as e:
            raise WebFetchError(f"timeout ({timeout}s)") from e
        with resp:
            ct = resp.headers.get("Content-Type", "")
            base_ct = ct.split(";")[0].strip().lower()
            if base_ct and base_ct not in _TEXT_CONTENT_TYPES:
                raise WebFetchError(f"content-type não textual: {base_ct}")
            declared = resp.headers.get("Content-Length")
            if declared and declared.isdigit() and int(declared) > max_bytes:
                raise WebFetchError(f"resposta excede {max_bytes} bytes (declarado {declared})")
            body = resp.read(max_bytes + 1)
            truncated = len(body) > max_bytes
            body = body[:max_bytes]
            title, text, published = extract_text(body, ct, encoding=_charset_of(ct))
            return FetchResult(url=current, content_type=base_ct or "text/plain",
                               status=getattr(resp, "status", 200) or 200,
                               title=title, text=text, published_at=published,
                               redirects=seen, truncated=truncated)
    raise WebFetchError(f"demasiados redireccionamentos (> {max_redirects})")
