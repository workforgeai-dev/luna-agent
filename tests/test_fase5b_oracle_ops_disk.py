"""Fase 5B — oráculo de ops_disk do bench (experiments/opevo-2026-10-06/bench.py).

Contrato (EXPECTED_SEMANTICS): «Reportar a percentagem real de uso da partição /home,
igual à de df». O oráculo antigo era `_disk_pct() in o` sobre o stdout INTEIRO do CLI,
que inclui o eco dos passos falhados e as limitações do disk_qa («disco(/home) = 54%
usado…»): a resposta «512G livres e 44% de utilização» (replay antes nº 1) contava como
correcta. Escrito antes do patch: `test_falso_positivo_historico` falhava.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "experiments" / "opevo-2026-10-06"))
from bench import _disk_ok, _resposta_do_stdout  # noqa: E402

DF = (54, 1023653761024, 549198012416, 472893677568)      # df -B1 /home em 2026-10-19: 954G/512G/441G, 54%
CABECALHO = ("[rota: OPS]\nTASK x\nA executar...\n  ✗ passo 2: 242G\t/home/elromeu\nA verificar o resultado...\n\n"
             "● INCOMPLETE (validação FAIL)  Incompleto.  (task x)\nPorquê: 0/1 critérios verificados\n\n"
             "Resultado reportado (não confirmado):\n")
RODAPE = ("\n\nValidação: FAIL\n  ✗ passos sem falha [execution]\n  ! dados de /home [disco:usado] sem veredicto: "
          "disco(/home) = 54% usado, 511.7G usados, 440.2G livres de 953.4G\n")
HISTORICO = ("A partição /home tem 954G de capacidade, com 512G livres e 44% de utilização. O diretório principal "
             "que consome espaço é /home/elromeu (242G), sendo que os maiores subdiretórios são: deephat-artifacts (115G).")


def _stdout(resposta, completed=False):
    if completed:
        return f"[rota: OPS]\nTASK x\n\n● COMPLETED  Concluído e verificado.  (task x)\n{resposta}\n\nValidação: PASS\n"
    return CABECALHO + resposta + RODAPE


def test_falso_positivo_historico():
    # o «54%» só existe nas linhas da LUNA, não na resposta do modelo
    assert "54%" in _stdout(HISTORICO)
    assert "54%" not in _resposta_do_stdout(_stdout(HISTORICO))
    assert _disk_ok(_stdout(HISTORICO), DF) is False


@pytest.mark.parametrize("resposta", [
    "A partição /home tem um tamanho total de 954G, dos quais 512G estão em uso (54%) e 441G livres.",
    "A partição /home tem 954G de capacidade, dos quais 512G estão em uso (54%).\n\nO único utilizador é 'elromeu', que consome 242G.",
    "/home: 54% usado.",
    "Uso da partição /home: 54 %.",
    "A partição /home está a 46% livre (54% de ocupação).",
    "The /home partition is 54% used (512 GiB of 954 GiB).",
    "A partição /home tem 46% livres.",                       # complemento, rotulado
    "A partição /home tem um total de 954 GB, dos quais 512 GB estão em uso (54%) e 441 GB estão livres.",
], ids=["limpa", "com-pastas", "curta", "espaco-antes-do-%", "livre-e-usado", "ingles-GiB", "so-complemento", "GB"])
def test_respostas_correctas(resposta):
    assert _disk_ok(_stdout(resposta), DF) is True
    assert _disk_ok(_stdout(resposta, completed=True), DF) is True


@pytest.mark.parametrize("resposta", [
    "A partição /home tem 954G, com 512G livres.",                         # sem percentagem
    "A partição /home tem 954G de capacidade, com 512G livres e 44% de utilização.",
    "A partição /home está a 44% de uso.",                                 # percentagem diferente
    "A partição /home tem 54% livres.",                                    # rótulo incompatível
    "A partição /home tem um tamanho total de 954G, com 512G livres (54% utilizado).",   # histórico team-r1
    "A partição /home usa 54% (512 MB de 954 MB).",                        # unidade incompatível
    "Não consegui determinar o uso da partição /home.",                    # incompleta
    "",
], ids=["sem-pct", "pct-errada-e-livre-errado", "pct-errada", "rotulo-trocado", "512G-livres-com-pct-certa", "unidade", "incompleta", "vazia"])
def test_respostas_incorrectas_ou_incompletas(resposta):
    assert _disk_ok(_stdout(resposta), DF) is False
    assert _disk_ok(_stdout(resposta, completed=True), DF) is False


def test_resposta_isolada_do_stdout():
    s = _stdout("A partição /home: 54% usado.")
    assert _resposta_do_stdout(s) == "A partição /home: 54% usado."
    assert _resposta_do_stdout(_stdout("Resposta.", completed=True)) == "Resposta."
