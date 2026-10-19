"""Fase 5B — compara_txt: ordinais de linha e listas de linhas com citação.

Três respostas históricas (bench f20038c, `evidence/bench-f20038c-all-r{1,2,3}.jsonl`,
caso compara_txt; oráculo do bench real_ok=True; LUNA INCOMPLETE por `diferencas` None):
  r1: «2ª linha» -> o indicador ordinal `ª` contava como palavra por explicar;
  r2: «linhas 1 ('um') e 3 ('tres')» -> a citação entre parênteses partia a lista de
      linhas: «3» ficava solto e «tres» ficava amarrado à linha 1;
  r3: «A linha diferente é a segunda» -> o ordinal como predicado não era uma
      referência de linha (os ordinais saem da moldura de propósito).
Escritos antes do patch: os três históricos davam None em f20038c.
"""
import pytest

from agent.file_qa import _ordinais_de_linha, file_qa_obligations, file_qa_result

PEDIDO = "compara a.txt e b.txt e diz-me que linhas são diferentes"
A, B = "um\ndois\ntres\n", "um\nDOIS\ntres\n"
R1 = ("A única diferença está na 2ª linha: em a.txt é 'dois' (minúsculas) e em b.txt é 'DOIS' "
      "(maiúsculas). As linhas 1 ('um') e 3 ('tres') são idênticas.")
R2 = ("A única linha diferente é a linha 2: em a.txt é 'dois' e em b.txt é 'DOIS'. "
      "As linhas 1 ('um') e 3 ('tres') são idênticas.")
R3 = "A linha diferente é a segunda: em a.txt é 'dois' e em b.txt é 'DOIS'. As linhas 1 e 3 são iguais."


def _v(resposta, a=A, b=B):
    obs = file_qa_obligations(PEDIDO)
    assert len(obs) == 1 and obs[0]["op"] == "diferencas", obs
    return file_qa_result(obs[0], (a, b), resposta)


@pytest.mark.parametrize("resposta", [R1, R2, R3], ids=["r1-ordinal-numerico", "r2-lista-com-citacao", "r3-ordinal-predicado"])
def test_historicos_passam(resposta):
    ok, det = _v(resposta)
    assert ok is True, det


@pytest.mark.parametrize("resposta", [
    "A diferença está na 2.ª linha: 'dois' em a.txt e 'DOIS' em b.txt.",
    "The different line is the second: 'dois' in a.txt vs 'DOIS' in b.txt.",
    "Diferem na 2ª linha: «dois» em a.txt e «DOIS» em b.txt. As linhas 1 («um») e 3 («tres») são iguais.",
], ids=["ponto-ordinal", "ingles", "aspas-angulares"])
def test_variantes_equivalentes(resposta):
    ok, det = _v(resposta)
    assert ok is True, det


@pytest.mark.parametrize("resposta", [
    # ordinal errado: a linha alterada é a 2, não a 3
    "A diferença está na 3ª linha: 'dois' em a.txt e 'DOIS' em b.txt.",
    "A linha diferente é a terceira: 'dois' em a.txt e 'DOIS' em b.txt.",
    # lista de linhas iguais que inclui a linha alterada
    "A linha 2 difere ('dois'/'DOIS'). As linhas 2 ('dois') e 3 ('tres') são idênticas.",
], ids=["ordinal-numerico-errado", "ordinal-predicado-errado", "linha-alterada-dita-igual"])
def test_contraexemplos_continuam_sem_veredicto(resposta):
    ok, det = _v(resposta)
    assert ok is None, det


def test_diferenca_real_continua_detectada():
    # ficheiros iguais e resposta que afirma diferença: refutação, não None
    # (em f20038c dava None só por causa do «ª»; «na linha 2» já dava False)
    ok, det = _v("Os ficheiros são diferentes na 2ª linha.", A, A)
    assert ok is False, det
    # citar conteúdo que não está em nenhum dos ficheiros continua None (semântica anterior)
    ok, det = _v("A única diferença está na 2ª linha: 'dois' em a.txt e 'DOIS' em b.txt.", A, A)
    assert ok is None, det


def test_falta_de_evidencia_continua_none():
    # não cita a linha alterada: continua inconclusivo
    ok, det = _v("A 2ª linha é diferente entre os dois ficheiros.")
    assert ok is None, det


@pytest.mark.parametrize("entrada,saida", [
    ("na 2ª linha", "na linha 2"),
    ("na 2.ª linha", "na linha 2"),
    ("the 3º line", "the line 3"),
    ("A linha diferente é a segunda: x", "A linha diferente é a linha 2: x"),
    ("the different line is the second.", "the different line is the linha 2."),
    # sem «linha» na frase, o ordinal não é referência de linha
    ("A diferença é a segunda.", "A diferença é a segunda."),
    ("a segunda linha", "a segunda linha"),       # já entendida; não se toca
    ("a 2ª", "a 2ª"),
])
def test_normalizacao_de_ordinais(entrada, saida):
    assert _ordinais_de_linha(entrada) == saida
