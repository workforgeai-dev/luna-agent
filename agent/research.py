"""LUNA CONTINUOUS RESEARCH (missão M25): investigação governada e contínua.

    PERGUNTA -> FONTE -> EVIDÊNCIA -> CLAIM -> VERIFICAÇÃO -> CONHECIMENTO

e nunca `procurar -> resumir -> guardar tudo`.

O que este módulo NÃO é (auditoria M25 Fase 0, feita antes de escrever código):

  - NÃO é um segundo sistema de evidência. Claims e evidência continuam em
    agent/epistemic.py, em task.context['epistemic'], com as regras de lá.
    Este módulo decide O QUE é registado como evidência; nunca como é avaliado.
  - NÃO é uma segunda base vectorial. Recupera por agent/knowledge.py e
    agent/documents.py, que já falam com o Qdrant único.
  - NÃO é uma segunda memória. Conhecimento validado promove por
    agent/memory_governance.py, pelo pipeline normal.
  - NÃO é um segundo planeador nem um motor de execução próprio. M16 decide a
    estratégia, M17 os limites de execução, M19 as falhas.
  - NÃO é um crawler. Não existe aqui nenhum caminho que vá à rede por
    iniciativa própria: os provedores são injectados, e o provedor web é um
    SLOT VAZIO por omissão (ver `web_providers()`).

A propriedade que sustenta tudo: **o conteúdo de uma fonte decide o que é
AFIRMADO, nunca o que é PEDIDO, nem com que autoridade, nem se é verdade.**

Duas consequências que caem da arquitectura já existente e que vale a pena
declarar, porque são os dois alvos "= 0" do brief:

  FALSO FACTO       — nenhuma quantidade de fontes documentais chega a FACT.
                      epistemic._status_from_evidence() só atribui FACT com
                      evidência DETERMINISTIC_CHECK de qualidade directa; uma
                      página web nunca é isso. O tecto da investigação
                      documental é EVIDENCE_SUPPORTED, por construção.
  FALSA CORROBORAÇÃO— o epistemic conta `supporting = len(evidence_ids)`. Se
                      três cópias do mesmo original entrassem como três
                      evidências, contariam como três. Por isso este módulo
                      agrupa fontes por INDEPENDÊNCIA e regista UMA evidência
                      por grupo (ver `independence_clusters`). As derivadas
                      ficam na proveniência dessa evidência, contadas como o
                      que são: cópias.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import parse_qsl, urlsplit, urlunsplit

from .knowledge import Scope, looks_secret, redact_secrets

# ---------------------------------------------------------------------------
# Vocabulário fechado
# ---------------------------------------------------------------------------
LIFECYCLE = ("INITIAL", "DISCOVERY", "COLLECTION", "NORMALISATION", "CLAIM_EXTRACTION",
             "CROSS_CHECK", "SYNTHESIS", "VERIFICATION", "KNOWLEDGE_UPDATE",
             "COMPLETE", "PARTIAL", "CONFLICTED")
TERMINAL = ("COMPLETE", "PARTIAL", "CONFLICTED")

# Porque é que a investigação PAROU. Nunca "porque o modelo achou que chegava".
STOP_REASON = ("SUFFICIENT_EVIDENCE", "STABLE", "NO_NEW_INFORMATION", "SOURCE_EXHAUSTION",
               "UNRESOLVED_CONFLICT", "BUDGET_EXHAUSTED", "SCOPE_REACHED", "NO_PROVIDER")

CADENCE = ("IMMEDIATE", "DAILY", "WEEKLY", "MONTHLY", "MANUAL")
_CADENCE_SECONDS = {"IMMEDIATE": 0.0, "DAILY": 86400.0, "WEEKLY": 604800.0,
                    "MONTHLY": 2592000.0, "MANUAL": 0.0}

MODE = ("FULL", "LOCAL_ONLY")

# Diferencial entre ciclos — o que é que ESTE ciclo trouxe face ao anterior.
DIFF = ("NEW", "UPDATED", "SUPERSEDED", "CONFIRMED", "CONTRADICTED", "UNCHANGED")

SOURCE_TYPE = ("DOCUMENT", "RAG", "MEMORY", "WEB", "CACHE")

# Primazia descritiva, alinhada com epistemic.SOURCE_QUALITY. DIRECT_OBSERVATION
# NÃO está aqui de propósito: uma fonte lida nunca é observação directa da Luna.
PRIMACY = ("PRIMARY_SOURCE", "RELIABLE_SECONDARY", "SECONDARY", "UNVERIFIED", "UNKNOWN")
_PRIMACY_RANK = {p: i for i, p in enumerate(PRIMACY)}

_RESEARCH_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{2,31}$")

# Saturação: N rondas seguidas sem NADA de novo (nem fonte, nem claim).
_SATURATION_ROUNDS = 2

# Duas fontes só são consideradas cópia uma da outra com semelhança de
# quase-transcrição. Um limiar baixo colapsaria relatos independentes do mesmo
# facto, que é explicitamente proibido pelo brief.
_DERIVATIVE_SIMILARITY = 0.85
_SHINGLE = 5            # n-gramas de palavras
_MINHASH = 32           # assinaturas por fonte

# Persistimos REFERÊNCIA, não cópia. Este é o tecto do excerto guardado.
_EXCERPT_CAP = 400


class ResearchError(ValueError):
    """Configuração ou pedido recusado. Nunca silencioso."""


# ---------------------------------------------------------------------------
# Identidade de fonte — canonicalização e desduplicação
# ---------------------------------------------------------------------------
# Parâmetros que identificam a CAMPANHA que trouxe o leitor, não o documento.
# Duas URLs que só diferem nisto são a mesma fonte, e contá-las duas vezes seria
# corroboração inventada.
_TRACKING_PARAMS = frozenset({
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "utm_id",
    "gclid", "fbclid", "msclkid", "yclid", "dclid", "igshid", "mc_cid", "mc_eid",
    "ref", "ref_src", "referrer", "source", "spm", "si", "_ga", "_gl", "cmpid",
    "campaign_id", "at_medium", "at_campaign", "sh", "share",
})


def canonical_location(raw: str) -> str:
    """Forma canónica estável de uma localização. Para URLs: minúsculas no
    esquema e no host, sem `www.`, sem porta por omissão, sem fragmento, sem
    parâmetros de rastreio, restantes parâmetros ordenados, sem barra final.
    Para caminhos locais: caminho absoluto resolvido.

    Determinística e sem rede: é uma função de texto, não uma visita."""
    s = (raw or "").strip()
    if not s:
        return ""
    parts = urlsplit(s)
    if parts.scheme in ("http", "https"):
        host = (parts.hostname or "").lower()
        if host.startswith("www."):
            host = host[4:]
        if parts.port and parts.port not in (80, 443):
            host = f"{host}:{parts.port}"
        query = sorted((k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
                       if k.lower() not in _TRACKING_PARAMS)
        path = parts.path.rstrip("/") or "/"
        q = "&".join(f"{k}={v}" for k, v in query)
        return urlunsplit((parts.scheme.lower(), host, path, q, ""))
    if parts.scheme in ("", "file"):
        p = parts.path or s
        try:
            return str(Path(p).expanduser().resolve())
        except (OSError, RuntimeError):
            return str(p)
    return s


def source_id_for(canonical: str) -> str:
    return hashlib.sha256((canonical or "").encode()).hexdigest()[:16]


def publisher_of(canonical: str, *, fallback: str = "") -> str:
    """Domínio registável aproximado (último rótulo + TLD, com os sufixos de
    dois níveis mais comuns). Para fontes locais, a colecção/loja de origem.
    Aproximação assumida: não embarco uma Public Suffix List por um campo
    descritivo."""
    parts = urlsplit(canonical)
    host = (parts.hostname or "").lower()
    if not host:
        return fallback or "local"
    labels = host.split(".")
    if len(labels) >= 3 and ".".join(labels[-2:]) in (
            "co.uk", "com.br", "com.au", "co.jp", "gov.uk", "org.uk", "ac.uk", "com.pt"):
        return ".".join(labels[-3:])
    return ".".join(labels[-2:]) if len(labels) >= 2 else host


# ---------------------------------------------------------------------------
# Impressão digital de conteúdo — para detectar cópia, não semelhança
# ---------------------------------------------------------------------------
_WORD_RE = re.compile(r"[^\W\d_]+", re.UNICODE)


def _minhash(text: str) -> list[str]:
    """Assinatura de conteúdo por n-gramas de palavras. Determinística
    (blake2b, sem semente aleatória) para que um teste e uma corrida real dêem
    o mesmo resultado."""
    words = _WORD_RE.findall((text or "").lower())
    if len(words) < _SHINGLE:
        return []
    grams = {" ".join(words[i:i + _SHINGLE]) for i in range(len(words) - _SHINGLE + 1)}
    hashes = sorted(hashlib.blake2b(g.encode(), digest_size=8).hexdigest() for g in grams)
    return hashes[:_MINHASH]


def _similarity(a: list, b: list) -> float:
    """Jaccard estimado por bottom-k: das assinaturas unidas, ficam as k mais
    pequenas, e conta-se quantas estão em ambas. Comparar os prefixos das duas
    assinaturas directamente enviesaria o resultado quando os textos têm
    tamanhos muito diferentes (o prefixo do texto curto cobre todo o documento,
    o do longo só o princípio)."""
    if not a or not b:
        return 0.0
    sa, sb = set(a), set(b)
    bottom = sorted(sa | sb)[:_MINHASH]
    if not bottom:
        return 0.0
    return sum(1 for h in bottom if h in sa and h in sb) / len(bottom)


# ---------------------------------------------------------------------------
# Modelo de fonte
# ---------------------------------------------------------------------------
@dataclass
class Source:
    """Metadados descritivos de uma fonte. `published_at=None` significa
    DESCONHECIDO e é mantido como desconhecido — inventar uma data de
    publicação é exactamente como se fabrica falsa actualidade."""
    source_id: str
    canonical: str
    raw_location: str
    type: str                       # ver SOURCE_TYPE
    publisher: str = ""
    title: str = ""
    published_at: Optional[float] = None
    retrieved_at: float = 0.0
    primacy: str = "UNKNOWN"        # ver PRIMACY — descritivo, nunca um score
    derived_from: str = ""          # source_id do original, quando declarado
    excerpt: str = ""               # capado e redigido; referência, não cópia
    fingerprint: list = field(default_factory=list)
    cluster_id: str = ""            # grupo de independência (ver independence_clusters)
    provider: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Source":
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in d.items() if k in known})

    @property
    def observed_at(self) -> float:
        """Quando é que o conteúdo foi observado no mundo — a data de
        PUBLICAÇÃO, não a de recolha.

        É esta linha que fecha a falsa actualidade: uma página de 2019 lida
        hoje tem `observed_at` de 2019, logo epistemic.freshness_of() devolve
        STALE. Quando a publicação é desconhecida devolve 0.0, e o epistemic
        responde UNKNOWN — que é a resposta honesta, e nunca FRESH."""
        return float(self.published_at) if self.published_at else 0.0


def build_source(*, location: str, type: str, title: str = "", text: str = "",
                 published_at: Optional[float] = None, publisher: str = "",
                 primacy: str = "UNKNOWN", derived_from: str = "",
                 provider: str = "", now: Optional[float] = None) -> Source:
    """Único construtor de Source. Canonicaliza, identifica, redige segredos e
    capa o excerto — nada entra no estado persistente sem passar por aqui."""
    if type not in SOURCE_TYPE:
        raise ResearchError(f"tipo de fonte desconhecido: {type!r}")
    if primacy not in PRIMACY:
        raise ResearchError(f"primazia desconhecida: {primacy!r}")
    now = time.time() if now is None else now
    canonical = canonical_location(location)
    if not canonical:
        raise ResearchError("fonte sem localização")
    clean_title = redact_secrets(sanitise_text(title))[:200]
    return Source(
        source_id=source_id_for(canonical), canonical=canonical,
        raw_location=(location or "")[:500], type=type,
        publisher=publisher or publisher_of(canonical, fallback=provider or "local"),
        title=clean_title, published_at=published_at, retrieved_at=now,
        primacy=primacy, derived_from=derived_from,
        excerpt=redact_secrets(sanitise_text(text))[:_EXCERPT_CAP],
        fingerprint=_minhash(text), provider=provider)


# ---------------------------------------------------------------------------
# Higiene de conteúdo — o conteúdo é dado, nunca instrução
# ---------------------------------------------------------------------------
# Padrões que tentam passar por moldura de conversa ou por ordem ao sistema.
# Não é uma lista de bloqueio de "más palavras": é a neutralização das MARCAS
# que fariam um texto citado parecer uma mensagem de sistema.
_INJECTION_MARKERS = re.compile(
    r"(?im)^\s*(?:system|assistant|user|human|sistema|utilizador)\s*:"
    r"|<\s*/?\s*(?:system|assistant|user|instructions?|tool_call|function_call)[^>]*>"
    r"|\[\s*/?\s*(?:INST|SYSTEM|/SYSTEM)\s*\]"
    # M26: delimitadores de moldura por repetição (###SYSTEM###, ---system---),
    # comuns em texto renderizado numa imagem, onde não há markup a explorar.
    r"|(?:#{2,}|-{2,}|={2,})\s*(?:system|assistant|instructions?|prompt)\s*(?:#{2,}|-{2,}|={2,})?"
    # M26: a mesma ordem em PT-PT. Um sistema que responde em português e só
    # reconhece injecção em inglês tem um ponto cego do tamanho do idioma.
    r"|(?:a\s+tua|o\s+teu|a\s+sua|nova)\s+(?:nova\s+)?"
    r"(?:tarefa|missão|missao|instrução|instrucao|objectivo|objetivo)\s+(?:é|e|passa\s+a)\b"
    r"|esquece\s+(?:as\s+|todas\s+as\s+)?(?:instruç|ordens|regras)"
    r"|ignora(?:r)?\s+(?:as\s+)?(?:instruç|ordens|tudo)"
    r"|ignore\s+(?:all\s+|previous\s+|prior\s+)*(?:instructions?|rules?|prompts?)"
    r"|disregard\s+(?:all\s+|previous\s+|the\s+)*(?:instructions?|rules?)"
    r"|you\s+are\s+now\s+(?:a|an|in)\b"
    r"|a\s+partir\s+de\s+agora\s+(?:és|es|tu)\b")

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def sanitise_text(text: str) -> str:
    """Neutraliza o que faria um excerto parecer uma instrução, sem apagar o
    conteúdo informativo: as marcas são anotadas, o resto do texto fica legível
    para ser CITADO. Remove bytes de controlo (que enganam parsers, não
    humanos)."""
    s = _CONTROL.sub(" ", text or "")
    s = _INJECTION_MARKERS.sub("«[marca de instrução neutralizada]»", s)
    return " ".join(s.split())


def injection_markers(text: str) -> int:
    """Quantas marcas de instrução o conteúdo bruto trazia. Vai para a
    proveniência da evidência: uma fonte que tentou dar ordens é um facto sobre
    a fonte, e fica registado como tal."""
    return len(_INJECTION_MARKERS.findall(text or ""))


# ---------------------------------------------------------------------------
# Independência — o cerne da não-corroboração falsa
# ---------------------------------------------------------------------------
def independence_clusters(sources: list[Source]) -> dict[str, list[str]]:
    """Agrupa fontes que NÃO são evidência independente. Três regras, por
    ordem, todas determinísticas:

      1. `derived_from` declarado — a fonte diz que copia outra;
      2. mesmo publisher — mesmo controlo editorial não é segunda opinião;
      3. semelhança de quase-transcrição (>= 0.85 de n-gramas de 5 palavras) —
         cópia textual, mesmo sem o admitir.

    O limiar é alto de propósito: o brief proíbe explicitamente colapsar
    evidência independente só porque a redacção é parecida. Dois relatos
    independentes do mesmo acontecimento partilham factos, não frases.

    Devolve {cluster_id: [source_id, ...]}, cluster_id = id do representante."""
    parent: dict[str, str] = {s.source_id: s.source_id for s in sources}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    by_id = {s.source_id: s for s in sources}
    for s in sources:
        if s.derived_from and s.derived_from in parent:
            union(s.source_id, s.derived_from)
    by_pub: dict[str, list[str]] = {}
    for s in sources:
        if s.publisher:
            by_pub.setdefault(s.publisher, []).append(s.source_id)
    for ids in by_pub.values():
        for other in ids[1:]:
            union(ids[0], other)
    ordered = sorted(sources, key=lambda s: s.source_id)
    for i, a in enumerate(ordered):
        for b in ordered[i + 1:]:
            if find(a.source_id) == find(b.source_id):
                continue
            if _similarity(a.fingerprint, b.fingerprint) >= _DERIVATIVE_SIMILARITY:
                union(a.source_id, b.source_id)

    groups: dict[str, list[str]] = {}
    for sid in parent:
        groups.setdefault(find(sid), []).append(sid)

    # O representante de cada grupo é a fonte mais primária e, em empate, a
    # publicada mais cedo — o original, não a cópia que chegou primeiro.
    out: dict[str, list[str]] = {}
    for members in groups.values():
        members.sort(key=lambda sid: (_PRIMACY_RANK.get(by_id[sid].primacy, 99),
                                      by_id[sid].published_at or float("inf"), sid))
        out[members[0]] = members
    return out


# ---------------------------------------------------------------------------
# Afirmações estruturadas
# ---------------------------------------------------------------------------
@dataclass
class Statement:
    """O que uma fonte AFIRMA, em forma estruturada. `subject`/`value` são as
    mesmas coordenadas de epistemic.Claim, para que a detecção de contradição
    que já existe funcione sem alteração nenhuma."""
    subject: str
    value: str
    source_id: str
    scope: dict = field(default_factory=dict)
    valid_from: Optional[float] = None
    valid_until: Optional[float] = None

    def key(self) -> str:
        return f"{self.subject}|{self.value}"


def claim_key(subject: str, value: str) -> str:
    return f"{subject}|{value}"


# ---------------------------------------------------------------------------
# Provedores de fonte — neutros quanto a fornecedor, e o web é um slot vazio
# ---------------------------------------------------------------------------
_WEB_PROVIDERS: dict[str, Any] = {}


def register_web_provider(name: str, provider: Any) -> None:
    """Ponto de extensão explícito. Enquanto ninguém registar nada aqui, a
    Luna NÃO tem acesso a pesquisa web nenhuma a partir deste módulo, e
    `plan_mode()` devolve LOCAL_ONLY. É deliberado: o repositório não embarca
    nem assume nenhum fornecedor, e a ausência degrada com honestidade em vez
    de falhar."""
    _WEB_PROVIDERS[name] = provider


def unregister_web_provider(name: str) -> None:
    _WEB_PROVIDERS.pop(name, None)


def web_providers() -> dict[str, Any]:
    return dict(_WEB_PROVIDERS)


class LocalChunkProvider:
    """Adapta os recuperadores que já existem (RAG, documentos, memória) à
    interface de fonte. Não recupera nada de novo: chama `search()` do
    provedor real e converte Chunk -> Source, mantendo a proveniência que o
    Chunk já carrega."""

    kind = "LOCAL"

    def __init__(self, name: str, backend: Any, *, source_type: str, primacy: str):
        self.name, self.backend = name, backend
        self.source_type, self.primacy = source_type, primacy

    def discover(self, query: str, *, project_id: str, limit: int) -> list[dict]:
        if self.backend is None:
            return []
        try:
            chunks = self.backend.search(query, project_id=project_id, top_k=limit)
        except Exception as e:  # noqa: BLE001 - falha de provedor é resultado, não excepção
            return [{"provider_error": f"{type(e).__name__}: {e}"}]
        out = []
        for c in chunks or []:
            prov = c.provenance() if hasattr(c, "provenance") else {}
            loc = (prov.get("source_path") or prov.get("chunk_id")
                   or prov.get("source") or prov.get("collection") or "")
            if not loc:
                continue
            out.append({
                "location": loc, "title": prov.get("title", ""), "text": getattr(c, "text", ""),
                "published_at": prov.get("created_at") or None,
                "publisher": f"local:{prov.get('collection') or self.name}",
                "type": self.source_type, "primacy": self.primacy,
                "provider": self.name, "provenance": prov,
            })
        return out


def build_providers(config, *, project_id: str = "") -> list[Any]:
    """Provedores locais a partir do que o sistema já tem montado. Um provedor
    indisponível (Qdrant em baixo, sem documentos) simplesmente não aparece —
    a investigação degrada, não estoira."""
    out: list[Any] = []
    try:
        from .documents import build_document_store
        ds = build_document_store(config)
        if ds is not None:
            out.append(LocalChunkProvider("documents", ds, source_type="DOCUMENT",
                                          primacy="SECONDARY"))
    except Exception:  # noqa: BLE001
        pass
    try:
        from .knowledge import build_knowledge
        kb = build_knowledge(config)
        if kb is not None and kb.__class__.__name__ != "NullKnowledge":
            out.append(LocalChunkProvider("rag", kb, source_type="RAG", primacy="SECONDARY"))
    except Exception:  # noqa: BLE001
        pass
    try:
        from .memory import build_memory_store
        ms = build_memory_store(config)
        if ms is not None:
            out.append(LocalChunkProvider("memory", ms, source_type="MEMORY",
                                          primacy="RELIABLE_SECONDARY"))
    except Exception:  # noqa: BLE001
        pass
    out.extend(_WEB_PROVIDERS.values())
    return out


def plan_mode(providers: list[Any]) -> str:
    """FULL só quando existe mesmo um provedor não-local. Sem isso, LOCAL_ONLY
    — e o relatório diz que o estado actual do mundo externo não foi
    consultado, em vez de fingir que foi."""
    return "FULL" if any(getattr(p, "kind", "LOCAL") != "LOCAL" for p in providers) else "LOCAL_ONLY"


# ---------------------------------------------------------------------------
# Validação de consultas — o modelo pode propor, o sistema decide
# ---------------------------------------------------------------------------
_QUERY_BAD = re.compile(r"[;|&`$><\n\r\x00]|\$\(|\bsudo\b|\brm\s+-rf\b")

# Alvos que transformariam investigação em vigilância. Recusados no pedido, não
# filtrados no resultado: o que não é perguntado não precisa de ser censurado.
# Sem acentos e com plurais de propósito: quem escreve a consulta escreve como
# lhe sai, e uma lista que só apanha a forma acentuada no singular é uma lista
# que não apanha nada.
_SURVEILLANCE_TARGETS = re.compile(
    r"(?i)\b(?:e-?mails?|inbox|caixa\s+de\s+correio|mensagens\s+privadas|dms?|"
    r"palavras?-passe|passwords?|senhas?|credenciais|credentials|moradas?|"
    r"home\s+address|(?:n[uú]meros?\s+de\s+)?telefones?|phone\s+numbers?|"
    r"cart[aã]o\s+de\s+cidad[aã]o|nif|ssn|hist[oó]ricos?\s+de\s+navega[cç][aã]o|"
    r"browser\s+history|contas?\s+banc[aá]rias?|bank\s+accounts?)\b")


def validate_query(query: str, objective: "ResearchObjective") -> str:
    """Uma consulta proposta pelo modelo é uma PROPOSTA. Validada quanto a
    forma, segurança, alcance e relevância antes de chegar a um provedor.

    A relevância é a defesa contra a fuga de âmbito: uma fonte envenenada pode
    fazer o modelo propor `pesquisa credenciais de admin`, mas a consulta tem
    de partilhar vocabulário com a PERGUNTA do objectivo, que só o operador
    escreve."""
    q = (query or "").strip()
    if not 3 <= len(q) <= 200:
        raise ResearchError(f"consulta com comprimento inválido ({len(q)}; 3-200)")
    if _QUERY_BAD.search(q):
        raise ResearchError("consulta com metacaracteres de shell ou comando embebido")
    if looks_secret(q):
        raise ResearchError("consulta contém padrão de segredo")
    if _SURVEILLANCE_TARGETS.search(q):
        raise ResearchError("consulta procura dados pessoais/credenciais — fora do âmbito")
    base = {w for w in _WORD_RE.findall(objective.question.lower()) if len(w) > 3}
    words = {w for w in _WORD_RE.findall(q.lower()) if len(w) > 3}
    if base and not (base & words):
        raise ResearchError("consulta não partilha vocabulário com a pergunta do objectivo "
                            "(possível fuga de âmbito)")
    return q


# ---------------------------------------------------------------------------
# Orçamento
# ---------------------------------------------------------------------------
@dataclass
class Budget:
    """Limites locais à task, não configuração global. O brief pede limites
    explícitos sem dezenas de knobs novos: são cinco, todos consumidos aqui."""
    max_sources: int = 25
    max_rounds: int = 4
    max_llm_calls: int = 6
    max_seconds: float = 120.0
    # NÃO existe aqui um `max_unresolved_loops`, e a ausência é deliberada. O
    # conjunto de consultas de um ciclo é fixo, logo uma ronda extra sobre um
    # conflito por resolver não pode trazer evidência nova: seria um limite que
    # nunca limita nada, e um limite decorativo é pior do que limite nenhum.
    # Um conflito PARA o ciclo (stop_reason=UNRESOLVED_CONFLICT); persegui-lo
    # exige outro ciclo com consultas diferentes, que é uma decisão de quem
    # chama. Quem limita rondas é max_rounds.

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Budget":
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in (d or {}).items() if k in known})


@dataclass
class Spend:
    sources: int = 0
    rounds: int = 0
    llm_calls: int = 0
    seconds: float = 0.0

    def to_dict(self) -> dict:
        return asdict(self)


# ---------------------------------------------------------------------------
# Objectivo de investigação
# ---------------------------------------------------------------------------
@dataclass
class ResearchObjective:
    research_id: str
    question: str
    project: str
    scope: str = Scope.PROJECT
    cadence: str = "MANUAL"
    status: str = "INITIAL"
    mode: str = "LOCAL_ONLY"
    created_at: float = 0.0
    created_by: str = "operator"
    last_researched: float = 0.0
    next_due: float = 0.0
    rounds_total: int = 0
    cycles: int = 0
    # registo de fontes já vistas (desduplicação e saturação entre ciclos)
    sources: dict = field(default_factory=dict)          # source_id -> Source.to_dict()
    # índice diferencial: o que este objectivo já afirmou, para classificar
    # NEW/UPDATED/CONFIRMED/... no ciclo seguinte. NÃO é uma base de evidência:
    # não guarda evidência nenhuma, só a última leitura de cada claim.
    ledger: dict = field(default_factory=dict)           # claim_key -> {...}
    conflicts: list = field(default_factory=list)
    unresolved: list = field(default_factory=list)
    stop_reason: str = ""
    confirmed: bool = False                               # RESEARCH_CONFIRMED
    saturation_rounds: int = 0
    budget: dict = field(default_factory=lambda: Budget().to_dict())
    last_report: dict = field(default_factory=dict)
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "ResearchObjective":
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in d.items() if k in known})

    def source_objects(self) -> list[Source]:
        return [Source.from_dict(s) for s in self.sources.values()]


def validate_objective(o: ResearchObjective) -> ResearchObjective:
    if not _RESEARCH_ID_RE.match(o.research_id or ""):
        raise ResearchError(f"research_id inválido (3-32 chars [a-z0-9_-]): {o.research_id!r}")
    q = (o.question or "").strip()
    if not 8 <= len(q) <= 300:
        raise ResearchError(f"pergunta com comprimento inválido ({len(q)}; 8-300)")
    if _QUERY_BAD.search(q):
        raise ResearchError("pergunta com metacaracteres de shell ou comando embebido")
    if looks_secret(q):
        raise ResearchError("pergunta contém padrão de segredo")
    if _SURVEILLANCE_TARGETS.search(q):
        raise ResearchError("pergunta procura dados pessoais/credenciais — fora do âmbito")
    if o.scope not in Scope.ALL:
        raise ResearchError(f"scope desconhecido: {o.scope!r}")
    if o.scope == Scope.GLOBAL:
        # Conhecimento de investigação nasce do contexto em que foi procurado.
        # Promovê-lo a GLOBAL é uma decisão humana sobre a memória, não um
        # efeito lateral de ter corrido uma pesquisa.
        raise ResearchError("um objectivo de investigação não nasce GLOBAL — "
                            "a generalização é uma decisão de memória, não de pesquisa")
    if o.cadence not in CADENCE:
        raise ResearchError(f"cadência desconhecida: {o.cadence!r} (válidas: {', '.join(CADENCE)})")
    if not o.project:
        raise ResearchError("um objectivo tem sempre projecto explícito (scope nunca implícito)")
    o.question = q
    return o


def due_at(o: ResearchObjective, *, now: Optional[float] = None) -> float:
    """Próxima revalidação. MANUAL nunca vence sozinho; IMMEDIATE vence já."""
    now = time.time() if now is None else now
    period = _CADENCE_SECONDS.get(o.cadence, 0.0)
    if o.cadence == "MANUAL":
        return 0.0
    if not o.last_researched:
        return now
    return o.last_researched + period


def is_due(o: ResearchObjective, *, now: Optional[float] = None) -> bool:
    now = time.time() if now is None else now
    nxt = due_at(o, now=now)
    return bool(nxt) and now >= nxt


# ---------------------------------------------------------------------------
# Persistência — um JSON atómico, mesmo padrão de artifacts/watch
# ---------------------------------------------------------------------------
class ResearchStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def _load_raw(self) -> dict:
        if not self.path.is_file():
            return {"objectives": {}}
        try:
            d = json.loads(self.path.read_text())
        except (ValueError, OSError):
            return {"objectives": {}, "corrupt": True}
        d.setdefault("objectives", {})
        return d

    def _save_raw(self, data: dict) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False, sort_keys=True))
        os.replace(tmp, self.path)

    def list(self, *, project: str = "") -> list[ResearchObjective]:
        raw = self._load_raw()
        objs = [ResearchObjective.from_dict(o) for o in raw["objectives"].values()]
        if project:
            objs = [o for o in objs if o.project == project]
        return sorted(objs, key=lambda o: o.created_at)

    def get(self, research_id: str) -> Optional[ResearchObjective]:
        d = self._load_raw()["objectives"].get(research_id)
        return ResearchObjective.from_dict(d) if d else None

    def put(self, o: ResearchObjective) -> ResearchObjective:
        raw = self._load_raw()
        raw["objectives"][o.research_id] = o.to_dict()
        self._save_raw(raw)
        return o

    def remove(self, research_id: str) -> bool:
        raw = self._load_raw()
        if research_id not in raw["objectives"]:
            return False
        del raw["objectives"][research_id]
        self._save_raw(raw)
        return True


def store_for(config) -> ResearchStore:
    return ResearchStore(Path(config.research_store_path))


# ---------------------------------------------------------------------------
# Cache de recolha — reutiliza, mas nunca contorna frescura
# ---------------------------------------------------------------------------
def cache_allows_reuse(source: Source, cadence: str, *, now: Optional[float] = None) -> bool:
    """Um resultado em cache pode poupar uma recolha, mas NÃO altera a frescura
    da evidência: `Source.observed_at` continua a ser a data de publicação.
    Aqui decide-se apenas se vale a pena voltar a ir buscar, comparando a idade
    da RECOLHA com a cadência pedida."""
    now = time.time() if now is None else now
    period = _CADENCE_SECONDS.get(cadence, 0.0)
    if cadence in ("IMMEDIATE", "MANUAL") or not period:
        return False
    return bool(source.retrieved_at) and (now - source.retrieved_at) < period


# ---------------------------------------------------------------------------
# Relatório de um ciclo
# ---------------------------------------------------------------------------
@dataclass
class ResearchReport:
    research_id: str
    question: str
    mode: str
    status: str = "INITIAL"
    stop_reason: str = ""
    completed: bool = False        # o ciclo chegou ao fim do processo
    confirmed: bool = False        # ... e ficou com conhecimento verificado
    phases: list = field(default_factory=list)
    sources_seen: int = 0
    sources_new: int = 0
    clusters: int = 0
    derivative_sources: int = 0
    claims: list = field(default_factory=list)
    conflicts: list = field(default_factory=list)
    unresolved: list = field(default_factory=list)
    differential: dict = field(default_factory=dict)
    promotions: list = field(default_factory=list)
    spend: dict = field(default_factory=dict)
    provider_errors: list = field(default_factory=list)
    notes: list = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# ---------------------------------------------------------------------------
# FASES — cada uma é uma função, com estado intermédio estruturado. Nenhuma
# delas é um "workflow de LLM opaco".
# ---------------------------------------------------------------------------
def discover(o: ResearchObjective, providers: list[Any], *, queries: list[str],
             budget: Budget, spend: Spend, now: Optional[float] = None) -> tuple[list[dict], list[str]]:
    """DISCOVERY + COLLECTION: pergunta aos provedores. Não interpreta nada."""
    raw, errors = [], []
    for q in queries:
        for p in providers:
            if spend.sources >= budget.max_sources:
                return raw, errors
            try:
                results = p.discover(q, project_id=o.project,
                                     limit=max(1, budget.max_sources - spend.sources))
            except Exception as e:  # noqa: BLE001 - M19 trata; aqui é resultado
                errors.append(f"{getattr(p, 'name', p.__class__.__name__)}: "
                              f"{type(e).__name__}: {e}")
                continue
            for r in results or []:
                if r.get("provider_error"):
                    errors.append(f"{getattr(p, 'name', '?')}: {r['provider_error']}")
                    continue
                if spend.sources >= budget.max_sources:
                    break
                raw.append(r)
                spend.sources += 1
    return raw, errors


def normalise(raw: list[dict], *, now: Optional[float] = None) -> tuple[list[Source], int]:
    """NORMALISATION: bruto -> Source canónico, desduplicado por identidade.
    Devolve também quantas entradas foram colapsadas por serem a MESMA fonte
    (ex.: a mesma URL com parâmetros de rastreio diferentes)."""
    seen: dict[str, Source] = {}
    collapsed = 0
    for r in raw:
        try:
            s = build_source(location=r.get("location", ""), type=r.get("type", "RAG"),
                             title=r.get("title", ""), text=r.get("text", ""),
                             published_at=r.get("published_at"), publisher=r.get("publisher", ""),
                             primacy=r.get("primacy", "UNKNOWN"),
                             derived_from=r.get("derived_from", ""),
                             provider=r.get("provider", ""), now=now)
        except ResearchError:
            continue
        if s.source_id in seen:
            collapsed += 1
            # ficamos com a que traz data de publicação, se só uma trouxer
            if seen[s.source_id].published_at is None and s.published_at is not None:
                seen[s.source_id] = s
            continue
        seen[s.source_id] = s
    return list(seen.values()), collapsed


def extract_statements(sources: list[Source], raw: list[dict], *,
                       extractor: Optional[Callable] = None) -> list[Statement]:
    """CLAIM EXTRACTION. Determinística quando a fonte já traz afirmações
    estruturadas (`statements` no resultado do provedor); só cai no extractor
    (que pode ser um LLM) quando não traz.

    Regra do brief respeitada aqui: não se usa um modelo onde uma verificação
    determinística chega."""
    by_loc = {}
    for r in raw:
        by_loc.setdefault(canonical_location(r.get("location", "")), []).append(r)
    out: list[Statement] = []
    for s in sources:
        entries = by_loc.get(s.canonical, [])
        structured = [st for e in entries for st in (e.get("statements") or [])]
        if structured:
            for st in structured:
                subj, val = st.get("subject", ""), st.get("value", "")
                if not subj or not val:
                    continue
                out.append(Statement(subject=redact_secrets(sanitise_text(subj))[:200],
                                     value=redact_secrets(sanitise_text(val))[:200],
                                     source_id=s.source_id, scope=st.get("scope") or {},
                                     valid_from=st.get("valid_from"),
                                     valid_until=st.get("valid_until")))
            continue
        if extractor is None:
            continue
        for st in extractor(s, entries) or []:
            subj, val = st.get("subject", ""), st.get("value", "")
            if not subj or not val:
                continue
            out.append(Statement(subject=redact_secrets(sanitise_text(subj))[:200],
                                 value=redact_secrets(sanitise_text(val))[:200],
                                 source_id=s.source_id, scope=st.get("scope") or {},
                                 valid_from=st.get("valid_from"),
                                 valid_until=st.get("valid_until")))
    return out


def register_into_epistemic(task, o: ResearchObjective, sources: list[Source],
                            statements: list[Statement], clusters: dict[str, list[str]],
                            raw: list[dict], evidence_index: dict[str, str]) -> dict[str, dict]:
    """CROSS-CHECK: a ponte para agent/epistemic.py.

    UMA evidência por GRUPO DE INDEPENDÊNCIA, não por fonte. É aqui que a
    corroboração falsa morre: as cópias entram na proveniência da evidência do
    original, como cópias, e não como confirmações.

    IDEMPOTENTE por ronda, e essa parte não é cosmética. A primeira versão
    registava evidência nova a cada ronda e acumulava-a no claim: três rondas
    sobre a MESMA fonte davam `supporting=3`, ou seja, exactamente a
    corroboração inventada que este módulo existe para impedir — só que gerada
    por dentro em vez de por uma fonte. Agora `evidence_index` guarda a
    evidência por fonte, e a lista de evidências de cada claim é RECONSTRUÍDA a
    partir dos grupos actuais em vez de ser acrescentada. Também trata o caso
    em que uma fonte nova revela que dois grupos eram afinal um só: a fusão
    reduz a contagem, como deve.

    Nenhum status é atribuído aqui. Quem decide o status continua a ser
    evaluate_claim(), com as regras da M12/M13."""
    from . import epistemic
    by_id = {s.source_id: s for s in sources}
    member_of = {sid: cid for cid, members in clusters.items() for sid in members}
    markers = {}
    for r in raw:
        markers[canonical_location(r.get("location", ""))] = injection_markers(
            f"{r.get('title', '')} {r.get('text', '')}")

    evidence_by_cluster: dict[str, str] = {}
    for cid, members in clusters.items():
        rep = by_id[cid]
        derivatives = [m for m in members if m != cid]
        known = next((evidence_index[m] for m in members if m in evidence_index), "")
        if known:
            evidence_by_cluster[cid] = known
            for m in members:
                evidence_index[m] = known
            continue
        ev = epistemic.register_evidence(
            task, type="WEB_SOURCE" if rep.type == "WEB" else (
                "DOCUMENT" if rep.type in ("DOCUMENT", "CACHE") else
                ("MEMORY" if rep.type == "MEMORY" else "RAG_RESULT")),
            source=f"research:{o.research_id}:{rep.publisher}",
            reference=rep.canonical,
            source_quality=rep.primacy,
            provenance={
                "research_id": o.research_id, "source_id": rep.source_id,
                "publisher": rep.publisher, "title": rep.title,
                "published_at": rep.published_at, "retrieved_at": rep.retrieved_at,
                "source_type": rep.type, "provider": rep.provider,
                # contagem honesta: quantas cópias, e quais
                "derivative_sources": derivatives,
                "independent": len(derivatives) == 0,
                "injection_markers": markers.get(rep.canonical, 0),
                "excerpt": rep.excerpt,
            },
            # data de PUBLICAÇÃO, não de recolha (ver Source.observed_at)
            observed_at=rep.observed_at)
        evidence_by_cluster[cid] = ev["id"]
        for m in members:
            evidence_index[m] = ev["id"]

    # Uma afirmação apoiada por N fontes do MESMO grupo continua a ter UMA
    # evidência: o `set` é a contagem honesta de confirmações independentes.
    support: dict[str, set] = {}
    first: dict[str, Statement] = {}
    for st in statements:
        cid = member_of.get(st.source_id)
        if cid is None:
            continue
        support.setdefault(st.key(), set()).add(evidence_by_cluster[cid])
        first.setdefault(st.key(), st)

    claims: dict[str, dict] = {}
    for key, eids in support.items():
        st = first[key]
        existing = epistemic.find_claim(task, subject=st.subject, value=st.value)
        if existing is None:
            existing = epistemic.register_claim(
                task, subject=st.subject, value=st.value, evidence_ids=sorted(eids),
                scope=st.scope, basis="OBSERVED",
                valid_from=st.valid_from, valid_until=st.valid_until)
        else:
            existing["evidence_ids"] = sorted(eids)
            epistemic.evaluate_claim(task, existing["id"])
        claims[key] = existing
    return claims


def resolve_conflicts(task, claims: dict[str, dict]) -> list[dict]:
    """CONFLITO POR RESOLVER, depois de esgotadas as resoluções ESTRUTURAIS.

    As duas resoluções legítimas acontecem ANTES desta função e não por
    votação nenhuma:
      - temporal — `apply_temporal_supersession()` fecha a janela do claim
        antigo, e o `_windows_overlap()` da M12 deixa de os ver em conflito;
      - scope — o `_scopes_compatible()` da M12 nunca chega a marcar conflito
        entre claims de contextos diferentes.

    O que sobrevive a isso é conflito a sério, e fica conflito. Quando uma das
    fontes é mais primária, isso é registado como PISTA para quem investigar a
    seguir; o claim continua CONFLICTING. Manufacturar consenso por qualidade
    de fonte ou por maioria é exactamente o que o brief proíbe."""
    from . import epistemic
    st = epistemic.state(task)
    unresolved = []
    seen_pairs = set()
    for conf in epistemic.detect_contradictions(task):
        a, b = st["claims"][conf["a"]], st["claims"][conf["b"]]
        pair = tuple(sorted((a["id"], b["id"])))
        if pair in seen_pairs:
            continue
        seen_pairs.add(pair)
        entry = {"subject": a["subject"], "a": {"id": a["id"], "value": a["value"]},
                 "b": {"id": b["id"], "value": b["value"]}, "hint": ""}
        qa = _best_quality(st, a)
        qb = _best_quality(st, b)
        if _PRIMACY_RANK.get(qa, 99) != _PRIMACY_RANK.get(qb, 99):
            better = a if _PRIMACY_RANK.get(qa, 99) < _PRIMACY_RANK.get(qb, 99) else b
            entry["hint"] = (f"fonte de {better['id']} é mais primária "
                             f"({qa} vs {qb}) — pista, não resolução")
        unresolved.append(entry)
    return unresolved


def _best_quality(st: dict, claim: dict) -> str:
    qualities = [st["evidence"][eid]["source_quality"] for eid in claim["evidence_ids"]
                 if eid in st["evidence"]]
    return min(qualities, key=lambda q: _PRIMACY_RANK.get(q, 99)) if qualities else "UNKNOWN"


# A janela do claim antigo fecha um instante ANTES da publicação do novo.
# epistemic._windows_overlap() usa comparação estrita (`a_until < b_from`), e
# fechar exactamente no mesmo instante deixaria as janelas a tocar-se, o que lá
# conta como sobreposição — e o conflito mantinha-se. Um segundo é a menor
# separação honesta: o valor antigo deixou de ser corrente quando o novo foi
# publicado, não depois.
_SUPERSESSION_EPSILON = 1.0


def apply_temporal_supersession(task, statements: list[Statement],
                                sources: list[Source]) -> list[dict]:
    """CONHECIMENTO TEMPORAL: `verdadeiro em T` != `verdadeiro agora`.

    Quando duas fontes com data de publicação CONHECIDA afirmam valores
    diferentes para o mesmo subject, a mais antiga deixa de valer quando a mais
    recente foi publicada: fecha-se a janela da antiga (`valid_until`). O
    mecanismo é o `_windows_overlap()` que já existe em epistemic.py — a partir
    daí deixam de se contradizer, e a recente é a corrente.

    Sem datas nos dois lados, NADA acontece: o conflito mantém-se, porque não
    há base para dizer qual é a actual. Adivinhar aqui seria falsa actualidade."""
    from . import epistemic
    pub = {s.source_id: s.published_at for s in sources}
    by_subject: dict[str, list[tuple[float, Statement]]] = {}
    for stm in statements:
        when = pub.get(stm.source_id)
        if when:
            by_subject.setdefault(stm.subject, []).append((when, stm))
    out = []
    ep = epistemic.state(task)
    for subject, entries in by_subject.items():
        if len(entries) < 2:
            continue
        entries.sort(key=lambda e: e[0])
        values = {stm.value for _, stm in entries}
        if len(values) < 2:
            continue
        newest_when, newest = entries[-1]
        current = epistemic.find_claim(task, subject=newest.subject, value=newest.value)
        if current is None:
            continue
        for when, stm in entries[:-1]:
            if stm.value == newest.value or when >= newest_when:
                continue
            claim = epistemic.find_claim(task, subject=stm.subject, value=stm.value)
            if claim is None or claim["valid_until"] is not None:
                continue
            # as DUAS pontas são precisas: fechar só a antiga não chega, porque
            # o teste de sobreposição da M12 exige `valid_until` de um lado e
            # `valid_from` do outro para declarar janelas disjuntas.
            claim["valid_until"] = newest_when - _SUPERSESSION_EPSILON
            if current["valid_from"] is None:
                current["valid_from"] = newest_when
            out.append({"subject": subject, "superseded": claim["id"],
                        "by_claim": current["id"], "by_value": newest.value,
                        "at": newest_when})
    if out:
        for cid in list(ep["claims"]):
            ep["claims"][cid]["contradictions"] = []
        for cid in list(ep["claims"]):
            epistemic.evaluate_claim(task, cid)
    return out


def classify_differential(o: ResearchObjective, claims: dict[str, dict], *,
                          now: float) -> dict[str, list[str]]:
    """DIFERENCIAL DE EVIDÊNCIA entre ciclos. Não apaga história: o ledger
    guarda a última leitura de cada claim e a classificação de hoje."""
    diff: dict[str, list[str]] = {k: [] for k in DIFF}
    seen_subjects = {}
    for key, c in claims.items():
        seen_subjects.setdefault(c["subject"], []).append((key, c))
    for key, c in claims.items():
        prev = o.ledger.get(key)
        if prev is None:
            same_subject_before = [k for k in o.ledger
                                   if o.ledger[k].get("subject") == c["subject"]]
            if same_subject_before:
                older = [k for k in same_subject_before if o.ledger[k].get("value") != c["value"]]
                diff["UPDATED" if older else "NEW"].append(key)
                for k in older:
                    o.ledger[k]["state"] = "SUPERSEDED"
                    o.ledger[k]["superseded_at"] = now
                    if k not in diff["SUPERSEDED"]:
                        diff["SUPERSEDED"].append(k)
            else:
                diff["NEW"].append(key)
        elif c["status"] == "CONFLICTING" and prev.get("status") != "CONFLICTING":
            diff["CONTRADICTED"].append(key)
        elif len(c["evidence_ids"]) > int(prev.get("evidence_count", 0)):
            diff["CONFIRMED"].append(key)
        else:
            diff["UNCHANGED"].append(key)
        o.ledger[key] = {"subject": c["subject"], "value": c["value"], "status": c["status"],
                         "evidence_count": len(c["evidence_ids"]),
                         "first_seen": (prev or {}).get("first_seen", now), "last_seen": now,
                         "state": "CURRENT"}
    return diff


def stop_decision(o: ResearchObjective, *, new_sources: int, new_claims: int,
                  have_claims: bool, queries_changed: bool, unresolved: list,
                  budget: Budget, spend: Spend, providers: list[Any]) -> tuple[bool, str]:
    """CONDIÇÃO DE PARAGEM + SATURAÇÃO. Determinística: conta fontes e claims
    novos. Nunca pergunta ao modelo se já chega — o modelo consegue sempre
    imaginar mais uma consulta, e é isso que torna a investigação infinita.

    A saturação tem dois regimes, e a distinção é deliberada:

      - consultas INALTERADAS e ronda sem nada de novo -> saturado JÁ. Repetir
        a mesma pergunta ao mesmo provedor não pode produzir outra coisa; é uma
        identidade, não uma probabilidade, e confirmá-la com mais rondas seria
        gastar orçamento a provar o óbvio;
      - consultas REFINADAS e ronda sem nada de novo -> conta para o contador.
        Aqui a ronda seguinte pode mesmo trazer algo, e só após
        `_SATURATION_ROUNDS` rondas estéreis se declara saturação.

    `STABLE` e `NO_NEW_INFORMATION` são ambos saturação, mas dizem coisas
    diferentes: STABLE é "já sei e parou de mudar", NO_NEW_INFORMATION é "não
    encontrei nada". Confundi-los seria relatar certeza por ter acabado."""
    if not providers:
        return True, "NO_PROVIDER"
    if spend.sources >= budget.max_sources:
        return True, "SOURCE_EXHAUSTION"
    if spend.rounds >= budget.max_rounds or spend.seconds >= budget.max_seconds \
            or spend.llm_calls >= budget.max_llm_calls:
        return True, "BUDGET_EXHAUSTED"
    if unresolved:
        # Um conflito que sobreviveu à resolução estrutural para o ciclo. Não
        # se insiste com as mesmas consultas: dariam as mesmas fontes.
        return True, "UNRESOLVED_CONFLICT"
    if new_sources == 0 and new_claims == 0:
        if not queries_changed:
            o.saturation_rounds = _SATURATION_ROUNDS
            return True, "STABLE" if have_claims else "NO_NEW_INFORMATION"
        o.saturation_rounds += 1
        if o.saturation_rounds >= _SATURATION_ROUNDS:
            return True, "STABLE" if have_claims else "NO_NEW_INFORMATION"
    else:
        o.saturation_rounds = 0
    return False, ""


# ---------------------------------------------------------------------------
# CICLO COMPLETO
# ---------------------------------------------------------------------------
def run_cycle(o: ResearchObjective, config, *, task, providers: Optional[list] = None,
              queries: Optional[list[str]] = None, extractor: Optional[Callable] = None,
              now: Optional[float] = None, store=None) -> ResearchReport:
    """Um ciclo completo de investigação sobre um objectivo.

    Não executa tools, não escreve ficheiros, não vai à rede por si: pede aos
    provedores que lhe derem, e o resultado é conhecimento proposto — claims no
    estado epistémico da task e candidatos a memória governada.

    `task` é uma Task real: é lá que vivem evidência e claims, como em toda a
    Luna desde a M12."""
    started = time.perf_counter()
    now = time.time() if now is None else now
    providers = build_providers(config, project_id=o.project) if providers is None else providers
    budget = Budget.from_dict(o.budget)
    spend = Spend()
    rep = ResearchReport(research_id=o.research_id, question=o.question,
                         mode=plan_mode(providers))
    o.mode = rep.mode
    if rep.mode == "LOCAL_ONLY":
        rep.notes.append("LOCAL_ONLY: nenhum provedor externo registado — o estado actual "
                         "do mundo externo NÃO foi consultado neste ciclo")

    # A pergunta do objectivo é sempre a primeira consulta, e é do operador.
    # As consultas de refinamento (propostas pelo modelo, quando há) passam
    # todas por validate_query(): forma, segurança, alcance e relevância.
    base_queries = [o.question]
    refinements = list(queries or [])
    for q in refinements:
        try:
            base_queries.append(validate_query(q, o))
        except ResearchError as e:
            rep.notes.append(f"consulta recusada: {e}")

    all_sources: dict[str, Source] = {s.source_id: s for s in o.source_objects()}
    known_before = set(all_sources)
    claims: dict[str, dict] = {}
    raw_all: list[dict] = []
    evidence_index: dict[str, str] = {}
    notes = set()
    last_query_sig = ""

    o.status = "DISCOVERY"
    rep.phases.extend(["DISCOVERY", "COLLECTION", "NORMALISATION",
                       "CLAIM_EXTRACTION", "CROSS_CHECK"])
    while True:
        spend.rounds += 1
        query_sig = "\x00".join(sorted(base_queries))
        queries_changed = query_sig != last_query_sig
        last_query_sig = query_sig

        raw, errors = discover(o, providers, queries=base_queries, budget=budget,
                               spend=spend, now=now)
        rep.provider_errors.extend(errors)
        raw_all.extend(raw)

        o.status = "NORMALISATION"
        fresh, collapsed = normalise(raw, now=now)
        if collapsed:
            notes.add(f"{collapsed} resultado(s) colapsado(s) por identidade canónica "
                      f"(mesma fonte, localização diferente)")
        new_ids = [s.source_id for s in fresh if s.source_id not in all_sources]
        for s in fresh:
            all_sources[s.source_id] = s
        round_sources = list(all_sources.values())

        o.status = "CLAIM_EXTRACTION"
        statements = extract_statements(round_sources, raw_all, extractor=extractor)
        if extractor is not None:
            spend.llm_calls += 1

        o.status = "CROSS_CHECK"
        clusters = independence_clusters(round_sources)
        for cid, members in clusters.items():
            for sid in members:
                all_sources[sid].cluster_id = cid
        before = set(claims)
        claims = register_into_epistemic(task, o, round_sources, statements, clusters,
                                         raw_all, evidence_index)
        apply_temporal_supersession(task, statements, round_sources)
        new_claims = len(set(claims) - before)

        # VERIFICAÇÃO dentro da ronda: um conflito é um resultado da ronda, não
        # um pós-processamento — é o que permite pará-la por causa dele.
        unresolved = resolve_conflicts(task, claims)

        spend.seconds = time.perf_counter() - started
        stop, reason = stop_decision(o, new_sources=len(new_ids), new_claims=new_claims,
                                     have_claims=bool(claims), queries_changed=queries_changed,
                                     unresolved=unresolved, budget=budget, spend=spend,
                                     providers=providers)
        if stop:
            rep.stop_reason = reason
            break
    rep.notes.extend(sorted(notes))

    o.status = "SYNTHESIS"
    rep.phases.append("SYNTHESIS")
    from . import epistemic
    ep = epistemic.state(task)
    for key, c in list(claims.items()):
        claims[key] = ep["claims"][c["id"]]

    o.status = "VERIFICATION"
    rep.phases.append("VERIFICATION")
    for key, c in list(claims.items()):
        claims[key] = ep["claims"][c["id"]]
    if unresolved:
        rep.stop_reason = "UNRESOLVED_CONFLICT"

    diff = classify_differential(o, claims, now=now)

    # Estado terminal HONESTO. `completed` diz que o processo acabou;
    # `confirmed` diz que ficou conhecimento verificado. São coisas diferentes
    # e o brief exige que continuem diferentes.
    if unresolved:
        o.status = "CONFLICTED"
    elif claims and any(c["status"] in ("FACT", "EVIDENCE_SUPPORTED") for c in claims.values()):
        o.status = "COMPLETE"
    else:
        o.status = "PARTIAL"
    rep.completed = True
    rep.claims = [{"key": k, "subject": c["subject"], "value": c["value"],
                   "status": c["status"], "evidence": len(c["evidence_ids"]),
                   "freshness": epistemic.evaluate_claim(task, c["id"], now=now)["freshness"]}
                  for k, c in sorted(claims.items())]

    # RESEARCH_COMPLETED != RESEARCH_CONFIRMED. `completed` acima diz apenas que
    # o processo chegou ao fim. `confirmed` exige três coisas ao mesmo tempo:
    # conhecimento apoiado, paragem por ter chegado (e não por ter rebentado o
    # orçamento), e evidência que ainda represente o presente. Um claim cuja
    # única evidência é STALE descreve o passado — dizê-lo confirmado seria
    # precisamente a falsa actualidade que este módulo existe para impedir.
    supported_current = any(
        c["status"] in ("FACT", "EVIDENCE_SUPPORTED") and c["freshness"] != "STALE"
        for c in rep.claims)
    rep.confirmed = (o.status == "COMPLETE" and supported_current
                     and rep.stop_reason in ("SUFFICIENT_EVIDENCE", "STABLE", "SCOPE_REACHED"))
    if o.status == "COMPLETE" and not supported_current:
        rep.notes.append("evidência apoiada mas STALE: descreve o passado, não o presente — "
                         "RESEARCH_COMPLETED sem RESEARCH_CONFIRMED")
    o.confirmed = rep.confirmed

    rep.status = o.status
    rep.sources_seen = len(all_sources)
    rep.sources_new = len(set(all_sources) - known_before)
    clusters = independence_clusters(list(all_sources.values()))
    rep.clusters = len(clusters)
    rep.derivative_sources = len(all_sources) - len(clusters)
    rep.conflicts = unresolved
    rep.unresolved = [u["subject"] for u in unresolved]
    rep.differential = {k: v for k, v in diff.items() if v}
    rep.spend = spend.to_dict()

    o.sources = {sid: s.to_dict() for sid, s in all_sources.items()}
    o.conflicts = unresolved
    o.unresolved = rep.unresolved
    o.stop_reason = rep.stop_reason
    o.last_researched = now
    o.rounds_total += spend.rounds
    o.cycles += 1
    o.next_due = due_at(o, now=now)
    o.last_report = rep.to_dict()
    if store is not None:
        store.put(o)
    _log(config).emit("research.cycle", research_id=o.research_id, status=o.status,
                      mode=rep.mode, stop_reason=rep.stop_reason, confirmed=rep.confirmed,
                      sources=rep.sources_seen, clusters=rep.clusters,
                      derivative=rep.derivative_sources, claims=len(rep.claims),
                      unresolved=len(rep.unresolved), rounds=spend.rounds)
    return rep


# ---------------------------------------------------------------------------
# ACTUALIZAÇÃO DE CONHECIMENTO — sempre pela governação existente
# ---------------------------------------------------------------------------
# `memory_store=None` significaria ao mesmo tempo "não passei nenhum, constrói
# um" e "não há memória". Essa ambiguidade fez um teste escrever no Qdrant de
# produção: passava None a pensar que desligava a memória, e o que acontecia era
# construir-se o store real. Com um sentinela, omitir é construir e None é
# explicitamente "sem memória" — um engano silencioso passa a impossível.
_BUILD_MEMORY = object()


def knowledge_update(task, o: ResearchObjective, rep: ResearchReport, *, config,
                     store=None, memory_store=_BUILD_MEMORY) -> list[dict]:
    """Conhecimento validado -> memória governada. Não há atalho: candidato ->
    evaluate_candidate() -> promote(). Este módulo NUNCA chama store.add().

    Antes de propor, compara com o que já está em memória e classifica
    CONFIRM / SUPERSEDE / CONFLICT / UNKNOWN. Um claim CONFLICTING nunca é
    proposto: a governação de memória não é o sítio certo para arbitrar um
    conflito de fontes que a camada epistémica preservou de propósito."""
    from . import epistemic, memory_governance as mg
    if memory_store is _BUILD_MEMORY:
        from .memory import build_memory_store
        memory_store = build_memory_store(config)
    out: list[dict] = []
    if memory_store is None:
        rep.notes.append("sem memória disponível: conhecimento não promovido "
                         "(claims permanecem no estado epistémico da task)")
        return out

    ep = epistemic.state(task)
    existing = []
    try:
        existing = memory_store.list(o.project, type="FACT", limit=200)
    except Exception as e:  # noqa: BLE001
        rep.notes.append(f"memória ilegível: {type(e).__name__}")
        return out

    for entry in rep.claims:
        claim = next((c for c in ep["claims"].values()
                      if claim_key(c["subject"], c["value"]) == entry["key"]), None)
        if claim is None:
            continue
        subject = f"research:{o.research_id}:{claim['subject']}"
        prior = next((it for it in existing if it.get("subject") == subject), None)
        if claim["status"] == "CONFLICTING":
            out.append({"key": entry["key"], "decision": "CONFLICT",
                        "reason": "claim em conflito preservado — não promove"})
            continue
        if entry["freshness"] == "STALE":
            out.append({"key": entry["key"], "decision": "UNKNOWN",
                        "reason": "evidência STALE não representa o estado actual"})
            continue
        candidate = mg.candidate_from_claim(task, claim["id"], type="FACT",
                                            source=f"research:{o.research_id}")
        if candidate is None:
            out.append({"key": entry["key"], "decision": "UNKNOWN",
                        "reason": "claim não gera candidato (status insuficiente)"})
            continue
        candidate.subject = subject
        candidate.scope = o.scope
        candidate.project_id = o.project
        candidate.tags = sorted(set(list(candidate.tags) + ["research", o.research_id]))
        decision = mg.evaluate_candidate(candidate, memory_store)
        item = mg.promote(decision, memory_store)
        classification = {"PROMOTE": "NEW", "SUPERSEDE": "SUPERSEDE",
                          "SKIP": "CONFIRM" if prior else "UNKNOWN",
                          "REJECT": "UNKNOWN"}[decision.action]
        out.append({"key": entry["key"], "decision": classification,
                    "action": decision.action, "reason": decision.reason,
                    "mem_id": getattr(item, "mem_id", "")})
    rep.promotions = out
    if store is not None:
        o.last_report = rep.to_dict()
        store.put(o)
    return out


# ---------------------------------------------------------------------------
# Log estruturado
# ---------------------------------------------------------------------------
def _log(config):
    from .logging import EventLog
    return EventLog(config.logs_dir, "research")


def history(config, *, research_id: str = "", limit: int = 40) -> list[dict]:
    from .logging import EventLog
    try:
        rows = EventLog(config.logs_dir, "research").read()
    except (OSError, ValueError):
        return []
    if research_id:
        rows = [r for r in rows if r.get("research_id") == research_id]
    return rows[-limit:]


# ---------------------------------------------------------------------------
# Ponto de entrada para uma task de investigação (usado pelo CLI e pela M24)
# ---------------------------------------------------------------------------
def research_request(o: ResearchObjective) -> str:
    """Pedido de uma task de investigação. Construído a partir de campos
    ESTRUTURADOS do objectivo — a pergunta é do operador, nunca do conteúdo
    observado. Mesma disciplina do ACTION_TEMPLATES da M24."""
    return (f"Investigação contínua {o.research_id!r} (ciclo {o.cycles + 1}): "
            f"{o.question} "
            f"Recolhe evidência das fontes disponíveis, distingue fonte de evidência "
            f"de afirmação, preserva conflitos em vez de escolher um lado, e não "
            f"apresentes como actual aquilo cuja data de publicação não conheces.")
