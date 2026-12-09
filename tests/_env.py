"""Sondas de ambiente e razões de skip CLASSIFICADAS.

A baseline tem de ser reproduzível e legível: um teste saltado só é aceitável se
disser porquê e em que categoria cai. As categorias são:

  NOT AVAILABLE          dependência externa ausente neste host (serviço, binário,
                         pacote). Reponha-se a dependência e o teste corre.
  NOT APPLICABLE         não faz sentido nesta plataforma/configuração.
  INTENTIONALLY SKIPPED  decisão deliberada (caro, destrutivo, manual).
  ENVIRONMENT-DEPENDENT  o resultado depende de estado externo variável.
  BROKEN TEST            o teste está errado. Nunca deve ficar aqui: corrige-se.

Um teste NÃO pode assumir que um pacote está ausente. O critério é sempre sondar.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import urllib.request

QDRANT = os.environ.get("AI_QDRANT_URL", "http://127.0.0.1:6333")
EMBED = os.environ.get("AI_EMBED_ENDPOINT", "http://127.0.0.1:11434/api/embed")
OLLAMA_TAGS = EMBED.replace("/api/embed", "/api/tags")
VENV_PY = os.environ.get("AI_VENV_PY", os.path.expanduser("~/ai/.venv/bin/python"))


# Qualificação obrigatória: com LUNA_REQUIRE_SERVICES a ausência de um serviço
# real é FALHA (nunca SKIP); sem isso é SKIP com a razão explícita. Um SKIP local
# não demonstra a capacidade. Fail-closed: só "", 0, false, no, off desligam; um
# valor desconhecido (typo) liga o modo estrito em vez de o ignorar em silêncio.
REQUIRE_SERVICES = os.environ.get("LUNA_REQUIRE_SERVICES", "").strip().lower() not in ("", "0", "false", "no", "off")


def reachable(url: str, timeout: float = 3.0) -> bool:
    try:
        urllib.request.urlopen(url, timeout=timeout).read()
        return True
    except Exception:
        return False


def have_bin(name: str) -> bool:
    return shutil.which(name) is not None


def have_pkg(modulo: str) -> bool:
    """O pacote existe no venv da plataforma? Sondado, nunca assumido."""
    if not os.path.isfile(VENV_PY):
        return False
    return subprocess.run([VENV_PY, "-c", f"import {modulo}"],
                          capture_output=True).returncode == 0


def missing(*partes: str) -> str:
    """Razão NOT AVAILABLE com os serviços que faltam, não uma lista genérica."""
    faltam = [p for p in partes if p]
    return "NOT AVAILABLE: " + ", ".join(faltam)


def model_in_tags(tags: dict, name: str) -> dict | None:
    """Entrada de `/api/tags` para `name` (nome ou modelo, sem caixa e sem
    `:latest`), ou None. O Ollama acrescenta `:latest` a nomes sem tag."""
    if not isinstance(tags, dict):
        return None

    def _norm(n: str) -> str:
        n = str(n or "").strip().lower()
        return n[:-len(":latest")] if n.endswith(":latest") else n

    wanted = _norm(name)
    if not wanted:
        return None
    for m in tags.get("models") or []:
        if not isinstance(m, dict):
            continue
        if wanted in (_norm(m.get("name")), _norm(m.get("model"))):
            return m
    return None


def ollama_model(name: str, timeout: float = 3.0) -> tuple[bool, str]:
    """(presente, razão). Sonda /api/tags; nunca assume que o modelo existe só
    porque o endpoint responde."""
    import json
    try:
        with urllib.request.urlopen(OLLAMA_TAGS, timeout=timeout) as r:
            tags = json.loads(r.read())
    except Exception as e:  # noqa: BLE001 - qualquer falha é "indisponível"
        return False, missing(f"Ollama ({OLLAMA_TAGS}) inacessível: {type(e).__name__}")
    if model_in_tags(tags, name) is not None:
        return True, ""
    return False, missing(f"modelo {name} no Ollama ({OLLAMA_TAGS})")


# Docling corre com HF_HUB_OFFLINE=1 e só usa o cache local. Quando o cache não
# tem os modelos de layout/tabela, o parser devolve FAILED com um erro de
# download desativado. É dependência externa, não defeito de parsing: distingue-se
# do erro de um PDF corrompido para não transformar falha de parser em segurança.
DOCLING_MODEL_ERRORS = (
    "LocalEntryNotFoundError",
    "Cannot find an appropriate cached snapshot",
    "outgoing traffic has been disabled",
    "HF_HUB_OFFLINE",
)


def docling_model_unavailable(result: dict | None) -> str:
    """Razão NOT AVAILABLE se o resultado do ingest FALHOU por falta dos modelos
    Docling em cache; "" se não for esse o caso (falha real mantém-se). Exige
    `state == "FAILED"`: um REJECTED/CLASSIFIED nunca é reclassificado."""
    data = result or {}
    if str(data.get("state") or "") != "FAILED":
        return ""
    texto = " ".join(str(data.get(k) or "") for k in ("error", "detail", "reason"))
    baixo = texto.lower()
    if any(marker.lower() in baixo for marker in DOCLING_MODEL_ERRORS):
        return missing("modelos Docling em cache HuggingFace (HF_HUB_OFFLINE=1)")
    return ""


def rag_state() -> tuple[bool, str]:
    """(disponível, razão). Distingue Qdrant de Ollama: dizer 'Qdrant/Ollama em
    baixo' quando só falta um deles esconde qual é o problema."""
    unsafe = qdrant_unsafe_reason()
    if unsafe:
        return False, missing(unsafe)
    q = reachable(f"{QDRANT}/collections")
    if q and qdrant_production_reason():
        return False, missing(qdrant_production_reason())
    o = reachable(OLLAMA_TAGS)
    if q and o:
        return True, ""
    faltam = []
    if not q:
        faltam.append(f"Qdrant ({QDRANT}) — abrir túnel: um790 tunnel")
    if not o:
        faltam.append(f"Ollama ({OLLAMA_TAGS}) — systemctl start ollama")
    return False, missing(*faltam)


# Proteção do Qdrant persistente: os testes de integração criam e apagam coleções.
# Só correm contra um endpoint EXPLÍCITO (AI_QDRANT_URL), em loopback e fora das
# portas do Qdrant persistente do LUNA (6333/6334). Sem override: a escolha é
# provisionar uma instância efémera noutro porto (ver o gate de qualificação).
PERSISTENT_QDRANT_PORTS = (6333, 6334)
# O conftest define este valor (porto 9, descarte) quando AI_QDRANT_URL falta, para que
# nem os testes que constroem AgentConfig() sem passar por aqui caiam no 6333 por omissão.
UNPROVISIONED = "http://127.0.0.1:9"
_TRUTHY = ("1", "true", "yes", "on")


def qdrant_unsafe_reason(url: str | None = None, explicit: str | None = None) -> str:
    """"" se `url` é um alvo aceitável para testes destrutivos; senão a razão."""
    from urllib.parse import urlsplit
    explicit = os.environ.get("AI_QDRANT_URL", "").strip() if explicit is None else explicit
    url = QDRANT if url is None else url
    if explicit == UNPROVISIONED and os.environ.get("LUNA_QDRANT_REJECTED_URL"):
        return (f"AI_QDRANT_URL={os.environ['LUNA_QDRANT_REJECTED_URL']} recusado pelo conftest "
                "(porto persistente 6333/6334, fora do loopback por IP literal ou não declarado efémero)")
    if not explicit or explicit == UNPROVISIONED:
        return ("AI_QDRANT_URL não definido: os testes não usam o Qdrant por omissão "
                "(127.0.0.1:6333 é o persistente); provisione um efémero noutro porto")
    try:
        u = urlsplit(url)
        host, port = u.hostname, u.port
    except ValueError:
        return f"AI_QDRANT_URL inválido: {url!r}"
    if u.scheme != "http" or port is None:
        return f"AI_QDRANT_URL tem de ser http://<loopback>:<porto>: {url!r}"
    if host not in ("127.0.0.1", "::1"):
        return f"AI_QDRANT_URL fora do loopback por IP literal ({host}): recusado"
    if port in PERSISTENT_QDRANT_PORTS:
        return f"AI_QDRANT_URL aponta ao porto {port} do Qdrant persistente: recusado"
    # Lista branca: um porto alto qualquer pode ser um túnel para o Qdrant de outra máquina.
    # Só se aceita uma instância declarada efémera (gate de qualificação ou
    # LUNA_QDRANT_EPHEMERAL=1). É guarda contra acidentes, não contra quem forja variáveis.
    gate = os.environ.get("LUNA_QDRANT_GATE_CONTAINER", "").strip()
    if REQUIRE_SERVICES:
        if not gate or os.environ.get("LUNA_QDRANT_GATE_URL", "").strip() != url:
            return ("qualificação estrita só corre contra o Qdrant efémero do gate "
                    "(LUNA_QDRANT_GATE_CONTAINER/LUNA_QDRANT_GATE_URL ausentes ou diferentes de AI_QDRANT_URL)")
    elif not gate and os.environ.get("LUNA_QDRANT_EPHEMERAL", "").strip().lower() not in _TRUTHY:
        return ("AI_QDRANT_URL não está declarado efémero: defina LUNA_QDRANT_EPHEMERAL=1 só para "
                "uma instância descartável criada para os testes (nunca um túnel ou serviço persistente)")
    return ""


PRODUCTION_COLLECTIONS = ("ai_documents", "ai_memory", "kb_hybrid")
_prod_checked: list = []


def qdrant_production_reason() -> str:
    """Rede de segurança do modo EPHEMERAL (declaração forjável): uma instância que, na PRIMEIRA
    sondagem da sessão, já tem coleções de produção não é descartável. Cacheado: testes 5b6/5d
    criam ai_documents/ai_memory depois, em instâncias que arrancaram vazias."""
    if not _prod_checked:
        import json
        try:
            with urllib.request.urlopen(f"{QDRANT}/collections", timeout=3) as r:
                nomes = [c.get("name") for c in json.loads(r.read())["result"]["collections"]]
        except Exception:
            return ""          # inacessível: tratado pela sondagem de disponibilidade
        _prod_checked.append(sorted(n for n in nomes if n in PRODUCTION_COLLECTIONS))
    return (f"o Qdrant em {QDRANT} já tem coleções de produção {_prod_checked[0]}: não é descartável"
            if _prod_checked[0] else "")


def qdrant_gate() -> None:
    """Porta única dos testes que escrevem em Qdrant real: alvo seguro + serviço
    acessível. Estrito (LUNA_REQUIRE_SERVICES): FAIL; local: SKIP com razão."""
    unsafe = qdrant_unsafe_reason()
    service_gate(not unsafe, unsafe)
    service_gate(reachable(f"{QDRANT}/collections"), missing(f"Qdrant ({QDRANT})"))
    prod = qdrant_production_reason()
    service_gate(not prod, prod)


RAG_UP, RAG_WHY = rag_state()


def service_gate(available: bool, reason: str, strict: bool | None = None) -> None:
    """No-op se o serviço está disponível; senão FAIL (estrito) ou SKIP.
    `strict=True` só pode endurecer: `strict=False` não anula LUNA_REQUIRE_SERVICES."""
    import pytest
    if available:
        return
    if REQUIRE_SERVICES or strict:
        pytest.fail(f"qualificação obrigatória sem serviço real: {reason}", pytrace=False)
    pytest.skip(reason)
