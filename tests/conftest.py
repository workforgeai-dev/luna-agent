"""Hermeticidade: a selecção de modelos (catalog.resolve_models) filtra pelos
modelos instalados no Ollama local. Sem isto, o resultado dos testes dependeria
de `ollama list` da máquina (ex.: cy4k em falta → fallback SECURITY). Lista
vazia = sem filtro, o comportamento determinístico de sempre. Testes que
precisem de uma lista concreta fazem o seu próprio mock.patch por cima."""
from unittest import mock

import pytest


@pytest.fixture(autouse=True)
def _no_real_installed_models():
    # L4.2: residentes no Ollama (/api/ps) idem — None = desconhecido.
    with mock.patch("agent.catalog.installed_for_routing", return_value=[]), \
         mock.patch("agent.catalog.resident_for_placement", return_value=None):
        yield
