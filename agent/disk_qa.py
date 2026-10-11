"""Prova positiva para perguntas sobre o espaço em disco de uma partição
nomeada («quanto espaço em disco está a ser usado na partição /home?»).

Mesma arquitectura do `file_qa`: obrigação do pedido → evidência (statvfs
antes do 1.º passo, como âncora, e no fecho) → validação tri-estado da
parte AFIRMADA da resposta → gate. True prova; False refuta (um valor
rotulado, numa frase limpa sobre a partição, fora de todas as leituras
possíveis); None é indecidível (INCOMPLETE). Vocabulário fechado: o que a
resposta afirma além dos números da partição (pastas, utilizadores,
dispositivo, comparações) não foi verificado e impede a prova.

O statvfs dá os números do SISTEMA DE FICHEIROS: só há obrigação para um
ponto de montagem, ou quando o pedido diz «partição/volume/…» antes do
caminho. «quanto ocupa /home/x» é uma pergunta de `du`, sem verificador."""
from __future__ import annotations

import math
import os
import re

from .file_qa import _afirmado

OPERACOES = frozenset({"disco"})

# rótulos: «por usar», «para uso» são o LIVRE (antes do «usar»/«uso» do usado)
_LIVRE = (r"por\s+(?:usar|utilizar|ocupar)|para\s+(?:uso|usar|utilizar)|for\s+use|to\s+use|"
          r"livres?|dispon[íi]ve(?:l|is)|restantes?|sobra|sobram|sobrando|sobrou|resta|restam|free|"
          r"available|avail|remaining|left|unused")
_USADO = (r"usad[oa]s?|utilizad[oa]s?|ocupad[oa]s?|em\s+uso|usar|utilizar|ocupar|usa|usam|utiliza|"
          r"utilizam|ocupa|ocupam|utiliza[çc][ãa]o|ocupa[çc][ãa]o|uso|use|used|in\s+use|usage|using|uses|"
          r"occupied|taken|consum\w+|chei[oa]|full")
_TOTAL = r"total|totais|tamanho|capacidade|size|capacity"
_ROTULO = re.compile(rf"(?<!\w)(?:(?P<livre>{_LIVRE})|(?P<usado>{_USADO})|(?P<total>{_TOTAL}))(?!\w)", re.I)

# o pedido: palavra de espaço, ponto de montagem (ou «partição X»), pergunta
# de VALOR, sem ordem de acção
_ESPACO = re.compile(r"\b(?:espa[çc]o|disco|disk|space|storage|armazenamento|ocupa[çc][ãa]o|ocupad\w*|"
                     r"usad\w*|livres?|free|full|chei[oa]|uso|usage|percentagem|parti[çc][ãa]o|partition|"
                     r"volume)\b", re.I)
_CAMINHO_PEDIDO = re.compile(r"(?<![\w/~.$])`?(?P<p>/(?:[\w\-]+(?:\.[\w\-]+)*/?)*)`?(?![\w/])")
_PARTICAO = re.compile(r"(?:parti[çc][ãa]o|ponto\s+de\s+montagem|volume|partition|mount(?:\s+point)?|"
                       r"filesystem|sistema\s+de\s+ficheiros)\s+`?$", re.I)
_PERGUNTA = re.compile(r"\b(?:quant[oa]s?|qual|quais|how\s+much|how\s+full|what|which|mostra|"
                       r"diz(?:-me)?|indica|reporta|verifica|check|show|tell|report)\b", re.I)
# tudo-ou-nada, como o `file_qa`: fora da pergunta, do caminho e dos rótulos,
# só moldura. Uma ordem («apaga…»), um consumidor («o docker»), uma hipótese
# («ficaria»), outro tempo («ontem»), outra máquina («no servidor»), inodes ou
# uma segunda pergunta deixam o pedido sem obrigação (sem verificador)
_MOLDURA_DO_PEDIDO = frozenset("""
    quanto quanta quantos quantas qual quais é são o a os as um uma de do da dos das em no na nos nas
    ao à está estão ser sendo há tem têm me diz mostra indica verifica reporta por favor atualmente
    actualmente agora neste momento espaço disco armazenamento ocupação percentagem partição partições
    volume ponto montagem sistema ficheiros e lá
    how much what which is are the of on in at there show tell me check report please currently
    now disk space storage partition volume mount point filesystem file system does do and
    percentage""".split())


# «posso usar» é o livre; fora desta forma, «posso/can I» é outra pergunta
# («can I free», «do I use»: recuperável, consumo do utilizador)
_POSSO_USAR = re.compile(r"\b(?:posso\s+(?:usar|utilizar)|can\s+(?:I\s+|we\s+)?use)\b", re.I)
# «what is using / what uses / what is consuming»: quem consome, não o df
_CONSUMIDOR = re.compile(r"\b(?:what|which|who)\b[^?.!]*\b(?:using|uses?|consum\w*|tak\w*|"
                         r"eat\w*|fill\w*|occup\w*)\b", re.I)


_UNIDADE = (r"(?P<u>%|por\s+cento|percent|(?:kilo|kibi|mega|mebi|giga|gibi|tera|tebi|peta|pebi)bytes?|"
            r"gigas?|teras?|megas?|[KMGTP]i?B|[KMGTP]i|[KMGTP]|[kmgtp]b|bytes?|B)")
_QUANTIDADE = re.compile(r"(?<![\w.,/-])(?P<n>\d{1,3}(?:[. ]\d{3})+(?![.,]?\d)|\d+(?:[.,]\d+)?)\s?"
                         + _UNIDADE + r"(?![\w])", re.I)
_CAMINHO = re.compile(r"(?<![\w/])/(?:[\w\-]+(?:\.[\w\-]+)*/?)*(?![\w])")
_SIMBOLO = re.compile(r"[<>≤≥±→≠=+]")
# a frase é sobre a partição: nomeia-a («partição», o caminho), não o «disco»
_SUJEITO = re.compile(r"\b(?:parti[çc][ãa]o|partition|volume|filesystem)\b", re.I)
_FRASES_DE_MOLDURA = re.compile(r"\b(?:sistema\s+de\s+ficheiros|file\s+system|ponto\s+de\s+montagem|"
                                r"mount\s+point|ou\s+seja|neste\s+momento)\b", re.I)

_MOLDURA = frozenset("""
    o a os as um uma uns umas de do da dos das em no na nos nas ao à aos às por pelo pela para com e
    que é são está estão ser foi tem têm há sua seu seus suas quais qual atualmente actualmente agora
    ainda cerca aproximadamente aprox perto quase correspondendo corresponde correspondem equivale
    equivalem representa representam taxa percentagem nível sendo fica ficam permanece permanecem
    partição partições montada montado disco espaço armazenamento volume resposta final resultado
    verificado resumo
    the an of in on at to for with and is are was has have there which its currently now still
    about around approximately roughly nearly almost corresponding corresponds represents rate
    percentage level being remains remain partition mounted filesystem disk space storage answer
    result verified out summary""".split())


def _e_montagem(p: str) -> bool:
    return os.path.ismount(p)


def disk_obligations(texto: str) -> list[dict]:
    """Uma obrigação por (partição, coluna pedida): `{"source", "op": "disco",
    "column": usado|livre|total|-}`. Um caminho que não é ponto de montagem
    nem vem depois de «partição/volume/…» é uma pergunta de `du` (pasta): o
    pedido todo fica sem obrigação."""
    texto = texto or ""
    resto = _ROTULO.sub(" ", _CAMINHO_PEDIDO.sub(" ", _POSSO_USAR.sub(" ", texto)))
    if (not _ESPACO.search(texto) or not _PERGUNTA.search(texto) or _CONSUMIDOR.search(texto)
            or any(w.lower() not in _MOLDURA_DO_PEDIDO for w in re.findall(r"[^\W\d_]+", resto))
            or re.search(r"\d|[~$`|&;<>]", resto)):
        return []
    fontes = []
    for frase in re.split(r"(?<=[.!?])\s+|\n+", texto):
        for m in _CAMINHO_PEDIDO.finditer(frase):
            p = m.group("p").rstrip("/") or "/"
            if p.split("/")[1] in ("dev", "proc", "sys") or not (
                    _e_montagem(p) or _PARTICAO.search(frase[:m.start()])):
                return []
            if p not in fontes:
                fontes.append(p)
    # o pedido todo é moldura, rótulos e caminhos: as colunas vêm de todo ele
    pergunta = texto
    # «posso usar» é o livre; o resto do «usar» é o usado
    sem_livre = _POSSO_USAR.sub(" ", pergunta)
    rots = {m.lastgroup for m in _ROTULO.finditer(sem_livre)}
    if _POSSO_USAR.search(pergunta):
        rots.add("livre")
    # «tamanho do espaço livre» não pede o total; «tamanho total», «capacidade» sim
    if "total" in rots and not re.search(r"\b(?:total|capacidade|capacity)\b", pergunta, re.I) and rots - {"total"}:
        rots.discard("total")
    cols = [c for c in ("usado", "livre", "total") if c in rots] or ["-"]
    return [{"source": p, "op": "disco", "column": c, "text": texto} for p in fontes for c in cols]


def disk_state(path: str) -> dict | None:
    """`{"total", "used", "avail"}` em bytes, como o `df` (used = blocos - livres
    para root; avail = livres para utilizadores), ou None se ilegível."""
    try:
        s = os.statvfs(path)
    except OSError:
        return None
    total = s.f_blocks * s.f_frsize
    return {"total": total, "used": total - s.f_bfree * s.f_frsize, "avail": s.f_bavail * s.f_frsize}


def anchor(estado: dict | None) -> str:
    return "" if not estado else f"{estado['total']}:{estado['used']}:{estado['avail']}"


def from_anchor(s: str) -> dict | None:
    try:
        t, u, a = (int(x) for x in s.split(":"))
    except (ValueError, AttributeError):
        return None
    return {"total": t, "used": u, "avail": a}


def percent_used(e: dict) -> int:
    """O `Use%` do df: arredondado para cima, sobre used + avail."""
    u, a = e["used"], e["avail"]
    return math.ceil(100 * u / (u + a)) if u + a else 0


def mount_point(path: str) -> str:
    p = os.path.realpath(path)
    while not os.path.ismount(p):
        p = os.path.dirname(p)
    return p


def _candidatos(e: dict, rotulo: str, pct: bool) -> list[float]:
    """As leituras do df: Used, Avail (o livre para utilizadores, sem os blocos
    reservados a root) e Size (ou Used + Avail)."""
    t, u, a = e["total"], e["used"], e["avail"]
    if pct:
        if not t or not u + a or rotulo == "total":
            return []
        df = percent_used(e)
        return {"usado": [df, 100 * u / t], "livre": [100 - df, 100 * a / t, 100 * a / (u + a)]}[rotulo]
    return {"usado": [u], "livre": [a], "total": [t, u + a]}[rotulo]


def _expoente(u: str) -> int | None:
    """Potência da unidade (G → 3), None para percentagem."""
    u = u.lower()
    if u in ("%", "percent") or u.startswith("por"):
        return None
    if u.startswith(("b", "byte")):
        return 0
    return "kmgtp".index(u[0]) + 1


def _binaria(u: str) -> bool:
    """«GiB», «Gi», «gibibytes»: só base 1024."""
    return bool(re.fullmatch(r"[kmgtp]ib?|\w+bibytes?", u.lower()))


def _compara(q: dict, cands: list, bases=(1024, 1000)) -> str:
    """«bate», «longe» (refuta) ou «perto» (nem uma coisa nem outra), em
    qualquer das leituras do número («1.024» é 1024 ou 1,024). Percentagem:
    bate a ±1 ponto, longe a mais de 3. Tamanho: bate a 0,5 %, ou dentro
    do arredondamento do último dígito (para baixo meio, para cima um: o
    df -h arredonda para cima) e a menos de 10 %; longe fora de 1,5
    dígitos mais 3 %."""
    if not cands:
        return "perto"
    if q["k"] is None:
        ds = [abs(v - c) for v, d in q["vs"] for c in cands]
        return ("bate" if any(abs(v - c) <= max(1.0, 10.0 ** -d) for v, d in q["vs"] for c in cands)
                else "longe" if min(ds) > 3 else "perto")
    bases = (1024,) if q["bin"] else bases
    es = [(v, 10.0 ** -d, c / b ** q["k"]) for v, d in q["vs"] for c in cands for b in bases]
    if any(abs(v - e) <= 0.005 * e or (e - u / 2 <= v <= e + u and abs(v - e) <= 0.1 * e) for v, u, e in es):
        return "bate"
    return "longe" if all(abs(v - e) > 1.5 * u + 0.03 * e for v, u, e in es) else "perto"


def _leituras(n: str) -> list[tuple[float, int]]:
    """`[(valor, casas decimais)]`: «1.024» é 1024 (milhares) ou 1,024."""
    if re.fullmatch(r"\d{1,3}(?:[. ]\d{3})+", n):
        inteiro = (float(re.sub(r"\D", "", n)), 0)
        # «520.000» não é 520 com três zeros: só milhares
        return [inteiro] if " " in n or n.count(".") > 1 or n.endswith("000") else [inteiro, (float(n), 3)]
    n = n.replace(",", ".")
    return [(float(n), len(n.split(".")[1]) if "." in n else 0)]


def _distancia(texto: str, para_tras: bool = False) -> int | None:
    """Palavras entre dois itens (uma palavra fora da moldura já suja a frase).
    Uma ligação não atravessa «e/and/mas/but» («usado é de 520G e o livre…»);
    para trás também não atravessa a vírgula; para a frente não atravessa
    «tem/has» («a partição em uso tem 954G»)."""
    if (re.search(r"\b(?:e|and|mas|but)\b", texto, re.I) or (para_tras and "," in texto)
            or (not para_tras and re.search(r"\b(?:tem|têm|has|have|possui)\b", texto, re.I))):
        return None
    return len(re.findall(r"[^\W\d_]+", texto))


# «de Y» colado à quantidade (ou ao rótulo dela) anterior, ou a abrir a frase
_DE_TOTAL = r"[\s()\[\],]*(?:de|dos|das|of|out\s+of)\s+(?:um\s+total\s+de\s+|its\s+|seus\s+|their\s+|the\s+)?"
# «954G do disco», «um volume de 954G»: o tamanho de outra coisa
_DO_DISCO = re.compile(r"\s*(?:d[oa]|n[oa]|of\s+the|on\s+the|in\s+the)\s+(?:disco|disk|volume)\b", re.I)
_DISCO_DE = re.compile(r"\b(?:disco|disk|volume)\s+(?:de|of)\s+$", re.I)


def _liga(frase: str, itens: list) -> None:
    """Dá a cada quantidade o seu rótulo, por ligação explícita e por esta ordem:
    1. «de/dos/of Q» depois de outra quantidade (ou a abrir a frase) é o total
       («520G usados de 954G», «De 954G, …»); «Q, dos quais» também; o
       rótulo colado a seguir («dos 954G totais») fica gasto;
    2. «Q rótulo» / «rótulo Q»: o mais próximo; empate não liga; um «Rótulo:»
       só liga para a frente, e um rótulo já ligado para trás não volta a
       ligar; uma percentagem ao lado de «total/capacidade» não liga
       («55% da capacidade disponível»);
    3. «(Q)» sozinho repete o rótulo anterior, fraco (prova, não refuta);
    4. percentagem sem nada à volta: o Use% do df, fraco (ver `disk_result`).
    «Q do disco», «disco de Q» e o que não se liga ficam sem rótulo (None)."""
    for i, it in enumerate(itens):
        if it["tipo"] != "q":
            continue
        it.update(rotulo=None, forte=True)
        ant = itens[i - 1] if i else None
        nxt = itens[i + 1] if i + 1 < len(itens) else None
        entre_ant = _distancia(frase[ant["b"]:it["a"]]) if ant else None
        entre_nxt = _distancia(frase[it["b"]:nxt["a"]], para_tras=True) if nxt else None
        pct = it["k"] is None
        if _DO_DISCO.match(frase, it["b"]) or _DISCO_DE.search(frase[:it["a"]]):
            continue
        if not pct and (
                (re.fullmatch(_DE_TOTAL, frase[ant["b"] if ant else 0:it["a"]], re.I)
                 and (ant is None or ant["tipo"] == "q" or ant.get("de_tras")))
                or re.match(r"\s*,?\s*(?:dos|das)\s+quais|\s*,?\s*of\s+which", frase[it["b"]:], re.I)):
            it["rotulo"] = "total"
            if nxt and nxt["tipo"] == "r" and nxt["classe"] == "total" and entre_nxt == 0:
                nxt["de_tras"] = True
            continue
        cands = []
        if nxt and nxt["tipo"] == "r" and not nxt["dois_pontos"] and entre_nxt is not None:
            cands.append((entre_nxt, nxt))
        if ant and ant["tipo"] == "r" and not ant.get("de_tras") and entre_ant is not None:
            cands.append((entre_ant, ant))
        cands = [(d, r) for d, r in cands if not (pct and r["classe"] == "total")]
        cands.sort(key=lambda x: x[0])
        if cands and (len(cands) == 1 or cands[0][0] < cands[1][0]):
            it["rotulo"] = cands[0][1]["classe"]
            if cands[0][1] is nxt:
                nxt["de_tras"] = True
        elif not cands and re.search(r"\(\s*$", frase[:it["a"]]) and re.match(r"\s*\)", frase[it["b"]:]):
            anterior = next((x for x in reversed(itens[:i]) if x["tipo"] == "q"), None)
            if anterior and anterior["rotulo"] and not (pct and anterior["rotulo"] == "total"):
                it.update(rotulo=anterior["rotulo"], forte=False)
            elif pct:
                it.update(rotulo="usado", forte=False, so_uso=True)
        elif not cands and pct:
            it.update(rotulo="usado", forte=False, so_uso=True)


_SEPARA_ORACAO = re.compile(r"[;,]|\b(?:e|and|mas|but|com|with)\b", re.I)


def _nomeia_particao(frase: str, frase_sem: str, it: dict) -> bool:
    """A oração da quantidade nomeia a partição (partição/volume/… ou o caminho
    pedido, que em `frase_sem` está apagado)? Numa resposta que fala do disco,
    um total fora dela pode ser o do disco físico."""
    ini = max((m.end() for m in _SEPARA_ORACAO.finditer(frase_sem, 0, it["a"])), default=0)
    m = _SEPARA_ORACAO.search(frase_sem, it["b"])
    fim = m.start() if m else len(frase_sem)
    return bool(_SUJEITO.search(frase_sem, ini, fim)) or any(
        c == "/" and d == " " for c, d in zip(frase[ini:fim], frase_sem[ini:fim]))


def disk_result(ob: dict, estados: list[dict], resposta: str) -> tuple:
    """`(ok, detalhe)` da resposta contra os estados lidos (início e fecho)."""
    src, col = ob["source"], ob["column"]
    e0 = estados[-1]
    det = (f"disco({src}) = {percent_used(e0)}% usado, {e0['used'] / 1024 ** 3:.1f}G usados, "
           f"{e0['avail'] / 1024 ** 3:.1f}G livres de {e0['total'] / 1024 ** 3:.1f}G")
    permitidos = {src, mount_point(src), os.path.realpath(src)}
    texto = _afirmado(resposta).replace("&gt;", ">").replace("&lt;", "<")
    texto = re.sub(r"(?m)^\s*(?:\d+[.)]|[-*•])\s+", " ", texto)          # listas
    texto = _FRASES_DE_MOLDURA.sub(" ", texto)
    texto = re.sub(r"(\d\s?[A-Za-z%]{0,5})\s+/\s+", r"\1; ", texto)       # «520G / Livres: 432G»
    quantidades, fora = [], []
    fisico = re.search(r"\b(?:disco|disk|drive|ssd|nvme|hdd)\b", texto, re.I)
    for frase in re.split(r"(?<=[.!?])\s+|\n+", texto):
        # o caminho pedido (ou o seu ponto de montagem) sai; outro caminho é
        # outro sujeito («o /home/x ocupa 312G», «o disco / tem 30G») e suja a frase
        frase_sem = _CAMINHO.sub(lambda m: " " * len(m.group(0)) if (m.group(0).rstrip("/") or "/")
                                 in permitidos else "§" * len(m.group(0)), frase)
        itens = [{"tipo": "r", "a": m.start(), "b": m.end(), "classe": m.lastgroup,
                  "dois_pontos": bool(re.match(r"\s*[:=]", frase_sem[m.end():]))}
                 for m in _ROTULO.finditer(frase_sem)]
        qs = list(_QUANTIDADE.finditer(frase_sem))
        itens = [r for r in itens if not any(q.start() <= r["a"] < q.end() for q in qs)]
        itens += [{"tipo": "q", "a": m.start(), "b": m.end(), "vs": _leituras(m.group("n")),
                   "k": _expoente(m.group("u")), "bin": _binaria(m.group("u")),
                   "unidade": m.group("u").lower(), "txt": m.group(0)} for m in qs]
        itens.sort(key=lambda x: x["a"])
        _liga(frase_sem, itens)
        classes = {it["classe"] for it in itens if it["tipo"] == "r"}
        for it in itens:
            if it.get("rotulo") == "total" and fisico and not _nomeia_particao(frase, frase_sem, it):
                it["rotulo"] = None     # «o disco tem 4T no total»: o disco físico, não a partição
            if it.get("so_uso") and ("usado" not in classes or "livre" in classes or re.search(
                    r"\b(?:ainda|still|rest\w*|sobr\w*)\b", frase_sem, re.I)):
                it["rotulo"] = None     # «ainda tem 55%», «55%» sozinho: não se sabe de quê
        resto = frase_sem
        for it in itens:
            resto = resto[:it["a"]] + " " * (it["b"] - it["a"]) + resto[it["b"]:]
        suja = [frase[m.start():m.end()] for m in re.finditer(r"§+", resto)]
        resto = resto.replace("§", " ")
        suja += re.findall(r"\d+", resto) + _SIMBOLO.findall(resto)
        suja += [w for w in re.findall(r"[^\W\d_]+", resto) if w.lower() not in _MOLDURA]
        # «No, 520G used», «there is no …»: o «no» inglês é negação («No /home …» não)
        if re.search(r"^\s*no\b(?!\s+(?:/|total|disco|momento|ponto|volume|parti))|"
                     r"\b(?:is|are|was|were|has|have)\s+no\b", frase, re.I):
            suja.append("no")
        # «Usados e livres: 520G e 432G»: rótulos a atribuir por ordem
        if re.search(rf"(?<!\w)(?:{_LIVRE}|{_USADO}|{_TOTAL})\s+(?:e|and|/)\s+(?:{_LIVRE}|{_USADO}|{_TOTAL})\s*:",
                     frase_sem, re.I):
            suja.append("rótulos por ordem")
            for it in itens:
                it["rotulo"] = None
        sobre = bool(_SUJEITO.search(frase_sem)) or any(p in frase for p in permitidos if p != "/")
        quantidades += [dict(it, limpa=not suja, sobre=sobre) for it in itens if it["tipo"] == "q"]
        fora += suja
    if not quantidades:
        return None, f"{det}; resposta sem quantidade"

    def cands(q):
        return [c for e in estados for c in _candidatos(e, q["rotulo"], q["k"] is None)]
    # a base de cada grafia de unidade: um tamanho que só bate numa base
    # («954G» total = GiB) fixa-a para os outros com a mesma grafia
    bases = {}
    for q in quantidades:
        if q["rotulo"] and q["k"] and not q["bin"] and q["unidade"] not in bases:
            so = [b for b in (1024, 1000) if _compara(q, cands(q), (b,)) == "bate"]
            if len(so) == 1:
                bases[q["unidade"]] = tuple(so)

    def compara(q):
        return _compara(q, cands(q), bases.get(q["unidade"], (1024, 1000)))
    # refuta: valor ligado ao rótulo, numa frase limpa sobre a partição (ou numa
    # resposta toda limpa), longe de toda a leitura
    for q in quantidades:
        if (q["rotulo"] and q["forte"] and q["limpa"] and (q["sobre"] or not fora)
                and all(v > 0 for v, _ in q["vs"]) and compara(q) == "longe"):
            return False, f"{det}; resposta afirma {q['txt']} {q['rotulo']}"
    if fora:
        return None, f"{det}; mas a resposta afirma o que não foi verificado: {fora[:6]}"
    for q in quantidades:
        if not q["rotulo"]:
            return None, f"{det}; quantidade sem rótulo: {q['txt']}"
        if compara(q) != "bate":
            return None, f"{det}; {q['txt']} {q['rotulo']} fora da tolerância"
    # «45% livres» responde a «quanto está usado» (complementares); um tamanho não
    if col != "-" and not any(q["rotulo"] == col or (q["k"] is None and col in ("usado", "livre"))
                              for q in quantidades):
        return None, f"{det}; resposta não diz o {col}"
    return True, f"{det}; resposta: {', '.join(q['txt'] + ' ' + q['rotulo'] for q in quantidades)}"
