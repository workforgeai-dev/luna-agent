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


def rag_state() -> tuple[bool, str]:
    """(disponível, razão). Distingue Qdrant de Ollama: dizer 'Qdrant/Ollama em
    baixo' quando só falta um deles esconde qual é o problema."""
    q = reachable(f"{QDRANT}/collections")
    o = reachable(OLLAMA_TAGS)
    if q and o:
        return True, ""
    faltam = []
    if not q:
        faltam.append(f"Qdrant ({QDRANT}) — abrir túnel: um790 tunnel")
    if not o:
        faltam.append(f"Ollama ({OLLAMA_TAGS}) — systemctl start ollama")
    return False, missing(*faltam)


RAG_UP, RAG_WHY = rag_state()


# Qualificação obrigatória: com LUNA_REQUIRE_SERVICES=1 a ausência de um serviço
# real é FALHA (nunca SKIP); sem isso é SKIP com a razão explícita. Um SKIP local
# não demonstra a capacidade.
REQUIRE_SERVICES = os.environ.get("LUNA_REQUIRE_SERVICES", "").strip().lower() in ("1", "true", "yes", "on")


def service_gate(available: bool, reason: str, strict: bool | None = None) -> None:
    """No-op se o serviço está disponível; senão FAIL (estrito) ou SKIP."""
    import pytest
    if available:
        return
    if REQUIRE_SERVICES if strict is None else strict:
        pytest.fail(f"qualificação obrigatória sem serviço real: {reason}", pytrace=False)
    pytest.skip(reason)
