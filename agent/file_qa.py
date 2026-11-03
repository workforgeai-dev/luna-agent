"""Pontos 2/3 (2026-10-11): perguntas sobre ficheiros NOMEADOS, com prova positiva.

Mesma forma de obrigação DATA (fonte, operação, coluna) e mesmo pipeline das
obrigações de log e de contagem de directório: âncora sha antes do primeiro
passo (`validation.data_sources_snapshot`), valor recalculado dos bytes da
fonte, comparação determinística com a resposta (`check:dados:`) e cobertura
no gate (`verification._cobre_obrigacoes_de_dados`). Um verificador por tipo
de obrigação, cada um com a sua semântica explícita:

  linhas       F, "-"      segmentos terminados em \\n, mais o último sem \\n se
                           não for vazio; ficheiro vazio = 0. Sem \\n final, o
                           valor do `wc -l` (N-1) não prova nem refuta. CR
                           isolado ou separadores Unicode: indecidível.
  igual        F1, F2      igualdade exacta do conteúdo. «São iguais» com
                           diferença só de espaços/fins de linha: indecidível
                           (igualdade semântica defensável); «são diferentes»
                           com conteúdo idêntico: refutado.
  diferencas   F1, F2      o mesmo, e a prova exige cada linha alterada citada.
  contem       F, termo    o termo literal (NFC) ocorre em F; se outra caixa
                           mudasse a resposta, indecidível.
  ocorrencias  F, termo    ocorrências não sobrepostas; o nº de LINHAS com o
                           termo, se diferente, não prova nem refuta.
  linhas_com   F, termo    o inverso: linhas com o termo; as ocorrências são a
                           alternativa que não prova nem refuta.
  lista        F|D, termo  todas as linhas com o termo (D recursivo, sem seguir
                           symlinks); a prova exige cada uma citada.
  existe       F, "-"      F é um ficheiro regular (sem seguir symlink); outro
                           tipo (pasta, symlink) é indecidível.

Pedido: tudo ou nada, como o log. Tirando a pergunta extraída, só palavras de
moldura; qualquer outra («ignora maiúsculas», «sem contar vazias», um segundo
ficheiro) pode mudar o valor pedido e anula a obrigação. Resposta: só
afirmações simples decidem; reserva, negação ambígua ou números por explicar
dão None. Falso VERIFIED é bloqueante, falso FAILED é pior do que INCOMPLETE:
na dúvida, None.

O comportamento de código («o calc.py soma bem?») NÃO tem verificador aqui: sem
especificação, alguns testes verdes não provam correcção geral. Fica sem
obrigação e o gate mantém-no INCOMPLETE (regra dos ficheiros nomeados sem prova).
"""
from __future__ import annotations

import copy
import difflib
import functools
import heapq
import itertools
import re
import unicodedata
from decimal import Decimal

from .executive import (_DATA_HORA, _FRASE, _NOME_DE_FICHEIRO, _NUMERO_NO_TEXTO,
                        _NUMERO_POR_EXTENSO, named_files)

OPERACOES = ("linhas", "igual", "diferencas", "contem", "ocorrencias", "linhas_com", "lista",
             "existe")
# extracção de texto (docx/xlsx) ou binários: a semântica de linha/igualdade
# deixava de ser a do ficheiro
_SEM_TEXTO_DIRECTO = re.compile(r"\.(?:docx?|xlsx?|pptx?|odt|ods|pdf|zip|png|jpe?g|gif)$", re.I)

_ART = r"(?:(?:o|a|os|as|the)\s+)?(?:(?:ficheiros?|arquivos?|files?)\s+)?"


def _f(g: str) -> str:
    return _ART + r"`?(?P<" + g + r">[\w\-][\w./\-]*\.\w+)`?"


_TERMO = (r"(?:[\"'«“‘`](?P<q>[^\"'«»“”‘’`\n#]{1,80})[\"'»”’`]"
          r"|(?P<t>[^\s\"'«»“”‘’`?!,;:#()]{1,60}))")
_PREF = (r"(?:(?P<pref>a\s+palavra|o\s+texto|o\s+termo|a\s+string|a\s+express[ãa]o|"
         r"the\s+(?:word|string|text|term|phrase))\s+)?")
_EM = r"\s+(?:em|no|na|in|inside|within)\s+"
_DIR = (r"(?:(?:o|a|the)\s+)?(?:(?:pasta|folder|directory|diret[óo]rio|direct[óo]rio)\s+)?"
        r"`?(?P<d>[\w\-](?:[\w./\-]*[\w\-])?)/?`?(?:\s+(?:folder|directory|dir|pasta))?")

_FORMAS = [
    # «quantas linhas de a.txt contêm X» antes de «quantas linhas tem a.txt»
    ("linhas_com", re.compile(
        r"\b(?:quant[ao]s\s+linhas|how\s+many\s+lines)\s+(?:(?:de|do|da|em|in|of)\s+)?" + _f("f")
        + r"\s+(?:cont[êeé]m|t[êe]m|incluem|contain|include|have|mention)\s+" + _PREF + _TERMO, re.I)),
    ("linhas", re.compile(
        r"\b(?:quant[ao]s\s+linhas|how\s+many\s+lines|(?:o\s+)?n[úu]mero\s+de\s+linhas|"
        r"(?:the\s+)?number\s+of\s+lines|cont[ae]r?\s+(?:as\s+)?linhas|count\s+(?:the\s+)?lines)"
        r"(?:\s+(?:tem|t[êe]m|h[áa]|existem|are\s+there|does|is\s+there))?"
        r"\s+(?:(?:em|in|no|na|de|do|da|of|on)\s+)?" + _f("f")
        + r"(?:\s+(?:tem|has|have))?", re.I)),
    ("linhas", re.compile(_f("f") + r"\s+(?:tem|has)\s+(?:quant[ao]s|how\s+many)\s+(?:linhas|lines)",
                          re.I)),
    ("igual", re.compile(
        r"\b(?:compara|comparar|compare|diff)\s+" + _f("f1")
        + r"\s*(?:,\s*|\s+(?:e|com|with|and|to|a|vs\.?)\s+|\s+)" + _f("f2"), re.I)),
    ("igual", re.compile(
        _f("f1") + r"\s+(?:e|and)\s+" + _f("f2") + r"\s+(?:s[ãa]o|are)\s+(?:iguais|id[êe]ntic[oa]s|"
        r"identical|the\s+same|equal|diferentes|different)", re.I)),
    ("igual", re.compile(
        r"\bare\s+" + _f("f1") + r"\s+and\s+" + _f("f2")
        + r"\s+(?:identical|the\s+same|equal|different)", re.I)),
    ("igual", re.compile(
        _f("f1") + r"\s+(?:é|is)\s+(?:igual|id[êe]ntic[oa]|identical|the\s+same|equal|diferente|"
        r"different)\s+(?:a|ao|à|de|do|da|to|as|from)\s+" + _f("f2"), re.I)),
    ("diferencas", re.compile(
        r"(?:\b(?:quais\s+(?:s[ãa]o\s+)?|que\s+|what\s+are\s+|mostra(?:-me)?\s+|lista\s+|"
        r"show\s+(?:me\s+)?|list\s+)?(?:as\s+|the\s+)?)(?:diferen[çc]as|differences)\s+"
        r"(?:entre|between)\s+" + _f("f1") + r"\s+(?:e|and)\s+" + _f("f2"), re.I)),
    ("ocorrencias", re.compile(
        r"\b(?:quantas\s+vezes|how\s+many\s+times)\s+(?:(?:é\s+que\s+)?(?:aparece|ocorre|surge)\s+|"
        r"does\s+|is\s+)?" + _PREF + _TERMO
        + r"(?:\s+(?:aparece|ocorre|appears?|occurs?|found|mentioned))?" + _EM + _f("f"), re.I)),
    ("ocorrencias", re.compile(
        r"\b(?:quantas\s+ocorr[êe]ncias|how\s+many\s+occurrences|(?:o\s+)?n[úu]mero\s+de\s+"
        r"ocorr[êe]ncias|(?:the\s+)?number\s+of\s+occurrences)\s+(?:de|do|da|of)\s+" + _PREF + _TERMO
        + r"(?:\s+(?:h[áa]|existem|are\s+there|there\s+are))?" + _EM + _f("f"), re.I)),
    ("contem", re.compile(
        _f("f") + r"\s+(?P<v>cont[ée]m|inclui|contains|includes|tem|has)\s+" + _PREF + _TERMO, re.I)),
    ("contem", re.compile(
        r"\bdoes\s+" + _f("f") + r"\s+(?P<v>contain|include|have)\s+" + _PREF + _TERMO, re.I)),
    ("contem", re.compile(
        r"(?:^|\bse\s+|\bif\s+|\bwhether\s+)" + _PREF + _TERMO
        + r"\s+(?:aparece|existe|ocorre|appears|occurs|exists)" + _EM + _f("f"), re.I)),
    ("existe", re.compile(r"\bexiste\s+" + _f("f"), re.I)),
    ("existe", re.compile(_f("f") + r"\s+existe\b", re.I)),
    ("existe", re.compile(r"\bdoes\s+" + _f("f") + r"\s+exist\b", re.I)),
    ("existe", re.compile(r"\bis\s+there\s+(?:a\s+)?(?:file\s+)?(?:(?:called|named)\s+)?" + _f("f"),
                          re.I)),
    ("lista", re.compile(
        r"\b(?:find|list|show|search\s+for|grep|procura|encontra|lista|mostra)(?:-me)?\s+"
        r"(?:all\s+(?:the\s+)?|every\s+|tod[oa]s\s+(?:[oa]s\s+)?|[oa]s\s+|the\s+)?"
        r"(?:(?:linhas|lines|ocorr[êe]ncias|occurrences|coment[áa]rios|comments|marcadores)\s+"
        r"(?:(?:com|with|of|de)\s+)?)?" + _TERMO
        + r"(?:\s+(?:comments?|coment[áa]rios?|markers?|lines?|linhas?|occurrences?))?" + _EM + _DIR,
        re.I)),
]
# termo sem aspas depois de «tem/has»: só com «a palavra X» («a.txt tem erros?»
# é uma pergunta sobre o conteúdo, não sobre a string «erros»)
_VERBO_POSSE = re.compile(r"tem|has|have", re.I)
# categorias semânticas, não strings: «contém erros», «contains secrets»
_TERMO_CATEGORIA = re.compile(
    r"(?:[^\W\d_]+s|erro|bug|problema|falha|vulnerabilidade|segredo|password|senha|credencial|"
    r"chave|dado|informa[çc][ãa]o|error|problem|issue|secret|key|data|v[íi]rus|malware|nada|"
    r"algo|tudo|isso|isto|something|anything|nothing|it|this|that|c[óo]digo|code|e-?mail|url|"
    r"link|n[úu]mero|number|nome|name|texto|text|palavra|word|linha|line|caracte?re?|char|"
    r"acento|espa[çc]o|space|tab|tabula[çc][ãa]o|coment[áa]rio|comment|fun[çc][ãa]o|function|"
    r"classe|class|vari[áa]vel|variable|import|bom|crlf|utf|ascii|unicode|json|xml|html|"
    r"endere[çc]o|address|ip|telefone|phone|data|date|hora|time|lista|list|tabela|table|t[íi]tulo|"
    r"title|cabe[çc]alho|header|imagem|image|assinatura|signature)", re.I)
_MOLDURA = frozenset("""
    analisa analise analisar verifica verificar verifique check confirma confirmar confirm
    vê ve diz diz-me diga diga-me dizer dizer-me tell indica indica-me mostra mostra-me show
    me qual quais what which é is são are o a os as the de do da dos das em no na in of on se
    if whether por favor please e and ficheiro ficheiros arquivo arquivos file files podes
    consegues can could you sabes conta contar count""".split())


def _sem_marcas(s: str) -> str:
    return unicodedata.normalize("NFC", s)


def file_qa_obligations(texto: str) -> list[dict]:
    """A obrigação de QA sobre ficheiro(s) nomeado(s) do pedido: [] ou [uma].
    A primeira forma que deixa só moldura ganha; sem nenhuma, []."""
    return copy.deepcopy(_file_qa_obligations(texto or ""))


# Função pura do texto, pedida ~14 vezes por task (gate, validação, rotas). As
# formas que começam pelo nome (`_f`) não têm âncora: numa sequência longa de
# `[\w./\-]` cada carácter é um início, O(n²) por chamada (2026-10-13: 3 KB de
# «X.X.…» = 2 s em 14 chamadas). A cache não muda o resultado (cópia funda
# para o chamador); o tecto do comprimento do pedido limita o resto.
@functools.lru_cache(maxsize=32)
def _file_qa_obligations(texto: str) -> list[dict]:
    nomeados = set(named_files(texto))
    for op, rx in _FORMAS:
        for m in _ocorrencias_da_forma(rx, texto):
            ob = _obrigacao(op, m, nomeados)
            if ob is None:
                continue
            resto = texto[:m.start()] + " " + texto[m.end():]
            if op == "igual":
                lp = _PEDE_LINHAS.match(resto, m.start() + 1)
                if lp:
                    ob["op"] = "diferencas"
                    resto = resto[:lp.start()] + " " + resto[lp.end():]
            if (re.search(r"[^\w\s:?.,!;\-]", resto)
                    or any(p.lower() not in _MOLDURA for p in re.findall(r"\w+(?:-\w+)*", resto))):
                continue
            ob["text"] = m.group(0)
            return [ob]
    return []


# As formas que começam pelo nome (`_f` à cabeça) não têm âncora: cada carácter
# de uma sequência longa de `[\w./\-]` era um início e o nome guloso percorria
# o resto dela, O(n²) por forma. Um match só pode começar (1) onde começa um
# artigo/«ficheiro» seguido de espaço (`_ART`, mesmo colado ao fim de uma
# palavra, como em «cri|a a.txt»), (2) numa crase, (3) no 1.º `[\w\-]` de cada
# sequência (contada a partir do recomeço) ou (4) no próprio recomeço: num
# `[\w\-]` mais à frente na mesma sequência, sem artigo nem crase, o nome que
# começa no 1.º chega ao mesmo fim, e o motor tê-lo-ia encontrado antes. Só
# nessas posições se tenta `rx.match`: o mesmo `Match` que `rx.finditer`.
_INICIO_DE_ARTIGO = re.compile(r"(?=(?:o|a|os|as|the|ficheiros?|arquivos?|files?)\s|`)", re.I)
_SEQUENCIA_DE_NOME = re.compile(r"[\w./\-]++")
_PRIMEIRO_DO_NOME = re.compile(r"[\w\-]")


def _inicios(texto: str, pos: int):
    yield pos
    for s in _SEQUENCIA_DE_NOME.finditer(texto, pos):
        if i := _PRIMEIRO_DO_NOME.search(texto, s.start(), s.end()):
            yield i.start()


def _ocorrencias_da_forma(rx: re.Pattern, texto: str):
    if not rx.pattern.startswith(_ART):
        yield from rx.finditer(texto)
        return
    pos = 0
    while True:
        inicios = heapq.merge(_inicios(texto, pos), (a.start() for a in _INICIO_DE_ARTIGO.finditer(texto, pos)))
        m = next((m for c, _ in itertools.groupby(inicios) if (m := rx.match(texto, c))), None)
        if m is None:
            return
        yield m
        pos = m.end()                      # nenhuma forma casa vazio


_PEDE_LINHAS = re.compile(
    r"\s*(?:e|and)\s+(?:diz(?:-me)?|mostra(?:-me)?|indica(?:-me)?|lista|tell\s+me|show(?:\s+me)?|"
    r"list)\s+(?:que|quais|as|which|the|what)\s+(?:s[ãa]o\s+)?(?:as\s+)?(?:linhas|lines|"
    r"diferen[çc]as|differences)(?:\s+(?:s[ãa]o|are|est[ãa]o|that\s+are)\s+(?:diferentes|different))?",
    re.I)


def _ficheiro_ok(nome: str, nomeados: set) -> bool:
    return nome in nomeados and not _SEM_TEXTO_DIRECTO.search(nome)


def _obrigacao(op: str, m, nomeados: set):
    g = m.groupdict()
    if op in ("igual", "diferencas"):
        a, b = g["f1"], g["f2"]
        if a == b or not (_ficheiro_ok(a, nomeados) and _ficheiro_ok(b, nomeados)):
            return None
        return {"source": a, "op": op, "column": b}
    if op in ("linhas", "existe"):
        return {"source": g["f"], "op": op, "column": "-"} if _ficheiro_ok(g["f"], nomeados) else None
    termo = g.get("q") or (g.get("t") or "").rstrip(".")
    if not termo.strip() or termo != termo.strip():
        return None
    if op == "lista":
        # sem aspas, só marcadores em maiúsculas (TODO, FIXME): «find all files
        # in src» não é uma pesquisa da string «files»
        if not g.get("q") and not re.fullmatch(r"[A-Z][A-Z0-9_]{1,30}", termo):
            return None
        alvo = g["d"]
        if not alvo or alvo.startswith("/") or ".." in alvo.split("/") or alvo.startswith("~"):
            return None
        if "." in alvo.rsplit("/", 1)[-1] and not _ficheiro_ok(alvo, nomeados):
            return None
        return {"source": alvo, "op": op, "column": termo}
    if not _ficheiro_ok(g["f"], nomeados):
        return None
    if not g.get("q"):
        if not g.get("pref") and g.get("v") and _VERBO_POSSE.fullmatch(g["v"]):
            return None
        # sem aspas, só uma palavra concreta em minúsculas: «CRLF», «BOM»,
        # «UTF-8», «Python», «código», «o» são propriedades, linguagens ou
        # categorias, não strings
        if (_TERMO_CATEGORIA.fullmatch(termo) or not re.fullmatch(r"[^\W\d_]{3,}", termo)
                or not termo.islower()):
            return None
    return {"source": g["f"], "op": op, "column": termo}


# ---------------------------------------------------------------------------
# Valor esperado (sobre a fonte) e veredicto da resposta
# ---------------------------------------------------------------------------
def _linhas(texto: str):
    n = texto.count("\n") + (1 if texto and not texto.endswith("\n") else 0)
    if len(texto.splitlines()) != n:
        return None, None, "linhas indecidíveis: CR isolado ou separador de linha Unicode"
    alt = n - 1 if texto and not texto.endswith("\n") else None
    det = f"linhas = {n}" + (f" (sem \\n final; wc -l dá {alt})" if alt is not None else "")
    return Decimal(n), alt, det


def _palavra(termo: str) -> str:
    """Regex do termo como palavra inteira (limites só onde o termo é \\w)."""
    return ((r"(?<!\w)" if re.match(r"\w", termo) else "") + re.escape(termo)
            + (r"(?!\w)" if re.search(r"\w$", termo) else ""))


def _ocorrencias(texto: str, termo: str):
    """`(ocorrências, linhas com o termo, ambíguo)`. Ambíguo: outra caixa ou
    o termo dentro de outra palavra («cat» em «concatenate») mudariam a
    contagem; «contém a palavra cat» e «contém cat» deixam de coincidir."""
    t, s = _sem_marcas(texto), _sem_marcas(termo)
    occ = t.count(s)
    lin = sum(1 for linha in t.split("\n") if s in linha)
    ambiguo = (t.lower().count(s.lower()) != occ
               or len(re.findall(_palavra(s), t)) != occ)
    return occ, lin, ambiguo


_UNIDADE_ALHEIA = (r"(?:palavras?|caracteres?|bytes?|words?|chars?|characters?|colunas?|"
                   r"columns?|kb|kib|mb|%)")
_REFERENCIA_DE_LINHA = re.compile(r"(?:\blinhas?|\blines?|\bl\.)\s*$", re.I)
# «a.txt:3», «src/x.py:12:4»: citação de linha, não valor («Total: 7» é valor)
_CITACAO_DE_LINHA = re.compile(r"[\w\-./]*\.[^\W\d_]\w*:\d+(?::\d+)?")
_DUVIDA = re.compile(
    r"\b(?:n[ãa]o|nunca|not|never|isn'?t|mas|por[ée]m|contudo|todavia|embora|ou|"
    r"talvez|provavelmente|aproximadamente|cerca|quase|mais\s+de|menos\s+de|diria|acho|parece|"
    r"se|caso|excepto|exceto|sem\s+contar|excluindo|incluindo|al[ée]m|but|however|or|maybe|perhaps|"
    r"probably|about|around|approximately|almost|over|under|more\s+than|less\s+than|if|unless|"
    r"except|excluding|including|without|besides)\b", re.I)
# «2 linhas de dados», «3 linhas não vazias»: uma contagem de OUTRA coisa
_QUALIFICADOR = re.compile(
    r"\s+(?:de\s+(?:dados|conte[úu]do|c[óo]digo|texto)|n[ãa]o\s+vazias|vazias|[úu]teis|em\s+branco|"
    r"com\b|sem\b|of\s+(?:data|code|text)|non-empty|blank|empty|with\b|without\b)", re.I)
_MILHARES = re.compile(r"(?<![\d.,])\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?!\d)")


def _contagens_da_resposta(resposta: str, unidade: str, retirar=(), fonte: str = "",
                           por_linhas: bool = False) -> tuple[list, list, list]:
    """`(afirmados, soltos, nus)`: números seguidos da unidade (dígitos ou por
    extenso, «nenhuma» = 0), os restantes por explicar, e destes os nus (sem
    palavra a seguir: «2.», «→ 3»). Referências de linha («linha 3»,
    «a.txt:3») e números de outra unidade («40 caracteres») não contam. Um
    número numa frase com dúvida/negação, ou qualificado («2 linhas de
    dados»), vai para os soltos; numa frase que nomeia outro ficheiro além
    da `fonte` («o b.txt tem 2 linhas») também."""
    texto = _MILHARES.sub(lambda m: re.sub(r"\D", "", m.group(0)), _DATA_HORA.sub(" ", resposta or ""))
    afirmados, soltos, nus = [], [], []
    rx_unid = re.compile(r"(?<![\w.,])(?P<n>\d+|[^\W\d_]+)\s+" + unidade + r"\b", re.I)
    for frase in _FRASE.split(texto):
        outro = bool(fonte) and any(x.rstrip(".") not in (fonte, fonte.rsplit("/", 1)[-1])
                                    for x in _FICHEIRO_NA_RESPOSTA.findall(frase))
        # «uma vez na linha 1», «linha 2: 1 ocorrência»: contagem POR LINHA, não total
        por_linha = por_linhas and not re.fullmatch(unidade, "linhas", re.I) and bool(
            _CITACAO_DE_LINHA.search(frase) or re.search(r"\b(?:linhas?|lines?)\s+\d|\bpor\s+linha\b|"
                                                          r"\bper\s+line\b|\b(?:cada|each)\s+(?:linha|line)\b",
                                                          frase, re.I))
        frase = _NOME_DE_FICHEIRO.sub(" ", _CITACAO_DE_LINHA.sub(" ", frase))
        for r in retirar:
            if r:
                frase = re.sub(_palavra(r), " ", frase)
        duvida = outro or por_linha or bool(_DUVIDA.search(frase))
        usados = []
        for m in rx_unid.finditer(frase):
            tok = m.group("n").lower()
            if _REFERENCIA_DE_LINHA.search(frase[:m.start()]):
                continue
            if tok.isdigit():
                v = Decimal(tok)
            elif tok in _NUMERO_POR_EXTENSO and tok not in ("once", "twice"):
                v = Decimal(_NUMERO_POR_EXTENSO[tok])
            else:
                continue
            qualificado = _QUALIFICADOR.match(frase, m.end())
            (soltos if duvida or qualificado else afirmados).append(v)
            usados.append(m.span("n"))
        for m in _NUMERO_NO_TEXTO.finditer(frase):
            if any(a <= m.start() < b for a, b in usados):
                continue
            if _REFERENCIA_DE_LINHA.search(frase[:m.start()]):
                continue
            if re.match(r"\s*" + _UNIDADE_ALHEIA + r"(?!\w)", frase[m.end():], re.I) or m.group(0).endswith("%"):
                continue
            tok = m.group(0)
            if not tok.isdigit():
                soltos.append(None)
                continue
            soltos.append(Decimal(tok))
            if re.match(r"\s*(?:$|[.,;:!?)\]`\"”»])", frase[m.end():]):
                nus.append(Decimal(tok))
    return afirmados, soltos, nus


def _veredicto_de_contagem(esperado: Decimal, alternativas, det: str, resposta: str,
                           unidade: str, retirar=(), fonte: str = "") -> tuple:
    afirmados, soltos, nus = _contagens_da_resposta(resposta, unidade, retirar, fonte, por_linhas=True)
    # um único número nu numa resposta curta («2», «Resultado: 2.»): é a
    # resposta; «contém apenas o valor 42» não é uma contagem
    if (not afirmados and len(soltos) == 1 and soltos == nus and not _DUVIDA.search(resposta or "")
            and len(re.findall(r"[^\W\d_]+", resposta or "")) <= 3):
        afirmados, soltos = soltos, []
    lidos = f"afirmado(s) {[str(v) for v in afirmados]}, por explicar {[str(v) for v in soltos]}"
    if not afirmados:
        return None, f"{det}; resposta sem contagem afirmada ({lidos})"
    classes = ["sim" if v == esperado else "talvez" if v in alternativas else "nao" for v in afirmados]
    if all(c == "nao" for c in classes):
        return False, f"{det}; resposta: {lidos}"
    # um número solto igual ao esperado («o wc -l devolveu 2») não contradiz
    if all(c == "sim" for c in classes) and all(v == esperado for v in soltos):
        return True, f"{det}; resposta: {lidos}"
    return None, f"{det}; resposta indecidível: {lidos}"


# igualdade: as formas negadas primeiro (tapadas antes das simples)
_EQ_NEGADO = re.compile(
    r"\bn[ãa]o\s+(?:s[ãa]o|est[ãa]o)\s+(?:exa(?:c)?tamente\s+|totalmente\s+|completamente\s+)?"
    r"(?:iguais|id[êe]ntic[oa]s)\b|\b(?:are|is)\s*n[o']?t\s+(?:exactly\s+)?(?:identical|the\s+same|"
    r"equal)\b|\baren'?t\s+(?:identical|the\s+same|equal)\b|\bn[ãa]o\s+(?:é|e)\s+(?:igual|"
    r"id[êe]ntic[oa])\b", re.I)
_DIF_NEGADO = re.compile(
    r"\bn[ãa]o\s+(?:se\s+)?(?:h[áa]|existem?|foram\s+encontrad[ao]s|encontr\w+|apresentam?|"
    r"t[êe]m)\s+(?:quaisquer\s+|qualquer\s+|nenhumas?\s+)?diferen[çc]as?\b|\bsem\s+(?:quaisquer\s+|"
    r"qualquer\s+|nenhumas?\s+)?diferen[çc]as?\b|\bnenhuma\s+diferen[çc]a\b|\b(?:0|zero)\s+"
    r"diferen[çc]as\b|\bno\s+differences?\b|\b(?:0|zero)\s+differences\b|\bn[ãa]o\s+(?:s[ãa]o\s+"
    r"diferentes|diferem)\b|\b(?:are|do)\s*n[o']?t\s+(?:different|differ)\b|\bdon'?t\s+differ\b|"
    r"\b(?:did\s*n[o']?t|could\s*n[o']?t)\s+find\s+(?:any\s+)?differences?\b|\bfound\s+no\s+"
    r"differences?\b", re.I)
_EQ = re.compile(
    r"\b(?:s[ãa]o|est[ãa]o)\s+(?:exa(?:c)?tamente\s+|totalmente\s+|completamente\s+)?(?:iguais|"
    r"id[êe]ntic[oa]s)\b|\b(?:are|is)\s+(?:exactly\s+|completely\s+)?(?:identical|the\s+same|"
    r"equal)\b|\bconte[úu]do\s+(?:é\s+)?(?:igual|id[êe]ntico)\b|\b(?:é|e)\s+(?:igual|"
    r"id[êe]ntic[oa])\b", re.I)
_NEQ = re.compile(
    r"\bs[ãa]o\s+diferentes\b|\bdifer(?:em|e)\b|\bdiffers?\b|\bare\s+different\b|\b(?:é|is)\s+"
    r"diferente\b|\bis\s+different\b|\bh[áa]\s+(?:\d+\s+|uma\s+|duas\s+|tr[êe]s\s+|algumas\s+|"
    r"v[áa]rias\s+)?diferen[çc]as?\b|\bdiferen[çc]as?\s*(?:encontradas?\s*)?:|\bdifferences?\s*"
    r"(?:found\s*)?:|\b(?:found|there\s+(?:are|is))\s+(?:\d+\s+|some\s+|a\s+|one\s+)?"
    r"differences?\b|\bencontr\w+\s+(?:\d+\s+|uma\s+|algumas\s+)?diferen[çc]as?\b", re.I)
# reserva que qualifica uma afirmação de IGUALDADE («iguais excepto…»)
_RESERVA_DE_IGUALDADE = re.compile(
    r"\b(?:mas|por[ée]m|contudo|todavia|embora|excepto|exceto|salvo|apenas|s[óo]|quase|"
    r"praticamente|basicamente|ignorando|talvez|provavelmente|parece|acho|but|however|except|"
    r"apart|only|almost|practically|basically|mostly|ignoring|maybe|probably|seems|think)\b", re.I)


# o sujeito de «são idênticas» são linhas («as linhas 1 e 3 são idênticas»,
# «o resto é igual»): igualdade parcial, não dos ficheiros
_SUJEITO_PARCIAL = re.compile(r"\b(?:linhas?|lines?|resto|rest|restantes?|remaining|outras|other)\b",
                              re.I)
_NEQ_EXTRA = re.compile(
    r"\b(?:[úu]nica|principal)\s+diferen[çc]a\b|\bapresentam?\s+(?:uma\s+|duas\s+|algumas\s+)?"
    r"diferen[çc]as?\b|\blinhas?\s+diferentes?\b|\bdifferent\s+lines?\b|\bthe\s+(?:only\s+)?"
    r"difference\s+is\b|\ba\s+diferen[çc]a\s+est[áa]\b", re.I)


# «não há diferenças significativas»: há diferenças, julgadas irrelevantes
_DIFERENCA_QUALIFICADA = re.compile(
    r"\s+(?:relevantes?|significativas?|importantes?|materia(?:l|is)|substanciais|substancial|"
    r"reais|real|relevant|significant|important|material|substantial|real|major|meaningful)\b", re.I)


# o sujeito de uma igualdade/diferença: só os ficheiros (vocabulário fechado).
# «São idênticos em tamanho», «O cabeçalho é igual», «Os nomes são
# diferentes» falam de outra coisa; uma palavra desconhecida antes da
# afirmação torna-a indecidível. Numa diferença, a linha também serve («a
# linha 2 difere»: os ficheiros diferem).
_SUJEITO_OK = frozenset("""
    o a os as the ficheiros ficheiro files file arquivos arquivo ambos both dois duas two they eles
    elas conteúdo conteúdos content contents e and de do da dos das of its their these estes estas
    esses essas those sim não yes no verificado verificada verified resposta resultado result
    comparação comparison revela revelam mostra mostram shows indica indicam confirma confirmam
    confirms que that diff comando command saída output efetivamente efectivamente realmente
    facto fact indeed são estão é is are conclusão conclusion portanto logo so therefore direta
    directa direct entre between um uma encontrei encontrámos encontramos encontrou found there
    existem existe há ha foram eu i we""".split())
_SUJEITO_LINHA = frozenset("""linha linhas line lines primeira segunda terceira quarta quinta
    última first second third fourth fifth last final em in no na única only principal main
    diferença diferenças difference differences diferentes different diferem differ""".split())
_SO_IGUALDADE = re.compile(r"\W*(?:(?P<eq>iguais|id[êe]ntic[oa]s|identical|the\s+same)|"
                           r"(?P<neq>diferentes|different))\W*", re.I)


def _sujeito_ok(prefixo: str, diferenca: bool) -> bool:
    for w in re.findall(r"\w+", prefixo.lower()):
        if not (w in _SUJEITO_OK or (diferenca and (w.isdigit() or w in _SUJEITO_LINHA))):
            return False
    return True


def _sim_nao_em_igualdade(sim: bool, op: str, polaridade) -> str:
    """«Sim»/«Não» responde à pergunta feita: «são iguais?» (eq), «é
    diferente?» (neq); a «compara» ou «que linhas diferem?» não responde."""
    if op != "igual" or polaridade is None:
        return "talvez"
    return polaridade if sim else ("neq" if polaridade == "eq" else "eq")


def _polaridade(pedido: str):
    pedido = _FICHEIRO_NA_RESPOSTA.sub(" ", pedido or "")      # «diferente.txt» não é a pergunta
    if re.search(r"\bdiferen|\bdifer|\bdiffer", pedido or "", re.I):
        return "neq"
    if re.search(r"\bigua|\bid[êe]ntic|\bidentical|\bsame\b|\bequal", pedido or "", re.I):
        return "eq"
    return None


def _classe_de_igualdade(resposta: str, op: str = "igual", nomes=(), polaridade=None) -> str:
    """eq / neq / nenhuma / talvez, frase a frase. Uma pergunta na resposta
    não afirma nada; «Não.»/«Sim.» respondem a «são iguais?» (não a «que
    linhas diferem?»); uma frase que nomeia outro ficheiro fala de outra coisa."""
    r = _limpa(resposta)
    if "?" in r:
        return "talvez"
    classes = set()
    inicial, r = _inicial(r)
    if inicial is not None:
        classes.add(_sim_nao_em_igualdade(inicial, op, polaridade))
    proprios = {x for n in nomes for x in (n, n.rsplit("/", 1)[-1])}
    for frase in _FRASE.split(r):
        so = _SO_SIM_OU_NAO.fullmatch(frase)
        if so:
            classes.add(_sim_nao_em_igualdade(so.group("p").lower() in ("sim", "yes"), op, polaridade))
            continue
        so = _SO_IGUALDADE.fullmatch(frase)
        if so:
            classes.add("eq" if so.group("eq") else "neq")
            continue
        outros = [x for x in _FICHEIRO_NA_RESPOSTA.findall(frase) if x.rstrip(".") not in proprios]
        # «no a.txt» some com o nome (a contracção não fica como negação)
        frase = re.sub(r"(?:" + _NO_CONTRACCAO + r"\s+)?" + _FICHEIRO_NA_RESPOSTA.pattern,
                       lambda m: " " * len(m.group(0)), frase)
        texto = frase
        for rx, c in ((_EQ_NEGADO, "neq"), (_DIF_NEGADO, "eq")):
            for m in rx.finditer(texto):
                # «não há diferenças de espaçamento», «as linhas 1 e 3 não
                # diferem»: ausência parcial, não igualdade dos ficheiros
                if c == "eq" and (re.match(r"\s+(?:de|of|in|em|na|no|nas|nos)\b", texto[m.end():])
                                  or _SUJEITO_PARCIAL.search(texto[:m.start()])):
                    continue
                if c == "eq" and _DIFERENCA_QUALIFICADA.match(texto[m.end():]):
                    classes.add("talvez")
                    continue
                classes.add(c if _sujeito_ok(texto[:m.start()], c == "neq") else "talvez")
            texto = rx.sub(lambda m: " " * len(m.group(0)), texto)
        afirma = False
        for m in _EQ.finditer(texto):
            if _SUJEITO_PARCIAL.search(texto[:m.start()]):
                continue
            classes.add("eq")
            afirma = True
            if (_RESERVA_DE_IGUALDADE.search(frase) or not _sujeito_ok(texto[:m.start()], False)
                    or re.match(r"\s+(?:em|in|no|na|nos|nas|quanto|a\s+n[íi]vel|ao\s+n[íi]vel|"
                                r"(?:a|ao|à|aos|às|to)\s+\w)", texto[m.end():])):
                classes.add("talvez")
        diferenca = False
        for rx in (_NEQ, _NEQ_EXTRA):
            for m in rx.finditer(texto):
                classes.add("neq" if _sujeito_ok(texto[:m.start()], True) else "talvez")
                afirma = diferenca = True
        # «idênticos, com uma diferença de caixa»: igualdade com diferença
        if "eq" in classes and not diferenca and re.search(r"\bdiferen\w*|\bdiffer\w*", texto, re.I):
            classes.add("talvez")
        if afirma and outros:
            classes.add("talvez")
        # «O diff não encontrou diferenças» sem forma reconhecida, «Diferenças:
        # nenhuma»: a negação que sobra torna a frase indecidível
        if afirma and _NEGACAO_RESIDUAL.search(texto):
            classes.add("talvez")
    if not classes:
        return "nenhuma"
    return classes.pop() if len(classes) == 1 else "talvez"


def _normalizado(s: str) -> list[str]:
    linhas = [ln.rstrip() for ln in s.replace("\r\n", "\n").split("\n")]
    while linhas and not linhas[-1]:
        linhas.pop()
    return linhas


def _citada(linha: str, resposta: str) -> bool:
    s = linha.strip()
    # «v=1.2» não cita «v=1.2.3», «host=db» não cita «host=db-old»
    return bool(s) and re.search(r"(?<!\w)(?<!\w[.-])" + re.escape(s) + r"(?!\w)(?![.-]\w)",
                                 resposta or "") is not None


_DIRECCAO = re.compile(r"\b(?:removid\w*|apagad\w*|eliminad\w*|acrescentad\w*|adicionad\w*|"
                       r"inserid\w*|added|removed|deleted|inserted|missing|em\s+falta|linhas?\s+(?:extra|adiciona\w+|a\s+mais)|"
                       r"(?:extra|additional)\s+lines?|acrescent\w*|adiciona|adds?|tem\s+(?:ainda|tamb[ée]m|a\s+mais)|"
                       r"also\s+(?:has|contains)|has\s+an?\s+(?:extra|additional))\b", re.I)
# o que a resposta cita entre aspas, ou dos lados de uma seta/«vs», tem de
# existir num dos ficheiros: «"x" passou a "z"» com z inventado não prova
_CITACAO = re.compile(r"[«\"“`]([^»\"”`\n]{1,200})[»\"”`]")
_NAO_SABE = re.compile(r"\bn[ãa]o\s+(?:foi|[ée]|era)\s+poss[íi]vel\b|\bimposs[íi]vel\b|\b(?:can\s*n[o']?t|"
                       r"could\s*n[o']?t|unable\s+to)\b", re.I)
_DESCREVE_ALTERACAO = re.compile(
    r"\b(?:linhas?|lines?)\b|->|→|=>|\bvs\b|\bversus\b|\bpassou\s+a\b|\bmud(?:ou|a)\b|\balterad\w*|\bsubstitu\w*|"
    r"\bchanged\b|\bbecame\b|\breplaced\b|\bem\s+vez\s+de\b|\binstead\s+of\b", re.I)
# «X -> Y», «X vs Y», «X mudou para Y»: X do 1.º ficheiro, Y do 2.º
_PAR = re.compile(r"(\S+)\s*(?:->|→|=>)\s*(\S+)|(\S+)\s+(?:vs\.?|versus|mudou\s+para|passou\s+(?:a|para)|"
                  r"changed\s+to|became|foi\s+substitu[íi]d[oa]\s+por|was\s+replaced\s+by)\s+(\S+)", re.I)
# vocabulário que descreve uma diferença (não conteúdo): numa frase que cita
# uma linha alterada, qualquer outra palavra tem de vir dos ficheiros
_FRAME_DIFERENCA = frozenset("""
    minúsculas maiúsculas minúscula maiúscula contém contem tem valor diferente diferentes difere
    diferem differ differs esta está enquanto capitalização versus vs consiste nas nos reside onde
    apresenta apresentam divergência indicando exclusivamente corresponde ao à devido idênticas
    idênticos iguais igual especificamente foi passou mudou para changed to became replaced by por
    whereas while has contains value uppercase lowercase case caixa letras letters capitalization
    apenas only mas but texto text escrito escrita aparece appears em in no na with com
    diferença difference inferido desconhecido insuficiente
    nesta nessa neste nesse outra outras outro outros restante restantes resto rest remaining
    other others this""".split()) | _SUJEITO_OK | _SUJEITO_LINHA
# «diferem apenas nesta linha», «as outras linhas são idênticas» (Fase 5B, live):
# demonstrativo e quantificador de moldura, sem conteúdo próprio; a igualdade
# das restantes já é consequência de citar todas as linhas alteradas
# «O conteúdo do b.txt consiste nas linhas "um", "DOIS" e "tres"»: afirmação
# sobre o conteúdo de UM ficheiro, verificada contra esse ficheiro
_DESCREVE_CONTEUDO = re.compile(r"\b(?:consiste\w*|conte[úu]do|cont[ée]m|content|contains|consists)\b", re.I)


def _igualdade_result(op: str, a: str, b: str, nome_a: str, nome_b: str, resposta: str,
                      polaridade=None) -> tuple:
    resposta = _ordinais_de_linha(resposta)
    exacto = a == b
    semantico = _normalizado(a) == _normalizado(b)
    det = (f"{nome_a} e {nome_b}: " + ("idênticos" if exacto else
           "diferem só em espaços/fins de linha" if semantico else "diferem"))
    classe = _classe_de_igualdade(resposta, op, (nome_a, nome_b), polaridade)
    if classe == "talvez" or (classe == "nenhuma" and op == "igual"):
        return None, f"{det}; resposta sem afirmação simples de igualdade/diferença"
    if classe == "nenhuma" and exacto:
        return None, f"{det}; resposta sem afirmação de igualdade"
    if exacto:
        return (True, f"{det}; resposta: iguais") if classe == "eq" else \
            (False, f"{det}; resposta afirma diferença")
    if classe == "eq":
        return (None, f"{det}; resposta «iguais» defensável só semanticamente") if semantico else \
            (False, f"{det}; resposta afirma igualdade")
    # «diferentes» (igual) ou «que linhas diferem» (diferencas): o que a
    # resposta diz da diferença tem de bater com ela (linhas, lados, valores)
    la, lb = a.replace("\r\n", "\n").split("\n"), b.replace("\r\n", "\n").split("\n")
    alteradas, alteradas_a, alteradas_b, num_alteradas, num_a, num_b = [], [], [], set(), set(), set()
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, la, lb, autojunk=False).get_opcodes():
        if tag != "equal":
            alteradas += la[i1:i2] + lb[j1:j2]
            alteradas_a += la[i1:i2]
            alteradas_b += lb[j1:j2]
            num_a |= set(range(i1 + 1, i2 + 1))
            num_b |= set(range(j1 + 1, j2 + 1))
            num_alteradas |= set(range(i1 + 1, i2 + 1)) | set(range(j1 + 1, j2 + 1))
    alteradas = [ln for ln in alteradas if ln.strip()]
    if not alteradas and op == "diferencas":
        return None, f"{det}; só linhas em branco alteradas: citação indecidível"
    em_falta = [ln.strip() for ln in alteradas if not _citada(ln, resposta)] if op == "diferencas" else []
    if em_falta:
        return None, f"{det}; resposta não cita linha(s) alterada(s): {em_falta[:5]}"
    r = _limpa(resposta)
    # só nas frases que descrevem uma alteração (linha, seta, «passou a»):
    # «qual é o "correto"» é comentário; o citado tem de existir
    frases = [f for f in _FRASE.split(r) if _DESCREVE_ALTERACAO.search(f) and not _NAO_SABE.search(f)]
    inventadas = [c for f in frases for x in _CITACAO.findall(f)
                  if (c := x.strip(" «»\"“”`'.,;:()[]")) and not _citada(c, a) and not _citada(c, b)
                  and not _NOME_DE_FICHEIRO.fullmatch(c)]
    if inventadas:
        return None, f"{det}; resposta cita texto que não está em nenhum dos ficheiros: {inventadas[:5]}"
    # pares: o lado esquerdo das linhas alteradas do 1.º, o direito do 2.º
    texto_a = "\n".join(ln for ln in alteradas_a if ln.strip())
    texto_b = "\n".join(ln for ln in alteradas_b if ln.strip())
    for f in frases:
        for m in _PAR.finditer(f):
            x, y = [g.strip(" «»\"“”`'.,;:()[]") for g in (m.group(1, 2) if m.group(1) else m.group(3, 4))]
            if (_NOME_DE_FICHEIRO.fullmatch(x) or _NOME_DE_FICHEIRO.fullmatch(y)
                    or (x.lower() in _FRAME_DIFERENCA and y.lower() in _FRAME_DIFERENCA)):
                continue
            if not (x and y and _citada(x, texto_a) and _citada(y, texto_b)):
                return None, f"{det}; resposta afirma {x!r} → {y!r}, que não é uma alteração de {nome_a} para {nome_b}"
    # cada linha alterada citada junto de UM nome de ficheiro (na mesma
    # cláusula) tem de ser desse ficheiro: «a.txt tem idade=31» com idade=31 só
    # no b.txt troca os lados; num bloco diff, «-»/«<» é do 1.º e «+»/«>» do 2.º
    so_a = [ln for ln in alteradas_a if ln.strip() and ln not in alteradas_b]
    so_b = [ln for ln in alteradas_b if ln.strip() and ln not in alteradas_a]
    base_a, base_b = nome_a.rsplit("/", 1)[-1], nome_b.rsplit("/", 1)[-1]
    # se a resposta nomeia os ficheiros, uma linha de um só lado citada fora
    # de uma cláusula com UM nome (cabeçalho, tabela, linha à parte) não tem
    # lado provado: «### a.txt\nxyz» não se distingue de uma tabela trocada
    nomeia = any(re.search(_palavra(n), r) for n in (nome_a, base_a, nome_b, base_b))
    so_um_lado = so_a + so_b

    def _sem_lado(c: str) -> bool:
        c = _OS_DOIS_FICHEIROS.sub(" ", c)   # «entre os dois ficheiros» não cita a linha «dois»
        if not (nomeia and any(_citada(ln, c) for ln in so_um_lado)):
            return False
        # «abc → xyz» sem nomes: a ordem do par já foi verificada acima
        pares = list(_PAR.finditer(c))
        return not pares or not all(
            _citada(x, texto_a) and _citada(y, texto_b)
            for m in pares for x, y in [[g.strip(" «»\"“”`'.,;:()[]")
                                         for g in (m.group(1, 2) if m.group(1) else m.group(3, 4))]])

    def _pos_fixado(c: str):
        """«"dois" em a.txt difere de "DOIS" em b.txt»: cada nome fecha o
        troço que cita a linha antes dele; um troço sem citação antes do nome
        («Em a.txt a linha é xyz em b.txt») não é pós-fixo."""
        ms = sorted({(m.start(), m.end(), x) for x, n in (("a", nome_a), ("a", base_a), ("b", nome_b),
                                                           ("b", base_b)) for m in re.finditer(_palavra(n), c)})
        ms = [m for m in ms if not any(o != m and o[0] <= m[0] and m[1] <= o[1] for o in ms)]
        if len({x for _, _, x in ms}) < 2:
            return None
        pecas, ini = [], 0
        for i0, i1, x in ms:
            if not any(_citada(ln, c[ini:i0]) for ln in so_um_lado):
                return None
            pecas.append((x, c[ini:i0]))
            ini = i1
        return None if any(_citada(ln, c[ini:]) for ln in so_um_lado) else pecas

    def _lados(c: str) -> set:
        return {x for x, n in (("a", nome_a), ("a", base_a), ("b", nome_b), ("b", base_b))
                if re.search(_palavra(n), c)}
    # cabeçalhos de diff: «--- b.txt / +++ a.txt» ou «diff b.txt a.txt»
    # invertem os lados dos marcadores
    for ln in r.split("\n"):
        l = ln.strip(" \t`*")
        esperado = {"a"} if l.startswith("---") else {"b"} if l.startswith("+++") else None
        if esperado and _lados(l) and _lados(l) != esperado:
            return None, f"{det}; cabeçalho de diff com os ficheiros trocados"
        for d in re.finditer(r"\bdiff\b", l):
            pos = {x: m.start() for x, n in (("b", base_b), ("b", nome_b), ("a", base_a), ("a", nome_a))
                   for m in [re.search(_palavra(n), l[d.end():])] if m}
            if len(pos) == 2 and pos["b"] < pos["a"]:
                return None, f"{det}; diff com os ficheiros trocados"
    # marcadores de diff fora de blocos («-nome=rui», `+x`, «< x»); «- x»
    # e «+ x» com espaço só se ambos aparecerem (senão são uma lista)
    fora_de_blocos = "\n".join(x for i, x in enumerate(re.split(r"```", r)) if not i % 2)
    lista_mais_menos = bool(re.search(r"(?m)^\s*-\s", fora_de_blocos) and re.search(r"(?m)^\s*\+\s", fora_de_blocos))
    clausulas = []
    for ln in so_um_lado:
        for m in re.finditer(r"(?:^|(?<=[\s`(]))([-+<>])(\s?)" + re.escape(ln.strip()) + r"(?!\w)(?![.-]\w)",
                             fora_de_blocos, re.M):
            if not (m.group(2) and m.group(1) in "-+" and not lista_mais_menos):
                clausulas.append(({"-": "a", "<": "a", "+": "b", ">": "b"}[m.group(1)], ln))
    for i, bloco in enumerate(re.split(r"```", r)):
        if i % 2:
            for ln in bloco.split("\n"):
                l = ln.lstrip()
                lado = {"-": "a", "<": "a", "+": "b", ">": "b"}.get(l[:1])
                if lado and not l.startswith(("---", "+++")):
                    clausulas.append((lado, l[1:]))
                elif _sem_lado(ln):
                    return None, f"{det}; resposta cita uma linha alterada sem a atribuir a um só ficheiro"
        else:
            # «No a.txt, a linha 3 é abc»: a vírgula só separa quando o
            # segmento nomeia os dois ficheiros («a.txt: abc, b.txt: xyz»)
            for seg in re.split(r"[;!?\n|·]|\s/\s|\.(?:\s+|$)|\s+(?:e|and|enquanto|while|whereas|vs\.?|"
                                r"versus|mas|but)\s+", bloco):
                for c in [seg] if len(_lados(seg)) == 1 else seg.split(","):
                    lados = _lados(c)
                    if len(lados) == 1:
                        clausulas.append((lados.pop(), c))
                    elif (pecas := _pos_fixado(c)) is not None:
                        clausulas += pecas
                    elif _sem_lado(c):
                        return None, f"{det}; resposta cita uma linha alterada sem a atribuir a um só ficheiro"
    for lado, c in clausulas:
        if any(_citada(ln, c) for ln in (so_b if lado == "a" else so_a)):
            return None, f"{det}; resposta atribui a {nome_a if lado == 'a' else nome_b} uma linha do outro ficheiro"
        # «nome=ana não está no a.txt»: atribuição negada não prova o lado
        resto = c
        for ln in sorted((x.strip() for x in so_um_lado if _citada(x, c)), key=len, reverse=True):
            resto = resto.replace(ln, " ")
        if resto != c and _NEGACAO_RESIDUAL.search(resto):
            return None, f"{det}; resposta nega a atribuição de uma linha alterada"
    # numa frase que cita uma linha alterada, as outras palavras são do
    # vocabulário de diferenças ou dos ficheiros («Diferem em beta, BETA e
    # zeta»: zeta inventado); e nenhuma é só de linhas inalteradas
    toks_alt = set(re.findall(r"\w+", "\n".join(alteradas)))
    toks_ab = set(re.findall(r"\w+", a + "\n" + b))
    for f in _FRASE.split(r):
        nomeados = {n for n in (nome_a, nome_b) if re.search(_palavra(n), f)
                    or re.search(_palavra(n.rsplit("/", 1)[-1]), f)}
        conteudo = _DESCREVE_CONTEUDO.search(f) and len(nomeados) == 1
        if _NAO_SABE.search(f) or not (conteudo or any(_citada(ln, f) for ln in alteradas)):
            continue
        palavras = re.findall(r"[^\W\d_]\w*", _FICHEIRO_NA_RESPOSTA.sub(" ", f))
        if conteudo:
            toks = set(re.findall(r"\w+", a if nomeados == {nome_a} else b))
            estranhas = [w for w in palavras if w.lower() not in _FRAME_DIFERENCA and w not in toks]
        else:
            estranhas = [w for w in palavras if w.lower() not in _FRAME_DIFERENCA
                         and (w not in toks_ab or (w not in toks_alt and not _EQ.search(f)))]
        if estranhas:
            return None, f"{det}; resposta afirma sobre {estranhas[:5]}, que não são das linhas alteradas"
    # cada número de linha referido tem de ser de uma linha alterada (ou, numa
    # frase de igualdade parcial, de uma inalterada); a direcção («removida»,
    # «acrescentada») não é verificada, logo não prova
    # (uma frase que declara não saber, «não foi possível verificar se há
    # linhas adicionais», não afirma direcção nenhuma)
    if any(_DIRECCAO.search(f) and not _NAO_SABE.search(f) for f in _FRASE.split(resposta or "")):
        return None, f"{det}; resposta afirma a direcção da alteração (não verificada)"
    # «a.txt:5»: o número tem de ser de uma linha alterada desse ficheiro
    for m in re.finditer(r"(?<![\w./-])([\w\-./]+\.\w+):(\d+)", r):
        nums = {nome_a: num_a, nome_b: num_b}.get(m.group(1)) or {
            n.rsplit("/", 1)[-1]: v for n, v in ((nome_a, num_a), (nome_b, num_b))}.get(m.group(1))
        if nums is None or int(m.group(2)) not in nums:
            return None, f"{det}; resposta cita {m.group(0)}, que não é uma linha alterada"
    for frase in _FRASE.split(resposta or ""):
        refs = {int(n) for grupo in _REF_DE_LINHAS.findall(frase)
                for n in re.findall(r"\d+", re.sub(r"\([^()\n]*\)", " ", grupo))}
        sem_neg = _EQ_NEGADO.sub(" ", frase)
        igual = bool(_EQ.search(sem_neg) or _DIF_NEGADO.search(sem_neg))
        erradas = sorted(refs & num_alteradas if igual else refs - num_alteradas)
        if erradas:
            return None, f"{det}; resposta refere linha(s) {erradas[:5]} que não batem com as alteradas"
    if op == "igual":
        return True, f"{det}; resposta: diferentes"
    return True, f"{det}; resposta cita as {len(alteradas)} linha(s) alterada(s)"


_SIM = re.compile(r"\bcont[ée]m\b|\bcontains\b|\baparece\b|\bappears\b|"
                  r"\bfoi\s+encontrad\w+|\bencontr(?:ei|ado|ada)\b|\bfound\b|\best[áa]\s+presente\b|"
                  r"\bis\s+present\b|\binclui\b|\bincludes\b|\bexiste\b|\bexists\b|\bocorre\b|"
                  r"\boccurs\b", re.I)
# a forma longa antes do «não» inicial: tapada inteira, «Não contém» não deixa
# um «contém» afirmativo para trás
_NAO = re.compile(r"\bn[ãa]o\s+(?:o\s+|a\s+)?(?:cont[ée]m|tem|inclui|aparece|"
                  r"existe|ocorre|encontr\w+|est[áa]|foi\s+encontrad\w+)\b|\b(?:does\s*n[o']?t|"
                  r"doesn'?t)\s+(?:contain|have|include|appear|occur|exist)\b|\bnot\s+(?:found|"
                  r"present|contained)\b|\bnenhuma?\s+ocorr\w+|\bno\s+(?:occurrences?|matches?)\b|"
                  r"\bsem\s+ocorr\w+|\bausente\b|\babsent\b|\bn[ãa]o\s+h[áa]\b|\bthere\s+(?:is|are)\s+no\b",
                  re.I)
_RESERVA = re.compile(r"\b(?:mas|por[ée]m|contudo|todavia|embora|excepto|exceto|apenas|s[óo]|"
                      r"talvez|provavelmente|parece|acho|ou|se|but|however|except|only|maybe|"
                      r"probably|seems|think|or|if)\b", re.I)


def _contem_result(texto: str, termo: str, resposta: str, fonte: str = "") -> tuple:
    occ, _, ambiguo = _ocorrencias(texto, termo)
    t, s = _sem_marcas(texto), _sem_marcas(termo)
    if ambiguo and ((s.lower() in t.lower()) != (s in t)
                    or (re.search(_palavra(s), t) is not None) != (s in t)):
        return None, f"contem({termo!r}) indecidível: outra caixa ou parte de palavra muda a resposta"
    esperado = s in t
    det = f"contem({termo!r}) = {'sim' if esperado else 'não'} ({occ} ocorrência(s))"
    sim = _sim_ou_nao(resposta, _SIM, _NAO, termo, fonte)
    if sim is None:
        return None, f"{det}; resposta sem afirmação simples"
    return sim == esperado, f"{det}; resposta: {'sim' if sim else 'não'}"


# a palavra inicial da resposta («Sim, …», «VERIFICADO: Não.», «**Sim** —»,
# «Não\n\n…»), e uma frase que é só sim/não
_INICIAL = re.compile(r"^\W*(?:[A-ZÇÃÕÁÉÍÓÚ/ ]{3,30}:\s*)?(?P<p>sim|yes|n[ãa]o|no)\b"
                      r"(?=\s*(?:[,.!;:—–-]|$)|[ \t]*\n)", re.I)
_SO_SIM_OU_NAO = re.compile(r"\W*(?P<p>sim|yes|n[ãa]o|no)\W*", re.I)
# «Não sei.» solto; «não sei se há outras frutas» é sobre outra coisa
_INCERTEZA = re.compile(r"\b(?:n[ãa]o\s+(?:sei|tenho\s+(?:a\s+)?certeza)|(?:i\s+)?don'?t\s+know|not\s+sure)"
                        r"(?=\s*(?:[.!;,]|$))", re.I)


def _limpa(resposta: str) -> str:
    """NFC e sem ênfase markdown («**Sim**», «## Resultado», «* item»); um «*»
    sem par é conteúdo («node_modules/*», «*.pyc»)."""
    r = re.sub(r"(\*{1,3}|__)(?=\S)([^\n]+?)(?<=\S)\1", r" \2 ", _sem_marcas(resposta or ""))
    return re.sub(r"^[ \t]*(?:[#>]+|\*(?=[ \t]))", " ", r, flags=re.M)


def _inicial(r: str):
    """`(sim?, resto)`: True/False pela palavra inicial, None sem ela."""
    m = _INICIAL.match(r)
    return (m.group("p").lower() in ("sim", "yes"), r[m.end():]) if m else (None, r)


# negação, nulo ou quantificador negativo que sobra numa frase depois de
# tapadas as formas negadas reconhecidas: «contém pera, não maçã», «encontrei 0
# ocorrências», «Diferenças: nenhuma»
_OUTROS = re.compile(r"\b(?:outr[oa]s?|other|others|more|mais)\b", re.I)
# «aparece no a.txt», «no ficheiro»: a contracção portuguesa (em + o) não
# nega; «No a.txt line…», «there is no a.txt» são o «no» inglês
_NO_CONTRACCAO = "".join(rf"(?<!\b{w}\s)" for w in ("is", "are", "was", "were", "there", "has", "have", "had",
                                                    "with", "contains", "found", "and", "or", "but", "exists")) \
    + r"(?-i:\bno)"
_NEGACAO_RESIDUAL = re.compile(r"\b(?:n[ãa]o|nem|nunca|sem|nenhum\w*|zero|not|none|nothing|never|nor|0|"
                               r"(?!" + _NO_CONTRACCAO + r"\s+[`*\"'«]*[\w\-./]*\.[^\W\d_]\w*)"
                               r"no(?!\s+(?:ficheiro|arquivo|diret[óo]rio|direct[óo]rio|documento|conte[úu]do|"
                               r"texto|fim|final|in[íi]cio|topo)\b))\b", re.I)


def _sim_ou_nao(resposta: str, sim_rx, nao_rx, termo: str, fonte: str = ""):
    """True/False para uma afirmação simples; None com as duas, nenhuma,
    reserva ou negação por explicar numa frase que afirma. Frase a frase: a
    reserva de uma secção que não fala da resposta não a anula. Uma frase só
    afirma com o termo (ou sem outra palavra além do verbo: «Não contém.»)."""
    r = _limpa(resposta)
    if "?" in r or _INCERTEZA.search(r):
        return None
    classes = set()
    inicial, r = _inicial(r)
    if inicial is not None:
        classes.add(inicial)
    alvo = _sem_marcas(termo)
    for frase in _FRASE.split(r):
        so = _SO_SIM_OU_NAO.fullmatch(frase)
        if so:
            classes.add(so.group("p").lower() in ("sim", "yes"))
            continue
        tapada = nao_rx.sub(" ", frase)
        nao = tapada != frase
        sim = bool(sim_rx.search(tapada))
        if not (nao or sim):
            continue
        palavras = re.findall(r"\w+", frase)
        # «nem»/«nunca» numa negação reforçam-na; noutra posição contradizem
        residual = [x.group(0).lower() for x in _NEGACAO_RESIDUAL.finditer(tapada)]
        if not sim:
            residual = [x for x in residual if x not in ("nem", "nunca", "never", "nor")]
        # outro ficheiro na frase («o b.txt contém maçã»), ou «outras/mais»
        # («contém maçã e outras frutas»): a frase fala de outra coisa
        outros = [x for x in _FICHEIRO_NA_RESPOSTA.findall(frase)
                  if fonte and x.rstrip(".") not in (fonte, fonte.rsplit("/", 1)[-1], alvo)]
        if (_RESERVA.search(frase) or residual or outros or _OUTROS.search(frase)
                or (alvo not in frase and len(palavras) > 3)):
            return None
        if nao:
            classes.add(False)
        if sim:
            classes.add(True)
    return classes.pop() if len(classes) == 1 else None


_EXISTE_SIM = re.compile(r"\bexiste\b|\bexists\b|\best[áa]\s+presente\b|"
                         r"\bis\s+present\b|\bencontr(?:ei|ado)\b|\bfound\b", re.I)
_EXISTE_NAO = re.compile(r"\bn[ãa]o\s+existe\b|\b(?:does\s*n[o']?t|doesn'?t)\s+exist\b|\bn[ãa]o\s+"
                         r"(?:foi\s+)?encontr\w+|\bnot\s+(?:found|present)\b|\bausente\b|\babsent\b|"
                         r"\bn[ãa]o\s+h[áa]\b|\bthere\s+is\s+no\b", re.I)


def _existe_result(estado: str, nome: str, resposta: str) -> tuple:
    if estado not in ("ficheiro", "ausente"):
        return None, f"existe({nome}) indecidível: {estado}"
    det = f"existe({nome}) = {'sim' if estado == 'ficheiro' else 'não'}"
    if re.search(r"\b(?:existe|exists|presente|present|encontr\w+|found)\s+(?:em|in|na|no|dentro|inside|"
                 r"under)\b", resposta or "", re.I):
        return None, f"{det}; resposta situa o ficheiro noutro sítio (não verificado)"
    sim = _sim_ou_nao(resposta, _EXISTE_SIM, _EXISTE_NAO, nome.rsplit("/", 1)[-1], nome)
    if sim is None:
        return None, f"{det}; resposta sem afirmação simples"
    return sim == (estado == "ficheiro"), f"{det}; resposta: {'sim' if sim else 'não'}"


_NENHUM = re.compile(r"\bn[ãa]o\s+(?:h[áa]|existem|foram\s+encontrad\w+|encontrei|t[êe]m|cont[ée]m|cont[êe]m)\b|"
                     r"\b(?:do|does)\s*n[o']?t\s+(?:contain|have)\b|\b(?:don|doesn)'?t\s+(?:contain|have)\b|"
                     r"\bnenhum\w*\b|\bthere\s+are\s+no\b|\bno\s+(?:\w+\s+)?(?:found|comments?|"
                     r"occurrences?|matches?|results?|lines?)\b|\b(?:did\s*n[o']?t|could\s*n[o']?t)\s+"
                     r"find\b|\bfound\s+no(?:thing)?\b|\bnone\b|\bzero\b", re.I)


_COMENTARIO = re.compile(r"#|//|/\*|<!--|--|;|^\s*\*")
# nomes de ficheiro na resposta («src/y.py»); «e.g»/«i.e» não são
_FICHEIRO_NA_RESPOSTA = re.compile(r"(?<![\w./-])(?!(?:e\.g|i\.e)\b)([\w\-./]+\.[A-Za-z]\w*)")


def _sufixos(rel: str, rels: list) -> list:
    """O caminho e cada sufixo dele que só ele tem na árvore («sub/c.py», «c.py»)."""
    partes = rel.split("/")
    return [rel] + [suf for k in range(1, len(partes)) for suf in ["/".join(partes[k:])]
                    if sum(x == suf or x.endswith("/" + suf) for x in rels) == 1]


def _lista_result(ficheiros: list, termo: str, resposta: str) -> tuple:
    """`ficheiros`: [(caminho relativo, texto ou None se binário)]. Prova: cada
    ocorrência citada (caminho:linha, nome+linha na mesma frase, ou o conteúdo
    da linha com o nome do ficheiro certo), ou todos os ficheiros com
    ocorrências nomeados e o total certo; e nenhuma citação, ficheiro ou
    contagem que não bata com a fonte."""
    s = _sem_marcas(termo)
    achados = []
    for rel, texto in ficheiros:
        if texto is None:
            continue
        t = _sem_marcas(texto)
        if (s in t) != (s.lower() in t.lower()) or t.count(s) != t.lower().count(s.lower()):
            return None, f"lista({termo!r}) indecidível: outra caixa em {rel}"
        for i, linha in enumerate(t.split("\n"), 1):
            if s in linha:
                # «TODOS», ou um TODO fora de comentário (string, texto): conta
                # para «grep TODO» e não para «comentários TODO»; indecidível
                if (len(re.findall(_palavra(s), linha)) != linha.count(s)
                        or not _COMENTARIO.search(linha[:linha.index(s)])):
                    return None, f"lista({termo!r}) indecidível: ocorrência fora de comentário ou parte de palavra em {rel}:{i}"
                achados.append((rel, i, linha))
    # um binário só conta se tiver o termo (bytecode em __pycache__ não tem)
    binarios = [rel for rel, texto in ficheiros if texto is None]
    if binarios:
        return None, f"lista({termo!r}) indecidível: ficheiro(s) não textual(is) com o termo {binarios[:3]}"
    det = f"lista({termo!r}) = {len(achados)} linha(s) em {len(ficheiros)} ficheiro(s)"
    r = _sem_marcas(resposta or "")
    frases = _FRASE.split(r)

    def sufixos(rel):
        return _sufixos(rel, [x for x, _ in ficheiros])

    def nomeia(rel, texto):
        """O texto nomeia `rel`: o caminho, ou um sufixo dele único na árvore."""
        return any(re.search(r"(?<![\w./-]){}(?![\w-])".format(re.escape(x)), texto) for x in sufixos(rel))

    # um ficheiro citado que não está na árvore é inventado (ou de outra pasta)
    for m in _FICHEIRO_NA_RESPOSTA.finditer(r):
        nome = m.group(1).rstrip(".")
        if not any(rel == nome or rel.endswith("/" + nome) for rel, _ in ficheiros):
            return None, f"lista({termo!r}): resposta cita {nome}, que não está na pasta"
    # «não há TODO» global; «não há TODO em c.py» é sobre esse ficheiro
    nenhum = any(_NENHUM.search(f) and not any(nomeia(rel, f) for rel, _ in ficheiros) for f in frases)
    por_ficheiro = {}
    for rel, _, _ in achados:
        por_ficheiro[rel] = por_ficheiro.get(rel, 0) + 1
    # o citado («"# TODO: fix 2"», `y=2`) e os marcadores de lista («1.») não são contagens
    sem_citado = re.sub(r"(?m)^[ \t]*\d+[.)][ \t]", " ", re.sub(r"[«\"“`'][^»\"”`'\n]*[»\"”`']", " ", r))
    # «120 linhas no total» é o tamanho dos ficheiros, não ocorrências
    unidade = (r"(?:" + re.escape(s) + r"s?|ocorr[êe]ncias?|occurrences?|matches|resultados?|results?|"
               r"coment[áa]rios?|comments?|in\s+total|no\s+total|em\s+total|ao\s+todo)")
    # «src/a.py: 1 TODO»: contagem desse ficheiro, verificada contra ele e
    # fora do total; dois ficheiros e duas contagens na mesma cláusula não
    # se distinguem
    # (a vírgula só separa quando o segmento nomeia 2+ ficheiros: «Em a.py, há 1 TODO»)
    def sujeitos(c):
        # «Há 3 TODO: a.py:1, …»: o ficheiro de uma citação não é o sujeito
        return [rel for rel, _ in ficheiros if nomeia(rel, _CITACAO_DE_LINHA.sub(" ", c))]
    partes = []
    for k, seg in enumerate(re.split(r"([;\n]|\.\s+)", sem_citado)):
        partes += [seg] if k % 2 or len(sujeitos(seg)) <= 1 else re.split(r"(,(?!\s*\d)\s*)", seg)
    for k in range(0, len(partes), 2):
        nomeados = sujeitos(partes[k])
        af_c = _contagens_da_resposta(partes[k], unidade)[0]
        if len(nomeados) == 1 and af_c:
            # certo para o ficheiro: sai do total; igual ao total: ambíguo;
            # errado nas duas leituras: fica como contagem global (refutável)
            if all(v == por_ficheiro.get(nomeados[0], 0) for v in af_c):
                partes[k] = " "
            elif any(v == len(achados) for v in af_c):
                return None, f"{det}; resposta afirma {[str(v) for v in af_c]} em {nomeados[0]}"
        elif len(nomeados) >= 2 and len(af_c) >= 2:
            return None, f"{det}; resposta com contagens por ficheiro por atribuir"
    # «migrar para 2.5» citado de uma linha encontrada é conteúdo, não contagem
    # (a amarração ao local verifica-o)
    afirmados, soltos, _ = _contagens_da_resposta(_NUMERO_COM_PONTOS.sub(
        lambda m: " " if any(_citada(m.group(0), ln) for _, _, ln in achados) else m.group(0),
        "".join(partes)), unidade)
    # um número por explicar («Total: 3», «(3)») que não é o total nem
    # aparece nas linhas encontradas impede a prova
    conhecidos = {Decimal(0), Decimal(len(achados))} | {Decimal(n) for _, _, ln in achados for n in re.findall(r"\d+", ln)}
    estranhos = [v for v in soltos if v not in conhecidos]
    if not achados and not nenhum and any(v > 0 for v in afirmados):
        return False, f"{det}; resposta afirma ocorrências"
    reais = {(rel, i) for rel, i, _ in achados}
    # «linha N» só com UM ficheiro nomeado na mesma cláusula, e tem de ser
    # uma ocorrência dele («a.py linha 7 e b.py linha 2» troca as linhas)
    por_linha = set()
    for seg in re.split(r"[;\n]|\.(?:\s+|$)|\s+(?:e|and|mas|but)\s+(?!\d)", r):
        n_seg = [rel for rel, _ in ficheiros if nomeia(rel, seg)]
        for c in [seg] if len(n_seg) <= 1 else re.split(r",(?!\s*\d)\s*", seg):
            refs = [int(n) for g in re.findall(r"\b(?:linhas?|lines?)\s+((?:\d+(?:\s*(?:,|e|and)\s*)?)+)", c, re.I)
                    for n in re.findall(r"\d+", g)]
            if not refs:
                continue
            nomeados = [rel for rel, _ in ficheiros if nomeia(rel, c)]
            if len(nomeados) != 1:
                return None, f"{det}; resposta refere a(s) linha(s) {refs[:5]} sem um só ficheiro"
            if any((nomeados[0], n) not in reais for n in refs):
                return None, f"{det}; resposta atribui a {nomeados[0]} a(s) linha(s) {refs[:5]}"
            por_linha |= {(nomeados[0], n) for n in refs}
    # citações «caminho:N» que não são ocorrências reais
    for m in re.finditer(r"(?<![\w./-])([\w\-./]+\.\w+):(\d+)", r):
        nome, n = m.group(1), int(m.group(2))
        alvos = [x for x, _ in ficheiros if nome in sufixos(x)]
        if not alvos or (alvos[0], n) not in reais:
            return None, f"{det}; resposta cita {nome}:{n}, que não é uma ocorrência"
    # um ficheiro sem ocorrências nomeado numa frase afirmativa (com ou sem o
    # termo: «Também há um em c.py»), ou «outro/mais» por nomear
    com = {rel for rel, _, _ in achados}
    for f in frases:
        sem = [rel for rel, _ in ficheiros if rel not in com and nomeia(rel, f)]
        if _NEGACAO_RESIDUAL.search(f) or _NENHUM.search(f):
            # «o b.py não tem TODO», «a.py:2 e c.py têm, d.py não»: uma negação
            # numa frase com um ficheiro com ocorrências pode negá-lo
            if any(nomeia(rel, f) for rel in com):
                return None, f"{det}; frase negada nomeia um ficheiro com ocorrências"
            continue
        if sem:
            return None, f"{det}; resposta atribui ocorrências a {sem[:3]}"
        # «um em a.py e outro em b.py» enumera; «e outro em README» não cita
        if any(not any(nomeia(rel, f[m.end():m.end() + 40]) for rel in com) for m in _OUTROS.finditer(f)):
            return None, f"{det}; resposta refere outras ocorrências sem as citar"
    if not achados:
        if nenhum and all(v == 0 for v in afirmados) and not _RESERVA.search(r) and not estranhos:
            return True, f"{det}; resposta: nenhum"
        return None, f"{det}; resposta sem afirmação simples"

    def citado(rel, i, linha):
        for f in frases:
            if not nomeia(rel, f):
                continue
            if (rel, i) in por_linha or re.search(
                    r"(?<![\w./-])(?:" + "|".join(map(re.escape, sufixos(rel))) + rf"):{i}(?!\d)", f):
                return True
            # o conteúdo da linha, com o ficheiro certo nomeado na frase e sem
            # aparecer noutra ocorrência (senão a atribuição é ambígua)
            conteudo = linha.strip()
            unico = sum(_citada(conteudo, x[2]) for x in achados) == 1
            if len(conteudo) >= len(s) + 4 and _citada(conteudo, f) and unico:
                return True
        return False
    em_falta = [f"{rel}:{i}" for rel, i, linha in achados if not citado(rel, i, linha)]
    # «Não há TODO.» com ocorrências citadas: contradição («nenhum outro» não é)
    if nenhum and (len(em_falta) < len(achados) or any(nomeia(rel, r) for rel in com)) and not any(
            _NENHUM.search(f) and re.search(r"\b(?:outr\w+|other|else|mais|more|restantes?|remaining)\b", f, re.I)
            for f in frases):
        return None, f"{det}; resposta cita ocorrências e diz que não há"
    # «2 comentários TODO em src/a.py e src/b.py»: todos os ficheiros com
    # ocorrências nomeados e o total afirmado é o real (e nenhum outro)
    if em_falta and afirmados and set(afirmados) == {Decimal(len(achados))} and all(
            nomeia(rel, r) for rel in com) and not estranhos:
        return True, f"{det}; resposta nomeia todos os ficheiros e o total"
    if len(em_falta) == len(achados):
        # nada citado: «não há», ou uma contagem global errada, refutam
        # «não há» só refuta se a resposta não nomeia nenhum ficheiro com
        # ocorrências («nenhum outro ficheiro» é sobre os restantes)
        if nenhum and not afirmados and not any(nomeia(rel, r) for rel in com):
            return False, f"{det}; resposta afirma que não há nenhuma"
        if afirmados and all(v != len(achados) for v in afirmados):
            return False, f"{det}; resposta afirma {[str(v) for v in afirmados]}"
        return None, f"{det}; resposta não cita nenhuma"
    if em_falta:
        return None, f"{det}; resposta não cita {em_falta[:5]}"
    # todas citadas: contagens por ficheiro («contém um comentário») podem
    # aparecer; uma contagem afirmada tem de ser a global
    if (afirmados and len(achados) not in afirmados) or estranhos:
        return None, f"{det}; resposta cita todas mas afirma {[str(v) for v in afirmados + estranhos]}"
    return True, f"{det}; resposta cita todas"


# --- a parte AFIRMADA da resposta tem de ser inteiramente interpretável -----------
# Verificar só as frases reconhecidas deixava passar afirmações extra falsas
# («Sim, contém maçã e banana», «A cidade também mudou para lisboa», «aparece 3
# vezes»). Um veredicto só vale se cada palavra da parte afirmada for de
# moldura ou do conteúdo envolvido e cada número for uma contagem, linha ou
# valor verificado. INFERIDO/DESCONHECIDO ficam de fora: o contrato da LUNA
# marca-os como não verificados (team.py), e uma resposta só com eles não
# afirma nada (None).
_SECCAO = re.compile(r"(?im)^[ \t>\-•]*(VERIFICADO|INFERIDO|DESCONHECIDO(?:\s*/\s*INSUFICIENTE)?|"
                     r"INSUFICIENTE)\b[ \t]*:?")
_MOLDURA_DA_RESPOSTA = frozenset("""
    o a os as um uma uns umas de do da dos das em no na nos nas ao à aos às por pelo pela para com e
    que é são está estão foi foram tem têm há contém contem aparece aparecem existe existem
    encontrei encontrámos encontramos encontrado encontrada encontrados encontradas identificados
    identificadas identifiquei ficheiro ficheiros arquivo arquivos pasta diretório directório linha
    linhas sim não nenhum nenhuma vez vezes ocorrência ocorrências palavra texto termo conteúdo
    resultado resposta final total verificado comando saída ambos igual iguais idêntico
    idênticos idêntica idênticas diferente diferentes diferem difere diferença diferenças seguinte
    seguintes exatamente exactamente devolveu devolve mostra mostrou indica confirma confirmei
    verifiquei the an of in on at to for with and is are was were has have contains contain
    appears appear exists exist found file files folder directory line lines yes no none time
    times occurrence occurrences word text term string content result answer verified command
    output both same identical different differ differs difference differences following
    exactly returned returns shows showed confirmed checked total wc grep diff cat find ls
    comentário comentários comment comments marcador marcadores presente present diz dizem says
    say there contêm têm encontraram encontrou encontra específico
    específica específicos específicas especificamente identificado identificada identificados
    identificadas exato exata exacto exacta exatas exactas restantes documento documentos
    associado associada código""".split())
# número seguido de um substantivo contável é uma contagem; «x = 1 em a.txt» não
_UNIDADE_CONTAVEL = re.compile(
    r"\s*(?:vez|vezes|times?|linhas?|lines?|ocorr\w+|occurr\w+|diferen\w+|differ\w+|coment\w+|"
    r"comments?|ficheiros?|files?|palavras?|words?|caracteres?|characters?|chars?|bytes?|matches|"
    r"resultados?|results?|entradas?|entries)\b", re.I)


# «wc -l», «grep -n», «grep -rn», «diff -u»: não mudam o que foi contado/comparado
_FLAGS_INOCUAS = frozenset({"-l", "-n", "-r", "-R", "-rn", "-nr", "-Rn", "-nR", "-u", "--recursive",
                            "--line-number", "--lines", "--unified"})


def _afirmado(resposta: str) -> str:
    """Sem as secções INFERIDO/DESCONHECIDO; cada uma acaba no rótulo seguinte
    ou na primeira linha em branco (uma conclusão depois delas é afirmada)."""
    partes = _SECCAO.split(_limpa(resposta))
    out = [partes[0]]
    for rotulo, corpo in zip(partes[1::2], partes[2::2]):
        if rotulo.upper().startswith("VERIFICADO"):
            out.append(corpo)
        else:
            # acaba na linha em branco ou num rótulo seguinte («Conclusão: …»)
            resto = re.split(r"\n[ \t]*\n|\n(?=[ \t>\-•]*[^\W\d_][\w /]{1,30}:)", corpo, maxsplit=1)
            out.append(resto[1] if len(resto) > 1 else "")
    return "\n".join(out)


_ORDINAL = {"primeira": 1, "primeiro": 1, "segunda": 2, "segundo": 2, "terceira": 3, "terceiro": 3,
            "quarta": 4, "quarto": 4, "quinta": 5, "quinto": 5, "first": 1, "second": 2, "third": 3,
            "fourth": 4, "fifth": 5}
_PALAVRAS_DE_CAIXA = frozenset("""capitalização maiúsculas minúsculas maiúscula minúscula caixa case
    uppercase lowercase capitalization capitalisation letras letters""".split())
_PALAVRAS_DE_ESPACO = frozenset("""só apenas only espaços espaço espaçamento whitespace spaces fins
    fim newline crlf""".split())
_UMA_LETRA = frozenset("aeoéài")
_OS_DOIS_FICHEIROS = re.compile(r"\b(?:(?:os|ambos\s+os|the|both)\s+)?(?:2|dois|two)\s+(?:ficheiros|arquivos|"
                                r"files)\b", re.I)
# uma frase sobre o que uma ferramenta devolveu («o wc -l mostra 3») afirma
# a saída dessa ferramenta, que não foi verificada
_FERRAMENTA = re.compile(r"\b(?:wc|grep|diff|cat|find|ls|awk|sed|sort|uniq|cut|head|tail|comando|command|"
                         r"sa[íi]da|output)\b", re.I)


def _vale(n, unidade: str, info: dict) -> bool:
    """Uma contagem com unidade só vale contra o verificado nessa unidade:
    «2 vezes em 2 linhas» com 2 ocorrências numa linha não passa."""
    if "por_unidade" not in info:
        return Decimal(n) in {Decimal(c) for c in info["contagens"]}
    u = unidade.strip().lower()
    classe = "linhas" if u.startswith(("lin", "line")) else \
        "vezes" if u.startswith(("vez", "time", "ocorr", "occurr", "match", "once", "twice")) else \
        "ficheiros" if u.startswith(("fich", "file")) else ""
    pu = info["por_unidade"]
    return Decimal(n) in {Decimal(c) for c in pu.get(classe, pu.get("*", ()))}


def _por_explicar(texto: str, info: dict, numeros: bool = True) -> list[str]:
    """Palavras e números da parte afirmada sem explicação. Palavra: moldura
    ou token do conteúdo envolvido (`info["toks"]`; numa frase de igualdade
    parcial também `info["parcial"]`). Número: contagem verificada (também
    por extenso, «duas vezes»), linha verificada («linha 3», «a.txt:3», «a
    segunda linha»), ou parte de um valor do conteúdo («idade=30»); um
    número solto que só por acaso está no ficheiro não explica nada."""
    contagens, linhas = info["contagens"], info["linhas"]
    t = _MILHARES.sub(lambda m: re.sub(r"\D", "", m.group(0)), _DATA_HORA.sub(" ", texto))
    if info.get("par"):                 # «os dois ficheiros» comparados; numa lista é uma contagem
        t = _OS_DOIS_FICHEIROS.sub(" ficheiros ", t)
    # «não se encontraram»: o «se» reflexo não é condição
    t = re.sub(r"\bse\s+(?=encontr|verific|observ|detect|detet)|(?<=\w)-se\b|\be\.g\.|\bi\.e\.|"
               r"\bex\.:?", " ", t, flags=re.I)
    fora = []
    if numeros:
        # datas e horas («às 10:00:03») são conteúdo: só das linhas envolvidas
        fora += [m.group(0) for m in _DATA_HORA.finditer(texto) if not _citada(m.group(0), info["texto"])]
        # o citado entre aspas ou crases tem de existir na fonte
        for x in _CITACAO.findall(texto):
            x = x.strip(" «»\"“”`'.,;:()[]")
            if x and not (_FICHEIRO_NA_RESPOSTA.fullmatch(x) or _CITACAO_DE_LINHA.fullmatch(x) or _FERRAMENTA.match(x)
                          or x.isdigit() or x.lower() in info["toks"]
                          or _citada(re.sub(r"\s+", " ", x), re.sub(r"[ \t]+", " ", info["citavel"]))):
                fora.append(x)
        fora += _tokens_por_explicar(texto, info)
    for m in _CITACAO_DE_LINHA.finditer(t) if numeros else ():
        if int(m.group(0).rsplit(":", 2)[1 if m.group(0).count(":") == 2 else -1]) not in linhas:
            fora.append(m.group(0))
    t = _CITACAO_DE_LINHA.sub(" ", t)
    t = _FICHEIRO_NA_RESPOSTA.sub(" ", t)
    t = re.sub(r"(?m)^[-+<>](?=\S)", " ", t)          # linhas de um diff («-idade=30»)
    for m in re.finditer(r"(?<![\w-])--?[A-Za-z][\w-]*", t):
        if m.group(0) not in _FLAGS_INOCUAS:
            fora.append(m.group(0))
    t = re.sub(r"(?<![\w-])--?[A-Za-z][\w-]*", " ", t)
    # «a segunda linha», «the last line»: referência de linha por extenso
    for m in re.finditer(r"\b(\w+)\s+(?:linha|line)\b", t, re.I):
        w = m.group(1).lower()
        n = _ORDINAL.get(w) or (info["ultima"] if w in ("última", "ultima", "last") else None)
        if n is not None and numeros and n not in linhas:
            fora.append(m.group(0))
    t = re.sub(r"\b(?:" + "|".join(list(_ORDINAL) + ["última", "ultima", "last"]) + r")\s+(?=linha|line)",
               " ", t, flags=re.I)
    # contagem por extenso: «duas vezes», «one occurrence», «uma linha»
    for m in re.finditer(r"\b([^\W\d_]+)(?=" + _UNIDADE_CONTAVEL.pattern + r")", t, re.I):
        w = m.group(1).lower()
        v = _NUMERO_POR_EXTENSO.get(w)
        if w in ("um", "uma", "one"):
            v = 1
        if v is not None and numeros and not _vale(v, _UNIDADE_CONTAVEL.match(t, m.end()).group(0), info):
            fora.append(m.group(1))
    t = re.sub(r"\b(?:" + "|".join(w for w in _NUMERO_POR_EXTENSO if w.isalpha()) + r"|one)\b(?="
               + _UNIDADE_CONTAVEL.pattern + ")", " ", t, flags=re.I)
    for w in ("once", "twice"):
        if numeros and re.search(rf"\b{w}\b", t, re.I) and not _vale(1 if w == "once" else 2, w, info):
            fora.append(w)
    # a citação literal de uma linha envolvida não traz palavras novas
    for ln in sorted(info["linhas_inteiras"], key=len, reverse=True):
        if len(ln.strip()) >= 3:
            t = re.sub(r"(?:^|(?<=[\s(\['\"«“`]))" + re.escape(ln.strip()) + r"(?=$|\s|[,.;:!?)\]'\"»”`]+(?:\s|$))",
                       " ", t, flags=re.M)
    for frase in _FRASE.split(t):
        # igualdade parcial («as linhas 1 e 3 são iguais») ou o conteúdo de um
        # ficheiro («o b.txt consiste em…», verificado em _igualdade_result)
        parcial = bool(info["parcial"]) and bool(
            (_EQ.search(frase) and _SUJEITO_PARCIAL.search(frase)) or _DESCREVE_CONTEUDO.search(frase))
        toks = info["toks"] | (info["parcial"] if parcial else set())
        for w in re.findall(r"[^\W\d_]+", frase):
            lw = w.lower()
            if ((lw in _UMA_LETRA if len(w) == 1 else lw in _MOLDURA_DA_RESPOSTA)
                    and lw not in info["sem"]) or lw in info["moldura"] or lw in toks:
                continue
            fora.append(w)
        # «2.30», «8.8.8.8», «9,75»: versões, IPs e decimais são valores inteiros do conteúdo
        # (com o token à volta, se tiver letras: «numpy==1.24» não é «numpy>=1.24»)
        for m in _NUMERO_COM_PONTOS.finditer(frase) if numeros else ():
            token = (re.search(r"\S*$", frase[:m.start()]).group(0) + m.group(0)
                     + re.match(r"\S*", frase[m.end():]).group(0)).strip("`'\"«»“”()[]{},.;:!?")
            if not _citada(token if re.search(r"[^\W\d_]", token) else m.group(0), info["texto"]):
                fora.append(token)
        for m in re.finditer(r"(?<![\w.,])\d+(?![\w.,]\d)", frase) if numeros else ():
            n = int(m.group(0))
            if _FERRAMENTA.search(frase):
                # só o wc -l da linhas tem saída conhecida (sem \n final dá menos 1)
                ok = ({f.lower() for f in _FERRAMENTA.findall(frase)}
                      - {"comando", "command", "saída", "saida", "output"} == {"wc"} and n == info.get("wc"))
            elif re.search(r"(?:\blinhas?|\blines?|\bl\.)\s*(?:" + _NUM_DE_LINHA + r"\s*(?:,|e|and|-|a|to|ou|or)\s*)*$",
                         frase[:m.start()], re.I):
                ok = n in linhas or (parcial and n <= info["ultima"])
            elif u := _UNIDADE_CONTAVEL.match(frase, m.end()):
                ok = _vale(n, u.group(0), info)
            else:
                # parte de um valor («idade=30», `porta=8080`) que existe no conteúdo
                a = frase.rfind(" ", 0, m.start()) + 1
                b = frase.find(" ", m.end())
                pedaco = frase[a:b if b >= 0 else None].strip("`'\"«»“”()[]{},.;:!?")
                chave = re.search(r"([^\W\d_]\w*)\s*[=:]\s*$", frase[:m.start()])
                if chave and chave.group(1).lower() not in _MOLDURA_DA_RESPOSTA:
                    # «maçã = 1», «timeout: 5»: um valor, tem de estar no conteúdo
                    ok = re.search(rf"(?<!\w){re.escape(chave.group(1))}\s*[=:]\s*{n}(?![\w.]\d|\w)",
                                   info["texto"], re.I) is not None
                else:
                    ok = n in contagens or (bool(re.search(r"[^\W\d_]", pedaco))
                                            and _citada(pedaco, info["texto"]))
            if not ok:
                fora.append(m.group(0))
    return fora


# token com símbolos de conteúdo («node_modules/*», «x=1», «### Uso»):
# só vale citado inteiro; «#» a meio da linha cola-se à palavra seguinte
_SIMBOLO_DE_CONTEUDO = re.compile(r"[#/*=<>~^|\\@$%&+]")
_TOKEN = re.compile(r"(?<=[^\s#])[ \t]+#+[ \t]+\S+|\S+")
_PONTUACAO_DE_PROSA = "`'\"«»“”()[]{},.;:!?"


def _token_citado(tok: str, texto: str) -> bool:
    """`tok` aparece em `texto` como token inteiro (só pontuação de prosa à volta)."""
    return re.search(r"(?:^|(?<=[\s(\['\"«“`]))" + re.escape(tok) + r"(?=$|\s|[,.;:!?)\]'\"»”`]+(?:\s|$))",
                     texto, re.M) is not None


def _tokens_por_explicar(texto: str, info: dict) -> list[str]:
    fora = []
    for m in _TOKEN.finditer(re.sub(r"(?m)^([ \t]*)[-+<>](?=\S)", r"\1 ", texto)):   # linhas de um diff
        tok = m.group(0).strip().strip(_PONTUACAO_DE_PROSA)
        for e in ("**", "__", "*", "_"):
            if len(tok) > 2 * len(e) and tok.startswith(e) and tok.endswith(e):
                tok = tok[len(e):-len(e)].strip(_PONTUACAO_DE_PROSA)
                break
        tok = re.sub(r"^" + _CITACAO_DE_LINHA.pattern + ":", "", tok)       # saída do grep: «f:N:conteúdo»
        if re.fullmatch(r"[^\W\d_]+(?:/[^\W\d_]+)+", tok) and all(
                w.lower() in _MOLDURA_DA_RESPOSTA or w.lower() in info["moldura"] for w in tok.split("/")):
            continue                                                       # «maiúsculas/minúsculas»
        if tok.endswith("/") and any(("/" + k).find("/" + tok) >= 0 for k in info["ficheiros"]):
            continue                                                       # «src/»: diretório dos envolvidos
        if (f := _FICHEIRO_NA_RESPOSTA.fullmatch(tok)) and not _SIMBOLO_DE_CONTEUDO.search(tok.replace("/", "")):
            # um nome de ficheiro que não é nenhum dos envolvidos («.env.local») é conteúdo
            if not any(tok == k or k.endswith("/" + tok) or tok.endswith("/" + k) for k in info["ficheiros"]) \
                    and not _token_citado(tok, info["texto"]):
                fora.append(tok)
        elif (_SIMBOLO_DE_CONTEUDO.search(tok) and re.search(r"[^\W_]", tok)
              and not _CITACAO_DE_LINHA.fullmatch(tok) and not _token_citado(tok, info["texto"])):
            fora.append(tok)
    return fora


_NUMERO_COM_PONTOS = re.compile(r"(?<![\w.,])\d+(?:[.,]\d+)+(?![\w]|[.,]\d)")
# «linhas 1 ('um') e 3 ('tres')»: a citação entre parênteses a seguir ao número
# não interrompe a lista de linhas (Fase 5B, compara_txt r2)
_NUM_DE_LINHA = r"\d+(?:\s*\([^()\n]{1,80}\))?"
_REF_DE_LINHAS = re.compile(r"\b(?:linhas?|lines?)\s+((?:" + _NUM_DE_LINHA + r"(?:\s*(?:,|e|and|-|a|to|ou|or)\s*)?)+)", re.I)


def _ordinais_de_linha(texto: str) -> str:
    """Ordinais de linha na forma que o resto do módulo já entende, «linha N»
    (Fase 5B, compara_txt r1/r3): «2ª linha», «2.ª linha», «3º line» -> «linha 2»;
    numa frase que fala de uma linha, «é a segunda» / «is the second» -> «é a
    linha 2». Nada mais muda: um ordinal solto («a 2ª») fica como está e
    continua por explicar."""
    t = re.sub(r"(?<![\w.,])(\d+)\s?\.?[ªº]\s+(linhas?|lines?)\b", r"\2 \1", texto or "", flags=re.I)
    ordinais = "|".join(_ORDINAL)
    return re.sub(r"(?i)(\b(?:linhas?|lines?)\b[^.;:!?\n]*?\b(?:é|e|is|are|s[ãa]o|was|were)\s+(?:a|the)\s+)("
                  + ordinais + r")\b(?!\s+(?:linhas?|lines?)\b)",
                  lambda m: f"{m.group(1)}linha {_ORDINAL[m.group(2).lower()]}", t)
_CITACAO_COM_LINHA = re.compile(r"(?<![\w./-])([\w\-./]*\.[^\W\d_]\w*):(\d+)")


def _refs_de_linha(c: str, ultima: int = 0) -> set:
    """«linha 3», «linhas 2 e 4», «a segunda linha», «the last line»."""
    return {int(n) for g in _REF_DE_LINHAS.findall(c) for n in re.findall(r"\d+", g)} | {
        _ORDINAL.get(w.lower()) or ultima for w in re.findall(
            r"\b(" + "|".join(list(_ORDINAL) + ["última", "ultima", "last"]) + r")\s+(?:linha|line)\b", c, re.I)}


def _n_linhas(texto: str) -> int:
    return texto.count("\n") + (1 if texto and not texto.endswith("\n") else 0)


def _amarracoes(texto: str, info: dict) -> list[str]:
    """Uma cláusula presa a UM local (linha N, ficheiro:N, ou um ficheiro) só
    cita conteúdo desse local: «linha 2 (`pera madura`)» com pera madura na
    linha 4, «src/a.py: validar input» com validar input no b.py, ou «linha 2:
    `maçã = 1`» com maçã = 3 não passam. `info["onde"]` resolve o local."""
    if "onde" not in info:
        return []
    fora = []
    # «- src/a.py, linha 2: …»: a vírgula só separa um segmento sem um só local
    clausulas = []
    for seg in re.split(r"[;\n]|\.(?:\s+|$)|\s+(?:e|and|mas|but|enquanto|while|whereas)\s+(?!\d)", texto):
        clausulas += [seg] if info["onde"](seg) is not None else re.split(r",(?!\s*\d)\s*", seg)
    for c in clausulas:
        alvo = info["onde"](c)
        if alvo is None:
            continue
        for x in _CITACAO.findall(c):
            x = x.strip(" «»\"“”`'.,;:()[]")
            if x and not (_FICHEIRO_NA_RESPOSTA.fullmatch(x) or _CITACAO_DE_LINHA.fullmatch(x)
                          or _FERRAMENTA.match(x) or x.lower() in info["livres"]
                          or _citada(re.sub(r"\s+", " ", x), re.sub(r"[ \t]+", " ", alvo))):
                fora.append(x)
        resto = re.sub(r"(?m)^\s*\d+[.)]\s", " ", _REF_DE_LINHAS.sub(" ", _FICHEIRO_NA_RESPOSTA.sub(
            " ", _CITACAO_DE_LINHA.sub(" ", c))))
        toks_alvo = _toks(alvo)
        fora += [w for w in re.findall(r"[^\W\d_]+", resto) if (lw := w.lower()) in info["conteudo"]
                 and lw not in toks_alvo and lw not in info["livres"] and lw not in _MOLDURA_DA_RESPOSTA]
        # um valor com chave («maçã = 7», «timeout 5») tem de estar assim no
        # local, antes ou depois dele; outro número só depois do local
        # («Found 1 TODO: a.py:1 …» conta antes de citar)
        inicio = min((m.start() for rx in (_CITACAO_COM_LINHA, _REF_DE_LINHAS, _FICHEIRO_NA_RESPOSTA)
                      for m in [rx.search(c)] if m), default=0)
        tapa = c
        for rx in (_CITACAO_DE_LINHA, _FICHEIRO_NA_RESPOSTA, _REF_DE_LINHAS, re.compile(r"(?m)^\s*\d+[.)]\s")):
            tapa = rx.sub(lambda m: " " * len(m.group(0)), tapa)
        numeros_alvo = set(re.findall(r"\d+", alvo))
        fora += [m.group(0) for m in _NUMERO_COM_PONTOS.finditer(tapa) if not _citada(m.group(0), alvo)]
        for m in re.finditer(r"(?<![\w.,])\d+(?![\w.,]\d)", tapa):
            chave = re.search(r"([^\W\d_]\w*)\s*([=:]?)\s*$", tapa[:m.start()])
            k = chave.group(1).lower() if chave else ""
            if k and k not in _MOLDURA_DA_RESPOSTA and (chave.group(2) or (k in info["conteudo"]
                                                                          and k not in info["livres"])):
                if not re.search(rf"(?<!\w){re.escape(k)}\s*[=:]?\s*{m.group(0)}(?!\d)", alvo, re.I):
                    fora.append(f"{chave.group(1)} {m.group(0)}")
            elif m.start() >= inicio and m.group(0) not in numeros_alvo and not _UNIDADE_CONTAVEL.match(tapa, m.end()):
                fora.append(m.group(0))
    return fora


def _linhas_com(texto: str, termo: str) -> set:
    t, s = _sem_marcas(texto), _sem_marcas(termo)
    return {i for i, ln in enumerate(t.split("\n"), 1) if s in ln}


def _toks(texto: str) -> set:
    return {w.lower() for w in re.findall(r"\w+", _sem_marcas(texto))}


def _o_que_explica(ob: dict, fonte) -> dict:
    """O que pode aparecer na parte afirmada: tokens do conteúdo ENVOLVIDO
    (só as linhas com o termo; só as linhas alteradas), linhas citáveis
    literalmente, contagens e números de linha verificados."""
    op, col = ob["op"], ob["column"]
    nomes = _toks(ob["source"] + " " + (col if op in ("igual", "diferencas") else ""))
    info = {"toks": nomes, "parcial": set(), "linhas_inteiras": [], "moldura": set(), "sem": set(),
            "contagens": set(), "linhas": set(), "texto": "", "ultima": 0,
            "citavel": _sem_marcas(fonte) if isinstance(fonte, str) else "",
            "ficheiros": {ob["source"]} | ({col} if op in ("igual", "diferencas") else set())}
    if op == "linhas":
        n, alt, _ = _linhas(fonte)
        n = int(n)
        info.update(wc=n if alt is None else alt, contagens={n}, por_unidade={"linhas": {n}}, linhas=set(range(1, n + 1)), ultima=n,
                    moldura={"vazio", "vazia", "empty"} if n == 0 else set())
    elif op in ("ocorrencias", "linhas_com", "contem"):
        occ, lin, _ = _ocorrencias(fonte, col)
        com = _linhas_com(fonte, col)
        envolvidas = [ln for i, ln in enumerate(_sem_marcas(fonte).split("\n"), 1) if i in com]
        info.update(toks=nomes | _toks(col) | _toks("\n".join(envolvidas)), linhas_inteiras=envolvidas,
                    contagens={occ} if op in ("ocorrencias", "contem") else {lin}, linhas=com,
                    por_unidade={"vezes": {occ}, "linhas": {lin}},
                    # «em linhas diferentes» não é uma contagem verificada
                    sem={"diferente", "diferentes", "different", "diferem", "difere", "differ", "differs"},
                    texto="\n".join(envolvidas), ultima=_n_linhas(_sem_marcas(fonte)))
        todas = _sem_marcas(fonte).split("\n")

        def onde(c):
            ns = {int(m.group(2)) for m in _CITACAO_COM_LINHA.finditer(c)} | _refs_de_linha(c, info["ultima"])
            return (todas[min(ns) - 1] if 1 <= min(ns) <= len(todas) else "") if len(ns) == 1 else None
        info.update(onde=onde, conteudo=_toks(fonte), livres=nomes | _toks(col))
    elif op in ("igual", "diferencas"):
        a, b = fonte
        la, lb = a.replace("\r\n", "\n").split("\n"), b.replace("\r\n", "\n").split("\n")
        alt_a, alt_b, num, blocos = [], [], set(), 0
        for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, la, lb, autojunk=False).get_opcodes():
            if tag != "equal":
                blocos += 1
                alt_a += la[i1:i2]
                alt_b += lb[j1:j2]
                num |= set(range(i1 + 1, i2 + 1)) | set(range(j1 + 1, j2 + 1))
        alteradas = alt_a + alt_b
        moldura = (set(_FRAME_DIFERENCA) - _PALAVRAS_DE_CAIXA - set(_ORDINAL)
                   - {"última", "last", "dois", "duas", "two", "três", "three"})
        if alt_a and len(alt_a) == len(alt_b) and all(x != y and x.lower() == y.lower()
                                                      for x, y in zip(alt_a, alt_b)):
            moldura |= _PALAVRAS_DE_CAIXA            # «diferem na capitalização» é verdade
        if a != b and _normalizado(a) == _normalizado(b):
            moldura |= _PALAVRAS_DE_ESPACO           # «diferem só em espaços» é verdade
        n = max(_n_linhas(a), _n_linhas(b))
        info.update(par=True, citavel=a + "\n" + b, toks=nomes | _toks("\n".join(alteradas)), parcial=_toks(a + "\n" + b),
                    linhas_inteiras=[ln for ln in alteradas if ln.strip()], moldura=moldura,
                    linhas=num if a != b else set(range(1, n + 1)), texto="\n".join(alteradas), ultima=n,
                    # «uma diferença»: só quando blocos e linhas alteradas coincidem
                    contagens={blocos} if blocos and blocos == max(len(alt_a), len(alt_b)) else set())
        lados = {"a": la, "b": lb}
        nomes_l = {"a": {ob["source"], ob["source"].rsplit("/", 1)[-1]}, "b": {col, col.rsplit("/", 1)[-1]}}

        def onde(c):
            cits = [(m.group(1), int(m.group(2))) for m in _CITACAO_COM_LINHA.finditer(c)]
            refs = _refs_de_linha(c, info["ultima"])
            resto = _CITACAO_COM_LINHA.sub(" ", c)
            nomeados = {x for x, ns in nomes_l.items() if any(re.search(_palavra(n), resto) for n in ns)}
            if cits:
                x = [k for k, ns in nomes_l.items() if cits[0][0] in ns]
                if len(cits) != 1 or refs or len(x) != 1:
                    return None
                sel = [(x[0], cits[0][1])]
            elif len(refs) == 1:
                sel = [(x, min(refs)) for x in sorted(nomeados or {"a", "b"})]
            elif not refs and len(nomeados) == 1:
                return "\n".join(lados[min(nomeados)])
            else:
                return None
            return "\n".join(lados[x][n - 1] for x, n in sel if 1 <= n <= len(lados[x]))
        info.update(onde=onde, conteudo=_toks(a + "\n" + b), livres=nomes)
    elif op == "lista":
        achados = [(rel, i, ln) for rel, texto in fonte if texto is not None
                   for i, ln in enumerate(_sem_marcas(texto).split("\n"), 1) if _sem_marcas(col) in ln]
        por_ficheiro = {}
        for rel, _, _ in achados:
            por_ficheiro[rel] = por_ficheiro.get(rel, 0) + 1
        linhas_txt = "\n".join(ln for _, _, ln in achados)
        # «um em a.py e outro em b.py» (o «outro» sem ficheiro é recusado em _lista_result)
        info.update(toks=nomes | _toks(col) | _toks(linhas_txt) | _toks(" ".join(
                        rel.replace("/", " ") for rel, _ in fonte)),
                    linhas_inteiras=[ln for _, _, ln in achados],
                    moldura={"outro", "outra", "another", "other"},
                    # «ambos os ficheiros têm TODO» não foi verificado
                    sem={"ambos", "ambas", "both"},
                    contagens={0, len(achados), *por_ficheiro.values()} | {
                        int(x) for _, _, ln in achados for x in re.findall(r"\d+", ln)},
                    # «em 3 ficheiros»: só o número de ficheiros com ocorrências
                    por_unidade={"ficheiros": {len(por_ficheiro)}, "*": {0, len(achados), *por_ficheiro.values()}},
                    linhas={i for _, i, _ in achados}, texto=linhas_txt)
        texto_de = {rel: _sem_marcas(t).split("\n") for rel, t in fonte if t is not None}
        info["citavel"] = "\n".join("\n".join(x) for x in texto_de.values())
        rels = list(texto_de)
        info["ficheiros"] |= set(rels)

        def onde(c):
            cits = [(m.group(1), int(m.group(2))) for m in _CITACAO_COM_LINHA.finditer(c)]
            resto = _CITACAO_COM_LINHA.sub(" ", c)
            refs = _refs_de_linha(resto)
            if cits:
                rel = [x for x in rels if cits[0][0] in _sufixos(x, rels)]
                if len(cits) != 1 or refs or len(rel) != 1:
                    return None
                rel, n = rel[0], cits[0][1]
            else:
                rel = [x for x in rels if any(re.search(r"(?<![\w./-]){}(?![\w-])".format(re.escape(k)), resto)
                                              for k in _sufixos(x, rels))]
                if len(rel) != 1 or len(refs) > 1:
                    return None
                rel = rel[0]
                if not refs:     # só o ficheiro: as linhas dele com o termo
                    return "\n".join(ln for ln in texto_de[rel] if _sem_marcas(col) in ln)
                n = min(refs)
            return texto_de[rel][n - 1] if 1 <= n <= len(texto_de[rel]) else ""
        info.update(onde=onde, conteudo=_toks(linhas_txt), livres=info["toks"] - _toks(linhas_txt) | _toks(col))
    return info


def file_qa_result(ob: dict, fonte, resposta: str) -> tuple:
    """`(veredicto, detalhe)` tri-estado. `fonte`: o texto da fonte; para
    igual/diferencas o par (texto_a, texto_b); para lista [(rel, texto|None)].
    Só a parte afirmada conta, e um veredicto exige-a inteira explicada."""
    afirmado = _ordinais_de_linha(_afirmado(resposta))
    ok, det = _veredicto(ob, fonte, afirmado)
    if ok is None:
        return ok, det
    # numa refutação o número errado É a afirmação refutada
    info = _o_que_explica(ob, fonte)
    fora = _por_explicar(afirmado, info, numeros=ok is True) + (_amarracoes(afirmado, info) if ok else [])
    if fora:
        return None, f"{det}; mas a resposta afirma o que não foi verificado: {fora[:6]}"
    return ok, det


def _veredicto(ob: dict, fonte, resposta: str) -> tuple:
    op, col = ob["op"], ob["column"]
    if op == "linhas":
        esperado, alt, det = _linhas(fonte)
        if esperado is None:
            return None, det
        return _veredicto_de_contagem(esperado, {alt} if alt is not None else set(), det,
                                      resposta, r"(?:linhas?|lines?)", fonte=ob["source"])
    if op in ("igual", "diferencas"):
        return _igualdade_result(op, fonte[0], fonte[1], ob["source"], col, resposta,
                                 _polaridade(ob.get("text", "")))
    if op == "contem":
        return _contem_result(fonte, col, resposta, ob["source"])
    if op in ("ocorrencias", "linhas_com"):
        if re.search(r"\d", col):
            return None, f"{op}({col!r}) indecidível: termo numérico confunde-se com a contagem"
        occ, lin, ambiguo = _ocorrencias(fonte, col)
        if ambiguo:
            return None, f"{op}({col!r}) indecidível: outra caixa ou parte de palavra muda a contagem"
        esperado, alt = (occ, lin) if op == "ocorrencias" else (lin, occ)
        det = f"{op}({col!r}) = {esperado}" + (f" (alternativa {alt})" if alt != esperado else "")
        unidade = (r"(?:vez|vezes|times?|ocorr[êe]ncias?|occurrences?|matches)" if op == "ocorrencias"
                   else r"(?:linhas?|lines?)")
        return _veredicto_de_contagem(Decimal(esperado), {Decimal(alt)} - {Decimal(esperado)}, det,
                                      _sem_marcas(resposta or ""), unidade, retirar=(_sem_marcas(col),),
                                      fonte=ob["source"])
    if op == "lista":
        return _lista_result(fonte, col, resposta)
    if op == "existe":
        return _existe_result(fonte, ob["source"], resposta)
    raise ValueError(f"operação de ficheiro desconhecida: {op!r}")
