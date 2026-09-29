"""Router de intenções da plataforma (fonte única de verdade).

Um só router, no backend, usado por todas as superfícies (`ai`, `ai agent`,
subagentes). Determinístico e offline: sinais de domínio por regex, resolvidos
por PRIORIDADE e não por ordem de definição. O classificador LLM (qwen3:4b) foi
abolido — lento (~5s), instável; a heurística ordenada ganha em latência (0ms)
e previsibilidade. Override manual disponível: `ai security "..."`
(por cima, `ai agent ...` corre sempre o loop universal).

Capabilities:
  GENERAL, CODING, DATA, CONTENT, DOCS, RESEARCH, OPS, OSINT,
  SECURITY, STUDY, PM, VISION

Superfícies (missão NEXT GENERATION): `code`->CODING, `content`->CONTENT,
`data`->DATA, `docs`->DOCS, `research`->RESEARCH, `ops`->OPS, `hack`->SECURITY,
`osint`->OSINT — todas sobre o MESMO backend. `ai` mantém o encaminhamento
automático entre todas (auto-routing híbrido §11/§27).

Evolução de semântica (contratos antigos preservados como aliases):
  - site/website/landing page/web app -> CODING (um site é CODE, missão §2);
    WEB permanece como alias de CODING para tarefas antigas.
  - Excel/XLSX é amígdalo: DOCUMENT generation ("cria um Excel", "formata uma
    folha") -> DOCS; DATA analysis ("analisa", "calcula", "agrega") -> DATA
    (o sinal concreto de análise ganha à menção de formato, missão §4).
  - LINUX -> OPS (mesma semântica de sistema; alias mantido).
  - OFFICE -> DOCS (alias mantido).

Encadeamento (pedidos híbridos): route().capabilities devolve a lista ORDENADA
de capabilities envolvidas — o runtime usa-a para reunir contexto/tools; a UI
mostra-a ao utilizador. Ex.:
  "analisa este código, identifica a vulnerabilidade e corrige-a"
      -> intent=SECURITY, capabilities=[SECURITY, CODING]
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

CAPABILITIES = ("GENERAL", "CODING", "DATA", "CONTENT", "DOCS", "RESEARCH", "OPS",
                "OSINT", "SECURITY", "STUDY", "PM", "VISION")

# aliases de compatibilidade: routing antigo -> capability actual. Aceites em
# route(forced=...) e resolvidos em capabilities por sinais; nunca removidos sem
# migrar testes/datasets que os referenciem.
CAPABILITY_ALIASES = {"WEB": "CODING", "LINUX": "OPS", "OFFICE": "DOCS",
                      "DOCUMENTS": "DOCS"}

# prioridade de resolução: domínios especializados ganham a genéricos.
# DOCS antes de DATA: a menção de formato (xlsx) sem verbo de análise é
# documental; sinais ANALÍTICOS (agregação/estatística/ETL) empurram para DATA
# via _DATA_ANALYTIC no desempate do route().
_PRIORITY = ("SECURITY", "OSINT", "CONTENT", "OPS", "DOCS", "VISION",
             "RESEARCH", "DATA", "STUDY", "PM", "CODING")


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
_CRED = (r'(?:\bsegredos?\b|\bsecrets?\b|\bcredencia(?:l|is)\b|\bcredentials?\b|\bpasswords?\b'
         r'|\bpalavras?[- ]passe\b|\bsenhas?\b|\bapi[ _-]?keys?\b|\bchaves?\s+(?:de\s+)?(?:api|acesso)\b'
         r'|\baccess[ _-]?tokens?\b|\btokens?\s+de\s+acesso\b)')
_EXPOSTO = (r'(?:\bexpost[oa]s?\b|\bexposed\b|\bleak(?:ed|s)?\b|\bvaz(?:ad[oa]s?|ament[oa]s?|aram|ou)\b'
            r'|\bhard-?coded?\b|\bhardcod\w*|\bem\s+claro\b|\bplain-?\s?text\b|\bcomprometid[oa]s?\b'
            r'|\bcompromised\b|\brotat\w*|\brota[çc][ãa]o\b|\brevog\w*|\brevok\w*)')
_CRED_QUAL = (r'(?:' + _EXPOSTO + r'|\baudit\w*|\bscan\w*|\bprocur\w*|\bsearch\w*|\bdetect\w*'
              r'|\bdeteta\w*|\bdetecta\w*|\bfind\b|\bencontr\w*|\bverifica\w*|\bcheck\w*)')
# Audit 2026-09-28: «handshake» sozinho é vocabulário de redes (TCP, TLS), não
# de ofensiva. Só conta com contexto wireless/ofensivo na mesma frase; deauth,
# hashcat, crack e pcap continuam a disparar pelos seus próprios termos.
_HANDSHAKE_CTX = (r'(?:wpa[23]?|wifi|wi-?fi|wireless|pmkid|eapol|aircrack|airodump|'
                  r'deauth|hashcat|crack\w*|captur\w*|\.cap\b|four-?way|4-?way|'
                  r'quatro\s+vias)')
_HANDSHAKE = (r'\bhandshake\b[^.!?\n]{0,60}?' + _HANDSHAKE_CTX +
              r'|' + _HANDSHAKE_CTX + r'[^.!?\n]{0,60}?\bhandshake\b')

_SECURITY = re.compile(
    r'\bseguran[çc]a\b|\bsegur\b|\bsecurity\b|hardening|\bxss\b|\bsqli\b|sql\s*inject|\bssrf\b|\bxxe\b|\bcsrf\b|\bprivesc\b|priv[- ]?esc'
    r'|\bfoothold\b|\bexploit|\bvulnerab|\bcves?\b|\bctf\b|\bhashcat\b|\bmetasploit\b'
    r'|\bmsfvenom\b|\bdeauth\b|' + _HANDSHAKE + r'|\bbypass\b|\bwebshell\b|\bpayloads?\b|\bcrack'
    r'|\bsha-?\d{3}\b|\bmd5\b|\bbcrypt\b'
    r'|\bpcap\b|captura\s+de\s+(rede|tr(á|a)fego)|an[áa]lise\s+de\s+tr[áa]fego'
    # §43 credenciais: nunca uma palavra isolada. `.env` real (não .env.example)
    # conta sozinho; segredo/credencial/password/API key só com um qualificador
    # de exposição ou auditoria na mesma frase; «token» (tokenizer, max_tokens)
    # só com exposição explícita
    r'|(?<![\w.])\.env\b(?!\.(?:example|sample|template|dist)\b)'
    r'|' + _CRED + r'[^.!?\n]{0,60}?' + _CRED_QUAL + r'|' + _CRED_QUAL + r'[^.!?\n]{0,60}?' + _CRED
    + r'|\btokens?\b[^.!?\n]{0,60}?' + _EXPOSTO + r'|' + _EXPOSTO + r'[^.!?\n]{0,60}?\btokens?\b', re.I)

_OSINT = re.compile(
    r'\bosint\b|\brecon\b|\bpentest\b|\bred\s?team\b|\bnmap\b|\bmasscan\b|\bsubdom'
    r'|port\s?scan|\bvarredura\b|\bshodan\b|\bcensys\b|\bwhois\b|\bbreach\b|\bleak\b'
    r'|\bvaz(ou|amento)\b|\bdorks?\b|\btakeover\b|\btheharvester\b|\bmaigret\b|\bholehe\b'
    r'|\bdarkweb\b|\bonion\b|\bbug\s?bounty\b|\bfootprint\b|\bphoneinfoga\b|\bfuga\b', re.I)

_CONTENT = re.compile(
    r'\bimagens?\s+(?:de\s+)?(?:gera|cria|edit|modif|desen)\w*'
    r'|gera(?:r|ç|c)(?:[ãa]o)?\s+(?:de\s+)?(?:imagens?|v[íi]deos?|audio|[áa]udio)'
    r'|\btext-?to-?image\b|\btext-?to-?video\b|\bimg2img\b|\btxt2vid\b'
    r'|\bthumbnail\b|\bsubt[íi]tulos?\b|\blegendas?\b|\bdublagem\b|\blocução\b|\blocu[çc][ãa]o\b'
    r'|\btts\b|\bstt\b|\btext-?to-?speech\b|\bspeech-?to-?text\b|\bvoice-?over\b'
    r'|\btranscrev|\btranscri(?:[çc][ãa]o)\s+(?:de|do|da)?\s*(?:[áa]udio|v[íi]deo|reuni[ãa]o)'
    r'|\bdesenhos?\b|\bilustra(?:[çc][ãa]o|ções|r|dor)\b|\blogo\b|\bbanners?\b'
    r'|\bmockups?\b|\brender(?:iza|izar|iza[çc][ãa]o)\b|\b3d\b|\bmesh\b|\btextura\b'
    r'|\bmodelo\s+3d\b|\bblender\b|\bcomfyui\b|\bstable\s?diffusion\b|\bmidjourney\b'
    r'|\bflux\b|\bqwen-?image\b|\bwan\b|\bltx\b|\bhunyuan\b|\bcosyvoice\b|\bwhisper\b'
    r'|\bmontagem\s+de\s+v[íi]deo|\bedi[çc][ãa]o\s+de\s+v[íi]deo|\btrim(?:ar|ming)\b'
    r'|\bcompress(?:[ãa]o|ar)\s+(?:o\s+)?v[íi]deo|\bconvert(?:er|er)?\s+(?:o\s+)?v[íi]deo'
    r'|\bextrair\s+(?:frames?|imagens?|audio|[áa]udio)\s+(?:de\s+)?(?:v[íi]deo|filme)'
    r'|\bremove\s+(?:o\s+)?fundo\b|\bupscal(?:e|ing|ar)\b|\bfiltro\b|\bcoloriza(?:[çc][ãa]o)?\b'
    r'|\bpodcast\b|\bvoice\s?clone|\bm[úu]sica\b|\bsonoplastia\b|\befeitos\s+sonoros\b'
    # verbo + artigo opcional + SUBSTANTIVO de media (preciso: não apanha
    # "cria uma aplicação" — só verbos de criação seguidos de media noun)
    r'|\b(?:gera|gerar|cria|criar|edita|editar|desenha|desenhar|modifica|modificar)'
    r'\s+(?:uma?|os?|as?)?\s*(?:imag(?:em|ens)|fotos?|v[íi]deos?|desenhos?|thumbnails?|logos?|paisag(?:em|ens)|retratos?)\b'
    r'|\b(?:faz|fazer)\s+(?:um|uma)?\s*(?:v[íi]deo|logo|thumbnail|desenho)\b'
    # menção nua a vídeo -> CONTENT (§3 video understanding, §17: "analisa este
    # vídeo"); imagem/foto ficam na VISION (compreensão visual de ficheiros)
    r'|\bv[íi]deos?\b', re.I)

_OPS = re.compile(
    r'\bsystemd\b|\bsystemctl\b|\bjournalctl\b|\bservi(ç|c)o\b|\bdaemon\b|\bpacman\b|\byay\b'
    r'|\bapt\b|\bdnf\b|\bpacotes?\b|\bpackages?\b|\binstala(r|(ç|c)(ã|a)o)\b|\bfirewall\b'
    r'|\biptables\b|\bnftables\b|\bufw\b|\bdns\b|\bvpn\b|\bmount\b|\bfilesystem\b|\bfstab\b'
    r'|\bpermiss(õ|o)es\b|\bpermissions?\b|\bprocessos?\b|\bkernel\b|\bdrivers?\b|\bgpu\b'
    r'|\bvulkan\b|\bollama\b|\bmem(ó|m)ria\b|\bstorage\b|\bdisco\b|\bparti(ç|c)(ã|a)o\b'
    r'|\bservidor\b|\bssh\b|\btcp\b|\budp\b|\bcidr\b'
    r'|\bboot\b|\bgrub\b|\bswap\b|\bwifi\b|\bwi-fi\b|\brede\b|\bnetwork\b'
    r'|\bcontainers?\b|\bpodman\b|\bdocker\s+(?:ps|logs|run|compose)\b|\bk8s\b|\bkubernetes\b'
    r'|\bportas?\s+(?:abertas?|em\s+escuta|tcp|udp)\b|\bdevops\b|\bdeploy\b'
    r'|\buptime\b|\bload\s+average\b|\btemperatura\b|\btroubleshoot\b|\bdiagn[óo]stico\b', re.I)

_DOCUMENTS = re.compile(
    r'\bpdf\b|\bdocx?\b|\bpptx?\b|\bdocumentos?\b|\bcv\b|curriculum|\bresumo\b|\bsummar'
    r'|\bocr\b|\bdocling\b|\brelat(ó|o)rio\b|\breport\b|\bcontrato\b'
    r'|\bapresenta(ç|c)(ã|a)o\b|\bpowerpoint\b|\bpresenta\w*\s+(?:em\s+)?pptx?\b'
    r'|\bformat(?:a|ar|a[çc][ãa]o)\s+(?:de\s+)?(?:documento|folha|planilha|xlsx?|excel)\b'
    r'|\bplanilha\b|\bfolha\s+de\s+c(á|a)lculo|\bf(ó|o)rmula\b|\bopenpyxl\b'
    r'|\bexcel\b|\bxlsx?\b|\bword\b', re.I)

_VISION = re.compile(
    r'\bimagem(s)?\b|\bfoto(s)?\b|\bscreenshot|\bdiagrama\b|\bgr(á|a)fic(?:os|as|o|a)?\b|\bvlm\b'
    r'|vis(ã|a)o\s+computacional|valida(ç|c)(ã|a)o\s+visual|visual\s+qa|inspe(ç|c)(ã|a)o\s+visual', re.I)

_RESEARCH = re.compile(
    r'\bpesquis(a|ar)\b|\binvestig(a|ar|a(ç|c)(ã|a)o)\b|\bcompar\w*'
    r'|estado\s+da\s+arte|\bliteratura\b|\bfontes\b|\bdeep\s?dive|an(á|a)lise\s+de\s+mercado'
    r'|\bconcorr(ê|e)ncia\b|plano\s+de\s+investiga(ç|c)(ã|a)o|\bfact.?check|fact-?checking'
    r'|\bs[íi]ntese\b|\baprend(er|izagem)\s+sobre|\bestudo\s+(?:de\s+|sobre)\w*', re.I)

_CODING = re.compile(
    r'\bcode\b|c(ó|o)digo|\bbugs?\b|\bdebug|depur|\brefactor|\brefator|\bcompil|\bbuild\b'
    r'|\btestes?\b|\bpytest\b|unit\s?test|\bcommit\b|\bgit\b|\brebase\b|\bmerge\b|reposit'
    r'|\bvenv\b|\bpip\b|\bnpm\b|\bpnpm\b|\bcargo\b|\btypescript\b|\bjavascript\b|\bpython\b'
    r'|\breact\b|\bvue\b|\bnode\b|\bdocker\b|\bpodman\b|\bscript\b|\bapi\b|\bclasse\b'
    r'|\bfun(ç|c)(ã|a)o\b|\bapp\b|\baplica(ç|c)(ã|a)o\b|\bjogo\b|\bgame\b'
    r'|\bhtml\b|\bcss\b|\bregex\b|\balgoritm|\bsql\b|backend|frontend|\bframework\b|\bbibliotec'
    # superfícies WEB debruçadas em software engineering (missão §2: um site é CODE)
    r'|\bsite\b|\bwebsite\b|\bweb\s?app|\blanding\s?page|\btailwind\b'
    r'|\bvite\b|\bnext\.?js\b|\bspa\b|\bwireframe|\bmaqueta|mockup'
    r'|\bresponsiv(o|a)\b|\bportf(ó|o)lio\b|p[áa]ginas?\s+web', re.I)

_DATA = re.compile(
    r'\bcsv\b|\bparquet\b|\bduckdb\b|\bpolars\b|\bpandas\b|\bdataframe|\bdataset\b|dados\b'
    r'|\bdata\s?analysis|\bdata\s?science|\bestat(í|i)stica|\bcorrela(ç|c)(ã|a)o\b|\bregress(ã|a)o\b'
    r'|\boutliers?\b|\bz-?score|\bm(é|e)dia\b|\bmediana\b|\bhistograma\b|\bvisualiza(ç|c)(ã|a)o\b'
    r'|\bforecast|\bprevis(ã|a)o\b|\bE\s?T\s?L\b|\blimpeza de dados|\blarge\s+datasets?\b|\bvendas?\b'
    r'|\bagrega(ç|c)(ã|a)o|\bagregar|\bgroup\s?by\b|\bpivot\b|\btabela\s+din(â|a)mica\b'
    r'|\ban(?:á|a)lis(?:e|a|ar)\s+(?:o|a|os|as|este|esta|estes|estas)?\s*(?:excel|xlsx?|csv|planilha|folha)\b'
    r'|\bexcel\s+(?:com\s+)?(?:dados|an(á|a)lise|estat|f[óo]rmulas?\s+complex)', re.I)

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
    ("CONTENT", _CONTENT),
    ("OPS", _OPS),
    ("DOCS", _DOCUMENTS),
    ("VISION", _VISION),
    ("RESEARCH", _RESEARCH),
    ("DATA", _DATA),
    ("STUDY", _STUDY),
    ("PM", _PM),
    ("CODING", _CODING),
)

# sinais ANALÍTICOS que decidem Excel/planilha entre DOCS (formato/documento) e
# DATA (análise de dados real, missão §4). Acima de qualquer menção de formato.
_DATA_ANALYTIC = re.compile(
    r'\ban(?:á|a)lis(?:e|a|ar)|\bcalcula|\bc(ó|o)mpila|\bastat[íi]stica|\bagrega'
    r'|\bcorrela|\boutliers?|\bforecast|\bprevis(ã|a)o|\btotais?|\bsum([áa]rio)?\s+(?:por|de)'
    r'|\bgr[áa]fico|\bgroup\s?by\b|\bfiltra|\borden(?:a|ar)\s+por|\bquer(?:y|ies)\b'
    r'|\bquant(?:os|as|idade)|\bm(é|e)dia\b|\bmediana\b|\bdesvio|\bdashboard', re.I)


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


def aliases(cap: str) -> str:
    """Resolve alias legado -> capability actual (WEB->CODING, LINUX->OPS,
    OFFICE/DOCUMENTS->DOCS). Identidade quando não é alias."""
    return CAPABILITY_ALIASES.get(cap, cap)


def route(text: str, *, forced: str = "") -> Route:
    """Roteia um pedido. `forced` (ex.: `ai security "..."`) salta a classificação
    (aliases aceites: forced="web" == forced="coding").

    Disambiguation Excel/planilha (missão §4): quando DOCS e DATA disparam em
    simultâneo e há sinal ANALÍTICO (_DATA_ANALYTIC), a rota primária passa a
    DATA e DOCS fica no encadeamento — 'analisa este Excel' é dados; 'formata
    este Excel' é documento."""
    if forced:
        f = aliases(forced.strip().upper())
        if f not in CAPABILITIES:
            raise ValueError(f"capability desconhecida: {forced!r} (válidas: {', '.join(CAPABILITIES)})")
        return Route(intent=f, capabilities=[f], matched=[], forced=True)
    hits = _signals(text or "")
    caps = [d for d in _PRIORITY if d in hits]
    # desempate DOCS vs DATA por sinais analíticos (concreto > formato)
    if ("DOCS" in caps and "DATA" in caps and "DATA" in hits
            and _DATA_ANALYTIC.search(text or "")):
        caps.remove("DATA")
        caps.insert(0, "DATA")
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

# pedido educado accionável ("podes criar o ficheiro?", "quero que apagues X"):
# é execução, não conversa — mesmo terminando em "?".
_POLITE_ACTION = re.compile(
    r'^\s*(podes|podias|pode|pod[ei]am|consegues?|queres?|quero que|quero'
    r'|gostava que|preciso que|precisas de|d[áa]-me|podes-me|faz(?:-me)? o favor)\b', re.I)

# 1.ª palavra que começa uma frase mas NÃO é verbo (artigo, pronome, interrogativo,
# adjectivo/interjeição comuns) — impede o detector morfológico de disparar nelas.
_NAO_VERBO_INICIAL = {
    "a", "o", "as", "os", "e", "que", "qual", "quais", "quem", "onde", "quando",
    "porque", "porquê", "como", "um", "uma", "este", "esta", "isto", "isso",
    "aquilo", "de", "do", "da", "em", "no", "na", "se", "sim", "nao", "não",
    "talvez", "ok", "interessante", "obrigado", "obrigada", "bom", "boa", "ola", "olá",
}
_PRIMEIRA_PALAVRA = re.compile(r'^\s*([a-zà-ú]+)', re.I)


def _is_imperative(t: str) -> bool:
    """Modo imperativo / pedido accionável dirigido ao agente, detectado por
    ESTRUTURA (não por whitelist de verbos): pedido educado explícito, ou frase
    iniciada por verbo regular PT (termina em -a/-e/-i/-ar/-er/-ir). Execution-first:
    a decisão executar-vs-explicar não pode depender de o verbo estar numa lista.
    Chat explícito (_EXPLAIN/_CONVERSATIONAL) e pergunta pura têm sempre prioridade."""
    t = (t or "").strip()
    if _EXPLAIN.match(t) or _CONVERSATIONAL.match(t):
        return False
    if _POLITE_ACTION.search(t):
        return True
    if t.endswith("?"):
        return False
    m = _PRIMEIRA_PALAVRA.match(t)
    if not m:
        return False
    w = m.group(1).lower()
    if w in _NAO_VERBO_INICIAL:
        return False
    return len(w) >= 3 and bool(re.search(r'(a|e|i|ar|er|ir)$', w))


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
    # modo imperativo / pedido educado accionável, detectado por estrutura e não
    # por whitelist de verbos (execution-first): "descarrega X", "podes criar Y?"
    if _is_imperative(t):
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


def is_informational(text: str) -> bool:
    """Pedido explicitamente informativo ('explica X', 'o que é Y', pergunta com
    '?') sem verbo de acção, cowork, estado vivo nem ficheiro concreto. Pede uma
    resposta; não autoriza alterar ficheiros do projecto (policy)."""
    t = (text or "").strip()
    return wants_chat(t) and (bool(_EXPLAIN.match(t)) or t.endswith("?"))
