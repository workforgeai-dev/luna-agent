"""filter_qa: obrigação de dados de uma TRANSFORMAÇÃO de filtragem CSV.

Mesma arquitectura de `disk_qa`/`file_qa`/`ports_qa`: a obrigação (fonte, coluna,
operador, limiar, destino) vem do PEDIDO; a evidência é determinística — recompõe
as linhas que passam o filtro a partir da FONTE (ancorada antes do 1.º passo) e
compara o conjunto com as linhas do DESTINO escrito. Nada do que o modelo afirma
ou imprime entra no cálculo.

Contrato coberto: «guarda só as linhas de <fonte>.csv cujo <coluna> <op> <N> em
<destino>.csv». A ORDEM das linhas não faz parte do contrato (comparação por
conjunto); o cabeçalho tem de ser preservado (o destino espelha o formato da
fonte). Qualquer linha que devia sair e ficou, ou que devia ficar e saiu, ou um
valor/coluna alterado, refuta. Coluna inexistente na fonte ou ficheiro ilegível
não decide (None), nunca refuta por engano.
"""
import csv
import io
import re

OPERACOES = frozenset({"filtro"})

# operador textual -> comparador numérico
_OPS = [
    (r">=|=>|pelo\s+menos|no\s+m[íi]nimo|at\s+least|maior\s+ou\s+igual", "ge"),
    (r"<=|=<|no\s+m[áa]ximo|at\s+most|menor\s+ou\s+igual", "le"),
    (r">|acima\s+de|maior(?:\s+(?:que|do\s+que|a))?|superior\s+a|mais\s+(?:de|que|do\s+que)|"
     r"above|greater\s+than|more\s+than|exceed\w*", "gt"),
    (r"<|abaixo\s+de|menor(?:\s+(?:que|do\s+que|a))?|inferior\s+a|menos\s+(?:de|que|do\s+que)|"
     r"below|less\s+than|under", "lt"),
]
_CMP = {"gt": lambda v, t: v > t, "lt": lambda v, t: v < t,
        "ge": lambda v, t: v >= t, "le": lambda v, t: v <= t}
_SIMBOLO = {"gt": ">", "lt": "<", "ge": ">=", "le": "<="}

_CSV = re.compile(r"\b([\w\-./]+\.csv)\b", re.I)
_DESTINO = re.compile(r"\b(?:em|para|no|na|ao|à|to|into|in)\s+(?:o\s+|a\s+|ficheiro\s+)?([\w\-./]+\.csv)\b", re.I)
# «... <coluna> <operador> <N> ...»: a coluna é a palavra imediatamente antes do operador
_PREDICADO = re.compile(
    r"(?:coluna\s+|campo\s+|column\s+|field\s+|de\s+|do\s+|da\s+|com\s+|cujo\s+|cuja\s+|whose\s+|where\s+)?"
    r"([A-Za-z_][\w\-]*)\s+"
    r"(" + "|".join(p for p, _ in _OPS) + r")\s+"
    r"(\d+(?:[.,]\d+)?)", re.I)
_SINAL_DE_FILTRO = re.compile(r"\bfiltr\w*|\bs[óo]\s+as\b|\bapenas\s+as\b|\bonly\s+(?:the\s+)?rows\b"
                              r"|\blinhas?\s+(?:cuj|com|de|onde|que)", re.I)


def _operador(texto: str) -> str | None:
    for padrao, nome in _OPS:
        if re.fullmatch(padrao, texto, re.I):
            return nome
    return None


def filter_obligations(texto: str) -> list[dict]:
    """[{"source","op":"filtro","column","comparador","limiar","destino","text"}]
    quando o pedido declara, de forma inequívoca, um filtro de linhas de um CSV
    nomeado para um CSV de destino nomeado. [] fora desta forma: sem destino, sem
    fonte distinta, sem coluna+operador+número, ou sem sinal de filtragem."""
    texto = texto or ""
    if not _SINAL_DE_FILTRO.search(texto):
        return []
    destinos = _DESTINO.findall(texto)
    if not destinos:
        return []
    destino = destinos[-1]
    fontes = [c for c in _CSV.findall(texto) if c != destino and ".." not in c.split("/")]
    if len(set(fontes)) != 1:
        return []
    source = fontes[0]
    pred = _PREDICADO.search(texto)
    if not pred:
        return []
    col, op_txt, num = pred.group(1), pred.group(2), pred.group(3)
    comp = _operador(op_txt)
    if comp is None:
        return []
    return [{"source": source, "op": "filtro", "column": col, "comparador": comp,
             "limiar": float(num.replace(",", ".")), "destino": destino,
             "text": pred.group(0)}]


def _linhas(conteudo: str) -> list[list[str]]:
    return [r for r in csv.reader(io.StringIO(conteudo or "")) if r]


def _num(s: str) -> float | None:
    try:
        return float(s.replace(",", ".").strip())
    except (ValueError, AttributeError):
        return None


def filter_result(ob: dict, fonte: str, destino: str) -> tuple:
    """(veredicto tri-estado, detalhe). Recompõe o filtro sobre a FONTE e
    compara o conjunto de linhas com o DESTINO. True satisfaz, False refuta,
    None não decide (coluna ausente na fonte, ficheiro ilegível/vazio)."""
    linhas_fonte = _linhas(fonte)
    linhas_dest = _linhas(destino)
    if len(linhas_fonte) < 1:
        return None, "fonte vazia ou ilegível"
    cab = linhas_fonte[0]
    if ob["column"] not in cab:
        return None, f"coluna {ob['column']!r} não existe na fonte (cabeçalho {cab})"
    idx = cab.index(ob["column"])
    cmp = _CMP[ob["comparador"]]
    limiar = ob["limiar"]
    esperado = set()
    for r in linhas_fonte[1:]:
        if idx >= len(r):
            continue
        v = _num(r[idx])
        if v is not None and cmp(v, limiar):
            esperado.add(tuple(r))
    simbolo = f"{ob['column']} {_SIMBOLO[ob['comparador']]} {limiar:g}"
    if not linhas_dest:
        return None, "destino vazio ou ilegível"
    if linhas_dest[0] != cab:
        return False, (f"cabeçalho do destino {linhas_dest[0]} não corresponde ao da fonte {cab}")
    obtido = {tuple(r) for r in linhas_dest[1:]}
    if obtido == esperado:
        return True, f"{len(obtido)} linha(s) com {simbolo}, iguais ao filtro da fonte"
    faltam = esperado - obtido
    sobram = obtido - esperado
    return False, (f"filtro {simbolo}: esperadas {sorted(esperado)}, obtidas {sorted(obtido)}"
                   + (f"; em falta {sorted(faltam)}" if faltam else "")
                   + (f"; a mais {sorted(sobram)}" if sobram else ""))
