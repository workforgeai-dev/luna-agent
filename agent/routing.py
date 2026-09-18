"""Router de intenções da plataforma (fonte única de verdade).

Um só router, no backend, usado por todas as superfícies (`ai`, `ai agent`,
subagentes). Determinístico e offline: sinais de domínio por regex, resolvidos
por PRIORIDADE e não por ordem de definição. O classificador LLM (qwen3:4b) foi
abolido — lento (~5s), instável; a heurística ordenada ganha em latência (0ms)
e previsibilidade. Override manual disponível: `ai security "..."`
(por cima, `ai agent ...` corre sempre o loop universal).

Capabilities:
  GENERAL, CODING, DATA, WEB, STUDY, PM, DOCUMENTS, OFFICE, RESEARCH, OSINT,
  SECURITY, LINUX, VISION

Encadeamento (pedidos híbridos): route().capabilities devolve a lista ORDENADA
de capabilities envolvidas — o runtime usa-a para reunir contexto/tools; a UI
mostra-a ao utilizador. Ex.:
  "analisa este código, identifica a vulnerabilidade e corrige-a"
      -> intent=SECURITY, capabilities=[SECURITY, CODING]
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

CAPABILITIES = ("GENERAL", "CODING", "DATA", "WEB", "STUDY", "PM", "DOCUMENTS",
                "OFFICE", "RESEARCH", "OSINT", "SECURITY", "LINUX", "VISION")

# prioridade de resolução: domínios especializados ganham a genéricos
_PRIORITY = ("SECURITY", "OSINT", "OFFICE", "DOCUMENTS", "VISION",
             "RESEARCH", "DATA", "WEB", "STUDY", "PM", "LINUX", "CODING")


@dataclass
class Route:
    intent: str                                   # capability primária
    capabilities: list[str] = field(default_factory=list)  # encadeamento ordenado
    matched: list[str] = field(default_factory=list)       # sinais que dispararam
    forced: bool = False                          # true se o utilizador forçou domínio

    def to_dict(self) -> dict:
        return {"intent": self.intent, "capabilities": self.capabilities,
                "matched": self.matched, "forced": self.forced}


# ---------------------------------------------------------------------------
# Sinais por domínio
# ---------------------------------------------------------------------------
_SECURITY = re.compile(
    r'\bseguran[çc]a\b|\bsegur\b|\bsecurity\b|hardening|\bxss\b|\bsqli\b|sql\s*inject|\bssrf\b|\bxxe\b|\bcsrf\b|\bprivesc\b|priv[- ]?esc'
    r'|\bfoothold\b|\bexploit|\bvulnerab|\bcves?\b|\bctf\b|\bhashcat\b|\bmetasploit\b'
    r'|\bmsfvenom\b|\bdeauth\b|\bhandshake\b|\bbypass\b|\bwebshell\b|\bpayloads?\b|\bcrack'
    r'|\bsha-?\d{3}\b|\bmd5\b|\bbcrypt\b'
    r'|\bpcap\b|captura\s+de\s+(rede|tr(á|a)fego)|an[áa]lise\s+de\s+tr[áa]fego', re.I)

_OSINT = re.compile(
    r'\bosint\b|\brecon\b|\bpentest\b|\bred\s?team\b|\bnmap\b|\bmasscan\b|\bsubdom'
    r'|port\s?scan|\bvarredura\b|\bshodan\b|\bcensys\b|\bwhois\b|\bbreach\b|\bleak\b'
    r'|\bvaz(ou|amento)\b|\bdorks?\b|\btakeover\b|\btheharvester\b|\bmaigret\b|\bholehe\b'
    r'|\bdarkweb\b|\bonion\b|\bbug\s?bounty\b|\bfootprint\b|\bphoneinfoga\b|\bfuga\b', re.I)

_OFFICE = re.compile(
    r'\bexcel\b|\bxlsx?\b|\bword\b|\bdocx\b|\bpowerpoint\b|\bpptx?\b|\bplanilha\b'
    r'|folha\s+de\s+c(á|a)lculo|\bf(ó|o)rmula|\bpivot\b|\bopenpyxl\b|\bpandas\b|\bfatura\b', re.I)

_DOCUMENTS = re.compile(
    r'\bpdf\b|\bdocx?\b|\bpptx?\b|\bdocumentos?\b|\bcv\b|curriculum|\bresumo\b|\bsummar'
    r'|\bocr\b|\bdocling\b|\brelat(ó|o)rio\b|\breport\b|\bcontrato\b', re.I)

_VISION = re.compile(
    r'\bimagem(s)?\b|\bfoto(s)?\b|\bscreenshot|\bdiagrama\b|\bgr(á|a)fic(?:os|as|o|a)?\b|\bvlm\b'
    r'|vis(ã|a)o\s+computacional|valida(ç|c)(ã|a)o\s+visual|visual\s+qa|inspe(ç|c)(ã|a)o\s+visual', re.I)

_RESEARCH = re.compile(
    r'\bpesquis(a|ar)\b|\binvestig(a|ar|a(ç|c)(ã|a)o)\b|\bcompar\w*'
    r'|estado\s+da\s+arte|\bliteratura\b|\bfontes\b|\bdeep\s?dive|an(á|a)lise\s+de\s+mercado'
    r'|\bconcorr(ê|e)ncia\b|plano\s+de\s+investiga(ç|c)(ã|a)o', re.I)

_LINUX = re.compile(
    r'\bsystemd\b|\bsystemctl\b|\bjournalctl\b|\bservi(ç|c)o\b|\bdaemon\b|\bpacman\b|\byay\b'
    r'|\bapt\b|\bdnf\b|\bpacotes?\b|\bpackages?\b|\binstala(r|(ç|c)(ã|a)o)\b|\bfirewall\b'
    r'|\biptables\b|\bnftables\b|\bufw\b|\bdns\b|\bvpn\b|\bmount\b|\bfilesystem\b|\bfstab\b'
    r'|\bpermiss(õ|o)es\b|\bpermissions?\b|\bprocessos?\b|\bkernel\b|\bdrivers?\b|\bgpu\b'
    r'|\bvulkan\b|\bollama\b|\bmem(ó|m)ria\b|\bstorage\b|\bdisco\b|\bparti(ç|c)(ã|a)o\b'
    r'|\bservidor\b|\bssh\b|\btcp\b|\budp\b|\bcidr\b'
    r'|\bboot\b|\bgrub\b|\bswap\b|\bwifi\b|\bwi-fi\b|\brede\b|\bnetwork\b', re.I)

_CODING = re.compile(
    r'\bcode\b|c(ó|o)digo|\bbugs?\b|\bdebug|depur|\brefactor|\brefator|\bcompil|\bbuild\b'
    r'|\btestes?\b|\bpytest\b|unit\s?test|\bcommit\b|\bgit\b|\brebase\b|\bmerge\b|reposit'
    r'|\bvenv\b|\bpip\b|\bnpm\b|\bpnpm\b|\bcargo\b|\btypescript\b|\bjavascript\b|\bpython\b'
    r'|\breact\b|\bvue\b|\bnode\b|\bdocker\b|\bpodman\b|\bscript\b|\bapi\b|\bclasse\b'
    r'|\bfun(ç|c)(ã|a)o\b|\bapp\b|\baplica(ç|c)(ã|a)o\b|\bjogo\b|\bgame\b'
    r'|\bhtml\b|\bcss\b|\bregex\b|\balgoritm|\bsql\b|backend|frontend|\bframework\b|\bbibliotec', re.I)

_DATA = re.compile(
    r'\bcsv\b|\bparquet\b|\bduckdb\b|\bpolars\b|\bpandas\b|\bdataframe|\bdataset\b|dados\b'
    r'|\bdata\s?analysis|\bdata\s?science|\bestat(í|i)stica|\bcorrela(ç|c)(ã|a)o\b|\bregress(ã|a)o\b'
    r'|\boutliers?\b|\bz-?score|\bm(é|e)dia\b|\bmediana\b|\bhistograma\b|\bvisualiza(ç|c)(ã|a)o\b'
    r'|\bforecast|\bprevis(ã|a)o\b|\bE\s?T\s?L\b|\blimpeza de dados|\blarge\s+datasets?\b|\bvendas?\b', re.I)

_WEB = re.compile(
    r'\bsite\b|\bwebsite\b|\bweb\s?app|\blanding\s?page|\bhtml\b|\bcss\b|\btailwind\b'
    r'|\breact\b|\bvue\b|\bvite\b|\bnext\.?js\b|\bspa\b|\bwireframe|\bmaqueta|mockup'
    r'|\bresponsiv(o|a)\b|\bscreenshot\b|\bdeploy\b|\bportf(ó|o)lio\b|p[áa]ginas?\s+web', re.I)

_STUDY = re.compile(
    r'\bflashcards?\b|\bquiz\b|question(á|a)rio|\bpergunta\s?-?me\b|faz-?me perguntas'
    r'|\bestud(a|á|r)\b|plano\s+de\s+estudo|\bplano\s+de\s+aprendizagem|\baprender\b'
    r'|\bensinar|\bexerc(í|i)cios?\b|\bexame\b|\brevis(ã|a)o\s+espa(ç|c)ada|\bapontamentos\b'
    r'|\bresumo escolar|\bmapa de conceitos|\bmapa mental|\bli(ç|c)(ã|a)o\b|\btutorial\b', re.I)

_PM = re.compile(
    r'\bbacklog\b|\bmilestones?\b|\bsprints?\b|\bkanban\b|\broadmap\b|\b stakeholders\b'
    r'|\brequisitos\b|\bgantt\b|\bdepend(ê|e)ncias\b|\bplano de projeto|\bplano de projecto'
    r'|\bgest(ã|a)o de projeto|\bgest(ã|a)o de projeto|\bproject plan|\bproject manager'
    r'|\bstatus report|\bprogresso do projeto|\bpr(ó|o)ximos passos\b', re.I)

_SIGNALS = (
    ("SECURITY", _SECURITY),
    ("OSINT", _OSINT),
    ("OFFICE", _OFFICE),
    ("DOCUMENTS", _DOCUMENTS),
    ("VISION", _VISION),
    ("RESEARCH", _RESEARCH),
    ("DATA", _DATA),
    ("WEB", _WEB),
    ("STUDY", _STUDY),
    ("PM", _PM),
    ("LINUX", _LINUX),
    ("CODING", _CODING),
)


def _signals(text: str) -> dict[str, list[str]]:
    """Texto matched REAL por domínio. finditer+group(0) (findall devolve grupos,
    não o match completo — com alternâncias multi-grupo tipo mem(ó|m)ria o texto
    matched perde-se)."""
    hits: dict[str, list[str]] = {}
    for name, rx in _SIGNALS:
        ms = [m.group(0) for m in rx.finditer(text)]
        if ms:
            hits[name] = ms
    return hits


def route(text: str, *, forced: str = "") -> Route:
    """Roteia um pedido. `forced` (ex.: `ai security "..."`) salta a classificação."""
    if forced:
        f = forced.strip().upper()
        if f not in CAPABILITIES:
            raise ValueError(f"capability desconhecida: {forced!r} (válidas: {', '.join(CAPABILITIES)})")
        return Route(intent=f, capabilities=[f], matched=[], forced=True)
    hits = _signals(text or "")
    caps = [d for d in _PRIORITY if d in hits]
    matched = [ms[0] for ms in (hits[d] for d in caps) if ms]
    return Route(intent=(caps[0] if caps else "GENERAL"),
                 capabilities=caps or ["GENERAL"], matched=matched[:8], forced=False)


def hybrid(text: str) -> list[str]:
    """Capabilities envolvidas num pedido, ordenadas por prioridade (encadeamento)."""
    return route(text).capabilities


# ---------------------------------------------------------------------------
# Gate chat vs. agentic: perguntas puras respondem-se directamente (sem gastar
# tools nem loop); verbos de acção sobre ficheiros/sistema pedem o agente.
# ---------------------------------------------------------------------------
_EXPLAIN = re.compile(
    r'^\s*(explica|explicame|explica-me|explicar|diz-me|dizme|que é|que e|o que (é|e)'
    r'|o que (sã|a)o|quem (é|e)|como funciona|porque|por que|qual (é|e)|quais (sã|a)o'
    r'|define|resumo o que|podes explicar|podes dizer)', re.I)

_ACTION = re.compile(
    # formas imperativas COMPLETAS (stem + \b final não casa a meio da palavra:
    # 'diagnostica'/'configura'/'instala' iam para chat sem tools — bug apanhado
    # pela bateria de orquestração)
    r'\b(corrig[aeo]|corrigir|cria|criar|implement[ae]|implementar|apag[ae]|apagar'
    r'|elimin[ae]|eliminar|instal[ae]|instalar|configur[ae]|configurar'
    r'|execut[ae]|executar|diagnostic[ae]|diagnosticar|refactor|refator|gera|gerar'
    r'|constr(?:ó|o)i|construir|construa|otimiz[ae]|otimizar|optimiz[ae]|migr[ae]|migrar'
    r'|atualiz[ae]|atualizar|rev(?:ê|e)|escreve|gravar|guarda|renome(?:i|e)a|renomear'
    r'|move|converte|compila|testa|corrige|analisa|audita|procura no|encontra no'
    r'|revis(?:a|e)|verifica|valida|monitoriza|planeia|planear|limpa|resume'
    r'|list(?:a|ar) os ficheiros|modifica|altera'
    r'|\bfaz\b|\bresolve\b|\bprocessa\b|\bprepara\b|\bextrai\b|\bcompara\b)\b', re.I)


_STATEQ = re.compile(
    # perguntas sobre ESTADO VIVO do sistema: precisam de tools (agent), não chat
    r'\b(ficheiros?|directório|diretório|pasta|processos?|servi(ç|c)os?|portas?\s+(abertas?)?'
    r'|disco|espa(ç|c)o\s+em\s+disco|gpu|vram|uptime|tempo\s+de\s+atividade|pacotes\s+instalados?'
    r'|carga\s+do\s+sistema|temperatura)\b', re.I)


# conversação que corrige/esclarece ou pensa em voz alta — mesmo com sinais de
# domínio ("na verdade queria dizer UDP") continua a ser chat, não task
_CONVERSATIONAL = re.compile(
    r'^\s*(na verdade|na realidade|ops|desculpa|perdão|queria dizer|na verdade queria'
    r'|estou a pensar|estava a pensar|estou a considerar|gostava de|talvez deva|e se)', re.I)

# cowork / continuação de projecto — precisa inspeccionar o projecto (tools), não
# é chat mesmo que pareça pergunta curta ("o que falta?")
_COWORK = re.compile(
    r'(v[eê] onde fic|s onde (fic|est)|o que falta|continua\b|encontra problemas?'
    r'|melhora (isto|isso)|mostra-me onde|onde estamos|estado do pro[jy]ecto'
    r'|pr[óo]ximos passos)', re.I)


def wants_chat(text: str) -> bool:
    """True -> resposta directa (chat one-shot no backend), sem loop agêntico.
    Pergunta pura ('explica-me como funciona o systemd') -> chat mesmo com sinais
    de domínio. Pedido com verbo de acção ('analisa este PDF', 'corrige o bug')
    -> agente (precisa de tools). Pergunta explícita sem verbo de acção ('como
    está a memória deste projeto?') -> conversa (o modelo responde do contexto
    sem abrir um loop de execução). Excepção: perguntas sobre estado VIVO do
    sistema (ficheiros/processos/portas/disco) vão ao agente — o chat não tem
    tools e ou recusa ou alucina."""
    t = text or ""
    # correcção / thinking aloud -> chat mesmo com sinais ("na verdade era UDP")
    if _CONVERSATIONAL.match(t.strip()):
        return True
    # cowork / continuação -> agent mesmo que pareça chat curto ("o que falta?")
    if _COWORK.search(t):
        return False
    if _ACTION.search(t):
        return False
    if _STATEQ.search(t):
        return False
    # referência a ficheiro concreto => provavelmente precisa de o ler/manipular
    # (ex.: "organiza as noticias.txt numa tabela") -> tools -> agente
    if re.search(r"[\w.-]+\.(?:txt|pdf|docx|xlsx|pptx|csv|md|json|py|html|js|ts|yaml|yml)\b", t, re.I):
        return False
    if t.rstrip().endswith("?"):
        return True
    if _EXPLAIN.match(t.strip()):
        return True
    # sem sinais de domínio nem acção -> conversa geral -> chat
    return not _signals(t)
