"""Fase 5E — oráculo ops_disk: falso negativo em formulações semanticamente equivalentes.

Live 2 da Fase 5D (`evidence/bench-fase5d-live-2.jsonl`): resposta «A partição /home
está a usar 514G de um total de 954G (54%)», tarefa COMPLETED, validação determinística
de `df` satisfeita (`514G usado, 954G total, 54% usado`), mas `_disk_ok` devolveu False.
Causa: `_rotulo` atribui «total» a «514G» pela ponte «de um total de» (que é de 954G) e
o verbo «usar» não estava no léxico de uso, deixando a `(54%)` sem rótulo (`pct_ok`
nunca ativa).

A correção reconhece estas formulações mantendo a proteção contra texto incidental,
números incompatíveis e o conteúdo dos logs da própria LUNA. Escrito antes do patch:
os positivos abaixo falham contra a implementação anterior.
"""
import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1] / "experiments" / "opevo-2026-10-06"
sys.path.insert(0, str(HERE))
from bench import _disk_ok, _resposta_do_stdout  # noqa: E402

# df associado à corrida live-2 (ref persistido: size:used:avail), 54% usado
DF = (54, 1023653761024, 551109672960, 471097950208)      # 953.4G / 513.4G / 438.7G

# resposta live EXACTA, lida do artefacto real (não uma substituta)
LIVE2 = json.loads(open(HERE / "evidence" / "bench-fase5d-live-2.jsonl").read().splitlines()[-1])["response_text"]
LIVE1 = json.loads(open(HERE / "evidence" / "bench-fase5d-live-1.jsonl").read().splitlines()[-1])["response_text"]

# moldura do CLI: cabeçalho de estado + rodapé de validação da LUNA (contém «54%»)
_CAB = "[rota: OPS]\nTASK x\n\n● COMPLETED  (task x)\n"
_ROD = ("\n\nValidação: PASS\n  ✓ dados de /home [disco:usado]: disco(/home) = 54% usado, "
        "513.3G usados, 438.7G livres de 953.4G\n")


def _stdout(resposta: str) -> str:
    return _CAB + resposta + _ROD


# ---------------- POSITIVOS ----------------

def test_live2_exacto_passa():
    assert "a usar 514G de um total de 954G (54%)" in LIVE2
    assert _disk_ok(LIVE2, DF) is True
    assert _disk_ok(_stdout(LIVE2), DF) is True


def test_live1_continua_a_passar():
    assert _disk_ok(_stdout(LIVE1), DF) is True


@pytest.mark.parametrize("resp", [
    "A partição /home está 54% utilizada; usa 514G de 954G e tem 439G livres.",
    "Utilizados 514G, de uma capacidade total de 954G (54%).",
    "A /home usa 514G dos 954G totais, ou seja 54%; restam 439G.",
    "54% da partição /home está em uso (514G de 954G).",
])
def test_variantes_equivalentes_passam(resp):
    assert _disk_ok(_stdout(resp), DF) is True


# ---------------- NEGATIVOS ----------------

@pytest.mark.parametrize("resp", [
    "A partição /home tem 512G livres e 44% de utilização.",          # 44% != 54%
    "A partição /home tem 512G livres (54% utilizado).",               # 512G livre != 438.7G
    "A partição /home está a usar 514G de um total de 954G (80%).",    # 80% != 54%
    "A partição /home tem 700G em uso de um total de 954G (54%).",     # 700G usado != 513.4G
    "A partição /home tem 954G, com 514G (54%).",                      # não distingue uso de livre -> sem rótulo
])
def test_respostas_erradas_continuam_rejeitadas(resp):
    assert _disk_ok(_stdout(resp), DF) is False


def test_percentagem_so_na_moldura_da_luna():
    # «54%» só no rodapé da LUNA; a resposta do modelo afirma 44%
    resp = "A partição /home está a usar 514G de um total de 954G (44%)."
    out = _stdout(resp)
    assert "54%" in out and "54%" not in _resposta_do_stdout(out)
    assert _disk_ok(out, DF) is False


def test_percentagem_so_no_eco_do_comando():
    # o «54%» aparece antes do bloco de resposta (eco), nunca na resposta
    eco = "[rota: OPS]\nTASK x\n  ✗ passo 1: df -h /home -> 54% usado\n"
    resp = "A partição /home está a usar 514G de um total de 954G (44%)."
    out = eco + "\n● COMPLETED  (task x)\n" + resp + _ROD
    assert _disk_ok(out, DF) is False
