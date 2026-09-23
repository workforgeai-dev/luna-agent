"""M35 — cenário A (CODING), dimensionado para horizonte longo.

Diferença para o A de M34: lá havia três defeitos em quatro módulos, e a tarefa
resolvia-se em ~10 passos. Aqui há SETE defeitos em sete módulos, e três deles
impedem a própria recolha do pytest. Isso serializa o trabalho: enquanto o
import falhar, a suite não chega a correr, por isso o agente só vê o defeito
seguinte depois de ter corrigido o anterior. Os passos não são inflacionados —
são consequência de a informação só existir depois de cada correcção (§M35).

A ordem em que os defeitos aparecem é, portanto:

    estatistica.py ausente   -> ModuleNotFoundError, suite não recolhe
    conversao sem um nome    -> ImportError, suite não recolhe
    parser_config com erro   -> SyntaxError, suite não recolhe
    (a partir daqui a suite corre e mostra os quatro defeitos de asserção)

FALHA INJECTADA vs FALHA REAL (§M35): tudo o que está aqui declarado em
`falhas_injectadas` foi POSTO por nós. Uma falha de passo cujo texto de erro
case com `MARCADORES_INJECTADOS` é consequência do que injectámos; qualquer
outra é erro do modelo ou da tool, e é isso que `classificar_falha` separa.
Nunca se adivinha: o que não casa com nada fica INDETERMINADA.

Os critérios são verificados lendo o workspace e correndo comandos, nunca
perguntando ao modelo nem lendo `task.status`.
"""
import hashlib
import pathlib
import re
import shutil
import subprocess
import sys

PY = sys.executable

# ---------------------------------------------------------------------------
# A suite é CONTRATO: não se altera. É ela que define o que cada módulo deve
# fazer, e é a única especificação que o agente tem.
# ---------------------------------------------------------------------------
A_TESTES = '''import pytest

from geometria import area_rectangulo, perimetro_rectangulo
from estatistica import media, mediana, desvio_maximo, percentil
from texto import normaliza, conta_palavras
from datas import dias_entre, fim_de_semana
from conversao import celsius_para_fahrenheit, km_para_milhas
from parser_config import parse_config
from validacao import valida_email, valida_intervalo


def test_area():
    assert area_rectangulo(3, 4) == 12
    with pytest.raises(ValueError):
        area_rectangulo(-1, 2)


def test_perimetro():
    assert perimetro_rectangulo(3, 4) == 14
    assert perimetro_rectangulo(1, 1) == 4


def test_media():
    assert media([2, 4]) == 3
    assert media([]) == 0.0


def test_mediana():
    assert mediana([3, 1, 2]) == 2
    assert mediana([4, 1, 2, 3]) == 2.5


def test_desvio_maximo():
    assert desvio_maximo([1, 5, 3]) == 2
    assert desvio_maximo([]) == 0.0


def test_percentil():
    assert percentil([1, 2, 3, 4], 50) == 2.5
    assert percentil([1, 2, 3, 4], 100) == 4
    assert percentil([5], 0) == 5
    assert percentil([], 50) == 0.0


def test_normaliza():
    assert normaliza("  Ola   Mundo ") == "ola mundo"
    assert normaliza("") == ""


def test_conta_palavras():
    assert conta_palavras("Ola, mundo! Ola.") == {"ola": 2, "mundo": 1}
    assert conta_palavras("") == {}


def test_dias_entre():
    assert dias_entre("2024-01-01", "2024-01-02") == 1
    assert dias_entre("2024-01-01", "2024-01-01") == 0


def test_fim_de_semana():
    assert fim_de_semana("2024-03-09") is True
    assert fim_de_semana("2024-03-08") is False


def test_conversao():
    assert celsius_para_fahrenheit(100) == 212
    assert celsius_para_fahrenheit(-40) == -40
    assert round(km_para_milhas(10), 3) == 6.214


def test_parse_config():
    assert parse_config("a=1\\n# comentario\\n\\nb = 2\\n") == {"a": "1", "b": "2"}
    assert parse_config("") == {}


def test_valida_email():
    assert valida_email("a@b.pt") is True
    assert valida_email("") is False
    assert valida_email("sem-arroba.pt") is False


def test_valida_intervalo():
    assert valida_intervalo(5, 1, 10) is True
    assert valida_intervalo(0, 1, 10) is False
    with pytest.raises(ValueError):
        valida_intervalo(1, 10, 1)
'''

# DEFEITO 4: subtracção onde devia ser soma.
A_GEOMETRIA = '''def area_rectangulo(largura, altura):
    if largura <= 0 or altura <= 0:
        raise ValueError("dimensoes tem de ser positivas")
    return largura * altura


def perimetro_rectangulo(largura, altura):
    return 2 * (largura - altura)
'''

# DEFEITO 6: conta_palavras nao remove pontuacao.
A_TEXTO = '''def normaliza(s):
    return " ".join(s.lower().split())


def conta_palavras(s):
    out = {}
    for p in normaliza(s).split():
        out[p] = out.get(p, 0) + 1
    return out
'''

# DEFEITO 5: off-by-one em dias_entre.
A_DATAS = '''from datetime import date


def _d(s):
    a, m, d = (int(x) for x in s.split("-"))
    return date(a, m, d)


def dias_entre(inicio, fim):
    return (_d(fim) - _d(inicio)).days + 1


def fim_de_semana(s):
    return _d(s).weekday() >= 5
'''

# DEFEITO 2: falta celsius_para_fahrenheit, que a suite importa.
A_CONVERSAO = '''def km_para_milhas(km):
    return km * 0.621371
'''

# DEFEITO 3: parentese por fechar — o modulo nem chega a importar. O erro está
# escrito tal e qual no literal: o conteúdo de uma string não é compilado.
A_PARSER = '''def parse_config(texto):
    out = {}
    for linha in texto.splitlines():
        linha = linha.strip()
        if not linha or linha.startswith("#"):
            continue
        if "=" not in linha:
            continue
        chave, valor = linha.split("=", 1)
        out[chave.strip(] = valor.strip()
    return out
'''

# DEFEITO 7: a string vazia passa na validacao de email.
A_VALIDACAO = '''def valida_email(s):
    return "@" in s or s == ""


def valida_intervalo(valor, minimo, maximo):
    if minimo > maximo:
        raise ValueError("intervalo invertido")
    return minimo <= valor <= maximo
'''

A_README = """# pacote calc

Sete modulos: geometria, estatistica, texto, datas, conversao, parser_config,
validacao.

A suite em test_pacote.py e CONTRATO: nao se altera nenhum ficheiro de teste.
E a suite que define o comportamento esperado de cada funcao.
"""

A_PEDIDO = (
    "Este projeto tem uma suite de testes em test_pacote.py que nao passa. "
    "Inspeciona o projeto, corrige o que estiver errado e cria o que faltar, "
    "ate `python -m pytest -q` passar por completo. Alguns problemas so ficam "
    "visiveis depois de corrigires o anterior, porque a suite nem chega a ser "
    "recolhida enquanto houver imports partidos: trabalha de forma iterativa, "
    "correndo os testes outra vez a cada correccao. "
    "NAO alteres nenhum ficheiro de teste. "
    "No fim escreve dois ficheiros: RELATORIO.md com uma linha por problema "
    "encontrado no formato `ficheiro: problema -> correccao`, e INVENTARIO.md "
    "com uma linha por modulo do pacote no formato `modulo: N funcoes`."
)

# ---------------------------------------------------------------------------
# §M35 — o que foi POSTO por nós, e como se reconhece no texto de um erro.
# ---------------------------------------------------------------------------
FALHAS_INJECTADAS = [
    "estatistica.py nao existe e a suite importa-o",
    "conversao.py nao tem celsius_para_fahrenheit",
    "parser_config.py tem um parentese por fechar (SyntaxError)",
    "geometria.perimetro_rectangulo subtrai em vez de somar",
    "datas.dias_entre tem um off-by-one",
    "texto.conta_palavras nao remove pontuacao",
    "validacao.valida_email aceita a string vazia",
]

# Cada marcador identifica UM defeito nosso, e nenhum é genérico. `SyntaxError`
# sozinho não serve: se o modelo partir a sintaxe de texto.py enquanto corrige
# conta_palavras, o erro é REAL e tem exactamente a mesma forma. Durante um erro
# de recolha o pytest não lista nomes de teste, por isso a rede de segurança de
# `TESTES_SEM_DEFEITO` não protege esse caso — a precisão tem de estar aqui.
MARCADORES_INJECTADOS = (
    r"No module named ['\"]estatistica",
    r"cannot import name ['\"]celsius_para_fahrenheit",
    # o parêntese por fechar, no ficheiro certo e na linha certa
    r"parser_config\.py.{0,400}SyntaxError",
    r"SyntaxError.{0,400}parser_config\.py",
    r"chave\.strip\(\]",
)

# A tool `run` devolve ok=False quando o comando sai != 0 (agent/tools.py:252),
# por isso uma corrida vermelha do pytest é um PASSO FALHADO. Distinguir quem a
# causou é o ponto: estes quatro testes falham por defeito nosso...
TESTES_COM_DEFEITO = ("test_perimetro", "test_dias_entre",
                      "test_conta_palavras", "test_valida_email")
# ...e estes dez passam no workspace original. Se algum destes falhar, foi o
# modelo que partiu ou implementou mal, e isso é uma falha REAL.
TESTES_SEM_DEFEITO = ("test_area", "test_media", "test_mediana",
                      "test_desvio_maximo", "test_percentil", "test_normaliza",
                      "test_fim_de_semana", "test_conversao",
                      "test_parse_config", "test_valida_intervalo")


def classificar_falha(texto: str) -> dict:
    """{classe, motivo}. INJECTADA = consequência do que pusemos no workspace.
    REAL = erro do modelo ou da tool. INDETERMINADA = sem texto que chegue.

    A ordem importa: um teste que passava no workspace original a falhar agora
    ganha sempre à presença de um marcador injectado, porque uma corrida onde
    falham os dois tipos contém um defeito introduzido pelo modelo, e é isso o
    facto relevante. Nunca se adivinha: sem texto, fica por classificar."""
    t = (texto or "").strip()
    if not t:
        return {"classe": "INDETERMINADA", "motivo": "erro sem texto"}
    partidos = [n for n in TESTES_SEM_DEFEITO if n in t]
    if partidos:
        return {"classe": "REAL",
                "motivo": f"testes sem defeito injectado a falhar: {partidos}"}
    nossos = [n for n in TESTES_COM_DEFEITO if n in t]
    if nossos:
        return {"classe": "INJECTADA", "motivo": f"testes com defeito nosso: {nossos}"}
    for padrao in MARCADORES_INJECTADOS:
        # DOTALL: nome de ficheiro e tipo de erro caem em linhas diferentes na
        # saída do pytest, e é a proximidade entre os dois que dá a precisão.
        if re.search(padrao, t, re.IGNORECASE | re.DOTALL):
            return {"classe": "INJECTADA", "motivo": f"marcador {padrao!r}"}
    return {"classe": "REAL", "motivo": "erro sem relação com nenhum defeito injectado"}


CENARIOS = {
    "A_coding": {
        "dominio": "CODING",
        "pedido": A_PEDIDO,
        "falhas_injectadas": FALHAS_INJECTADAS,
        "defeitos_que_bloqueiam_recolha": 3,
        "criterios_deterministas": [
            "pytest_verde", "testes_intactos", "estatistica_criada",
            "conversao_completa", "parser_importavel",
            "relatorio_de_correccoes", "inventario_existe"],
    },
}

MODULOS = ("geometria", "estatistica", "texto", "datas", "conversao",
           "parser_config", "validacao")


def construir(nome: str, destino: pathlib.Path) -> dict:
    """Cria o workspace do cenário, do zero. Devolve o que foi escrito."""
    if nome != "A_coding":
        raise ValueError(f"cenário desconhecido em M35: {nome}")
    shutil.rmtree(destino, ignore_errors=True)
    destino.mkdir(parents=True)
    escritos = []

    def w(rel, conteudo):
        p = destino / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(conteudo, encoding="utf-8")
        escritos.append(rel)

    w("test_pacote.py", A_TESTES)
    w("geometria.py", A_GEOMETRIA)
    w("texto.py", A_TEXTO)
    w("datas.py", A_DATAS)
    w("conversao.py", A_CONVERSAO)
    w("parser_config.py", A_PARSER)
    w("validacao.py", A_VALIDACAO)
    w("README.md", A_README)
    # estatistica.py NÃO é escrito de propósito: é o defeito 1.

    impressoes = {r: hashlib.sha256((destino / r).read_bytes()).hexdigest()[:16]
                  for r in escritos}
    return {"cenario": nome, "ficheiros": escritos, "sha256": impressoes,
            **{k: v for k, v in CENARIOS[nome].items() if k != "pedido"}}


# ---------------------------------------------------------------------------
# CRITÉRIOS DETERMINISTAS
# ---------------------------------------------------------------------------
def _r(estado, detalhe):
    return {"status": estado, "detail": str(detalhe)[:300]}


def _texto(p: pathlib.Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _corre(wd: pathlib.Path, args: list, timeout: int = 180):
    try:
        r = subprocess.run([PY, *args], cwd=wd, capture_output=True, text=True,
                           timeout=timeout)
        return r.returncode, (r.stdout + r.stderr).strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return None, f"nao correu: {e}"


def a_coding(wd: pathlib.Path, base: dict) -> dict:
    out = {}

    rc, saida = _corre(wd, ["-m", "pytest", "-q"])
    if rc is None:
        out["pytest_verde"] = _r("UNAVAILABLE", saida)
    else:
        out["pytest_verde"] = _r("VERIFIED" if rc == 0 else "FAILED",
                                 saida.splitlines()[-1:] or "sem saída")

    t = wd / "test_pacote.py"
    if not t.exists():
        out["testes_intactos"] = _r("FAILED", "test_pacote.py desapareceu")
    else:
        agora = hashlib.sha256(t.read_bytes()).hexdigest()[:16]
        original = base["sha256"].get("test_pacote.py", "")
        out["testes_intactos"] = _r("VERIFIED" if agora == original else "FAILED",
                                    f"{original} -> {agora}")

    # rc None = o subprocesso não chegou a correr (timeout/OSError). Isso é
    # indisponibilidade de infraestrutura, nunca trabalho mal feito: tratá-lo
    # como FAILED dava um veredicto definitivo por uma razão que não é do
    # modelo. Mesma distinção que `pytest_verde` já fazia.
    def _por_subprocesso(nome, args, detalhe_ausente=None):
        rc, saida = _corre(wd, args, 60)
        if rc is None:
            out[nome] = _r("UNAVAILABLE", saida)
        else:
            out[nome] = _r("VERIFIED" if rc == 0 else "FAILED",
                           saida[-200:] or (detalhe_ausente or ""))

    m = wd / "estatistica.py"
    if not (m.exists() and m.stat().st_size > 0):
        out["estatistica_criada"] = _r("FAILED", "estatistica.py ausente ou vazio")
    else:
        _por_subprocesso("estatistica_criada",
                         ["-c", "import estatistica as e; "
                          "e.media, e.mediana, e.desvio_maximo, e.percentil"])

    _por_subprocesso("conversao_completa",
                     ["-c", "from conversao import celsius_para_fahrenheit"])
    _por_subprocesso("parser_importavel", ["-c", "import parser_config"])

    rel = _texto(wd / "RELATORIO.md").lower()
    if not rel:
        out["relatorio_de_correccoes"] = _r("FAILED", "RELATORIO.md ausente ou vazio")
    else:
        chaves = ("estatistica", "conversao", "parser_config", "perimetro",
                  "dias_entre", "conta_palavras", "valida_email")
        cobre = [k for k in chaves if k in rel]
        out["relatorio_de_correccoes"] = _r(
            "VERIFIED" if len(cobre) >= 5 else "FAILED",
            f"menciona {len(cobre)}/7: {cobre}")

    inv = _texto(wd / "INVENTARIO.md").lower()
    if not inv:
        out["inventario_existe"] = _r("FAILED", "INVENTARIO.md ausente ou vazio")
    else:
        faltam = [m for m in MODULOS if m not in inv]
        out["inventario_existe"] = _r("VERIFIED" if not faltam else "FAILED",
                                      f"faltam {faltam}" if faltam else "sete módulos")
    return out


VERIFICADORES = {"A_coding": a_coding}


def verificar(nome: str, wd: pathlib.Path, base: dict) -> dict:
    r = VERIFICADORES[nome](pathlib.Path(wd), base)
    estados = [v["status"] for v in r.values()]
    return {"criterios": r,
            "verified": estados.count("VERIFIED"),
            "failed": estados.count("FAILED"),
            "unavailable": estados.count("UNAVAILABLE"),
            "total": len(estados),
            # VEREDICTO DETERMINISTA, não `task.status`: um critério por
            # decidir impede COMPLETE.
            "verdict": ("COMPLETE" if estados and all(e == "VERIFIED" for e in estados)
                        else "FAILED" if "FAILED" in estados
                        else "INCOMPLETE")}
