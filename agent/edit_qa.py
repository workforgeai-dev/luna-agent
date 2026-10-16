"""Edições dirigidas a um ficheiro que já existe (bench opevo: payload_fix, ops_config).

Duas metades separadas. `edit_obligations` INTERPRETA o pedido, só em formas
fechadas e só quando o pedido inteiro é essa edição: «o campo 'nmae' deve ser
'name'», «muda 'X' para 'Y' em a.py», «a porta mal configurada; corrige-a para
8080», «muda a porta de 80 para 8080 em c.ini», com ou sem «sem mexer no resto».
Qualquer outra coisa no pedido (outro verbo, outro ficheiro, outra edição) dá
[] e a task fica com as guardas de sempre (INCOMPLETE): uma edição provada ao
lado de uma obrigação que ninguém verifica seria uma conclusão falsa.

`edit_result` PROVA, contra os bytes do ficheiro antes do 1.º passo: recalcula
o esperado a partir do original e compara-o com o ficheiro guardado no fim.
True só com a alteração pedida no sítio certo e nada mais mudado (ou, sem
«sem mexer no resto», nada mais mudado de todo: outras mudanças não se
refutam, ficam sem veredicto). False só com prova determinística de que a
alteração não foi feita ou foi feita mal. Tudo o resto é None.

Regex lineares (invariante de 2026-10-13, `tests/test_regex_linear.py`):
repetições limitadas e classes sem sobreposição em repetição aninhada."""
from __future__ import annotations

import configparser
import difflib
import re
import unicodedata

# Valor citado: o par de aspas fecha com o seu par, numa linha, até 100 caracteres
_Q = (r"(?:'[^'\n]{1,100}'|\"[^\"\n]{1,100}\"|«[^«»\n]{1,100}»|“[^“”\n]{1,100}”|"
      r"`[^`\n]{1,100}`|‘[^‘’\n]{1,100}’)")
# Valor nu: sem ponto final colado («para 8080.»)
_NU = r"[\w:/+-](?:[\w.:/+-]{0,98}[\w:/+-])?"
_FIM = r"(?=[\s,;:!?)]|\.(?:\s|$)|$)"
_FICHEIRO = r"[\w\u0300-\u036f][\w\u0300-\u036f.\-/]{0,200}\.\w{1,10}"
_ROTULO = (r"(?:campo|chave|nome|valor|vari[áa]vel|identificador|texto|palavra|string|"
           r"field|key|name|value|variable|identifier|word|text)")
_DEVE_SER = r"(?:deve(?:ria)?\s+ser|tem\s+de\s+ser|passa\s+a\s+ser|should\s+be|must\s+be)"
_EM_FICHEIRO = rf"(?:\s+(?:em|no|na|de|d[oa]|in|of)\s+(?:(?:o|a|the)\s+)?(?:(?:ficheiro|arquivo|file)\s+)?{_FICHEIRO})"
_PROP = r"(?!(?:it|this|that|isso|isto|aquilo)\b)[^\W\d_][\w.-]{0,63}"

_RENOMEIA_DEVE = re.compile(
    rf"\b(?:(?:o|a|the)\s+)?(?:{_ROTULO}\s+)?(?P<old>{_Q}){_EM_FICHEIRO}?\s+{_DEVE_SER}\s+(?P<new>{_Q})", re.I)
_RENOMEIA_VERBO = re.compile(
    r"\b(?:muda|mude|altera|altere|troca|troque|substitui|substitua|renomeia|renomeie|corrige|"
    r"corrija|change|replace|rename|fix)\s+(?:(?:o|a|the)\s+)?"
    rf"(?:{_ROTULO}\s+)?(?P<old>{_Q}){_EM_FICHEIRO}?\s+(?:para|por|to|with|into)\s+(?P<new>{_Q})", re.I)
_DEFINE_VERBO = re.compile(
    r"\b(?:muda|mude|altera|altere|corrige|corrija|define|defina|configura|configure|ajusta|ajuste|"
    r"p[õo]e|ponha|coloca|coloque|set|change|fix)\s+(?:(?:o|a|the)\s+)?"
    r"(?:(?:op[çc][ãa]o|chave|par[âa]metro|defini[çc][ãa]o|valor\s+d[aeo]|option|key|setting|"
    r"parameter|value\s+of)\s+)?"
    rf"(?P<prop>{_PROP}){_EM_FICHEIRO}?(?:\s+(?:de|from)\s+(?P<de>{_Q}|{_NU}))?"
    rf"{_EM_FICHEIRO}?\s+(?:para|to)\s+(?P<val>{_Q}|{_NU}){_FIM}", re.I)
_DEFINE_DEVE = re.compile(
    rf"\b(?:o|a|the)\s+(?P<prop>{_PROP}){_EM_FICHEIRO}?\s+{_DEVE_SER}\s+(?P<val>{_Q}|{_NU}){_FIM}", re.I)
# anáfora: «a porta (está) mal configurada; corrige-a para 8080»
_DEFEITO = re.compile(
    rf"\b(?P<art>o|a|the)\s+(?P<prop>{_PROP})\s+(?:(?:est[áa]|anda|ficou|is)\s+)?"
    r"(?:mal\s+configurad[oa]|errad[oa]|incorrect[oa]|inv[áa]lid[oa]|wrong|misconfigured|incorrect)\b", re.I)
_CLITICO = re.compile(
    r"\b(?:corrige|corrija|muda|mude|altera|altere|p[õo]e|ponha|define|defina|ajusta|ajuste)-"
    rf"(?P<cl>o|a|lo|la)\s+(?:para|como)\s+(?P<val>{_Q}|{_NU}){_FIM}"
    rf"|\b(?:fix|set|change)\s+it\s+to\s+(?P<val_en>{_Q}|{_NU}){_FIM}", re.I)
_MANTER_RESTO = re.compile(
    r"\b(?:sem\s+(?:mexer|tocar|alterar|mudar|modificar)\s+(?:(?:em|n[oa]s?)\s+)?"
    r"(?:mais\s+nada|nada\s+mais|o\s+resto|resto|o\s+restante|restante)"
    r"|mant[ée]m\s+(?:o\s+resto|tudo\s+o\s+resto)|deixa\s+o\s+resto\s+(?:igual|como\s+est[áa])"
    r"|without\s+(?:changing|touching|modifying)\s+anything\s+else"
    r"|leave\s+(?:everything\s+else|the\s+rest)(?:\s+(?:as\s+is|unchanged|alone))?)\b", re.I)
_NEGADO = re.compile(r"\b(?:n[ãa]o|nunca|jamais|nem|never|don'?t|do\s+not)\s+(?:\w+\s+){0,2}$", re.I)
# Enquadramento que não acrescenta obrigação: «corrige o payload JSON em app.py:»
# (só à cabeça do pedido, objecto num vocabulário fechado de substantivos e
# terminado em «:»; verifier 2026-10-16: com «até 4 palavras quaisquer» o
# enquadramento engolia «corrige o bug e adiciona testes em app.py:»),
# «o config.ini tem …», «em app.py», cortesia.
_OBJECTO_DO_ENQUADRAMENTO = (r"(?:payload|json|dicion[áa]rio|dict|objec?to|object|c[óo]digo|code|"
                             r"ficheiro|arquivo|file|configura[çc][ãa]o|config|configuration)")
_ENQUADRAMENTO = (
    re.compile(r"^\s*(?:corrige|corrija|altera|altere|muda|mude|edita|edite|atualiza|actualiza|"
               rf"fix|edit|update)\s+(?:(?:o|a|os|as|the)\s+)?(?:{_OBJECTO_DO_ENQUADRAMENTO}\s+){{0,3}}"
               rf"(?:em|no|na|in)\s+(?:(?:o|a|the)\s+)?(?:(?:ficheiro|arquivo|file)\s+)?{_FICHEIRO}\s*:", re.I),
    re.compile(rf"\b(?:(?:o|a|the)\s+)?(?:(?:ficheiro|arquivo|file)\s+)?{_FICHEIRO}\s+(?:tem|has)\b", re.I),
    re.compile(rf"\b(?:em|no|na|in)\s+(?:(?:o|a|the)\s+)?(?:(?:ficheiro|arquivo|file)\s+)?{_FICHEIRO}", re.I),
    re.compile(r"\b(?:por\s+favor|please|e|and)\b", re.I),
)
_SOBRA_VAZIA = re.compile(r"[\s.,;:!\-–—]*")

# Glossário fechado propriedade em português -> chave de configuração
_GLOSSARIO = {"porta": ("port",), "anfitriao": ("host",), "utilizador": ("user", "username"),
              "usuario": ("user", "username"), "nome": ("name",), "endereco": ("address", "host")}
_EXT_TEXTO = frozenset({"md", "markdown", "rst", "adoc", "txt", "csv", "tsv", "json", "yaml", "yml",
                        "toml", "ini", "xml", "html", "htm", "py", "sh", "sql"})
_EXT_CHAVE_VALOR = frozenset({"ini"})


def _sem_aspas(v: str) -> str:
    return v[1:-1] if len(v) >= 2 and v[0] in "'\"«“`‘" else v


def _fold(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s.casefold()) if not unicodedata.combining(c))


def keys_for(prop: str) -> tuple[str, ...]:
    """As chaves de configuração que uma propriedade nomeada no pedido designa."""
    p = _fold(prop)
    return tuple(dict.fromkeys((p, *_GLOSSARIO.get(p, ()))))


def edit_obligations(texto: str) -> list[dict]:
    """A edição pedida, em forma fechada, ou []. Uma só, sobre um só ficheiro
    nomeado, e o pedido sem mais nada. `op`: «rename» (valor citado -> valor
    citado, qualquer ficheiro de texto) ou «set» (chave de um .ini -> valor)."""
    from .executive import named_files
    texto = texto or ""
    ficheiros = named_files(texto)
    if len(ficheiros) != 1:
        return []
    alvo = ficheiros[0]
    ext = alvo.rsplit(".", 1)[-1].lower()
    # `named_files` corta «../», «/» e «~/» à frente: o nome tem de aparecer sem
    # prefixo de caminho colado, senão é outro ficheiro (fora do workspace)
    if (".." in alvo.split("/") or ext not in _EXT_TEXTO
            or not re.search(rf"(?<![\w./~\\-]){re.escape(alvo)}", texto)):
        return []
    # «em "my app.py"»: `named_files` lê só «app.py», que seria outro ficheiro
    if any(alvo in _sem_aspas(q.group(0)) and _sem_aspas(q.group(0)) != alvo
           for q in re.finditer(_Q, texto)):
        return []
    achados = []
    for rx in (_RENOMEIA_DEVE, _RENOMEIA_VERBO):
        for m in rx.finditer(texto):
            achados.append(({"op": "rename", "old": _sem_aspas(m.group("old")),
                             "new": _sem_aspas(m.group("new"))}, [m.span()]))
    for rx in (_DEFINE_VERBO, _DEFINE_DEVE):
        for m in rx.finditer(texto):
            de = m.groupdict().get("de")
            achados.append(({"op": "set", "prop": m.group("prop"), "new": _sem_aspas(m.group("val")),
                             "old": _sem_aspas(de) if de else None}, [m.span()]))
    defeitos, cliticos = list(_DEFEITO.finditer(texto)), list(_CLITICO.finditer(texto))
    if len(defeitos) == 1 and len(cliticos) == 1 and cliticos[0].start() > defeitos[0].end():
        d, c = defeitos[0], cliticos[0]
        cl = (c.group("cl") or "").lower()
        concorda = (c.group("val_en") is not None and d.group("art").lower() == "the") or (
            d.group("art").lower() in ("o", "a") and cl[-1:] == d.group("art").lower())
        if concorda:
            achados.append(({"op": "set", "prop": d.group("prop"), "old": None,
                             "new": _sem_aspas(c.group("val") or c.group("val_en"))},
                            [d.span(), c.span()]))
    if len(achados) != 1:
        return []
    ob, spans = achados[0]
    if any(_NEGADO.search(texto[:s[0]]) for s in spans):
        return []
    if ob["op"] == "set" and ext not in _EXT_CHAVE_VALOR:
        return []
    if not ob["new"] or ob["new"] == ob.get("old") or (ob["op"] == "rename" and ob["old"] == ob["new"]):
        return []
    if any(ch in ob["new"] + (ob.get("old") or "") for ch in "\r\n\x00"):
        return []
    manter = list(_MANTER_RESTO.finditer(texto))
    # o resto do pedido tem de ser só enquadramento: nada de outra obrigação
    sobra = list(texto)
    for a, b in [*spans, *(m.span() for m in manter)]:
        sobra[a:b] = " " * (b - a)
    sobra = "".join(sobra)
    for rx in _ENQUADRAMENTO:
        sobra = rx.sub(" ", sobra)
    if not _SOBRA_VAZIA.fullmatch(sobra):
        return []
    return [{"target": alvo, **ob, "keep_rest": bool(manter),
             "text": texto[min(s[0] for s in spans):max(s[1] for s in spans)], "spans": spans}]


def describe(ob: dict) -> str:
    if ob["op"] == "rename":
        d = f"«{ob['old']}» passa a «{ob['new']}»"
    else:
        d = f"{ob['prop']}{' de «' + ob['old'] + '»' if ob.get('old') else ''} para «{ob['new']}»"
    return d + (", sem mexer no resto" if ob.get("keep_rest") else "")


# --------------------------------------------------------------------------- prova

# blocos Unicode de marcas combinantes (não são `\w` para o `re`)
_COMBINANTES = "\u0300-\u036f\u1ab0-\u1aff\u1dc0-\u1dff\u20d0-\u20ff\ufe20-\ufe2f"
# tecto do alinhamento por linhas (sec-review 2026-10-16: o SequenceMatcher é
# quadrático e o ficheiro do fim é escrito pelo LLM; acima disto, sem veredicto)
_MAX_ALINHAMENTO = 1_000_000

def _token(s: str) -> re.Pattern:
    """Ocorrência do valor como unidade: sem letra/dígito colado nas pontas
    que são alfanuméricas («nmae» não casa em «nmaes»). As marcas combinantes
    contam como parte da palavra: em NFD «cafe» não casa em «café»."""
    a = rf"(?<![\w{_COMBINANTES}])" if re.match(r"\w", s) else ""
    b = rf"(?![\w{_COMBINANTES}])" if re.search(r"\w$", s) else ""
    return re.compile(a + re.escape(s) + b)


def _resto_igual(antes: list, depois: list, i: int, j: int) -> bool:
    return antes[:i] + antes[i + 1:] == depois[:j] + depois[j + 1:]


def _so_finais_de_linha(antes: list, depois: list, i: int, j: int) -> bool:
    norm = lambda ls: [ln.rstrip("\r\n") for ln in ls]
    return _resto_igual(norm(antes), norm(depois), i, j)


def _linha_correspondente(antes: list, depois: list, i: int):
    """O índice em `depois` da linha `i` de `antes`: «igual» (mesma linha),
    «troca» (bloco substituído do mesmo tamanho), ou None (fundida, partida,
    apagada: não se sabe qual é)."""
    if len(antes) == len(depois):
        if antes[:i] == depois[:i] and antes[i + 1:] == depois[i + 1:]:
            return ("igual" if antes[i] == depois[i] else "troca"), i
    if len(antes) * len(depois) > _MAX_ALINHAMENTO:
        return None, None
    sm = difflib.SequenceMatcher(None, antes, depois, autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if i1 <= i < i2:
            if tag == "equal":
                return "igual", j1 + (i - i1)
            if tag == "replace" and i2 - i1 == j2 - j1:
                return "troca", j1 + (i - i1)
            return None, None
    return None, None


def _decide_resto(ob, antes, depois, i, j, prova: str, so_eol: bool = False):
    if _resto_igual(antes, depois, i, j) and not so_eol:
        return True, prova
    if ob.get("keep_rest") and not _so_finais_de_linha(antes, depois, i, j):
        return False, prova + "; mas há alterações fora do pedido («sem mexer no resto»)"
    return None, prova + "; e há outras alterações no ficheiro (não pedidas nem proibidas, ou só finais de linha)"


def _rename(ob, antes_t: str, depois_t: str):
    old, new = _token(ob["old"]), _token(ob["new"])
    n = len(old.findall(antes_t))
    if n == 0:
        return None, f"«{ob['old']}» não existia no ficheiro antes da task"
    if not new.search(depois_t):
        return False, f"«{ob['new']}» não aparece no ficheiro no fim"
    if n > 1:
        return None, f"«{ob['old']}» tinha {n} ocorrências antes da task: qual era a pedida não se decide"
    if antes_t == depois_t:
        return False, "ficheiro inalterado: a edição pedida não foi feita"
    antes, depois = antes_t.splitlines(keepends=True), depois_t.splitlines(keepends=True)
    i = next(k for k, ln in enumerate(antes) if old.search(ln))
    esperado = old.sub(lambda _m: ob["new"], antes[i])
    tipo, j = _linha_correspondente(antes, depois, i)
    if tipo == "igual":
        return False, f"a linha {i + 1} ainda tem «{ob['old']}» (não foi alterada)"
    if tipo is None:
        return None, f"a linha {i + 1} foi apagada, partida ou fundida: não se decide"
    if depois[j].rstrip("\r\n") == esperado.rstrip("\r\n"):
        return _decide_resto(ob, antes, depois, i, j, f"linha {i + 1}: «{ob['old']}» -> «{ob['new']}»",
                             so_eol=depois[j] != esperado)
    if old.search(depois[j]):
        return False, f"a linha {i + 1} ainda tem «{ob['old']}»"
    if not new.search(depois[j]):
        return False, f"a linha {i + 1} mudou sem «{ob['new']}»: {depois[j].strip()[:80]!r}"
    if ob.get("keep_rest"):
        return False, f"a linha {i + 1} tem mais alterações do que «{ob['old']}» -> «{ob['new']}»"
    return None, f"a linha {i + 1} tem «{ob['new']}» e outras alterações não pedidas"


# o SECTCRE do configparser
_SECCAO = re.compile(r"\[(?P<header>.+)\]")
_LINHA_KV = re.compile(r"(?P<k>[^=:\s\[#;][^=:]{0,200}?)\s*[=:]\s*(?P<v>.*?)\s*$")


def _entradas_ini(texto: str, chaves: tuple):
    """([(índice da linha, secção, chave, valor)], motivo) das atribuições com
    uma das chaves. Motivo «ilegível» se o configparser não lê o ficheiro;
    «desalinhado» se a leitura por linhas não dá as mesmas chaves e valores
    que o configparser (chave indentada, valor em várias linhas, quebras de
    linha que não são \n, cabeçalho que só ele lê): aí não se sabe a linha.
    Sem secção DEFAULT especial: é uma secção como as outras."""
    cp = configparser.RawConfigParser(strict=False, interpolation=None, allow_no_value=True,
                                      inline_comment_prefixes=None, comment_prefixes=("#", ";"),
                                      default_section="\x00")
    cp.optionxform = str
    try:
        cp.read_string(texto)
    except configparser.Error:
        return [], "ilegível"
    out, seccao = [], None
    for k, ln in enumerate(texto.splitlines()):
        s = ln.strip()
        if not s or s[0] in "#;":
            continue
        m = _SECCAO.match(s)
        if m:
            seccao = m.group("header")
            continue
        m = _LINHA_KV.match(ln)
        if m and _fold(m.group("k").strip()) in chaves:
            out.append((k, seccao, m.group("k").strip(), m.group("v")))
    linhas = {(sec, ch): v for _, sec, ch, v in out}
    do_cp = {(sec, ch): cp.get(sec, ch) for sec in cp.sections() for ch in cp.options(sec)
             if _fold(ch) in chaves}
    if linhas != do_cp:
        return [], "desalinhado"
    return out, ""


def _set_ini(ob, antes_t: str, depois_t: str):
    chaves = keys_for(ob["prop"])
    (ea, ma), (ed, md) = _entradas_ini(antes_t, chaves), _entradas_ini(depois_t, chaves)
    if ma:
        return None, ("o ficheiro original não se lê como .ini" if ma == "ilegível" else
                      "o original tem linhas que o configparser lê de outra forma (indentação, "
                      "continuação, quebras de linha): não se decide")
    if md == "ilegível":
        return False, "o ficheiro no fim já não se lê como .ini"
    if md:
        return None, "o ficheiro no fim tem linhas que o configparser lê de outra forma: não se decide"
    if len(ea) != 1:
        return None, (f"nenhuma chave {'/'.join(chaves)} no ficheiro antes da task" if not ea else
                      f"{len(ea)} atribuições de {'/'.join(chaves)} antes da task: qual era a pedida não se decide")
    i, seccao, chave, valor_antes = ea[0]
    if ob.get("old") is not None and valor_antes != ob["old"]:
        return None, f"o valor anterior era «{valor_antes}», não «{ob['old']}» como o pedido diz"
    if "%(" in valor_antes or "${" in valor_antes or re.search(r"\s[;#]", valor_antes):
        return None, f"{chave} = {valor_antes!r}: interpolação ou comentário em linha, não se decide"
    if valor_antes == ob["new"]:
        return None, f"{chave} já valia «{valor_antes}» antes da task"
    if antes_t == depois_t:
        return False, "ficheiro inalterado: a edição pedida não foi feita"
    na_seccao = [e for e in ed if e[1] == seccao and _fold(e[2]) == _fold(chave)]
    if not na_seccao:
        return False, f"a chave {chave} em [{seccao}] desapareceu"
    if len(na_seccao) > 1:
        return None, f"a chave {chave} aparece {len(na_seccao)} vezes em [{seccao}] no fim"
    j, _, _, valor = na_seccao[0]
    if valor != ob["new"]:
        if valor.startswith(ob["new"]) and re.match(r"\s*[;#]", valor[len(ob["new"]):]) \
                or _sem_aspas(valor) == ob["new"]:
            return None, f"{chave} = {valor!r}: valor com comentário ou aspas, não se decide"
        return False, f"{chave} em [{seccao}] vale «{valor}» no fim, não «{ob['new']}»"
    antes, depois = antes_t.splitlines(keepends=True), depois_t.splitlines(keepends=True)
    ok, det = _decide_resto(ob, antes, depois, i, j, f"{chave} em [{seccao}]: «{valor_antes}» -> «{valor}»")
    if ok and j != i:
        return None, det + f"; mas a linha da chave passou de {i + 1} para {j + 1}"
    return ok, det


def edit_result(ob: dict, antes: bytes, depois: bytes) -> tuple:
    """(True|False|None, detalhe): a edição pedida contra o ficheiro antes da
    task e o ficheiro guardado no fim (bytes)."""
    try:
        antes_t, depois_t = antes.decode("utf-8"), depois.decode("utf-8")
    except UnicodeDecodeError:
        return None, "não é texto UTF-8"
    if antes_t.startswith("\ufeff") != depois_t.startswith("\ufeff"):
        return None, "BOM UTF-8 acrescentado ou retirado"
    return (_rename if ob["op"] == "rename" else _set_ini)(ob, antes_t, depois_t)
