"""Prova positiva para «que portos estão em escuta nesta máquina?» (en_ports do
bench opevo-2026-10-06: concluía com portos inventados, ou sem executar nada).

Mesma arquitectura do `disk_qa`: obrigação do pedido (vocabulário fechado,
tudo-ou-nada) → evidência (`/proc/net/{tcp,tcp6,udp,udp6}` antes do 1.º passo,
como âncora, e no fecho) → validação tri-estado da parte AFIRMADA da resposta
→ gate. True: todos os portos ESTÁVEIS (em escuta nas duas leituras) do
protocolo pedido são citados, todo o porto citado esteve em escuta, e nada
fica por explicar. False: um porto afirmado em escuta (forma local, numa frase
limpa) que não esteve em escuta em nenhuma leitura. O resto é None.

Fora do que se verifica: a atribuição porto→processo (o nome do processo só
tem de existir na máquina), ligações estabelecidas, outras máquinas."""
from __future__ import annotations

import os
import re
import socket

from .file_qa import _afirmado

OPERACOES = frozenset({"portos"})

_PORTOS = r"(?:portas?|portos?|ports?)"
_ESCUTA = (r"(?:em\s+escuta|[àa]\s+escuta|a\s+escutar|a\s+ouvir|listening|listen|abert[oa]s|open|"
           r"ativ[oa]s|activ[oa]s)")
_LOCAL = (r"(?:n?est[ae]\s+(?:m[áa]quina|computador|host|sistema|pc)|neste\s+(?:computador|host|sistema|pc)|"
          r"localmente|locally|on\s+this\s+(?:machine|host|computer|system|box)|aqui|here)")
_PROTOCOLO = re.compile(r"\b(tcp|udp)\b", re.I)
_PERGUNTA = re.compile(r"\b(?:quais|que|qual|which|what|lista|list|mostra|show|verifica|check|indica|"
                       r"diz(?:-me)?|tell)\b", re.I)
_MOLDURA_DO_PEDIDO = frozenset("""
    quais que qual são estão está há existem tem têm a as o os de da do na no em e me lista mostra
    verifica indica diz todas todos por favor
    which what are is there the on in of and me list show check tell all please""".split())


def ports_obligations(texto: str) -> list[dict]:
    """Uma obrigação por protocolo pedido (tcp por omissão): `{"source":
    "localhost", "op": "portos", "column": "tcp"|"udp"}`. Fora da forma (outra
    máquina, um porto concreto, ligações, processos, ordens) → []."""
    texto = texto or ""
    if not (re.search(rf"\b{_PORTOS}\b", texto, re.I) and re.search(rf"\b{_ESCUTA}\b", texto, re.I)
            and _PERGUNTA.search(texto)):
        return []
    resto = texto
    for r in (_PORTOS, _ESCUTA, _LOCAL, r"tcp|udp"):
        resto = re.sub(rf"\b{r}\b", " ", resto, flags=re.I)
    if (any(w.lower() not in _MOLDURA_DO_PEDIDO for w in re.findall(r"[^\W\d_]+", resto))
            or re.search(r"[^\w\s?!.,:-]|\d", resto)):
        return []
    cols = sorted({p.lower() for p in _PROTOCOLO.findall(texto)}) or ["tcp"]
    return [{"source": "localhost", "op": "portos", "column": c, "text": texto} for c in cols]


def _portos_de(caminho: str, estado: str) -> set[int]:
    out = set()
    with open(caminho) as f:
        next(f, None)
        for linha in f:
            campos = linha.split()
            if len(campos) < 4 or campos[3] != estado:
                continue
            local, remoto = campos[1], campos[2]
            if estado == "07" and not remoto.endswith(":0000"):
                continue                                 # UDP «ligado» a um par: não é escuta
            out.add(int(local.rsplit(":", 1)[1], 16))
    return out


def ports_state() -> dict | None:
    """`{"tcp": {...}, "udp": {...}}`: TCP em LISTEN e UDP sem par, IPv4 e IPv6,
    como o `ss -tuln`; None se nada se lê."""
    out, lido = {"tcp": set(), "udp": set()}, False
    for proto, estado in (("tcp", "0A"), ("udp", "07")):
        for v in ("", "6"):
            try:
                out[proto] |= _portos_de(f"/proc/net/{proto}{v}", estado)
                lido = True
            except (OSError, ValueError, IndexError):
                pass
    return out if lido else None


def process_names() -> set[str]:
    """Nomes (comm) dos processos visíveis: um nome citado tem de existir."""
    out = set()
    try:
        pids = [p for p in os.listdir("/proc") if p.isdigit()]
    except OSError:
        return out
    for p in pids:
        try:
            with open(f"/proc/{p}/comm") as f:
                out.add(f.read().strip().lower())
        except OSError:
            pass
    return out


def anchor(estado: dict | None) -> str:
    if not estado:
        return ""
    return ";".join(f"{k}={','.join(map(str, sorted(estado[k])))}" for k in ("tcp", "udp"))


def from_anchor(s: str) -> dict | None:
    try:
        partes = dict(p.split("=", 1) for p in s.split(";"))
        return {k: {int(x) for x in partes[k].split(",") if x} for k in ("tcp", "udp")}
    except (ValueError, KeyError, AttributeError):
        return None


def _servicos(portos: set[int]) -> set[str]:
    out = set()
    for p in portos:
        for proto in ("tcp", "udp"):
            try:
                out.add(socket.getservbyport(p, proto).lower())
            except (OSError, OverflowError):
                pass
    return out


_IPV4 = r"\b\d{1,3}(?:\.\d{1,3}){3}\b"
# endereço de escuta local: «*:22», «0.0.0.0:22», «[::]:22», «127.0.0.53%lo:53», «localhost:631»
_ESCUTA_LOCAL = (r"(?:\*|0\.0\.0\.0|127\.\d{1,3}\.\d{1,3}\.\d{1,3}|\[::1?\]|::1?|localhost)")
_ENDERECO = re.compile(rf"(?P<a>{_IPV4}|\[[0-9A-Fa-f:.]*\]|\*|\blocalhost\b|::1?)(?:%\w+)?:(?P<p>\d{{1,5}})\b")
_BARRA = re.compile(r"\b(?P<p>\d{1,5})/(?P<proto>tcp|udp)\b", re.I)
_ROTULO = re.compile(rf"\b(?:{_PORTOS}|{_ESCUTA}|tcp|udp)\b", re.I)
_CONTAGEM = re.compile(rf"\b(?P<n>\d{{1,3}})\s+(?:(?:tcp|udp)\s+)?{_PORTOS}\b", re.I)  # «3 portas», «3 TCP ports»
_LISTA = re.compile(r"(?P<p>\d{1,5})\b(?:\s*\([^()\n]{0,40}\))?")
_SEPARA = re.compile(r"\s*(?:,|;|\be\b|\band\b|&)?\s*", re.I)
_ITEM = re.compile(r"^\s*(?:[-*•]|\|)?\s*(?P<p>\d{1,5})\b", re.M)
# «DNS (53)», «Ollama (11434)»
_NOME_PORTO = re.compile(r"(?P<nome>[^\W\d_][\w.-]*)\s*\(\s*(?P<p>\d{1,5})\s*\)")
# pontuação de prosa e de lista; outro símbolo («->», «=>», «↔», «<=>») é conteúdo por verificar
_SIMBOLO = re.compile(r"[^\w\s,.;:()|%/'\"!#&-]")
_MOLDURA = frozenset("""
    portas porta portos porto ports port em escuta à a escutar ouvir listening listen abertas aberta abertos
    aberto open ativas ativos activas activos tcp udp todas todos estão está há existem seguintes
    seguinte são é o os as de do da dos das no na nos nas em e para por com pelo pela
    máquina sistema host computador verificado resposta resultado neste momento atualmente actualmente
    following are is there the of on in at for with and by machine system computer all
    currently now verified result answer
    """.split())


def _mencoes(frase: str, rotulada: bool) -> list[tuple[int, int, int, bool, str]]:
    """`(a, b, porto, refutavel, proto)` de cada porto citado na frase:
    endereço:porto (refutável só se o endereço é de escuta local), «N/tcp», a
    lista depois de «portas/listening/tcp», «Nome (N)», e o 1.º número de um
    item de lista/tabela numa resposta sobre portos. `proto` só no «N/tcp»."""
    out = []
    for m in _ENDERECO.finditer(frase):
        out.append((m.start(), m.end(), int(m.group("p")), bool(re.fullmatch(_ESCUTA_LOCAL, m.group("a"))), ""))
    for m in _BARRA.finditer(frase):
        out.append((m.start(), m.end(), int(m.group("p")), True, m.group("proto").lower()))
    for m in _NOME_PORTO.finditer(frase):
        if rotulada and not any(a <= m.start("p") < b for a, b, *_ in out):
            out.append((m.start("p"), m.end("p"), int(m.group("p")), False, ""))
    for r in _ROTULO.finditer(frase):
        pos = r.end()
        salto = re.match(r"[^\d\n]{0,30}?(?=\d)", frase[pos:])
        if not salto or re.search(r"[.;!?]", salto.group(0)):
            continue
        pos += salto.end()
        lista = []
        while (m := _LISTA.match(frase, pos)):
            if any(a <= m.start() < b for a, b, *_ in out):
                break
            lista.append((m.start(), m.end("p"), int(m.group("p"))))
            sep = _SEPARA.match(frase, m.end())
            if not sep or not sep.group(0) or not _LISTA.match(frase, sep.end()):
                break
            pos = sep.end()
        # um número só depois do rótulo pode ser contagem ou índice («Portas TCP em escuta: 3»)
        out += [(a, b, p, len(lista) > 1, "") for a, b, p in lista]
    if rotulada:
        for m in _ITEM.finditer(frase):
            if not any(a <= m.start("p") < b for a, b, *_ in out):
                out.append((m.start("p"), m.end("p"), int(m.group("p")), False, ""))  # pode ser índice
    return [x for x in out if 0 < x[2] < 65536]


def ports_result(ob: dict, estados: list[dict], resposta: str, nomes: set[str] | None = None) -> tuple:
    """`(ok, detalhe)` da resposta contra as leituras (início e fecho). Refutar
    exige a resposta TODA limpa (como o `disk_qa`): um cabeçalho «Portas
    fechadas:», uma anotação «(not listening)», uma seta ou outra máquina
    noutra linha mudam o sentido de um porto, e uma lista negra nunca fica
    completa."""
    proto = ob["column"]
    estaveis = set.intersection(*(e[proto] for e in estados))
    lidos = {k: set().union(*(e[k] for e in estados)) for k in ("tcp", "udp")}
    possiveis = lidos["tcp"] | lidos["udp"]
    det = f"portos {proto} em escuta: {sorted(estaveis) or 'nenhum'}"
    texto = _afirmado(resposta)
    texto = re.sub(r"(?m)^([ \t]*)\d{1,2}[.)][ \t]+", r"\1", texto)        # «1. 53»: o ordinal sai
    texto = re.sub(r"`([^`\n]{1,40})`", r" \1 ", texto)                 # «`53`»
    rotulada = bool(_ROTULO.search(texto))
    # um processo pode anotar qualquer porto (a atribuição não se verifica, o nome
    # tem de existir); um serviço só o SEU porto («53 (domain)», «DNS (53)»)
    processos = {n for x in (nomes if nomes is not None else process_names()) for n in re.findall(r"[^\W\d_]+", x)}

    def anota(w: str, porto: int) -> bool:
        servicos = {n for x in _servicos({porto}) for n in re.findall(r"[^\W\d_]+", x)}
        return w in processos or w in servicos or (w == "dns" and porto == 53)
    pares, refutaveis, fora, so_prova = set(), [], [], []
    # o protocolo de cada porto: o pedido, salvo se a resposta fala do OUTRO
    # protocolo («(TCP e UDP)», «5353/udp», «também em UDP»); aí só o «N/tcp» explícito
    outro = re.search(r"\b" + ("udp" if proto == "tcp" else "tcp") + r"\b", texto, re.I)
    for fm in re.finditer(r"(?:[^.!?\n]|[.!?](?!\s))+[.!?]?", texto):
        frase = fm.group(0)
        # «3 portas», «5 portas TCP»: a contagem não se verifica
        mencoes = _mencoes(frase, rotulada)
        fora += [f"contagem ({c.group(0)})" for c in _CONTAGEM.finditer(frase)]
        resto = _CONTAGEM.sub(lambda m: " " * len(m.group(0)), frase)
        for a, b, *_ in mencoes:
            resto = resto[:a] + " " * (b - a) + resto[b:]
        anexos = [(b + m.start(1), b + m.end(1), p) for _, b, p, *_ in mencoes
                  if (m := re.match(r"\s*(\([^()\n]{0,40}\))", frase[b:]))]
        anexos += [(*m.span("nome"), int(m.group("p"))) for m in _NOME_PORTO.finditer(frase)]
        fora += re.findall(r"\d+", resto) + _SIMBOLO.findall(resto)
        for w in re.finditer(r"[^\W\d_]+", resto):
            dono = next((p for a, b, p in anexos if a <= w.start() < b), None)
            if w.group(0).lower() not in _MOLDURA and (dono is None or not anota(w.group(0).lower(), dono)):
                fora.append(w.group(0))
        # dois endereços na frase: extremos de uma ligação («de X:40000 para Y:631») ou
        # uma lista de endereços de escuta; nenhum dos dois se verifica
        if len(_ENDERECO.findall(frase)) > 1:
            fora.append("ligação ou lista de endereços")
        for a, b, p, local, pr in mencoes:
            if _ENDERECO.match(frase, a):
                # o endereço não se lê: um local refuta mas não prova; outra máquina nem isso
                so_prova.append(f"endereço ({frase[a:b]})")
            if local:
                refutaveis.append(p)
            if not pr and outro:
                fora.append(f"protocolo de {p} por decidir")
                continue
            pares.add((p, pr or proto))
    if not fora and any(p not in possiveis for p in refutaveis):
        p = next(p for p in refutaveis if p not in possiveis)
        return False, f"{det}; a resposta afirma o porto {p}, que não esteve em escuta"
    if fora or so_prova:
        return None, f"{det}; a resposta afirma o que não foi verificado: {(fora + so_prova)[:6]}"
    if not pares:
        return None, f"{det}; resposta sem portos"
    outros = [f"{p}/{pr}" for p, pr in sorted(pares) if p not in lidos[pr]]
    if outros:
        return None, f"{det}; portos citados que não estiveram em escuta nesse protocolo: {outros[:6]}"
    citados = {p for p, pr in pares if pr == proto}
    if estaveis - citados:
        return None, f"{det}; faltam {sorted(estaveis - citados)}"
    return True, f"{det}; resposta: {sorted(citados)}"
