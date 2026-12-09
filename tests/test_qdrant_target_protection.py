"""Proteção do Qdrant persistente (127.0.0.1:6333) nos testes de integração.

Corre a sério os ficheiros de publicação 5b5 num pytest filho, com ambientes
diferentes. Nenhum dos cenários liga a um Qdrant: ou o alvo é recusado antes de
qualquer pedido (omissão e 6333/6334) ou o porto (26999) está morto.
"""
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ALVO = "tests/test_document_publication_5b5.py"


def pytest_filho(**extra):
    env = {k: v for k, v in os.environ.items() if k != "AI_QDRANT_URL" and not k.startswith("LUNA_")}
    env.update(extra)
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-rs", "-p", "no:cacheprovider", ALVO],
                       cwd=ROOT, env=env, capture_output=True, text=True, timeout=240)
    resumo = r.stdout.strip().splitlines()[-1]
    contagens = {k: int(n) for n, k in re.findall(r"(\d+) (passed|failed|errors?|skipped)", resumo)}
    return r.returncode, r.stdout, contagens


def test_local_sem_url_explicito_salta_com_razao_e_nao_usa_o_persistente():
    rc, out, n = pytest_filho()
    assert rc == 0 and n.get("skipped", 0) > 0 and not n.get("passed")
    assert "AI_QDRANT_URL" in out and "persistente" in out


def test_estrito_sem_url_explicito_falha_nunca_salta():
    rc, out, n = pytest_filho(LUNA_REQUIRE_SERVICES="1")
    assert rc != 0 and not n.get("skipped") and not n.get("passed")
    assert n.get("errors") or n.get("error")
    assert "qualificação obrigatória" in out and "AI_QDRANT_URL" in out


@pytest.mark.parametrize("url", ["http://127.0.0.1:6333", "http://localhost:6334", "http://10.1.2.3:26333"])
def test_estrito_recusa_persistente_e_fora_do_loopback(url):
    rc, out, n = pytest_filho(LUNA_REQUIRE_SERVICES="1", AI_QDRANT_URL=url)
    assert rc != 0 and not n.get("passed") and not n.get("skipped")
    assert "qualificação obrigatória" in out and "recusado" in out


def test_local_recusa_o_persistente_explicito_com_skip():
    rc, out, n = pytest_filho(AI_QDRANT_URL="http://127.0.0.1:6333")
    assert rc == 0 and n.get("skipped", 0) > 0 and "recusado" in out


def test_porto_morto_explicito_salta_localmente_e_falha_no_estrito():
    rc, out, n = pytest_filho(AI_QDRANT_URL="http://127.0.0.1:26999", LUNA_QDRANT_EPHEMERAL="1")
    assert rc == 0 and n.get("skipped", 0) > 0 and not n.get("passed")
    rc, out, n = pytest_filho(AI_QDRANT_URL="http://127.0.0.1:26999", LUNA_REQUIRE_SERVICES="1",
                              LUNA_QDRANT_GATE_CONTAINER="c", LUNA_QDRANT_GATE_URL="http://127.0.0.1:26999")
    assert rc != 0 and not n.get("skipped") and not n.get("passed")


def test_valor_desconhecido_de_require_services_nao_e_ignorado():
    rc, out, n = pytest_filho(LUNA_REQUIRE_SERVICES="enabled", AI_QDRANT_URL="http://127.0.0.1:26999",
                              LUNA_QDRANT_GATE_CONTAINER="c", LUNA_QDRANT_GATE_URL="http://127.0.0.1:26999")
    assert rc != 0 and not n.get("skipped")


def test_porto_alto_sem_declaracao_de_efemero_nao_e_usado():
    """p. ex. um túnel 127.0.0.1:16333 herdado da shell: SKIP local, nunca escrita."""
    rc, out, n = pytest_filho(AI_QDRANT_URL="http://127.0.0.1:16333")
    assert rc == 0 and n.get("skipped", 0) > 0 and not n.get("passed") and "efémero" in out


def test_freeze_a4_com_url_persistente_herdado_da_shell_e_recusado():
    """AI_QDRANT_URL=...:6333 exportado na shell: o conftest substitui-o; nada chega ao 6333."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("LUNA_")}
    env["AI_QDRANT_URL"] = "http://127.0.0.1:6333"
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-rs", "-p", "no:cacheprovider",
                        "tests/test_freeze_a4_rag_ghosts.py"], cwd=ROOT, env=env,
                       capture_output=True, text=True, timeout=240)
    assert r.returncode == 0 and int(re.search(r"(\d+) skipped", r.stdout.splitlines()[-1]).group(1)) >= 6


def test_freeze_a4_sem_url_nao_usa_o_persistente():
    """O teste que constrói AgentConfig() (sem passar por _env) também fica longe do 6333."""
    env = {k: v for k, v in os.environ.items() if k != "AI_QDRANT_URL" and not k.startswith("LUNA_")}
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-rs", "-p", "no:cacheprovider",
                        "tests/test_freeze_a4_rag_ghosts.py"], cwd=ROOT, env=env,
                       capture_output=True, text=True, timeout=240)
    assert r.returncode == 0 and "6333" not in r.stdout
    assert int(re.search(r"(\d+) skipped", r.stdout.splitlines()[-1]).group(1)) >= 6       # os 6 que escrevem em Qdrant saltam


def test_freeze_a4_com_tunel_em_porto_alto_nao_declarado_e_recusado():
    """O teste que usa AgentConfig() (sem _env): 127.0.0.1:16333 sem declaração de efémero → SKIP."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("LUNA_")}
    env["AI_QDRANT_URL"] = "http://127.0.0.1:16333"
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-rs", "-p", "no:cacheprovider",
                        "tests/test_freeze_a4_rag_ghosts.py"], cwd=ROOT, env=env,
                       capture_output=True, text=True, timeout=240)
    assert r.returncode == 0 and int(re.search(r"(\d+) skipped", r.stdout.splitlines()[-1]).group(1)) >= 6
