"""Reescritas lineares de regexes que liam o pedido em O(n²)/O(n³) (2026-10-13).

Cada reescrita tem de dar EXACTAMENTE o resultado da regex original (fuzz
diferencial com semente fixa; as baterias grandes estão em
`experiments/recursos-2026-10-13/equiv_*.py`) e o trabalho tem de crescer com
o número de sequências, não com o quadrado do comprimento: conta-se tentativas
de `match`, não segundos (sem limites de tempo frágeis no CI)."""
import random
import re

import pytest

from agent import file_qa
from agent.executive import _FICHEIRO_NOMEADO, _FONTE_TABULAR, _NomesDeFicheiro, _SO_LEITURA_DEPOIS
from agent.kernel_qa import _CORTESIA_FIM, _CORTESIA_INICIO, kernel_obligations
from agent.knowledge import _SECRET, _redige, looks_secret, redact_secrets
from agent.modality import _CAMINHO_COM_EXTENSAO, _caminhos_com_extensao

NOMES = ["a", "X", "É", "é", "é", "́", "1", "_", ".", ".", "-", "/", " ", "md", "txt", "Md", "markdown",
         "html", "htm", "yaml", "json", ".bak", "\n", '"', "«", "»", "ç", "２", "．", "／", "\\", "~", "py", "x",
         ".md", ".txt", ",", "csv", ".csv", "tsv", ": read-only", " é só de leitura", ".a.md", " (apenas leitura"]


def _aleatorios(frag, n, seed, maximo=20, sep=("",)):
    rnd = random.Random(seed)
    return ["".join(rnd.choice(frag) + rnd.choice(sep) for _ in range(rnd.randint(1, maximo))) for _ in range(n)]


@pytest.mark.parametrize("seed", [1, 2])
def test_nomes_de_ficheiro_igual_a_regex(seed):
    ant, tab = _FICHEIRO_NOMEADO._re, _FONTE_TABULAR._re
    so_ant = re.compile(rf"({ant.pattern[2:]})" + _SO_LEITURA_DEPOIS.pattern, re.I)
    for s in _aleatorios(NOMES, 15_000, seed):
        assert [m.span(1) for m in ant.finditer(s)] == [m.span(1) for m in _FICHEIRO_NOMEADO.finditer(s)], s
        assert (ant.search(s) and ant.search(s).span()) == (
            _FICHEIRO_NOMEADO.search(s) and _FICHEIRO_NOMEADO.search(s).span()), s
        assert ant.sub(" ", s) == _FICHEIRO_NOMEADO.sub(" ", s), s
        assert [m.span() for m in tab.finditer(s)] == [m.span() for m in _FONTE_TABULAR.finditer(s)], s
        novo, pos = [], 0
        while m := _FICHEIRO_NOMEADO.search(s, pos):
            d = _SO_LEITURA_DEPOIS.match(s, m.end())
            novo += [m.group(1)] if d else []
            pos = d.end() if d else m.end()
        assert [m.group(1) for m in so_ant.finditer(s)] == novo, s


def test_so_leitura_sem_sobreposicao():
    # o sufixo «read-only» pode acabar dentro de outro nome; esse nome já foi
    # consumido pela regex original e não conta
    ant = re.compile(rf"({_FICHEIRO_NOMEADO._re.pattern[2:]})" + _SO_LEITURA_DEPOIS.pattern, re.I)
    from agent.executive import protected_files
    s = "x.md: read-only.a.md: read-only"
    assert [m.group(1) for m in ant.finditer(s)] == ["x.md", "a.md"] == protected_files(s)


def test_casos_validados_de_nomes():
    for texto, nomes in [("cria Índice.md com olá", ["Índice.md"]),
                         ("cria Índice.md", ["Índice.md"]),
                         ("cópia de RELATORIO.md.bak e RELATORIO.md.", ["RELATORIO.md"]),
                         ("escreve ../../segredos/x.json", ["segredos/x.json"]),
                         ('cria "meu ficheiro.txt"', ["ficheiro.txt"]),
                         ("X." * 3000 + "md e a.txt", ["X." * 3000 + "md", "a.txt"])]:
        assert [m.group(1) for m in _FICHEIRO_NOMEADO.finditer(texto)] == nomes


class _Contador:
    """Embrulha uma regex e conta as tentativas de `match`."""

    def __init__(self, rx):
        self.rx, self.pattern, self.n = rx, rx.pattern, 0

    def match(self, *a):
        self.n += 1
        return self.rx.match(*a)

    def finditer(self, *a):
        return self.rx.finditer(*a)


@pytest.mark.parametrize("unidade", ["X.", "É.", "a..", "a/", "a-", "a", "é."])
def test_trabalho_linear_nas_sequencias(unidade):
    """Uma sequência sem espaços de qualquer comprimento custa UMA tentativa
    (antes, uma por cada `\\w`, cada uma a percorrer o resto)."""
    tentativas = []
    for n in (1_000, 8_000):
        texto = "cria " + unidade * n + " com olá"
        c = _Contador(_FICHEIRO_NOMEADO._re)
        list(_NomesDeFicheiro(c).finditer(texto))
        contas = [c.n]
        for _op, rx in file_qa._FORMAS:
            if rx.pattern.startswith(file_qa._ART):
                cf = _Contador(rx)
                list(file_qa._ocorrencias_da_forma(cf, texto))
                contas.append(cf.n)
        tentativas.append(contas)
    assert tentativas[0][0] == tentativas[1][0] <= 4, tentativas          # 4 sequências, qualquer n
    if re.fullmatch(r"[\w./\-]+", unidade):                               # a classe do nome em file_qa
        assert tentativas[0] == tentativas[1] and max(tentativas[0]) <= 8, tentativas
    else:                                   # «é» parte a sequência: uma tentativa curta por pedaço
        assert all(b <= 8 * a + 8 for a, b in zip(*tentativas)), tentativas


@pytest.mark.parametrize("unidade", ["password", "token_", "TOKEN_", " ", "\n", "\t ", "=", "A=", "a=b;"])  # verifier r4/r5
def test_redaccao_linear_em_palavras_chave_repetidas(unidade):
    """sec-review 2026-10-13: «password»×N tentava cada palavra-chave até ao fim
    da sequência (100 KB ≈ 30 s). Linear: 8× o texto custa ~8× (era ~64×)."""
    import time

    def mede(n):
        texto = (unidade * (n // len(unidade) + 1))[:n] + "=a"
        t = time.perf_counter()
        redact_secrets(texto)
        return time.perf_counter() - t
    mede(1_000)
    assert mede(64_000) < 20 * mede(8_000) + 0.05


def test_redaccao_sem_backtracking_exponencial_no_identificador():
    """verifier r6: `[A-Za-z_]+(?:[._][A-Za-z_]+)+` com `_` nas duas classes era
    exponencial em «a_b_…» falhado (25 segmentos ≈ 100 s)."""
    import time
    for texto in ("A=" + "a_" * 24, "x=" + "seg_" * 24 + "=abcdefghi", "value = " + "a_" * 24 + ' == "abcdefgh"'):  # 24: falha sem pendurar
        t = time.perf_counter()
        redact_secrets(texto)
        assert time.perf_counter() - t < 0.5, texto


SEGREDOS = ["a", "X", "_", ".", "-", " ", "\n", "=", ":", "token", "password", "api_key", "secret", "PASS",
            "DB_PASSWORD", "AKIAIOSFODNN7EXAMPLE", "ghp_" + "a" * 20, "hunter22", "Abc123xyz", "é", "'", '"',
            "sk-" + "b" * 20, "bearer ", "postgres://u:p@h", "a1b2c3d4e5", "get_token()", "is ", "é ", "1", "/",
            "-----BEGIN RSA PRIVATE KEY-----", "-----END RSA PRIVATE KEY-----", "MY_TOKEN", "  ", ",", "("]


@pytest.mark.parametrize("seed", [1, 2])
def test_redaccao_igual_a_regex(seed):
    for s in _aleatorios(SEGREDOS, 15_000, seed, maximo=16):
        assert redact_secrets(s) == _SECRET.sub(_redige, s), s
        assert looks_secret(s) == bool(_SECRET.search(s)), s


def test_redaccao_depois_de_match_a_meio_da_sequencia():
    # o ramo «nome=valor» a começar logo a seguir ao fim de outro match (AKIA…)
    # não pode perder-se por estar a meio de uma sequência
    s = "AKIAIOSFODNN7EXAMPLE.db_password=hunter22"
    assert redact_secrets(s) == _SECRET.sub(_redige, s)
    assert "hunter22" not in redact_secrets(s)


FORMAS = ["a", "o", "os", "as", "the", "ficheiro", "file", "arquivo", " ", "\n", "`", ".", "/", "-", "_", "txt",
          "a.txt", "b.md", "./c.txt", "existe", "tem", "contém", "contains", "e", "and", "são iguais", "is", "é",
          "igual", "different", "to", "quantas linhas", "has", "X", "1", "cria", "?", ",", "palavra", "lines"]


@pytest.mark.parametrize("seed", [1, 2])
def test_formas_de_file_qa_iguais_a_regex(seed):
    for s in _aleatorios(FORMAS, 6_000, seed, maximo=14, sep=("", " ", " ")):
        for _op, rx in file_qa._FORMAS:
            assert ([(m.span(), m.groupdict()) for m in rx.finditer(s)]
                    == [(m.span(), m.groupdict()) for m in file_qa._ocorrencias_da_forma(rx, s)]), (s, rx.pattern)


def test_file_qa_casos_validados():
    assert file_qa.file_qa_obligations("a.txt e b.txt são iguais?")[0]["op"] == "igual"
    assert file_qa.file_qa_obligations("o ficheiro notas.md existe?")[0]["op"] == "existe"
    assert file_qa.file_qa_obligations("cria " + "X." * 4000 + "txt existe?") == []
    # cópia funda: mexer no resultado não estraga a cache
    ob = file_qa.file_qa_obligations("a.txt e b.txt são iguais?")
    ob[0]["op"] = "mexido"
    assert file_qa.file_qa_obligations("a.txt e b.txt são iguais?")[0]["op"] == "igual"


def test_caminhos_de_modalidade_iguais_a_findall():
    frag = ["a", "X", "é", ".", "/", "-", "_", "md", "png", "mp4", "abcdef", "1", " ", "\n", ",", "Ab", "́"]
    for s in _aleatorios(frag, 30_000, 3):
        assert _CAMINHO_COM_EXTENSAO.findall(s) == _caminhos_com_extensao(s), s


def test_cortesia_e_pontuacao_do_kernel_iguais_as_regexes():
    ant = re.compile(r"^\s*(?:por\s+favor|please)\s*,?\s*|\s*,?\s*(?:por\s+favor|please)\s*[?.!]*\s*$", re.I)
    pont_ant, pont = re.compile(r"\s*[?.!]+$"), re.compile(r"(?<!\s)(?!(?<=[?.!])[?.!])\s*+[?.!]++$")
    frag = [" ", "  ", "\t", "\n", ",", "por favor", "Por  Favor", "please", "?", "!", ".", "a", "qual é", "\n\n"]
    for s in _aleatorios(frag, 30_000, 4, maximo=12):
        assert ant.sub("", s) == _CORTESIA_FIM.sub("", _CORTESIA_INICIO.sub("", s)), repr(s)
        assert pont_ant.sub("", s) == pont.sub("", s), repr(s)
    assert kernel_obligations("Por favor, qual é a versão do kernel?")
    assert kernel_obligations("qual é a versão do kernel, por favor?")


def test_pontuacao_final_com_espaco_no_kernel():
    for p in ("qual é a versão do kernel ?", "qual é a versão do kernel  ?!", "qual é a versão do kernel?"):
        assert kernel_obligations(p), p
    ob = kernel_obligations("guarda a versão do kernel em k.txt !")
    assert ob and ob[0]["destinos"] == ["k.txt"], ob
