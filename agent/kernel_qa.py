"""Prova positiva para «qual é a versão do kernel?» e «… e guarda-a em k.txt»
(sonda p4 de 2026-10-11: «5.4.0» inventado concluía, e com destino o
«entregável k.txt existe» VERIFIED calava a resposta).

Mesma arquitectura do `disk_qa`/`ports_qa`: obrigação do pedido (vocabulário
fechado, tudo-ou-nada) → evidência → validação tri-estado → gate. Três
evidências, todas independentes do texto do modelo:

1. o valor: `os.uname().release`, lido pelo validador antes do 1.º passo
   (âncora) e no fecho;
2. a observação: um passo ok da task que leu o kernel com uma ferramenta de um
   conjunto FECHADO (`uname -r`/`-a`, `/proc/sys/kernel/osrelease`,
   `/proc/version`, `hostnamectl`) e cuja saída contém o valor, ou que o
   redireccionou para o destino pedido; `echo 7.2.9` não é observação;
3. o destino: o ficheiro que o pedido manda escrever, com sha anterior ao 1.º
   passo; um destino que a task não mudou não prova nada.

Cada superfície (resposta, cada destino) é comparada como VERSÃO tipada:
igual ao valor → True; prefixo (truncado, parcial) ou só a caixa difere →
None; outra versão numa superfície limpa → False. True exige todas as
superfícies True e a observação; uma False refuta."""
from __future__ import annotations

import os
import re
import shlex
import unicodedata

from .file_qa import _afirmado

OPERACOES = frozenset({"kernel"})

# destino entre aspas (com espaços) ou nome simples com extensão, relativo
_NOME = r"[\w][\w.\-]*(?:/[\w][\w.\-]*)*\.\w+"
_DESTINO = (r"(?:[«\"“'`](?P<q>[^«»\"“”'`\n/][^«»\"“”'`\n]{0,200})[»\"”'`]|(?P<n>" + _NOME + r"))")
_PREP = (r"(?:em|no|na|para|to|into|in)\s+(?:(?:o|a|the)\s+)?(?:(?:ficheiro|arquivo|file)\s+)?")

# O pedido é uma FRASE de uma forma fechada (fullmatch), não um saco de
# palavras: com moldura de palavras, «qual é a versão do kernel? qual é a do
# sistema?», «… e guarda a versão do sistema em k.txt» e «a máquina regista a
# versão do kernel em k.txt?» (3.ª pessoa: ler, não escrever) passavam
# (verifier, rondas 1–2). «instalada/installed» fica de fora (depois de uma
# actualização sem reboot o kernel instalado não é o que corre), e
# «atual/current» também (pode ser a mais recente publicada).
_LOCAL_SIM = (r"\s+(?:desta\s+m[áa]quina|nesta\s+m[áa]quina|deste\s+(?:sistema|computador|pc|host)|"
              r"neste\s+(?:sistema|computador|pc|host)|aqui|on\s+this\s+(?:machine|host|system|computer))")
_EM_USO_SIM = r"\s+(?:em\s+uso|a\s+correr|que\s+(?:est[áa]\s+a\s+correr|corre))"
_LOCAL, _EM_USO = rf"(?:{_LOCAL_SIM})?", rf"(?:{_EM_USO_SIM})?"
# «a versão do kernel linux» sozinha também pode ser a mais recente publicada:
# com «linux» só entra com um sinal de máquina («desta máquina», «em uso», «a
# correr»); sem ele fica para o gate (Fase 2F, 2026-10-13: sem verificador)
_LINUX_AQUI = (rf"(?:{_EM_USO_SIM}{_LOCAL}{_EM_USO}|{_LOCAL_SIM}{_EM_USO})")
_OBJ_PT = rf"(?:a\s+)?vers[ãa]o\s+do\s+kernel(?:{_EM_USO}{_LOCAL}{_EM_USO}|\s+(?:do\s+)?linux{_LINUX_AQUI})"
_OBJ_EN = (rf"(?:(?:the\s+)?kernel\s+(?:version|release){_LOCAL}"
           rf"|(?:the\s+)?linux\s+kernel\s+(?:version|release){_LOCAL_SIM})")
_VERBO_PT = (r"(?:(?:podes|pode|consegues)\s+)?(?:ver|v[êe]|verificar|verifica|dizer(?:-me)?|diz(?:-me)?|"
             r"mostrar(?:-me)?|mostra(?:-me)?|indicar(?:-me)?|indica(?:-me)?)")
_PERGUNTA = (rf"(?:{_VERBO_PT}\s+(?:qual\s+(?:[ée]\s+)?)?{_OBJ_PT}"
             rf"|qual\s+(?:[ée]\s+)?{_OBJ_PT}"
             rf"|que\s+vers[ãa]o\s+do\s+kernel(?:\s+(?:do\s+)?linux)?\s+(?:est[áa]\s+a\s+correr|corre){_LOCAL}"
             rf"|what(?:'s|’s|\s+is)\s+{_OBJ_EN}"
             rf"|what\s+kernel\s+(?:version|release)\s+(?:is\s+this\s+(?:machine|host|system|computer)|am\s+i)"
             rf"\s+(?:currently\s+)?running"
             rf"|(?:(?:can|could)\s+you\s+)?(?:check|show(?:\s+me)?|tell\s+me|get)\s+{_OBJ_EN})")
# só imperativo, infinitivo e clítico: «guardada/registado em k.txt» é o que já
# lá está (ler), não uma ordem de escrever
_GUARDA = (r"(?:guarda|guardar|guardá|grava|gravar|gravá|escreve|escrever|escrevê|coloca|colocar|colocá|"
           r"p[õo]e|pôr|pô|regista|registar|registá|salva|salvar|salvá|save|write|store|put)"
           r"(?:-(?:a|la|o|lo))?")
_SO_PERGUNTA = re.compile(_PERGUNTA, re.I)
_PERGUNTA_E_GUARDA = re.compile(
    rf"{_PERGUNTA}(?:\s*,?\s+(?:e|and)\s+|\s*[?.]\s+){_GUARDA}(?:\s+(?:it|that))?\s+{_PREP}{_DESTINO}", re.I)
_GUARDA_A_VERSAO = re.compile(
    rf"{_GUARDA}\s+(?:{_OBJ_PT}|{_OBJ_EN})\s+{_PREP}{_DESTINO}(?P<diz>\s+e\s+diz-me\s+qual\s+[ée])?", re.I)
# com destino, a resposta só tem de dizer o valor quando o pedido o pede
# («qual é …? guarda-a», «… e diz-me qual é»); «vê/verifica/check … e guarda»
# pede o ficheiro
_SO_OBSERVAR = re.compile(r"(?:(?:podes|pode|consegues|can\s+you|could\s+you)\s+)?"
                          r"(?:ver|v[êe]|verificar|verifica|check|get)\b", re.I)
# Dois passos, não uma alternância: com `\s*,?\s*` sem âncora, cada espaço
# era um início e os dois `\s*` repartiam a sequência, O(n³) (800 espaços
# ≈ 3 s). O fim só começa no 1.º espaço de uma sequência (`(?<!\s)`) e corre
# sobre o que o início deixou, porque o lookbehind também via o que o início
# já tinha consumido.
_CORTESIA_INICIO = re.compile(r"^\s*(?:por\s+favor|please)\s*,?\s*", re.I)
_CORTESIA_FIM = re.compile(r"(?<!\s)\s*+(?:,\s*+)?(?:por\s+favor|please)\s*+[?.!]*+\s*+$", re.I)


# Fase 2F (verifier r3, 2026-10-13): pedido do VALOR da versão do kernel. Uma
# gramática fechada do pedido deixava escapar formas naturais («Olá, qual é a
# versão do kernel?», «What's my kernel version?», «quero a versão do kernel»);
# o conservador é o inverso: detectar largo (versão perto de kernel, ou
# «qual/which kernel») e excluir só por marcadores INEQUÍVOCOS de pergunta de
# conhecimento («como», «recomendas», «introduzido», «mínima», outro sistema),
# na mesma oração. Não é obrigação (sem sinal de máquina não se sabe QUAL
# versão); serve ao gate para não aceitar um valor sem observação.
_KERNEL = r"(?:kernel|n[úu]cleo)(?:['’]s)?"
# Prioridades explícitas (verifier r4-r6: listas soltas oscilavam entre falsas
# conclusões e falsos positivos), por oração:
# 0. como-fazer ANTES do que se pergunta («how do I check…») → método, não valor.
# 1. «versão/release» perto de kernel → pede o valor, salvo conhecimento
#    (recomendação, definição, CVE/histórico, notas) SEM sinal nenhum desta
#    máquina; um sinal fraco basta («Is my kernel version affected by CVE-…?»
#    só se responde a observar). «Qual a melhor versão do kernel para o meu
#    portátil?» fica UNCERTAIN: conservador, aceite.
# 2. «qual/que/which/what kernel» sem «versão» → só com sinal de uso ou desta
#    máquina, fraco incluído («Qual é o kernel atual?», «which kernel is
#    running?»); sem ele é outro kernel («núcleo da matriz», «kernel gaussiano»).
_PEDE_VERSAO = re.compile(
    rf"\b(?:vers[ãa]o|release|version)(?:\s+\S+){{0,4}}?\s+(?:linux\s+)?{_KERNEL}\b"
    rf"|\b{_KERNEL}[:,]?(?:\s+\S+){{0,4}}?\s+(?:vers[ãa]o|release|version)\b", re.I)
_QUAL_KERNEL = re.compile(
    rf"\b(?:qual|que|which|what|what['’]s|(?:diz|d[áa]|mostra|indica|tell|show|give)(?:-me|\s+me)?)\s+"
    rf"(?:(?:[ée]|o|a|the|is|my|minha|meu|running|current)\s+)*(?:linux\s+)?{_KERNEL}\b", re.I)
# como-fazer pede um método, não um valor, quando vem ANTES do que se pergunta
# («como vejo a versão do kernel?»); depois («diz-me a versão do meu kernel para
# saber como instalar os headers») é o propósito, e o valor continua pedido (r6)
_COMO_FAZER = re.compile(
    r"\b(?:como\s+(?:(?:é\s+que\s+|se\s+)?(?:vejo|v[êe]|verifico|verifica|sei|sabe|descubro|consulto|confirmo|"
    r"posso|consigo|fa[çc]o)|\w+(?:ar|er|ir)\b)|how\s+(?:do|does|can|could|to|would|should))\b", re.I)
_CONHECIMENTO = re.compile(
    r"\b(?:explain|explica\w*|"
    r"significa\w*|mean|means|meaning|numbering|numera[çc][ãa]o|recomend\w*|recommend\w*|aconselh\w*|melhor|"
    r"better|best|devo|deveria|should|escolh\w*|choose|introduzid\w*|introduced|adicionad\w*|added|fixed|fix|"
    r"corrig\w*|cve|m[íi]nim[ao]|minimum|requer\w*|requires?|required|necess[áa]ri[ao]|release\s+notes|"
    r"changelog|notas|compil\w*|resume|resumo|"
    r"summari[sz]e|diferen[çc]as?|difference|compar\w*)\b"
    r"|\bo\s+que\s+(?:[ée]|significa)\b|\bwhat\s+(?:is|are)\s+an?\b", re.I)
_MAQUINA_FORTE = re.compile(
    r"\b(?:aqui|nesta\s+m[áa]quina|desta\s+m[áa]quina|n?deste\s+(?:sistema|pc|computador|servidor|host)|"
    r"neste\s+(?:sistema|pc|computador|servidor|host)|em\s+execu[çc][ãa]o|que\s+corre|a\s+correr|"
    r"est[ea]\s+(?:m[áa]quina|sistema|pc|computador|servidor|host|port[áa]til)|do\s+host|"
    r"estou\s+a\s+(?:usar|correr)|this\s+(?:machine|host|system|computer|box|server)|"
    r"am\s+i\s+(?:running|using|on)|i(?:'m|’m|\s+am)\s+(?:running|using|on))\b", re.I)
_USO = re.compile(
    r"\b(?:atual|actual|corrente|current|running|corre|estou|uso|em\s+uso|in\s+use|usa\s+(?:esta|este)|tenho|instalad[oa]|"
    r"installed|agora|now|my|meu|minha|do\s+sistema|uname|have)\b", re.I)
# só pontuação seguida de espaço/fim separa orações («6.6» não; «Kernel: que
# versão?» fica inteiro: o «:» não separa)
_ORACOES = re.compile(r"\s*[?.!;,]+(?=\s|$)\s*|(?:^|\s+)(?:e|and)\s+", re.I)


def kernel_version_question(texto: str) -> bool:
    """Alguma oração do pedido pede o valor da versão do kernel?"""
    frase = re.sub(r"\s+", " ", unicodedata.normalize("NFC", texto or ""))
    for o in _ORACOES.split(frase):
        pede = _PEDE_VERSAO.search(o) or _QUAL_KERNEL.search(o)
        como = _COMO_FAZER.search(o)
        if not pede or como and como.start() < pede.start():
            continue
        maquina = _MAQUINA_FORTE.search(o) or _USO.search(o)
        if _PEDE_VERSAO.search(o) and (maquina or not _CONHECIMENTO.search(o)):
            return True
        if _QUAL_KERNEL.search(o) and maquina:
            return True
    return False


def kernel_obligations(texto: str) -> list[dict]:
    """`[{"source": "localhost", "op": "kernel", "column": "release",
    "destinos": [...]}]` para «qual é a versão do kernel (desta máquina)?»,
    «mostra a versão do kernel», «podes ver qual é a versão do kernel e
    guardá-la em k.txt?», «guarda a versão do kernel em k.txt». Qualquer outra
    frase (outra máquina, instalado, mais recente, comparações, segunda
    pergunta, outra acção, caminho fora do workspace, mais de um destino) → []."""
    # NFD («versão» colado do macOS) é a mesma frase: sem isto não casava (verifier 2026-10-13)
    texto_nfc = unicodedata.normalize("NFC", texto or "")
    frase = re.sub(r"\s+", " ", _CORTESIA_FIM.sub("", _CORTESIA_INICIO.sub("", texto_nfc))).strip()
    # pontuação final: só no 1.º carácter de cada sequência (cada «.» de
    # «……» era um início que a percorria até ao fim, O(n²))
    frase = re.sub(r"(?<!\s)(?!(?<=[?.!])[?.!])\s*+[?.!]++$", "", frase)
    destinos, resposta = [], True
    if not _SO_PERGUNTA.fullmatch(frase):
        m = _PERGUNTA_E_GUARDA.fullmatch(frase)
        if m:
            resposta = not _SO_OBSERVAR.match(frase)
        else:
            m = _GUARDA_A_VERSAO.fullmatch(frase)
            if not m:
                return []
            resposta = bool(m.group("diz"))
        destinos = [m.group("q") or m.group("n")]
    for d in destinos:
        # controlo, «\» e «:» (C:/, UNC) divergem do parser de entregáveis ou do sistema
        if (d.startswith(("/", "~")) or ".." in d.split("/") or d != d.strip()
                or re.search(r"[\x00-\x1f\x7f\\:]", d) or not re.search(r"\.[^\W\d_]\w*$", d)):
            return []
    return [{"source": "localhost", "op": "kernel", "column": "release", "destinos": destinos,
             "resposta": resposta, "text": texto}]


def kernel_release() -> str:
    """O valor, lido pelo validador e não pelo agente; "" se não se lê."""
    try:
        r = os.uname().release.strip()
    except (OSError, AttributeError):
        return ""
    # uma versão sem dígito e ponto não se compara como versão
    return r if re.match(r"\d+\.\d", r) and not re.search(r"\s", r) else ""


# --- observação pelo trace -----------------------------------------------------
_PROC = ("/proc/sys/kernel/osrelease", "/proc/version")


def _uname(args: list[str]) -> bool:
    if not args:
        return False
    for a in args:
        if a in ("--kernel-release", "--all"):
            continue
        if not re.fullmatch(r"-[asnrvmpio]+", a):
            return False
    return any(a in ("--kernel-release", "--all") or "r" in a or "a" in a for a in args)


def _leitura(tokens: list[str]) -> bool:
    cmd, args = tokens[0], tokens[1:]
    return ((cmd == "uname" and _uname(args)) or (cmd == "cat" and len(args) == 1 and args[0] in _PROC)
            or (cmd == "hostnamectl" and args in ([], ["status"])))


def _comando_de_leitura(cmd: str) -> tuple[bool, set[str]]:
    """`(lê o kernel?, destinos redireccionados)` de um comando de `run`, numa
    gramática FECHADA: cadeia `&&` de pipelines `LEITURA [| tee [-a] D] [>|>> D]`
    ou `cat D`. Outra coisa qualquer (`;`, `echo`, variáveis, subshells) → não
    é observação."""
    try:
        lx = shlex.shlex(cmd, posix=True, punctuation_chars=True)
        lx.whitespace_split = True
        tokens = list(lx)
    except ValueError:
        return False, set()
    le, destinos = False, set()
    partes: list[list[str]] = [[]]
    for t in tokens:
        if t == "&&":
            partes.append([])
        else:
            partes[-1].append(t)
    for parte in partes:
        segmentos: list[list[str]] = [[]]
        for t in parte:
            if t == "|":
                segmentos.append([])
            else:
                segmentos[-1].append(t)
        ultimo = segmentos[-1]
        redir = None
        if len(ultimo) >= 3 and ultimo[-2] in (">", ">>"):
            redir, segmentos[-1] = ultimo[-1], ultimo[:-2]
        if not segmentos[0] or any(not s for s in segmentos):
            return False, set()
        if segmentos[0][0] == "cat" and len(segmentos[0]) == 2 and segmentos[0][1] not in _PROC:
            if len(segmentos) > 1 or redir:
                return False, set()
            continue
        if not _leitura(segmentos[0]):
            return False, set()
        for s in segmentos[1:]:
            if s[0] != "tee" or not (len(s) == 2 or (len(s) == 3 and s[1] == "-a")):
                return False, set()
            destinos.add(s[-1])
        if redir:
            destinos.add(redir)
        le = True
    return le, destinos


def observed(steps, release: str, destinos: list[str]) -> str:
    """O passo que observou o kernel ("" se nenhum): `run` ok com rc 0 na
    gramática fechada cuja saída contém o valor como token inteiro, ou que o
    redireccionou para um destino pedido; `read_file` ok de /proc."""
    for s in steps or []:
        if not s.ok:
            continue
        saida = (s.output or "").split()
        if s.tool == "run" and s.exit_code == 0:
            cmd = str((s.args or {}).get("command", ""))
            le, redir = _comando_de_leitura(cmd)
            if le and (release in saida or {os.path.normpath(d) for d in redir}
                       & {os.path.normpath(d) for d in destinos}):
                return cmd
        elif s.tool == "read_file" and str((s.args or {}).get("path", "")) in _PROC and release in saida:
            return f"read_file {s.args['path']}"
    return ""


def written(steps, destinos: list[str], raiz) -> set[str]:
    """Destinos que a task escreveu num passo ok: `write_file` com esse
    caminho (relativo ao workspace `raiz` ou absoluto dentro dele), ou um
    `run` de leitura (rc 0) com `> D`/`| tee D`. Reescrever o mesmo conteúdo
    conta (o sha não muda, a escrita aconteceu)."""
    def rel(p: str) -> str:
        return os.path.normpath(os.path.relpath(p, raiz) if os.path.isabs(p) else p)
    alvo = {rel(d): d for d in destinos}
    out = set()
    for s in steps or []:
        if not s.ok:
            continue
        if s.tool in ("write_file", "doc_write") and (s.args or {}).get("path"):
            out.add(rel(str(s.args["path"])))
        elif s.tool == "run" and s.exit_code == 0:
            le, redir = _comando_de_leitura(str((s.args or {}).get("command", "")))
            out |= {rel(d) for d in redir} if le else set()
    return {alvo[d] for d in out if d in alvo}


# --- validação de uma superfície -----------------------------------------------
_MOLDURA_DA_RESPOSTA = frozenset("""
    a o os as é e de do da dos das desta deste nesta neste esta este máquina maquina sistema computador
    host aqui kernel linux versão versao version release actual atual actualmente atualmente em uso corre
    correr está que com segundo pelo pela via comando saída resultado valor seguinte também
    ficheiro arquivo no na num numa para guardada guardado guardei gravada gravado gravei escrita escrito
    escrevi salva salvo salvei registada registado foi ficou conteúdo contém ok pronto feito
    the this machine system computer current currently running runs is are of on in to into
    file saved written wrote stored store save it was has been have i and also with according by command
    output result value following content contains done devolve devolveu mostra mostrou indica
    returns returned shows showed reports
    """.split())
# comandos de leitura citados na resposta («`uname -r` devolve …») são moldura
_COMANDO_CITADO = re.compile(r"\buname(?:\s+-{1,2}[\w-]+)*|/proc/sys/kernel/osrelease|/proc/version|"
                             r"\bhostnamectl\b", re.I)
_TOKEN = re.compile(r"[\w.+~-]+")
_SIMBOLO = re.compile(r"[^\w\s.,;:!()'\"«»`*’-]")


def surface_result(texto: str, release: str, nomes: tuple = (), prosa: bool = True) -> tuple:
    """`(ok, detalhe)` de uma superfície (resposta ou conteúdo de ficheiro). Só
    na prosa o ponto final sai do token; num ficheiro o token é o que lá está
    («R-» não é R)."""
    t = texto or ""
    for n in sorted(nomes, key=len, reverse=True):
        t = t.replace(n, " ")
    t = _COMANDO_CITADO.sub(" ", t)
    versoes, fora = [], []
    for m in _TOKEN.finditer(t):
        tok = m.group(0)
        nucleo = tok if tok == release or not prosa else tok.rstrip(".")
        if not re.search(r"\d", nucleo):
            fora += [w for w in re.findall(r"[^\W\d_]+", nucleo) if w.lower() not in _MOLDURA_DA_RESPOSTA]
        elif nucleo[0].isdigit():
            versoes.append(nucleo)
        else:
            fora.append(nucleo)                      # «x86_64», «v7.2»
    fora += _SIMBOLO.findall(t)
    if fora:
        return None, f"por explicar: {fora[:6]}"
    if not versoes:
        return None, "sem versão"
    certas = [v for v in versoes if v == release]
    outras = [v for v in versoes if v != release]
    # truncado («6.8»), colado a lixo («R-», escrita parcial) ou só a caixa: não decide
    parciais = [v for v in outras if release.startswith(v) or v.startswith(release)
                or v.casefold() == release.casefold()]
    if certas and not outras:
        return True, f"{release}"
    if outras and not certas and not parciais:
        return False, f"afirma {outras[0]}, observado {release}"
    return None, f"candidatos {versoes[:4]} para {release}"


def kernel_result(ob: dict, release: str, resposta: str, destinos: dict, observacao: str) -> tuple:
    """`(ok, detalhe)` do pedido. `destinos`: nome → `(texto, motivo, mudou)`.
    Refuta qualquer superfície False. Prova: todas True, com observação. A
    resposta limpa e sem versão («Guardei em k.txt.») só não conta quando o
    pedido manda observar e guardar (`resposta` False: o valor vive no
    ficheiro, como em `data_checks`); se o pedido pede o valor, ou sem
    destino, fica sem veredicto. Uma resposta com o que não se explica («não
    consegui guardar») impede a prova."""
    det = f"kernel {release}"
    nomes = tuple(ob.get("destinos") or ())
    vereditos = []
    ok_r, det_r = surface_result(_afirmado(resposta), release, nomes)
    if not (ok_r is None and det_r == "sem versão" and not ob.get("resposta", True)):
        vereditos.append((ok_r, f"resposta: {det_r}"))
    for nome in nomes:
        texto, motivo, mudou = destinos.get(nome, ("", "sem leitura", False))
        if motivo:
            vereditos.append((None, f"{nome}: {motivo}"))
            continue
        ok_f, det_f = surface_result(texto, release, prosa=False)
        if ok_f is True and not mudou:
            ok_f, det_f = None, "não foi escrito pela task (conteúdo anterior)"
        vereditos.append((ok_f, f"{nome}: {det_f}"))
    resumo = "; ".join(d for _, d in vereditos)
    if any(v is False for v, _ in vereditos):
        return False, f"{det}; {resumo}"
    if not vereditos or any(v is not True for v, _ in vereditos):
        return None, f"{det}; {resumo}"
    if not observacao:
        return None, f"{det}; {resumo}; nenhuma ferramenta observou o kernel nesta task"
    return True, f"{det}; {resumo}; observado por «{observacao[:60]}»"
