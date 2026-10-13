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
    r'|\bmsfvenom\b|\bdeauth\b|' + _HANDSHAKE + r'|\bwebshell\b|\bcrack'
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
    r'|port\s?scan|\bvarredura\b|\bshodan\b|\bcensys\b|\bwhois\b|\bbreach\b'
    r'|\bvaz(ou|amento)\b|\bdorks?\b|\btakeover\b|\btheharvester\b|\bmaigret\b|\bholehe\b'
    r'|\bdarkweb\b|\bonion\b|\bbug\s?bounty\b|\bfootprint\b|\bphoneinfoga\b', re.I)

# nome de media seguido de extensão de texto/código/documento é um ficheiro
# comum («cria um logo.txt»), não um pedido de media
_NAO_TEXTO = (r'(?!\.(?:txt|md|json|csv|py|html?|css|js|ts|ya?ml|log|ini|toml|sh'
              r'|docx?|pdf|xlsx?|pptx?)\b)')

_CONTENT = re.compile(
    r'\bimagens?\s+(?:de\s+)?(?:gera|cria|edit|modif|desen)\w*'
    r'|gera(?:r|ç|c)(?:[ãa]o)?\s+(?:de\s+)?(?:imagens?|v[íi]deos?|audio|[áa]udio)'
    r'|\btext-?to-?image\b|\btext-?to-?video\b|\bimg2img\b|\btxt2vid\b'
    r'|\bthumbnail\b|\bsubt[íi]tulos?\b|\blegendas?\b|\bdublagem\b|\blocução\b|\blocu[çc][ãa]o\b'
    r'|\btts\b|\bstt\b|\btext-?to-?speech\b|\bspeech-?to-?text\b|\bvoice-?over\b'
    r'|\btranscrev|\btranscri(?:[çc][ãa]o)\s+(?:de|do|da)?\s*(?:[áa]udio|v[íi]deo|reuni[ãa]o)'
    r'|\bdesenhos?\b|\bilustra(?:[çc][ãa]o|ções|r|dor)\b|\bbanners?\b'
    # «logo» é sobretudo advérbio PT («logo a seguir»): só logótipo ou artigo +
    # logo que não seja um ficheiro de texto (logo.txt) conta como media
    r'|\blog[oó]tipos?\b|\b(?:um|o|novo|nosso|meu|teu)\s+logo\b' + _NAO_TEXTO +
    r'|\bmockups?\b|\b3d\b|\btextura\b'
    r'|\bmodelo\s+3d\b|\bblender\b|\bcomfyui\b|\bstable\s?diffusion\b|\bmidjourney\b'
    r'|\bflux\b|\bqwen-?image\b|\bwan\s?-?(?:2(?:\.\d)?|i2v|t2v)\b|\bltx\b|\bhunyuan\b|\bcosyvoice\b|\bwhisper\b'
    r'|\bmontagem\s+de\s+v[íi]deo|\bedi[çc][ãa]o\s+de\s+v[íi]deo|\btrim(?:ar|ming)\b'
    r'|\bcompress(?:[ãa]o|ar)\s+(?:o\s+)?v[íi]deo|\bconvert(?:er|er)?\s+(?:o\s+)?v[íi]deo'
    r'|\bextrair\s+(?:frames?|imagens?|audio|[áa]udio)\s+(?:de\s+)?(?:v[íi]deo|filme)'
    r'|\bremove\s+(?:o\s+)?fundo\b|\bupscal(?:e|ing|ar)\b|\bcoloriza(?:[çc][ãa]o)?\b'
    r'|\bpodcast\b|\bvoice\s?clone|\bm[úu]sica\b|\bsonoplastia\b|\befeitos\s+sonoros\b'
    # verbo + artigo opcional + SUBSTANTIVO de media (preciso: não apanha
    # "cria uma aplicação" — só verbos de criação seguidos de media noun)
    # (`\s++…\s*+`: com `\s+…?\s*` os dois quantificadores repartiam os espaços
    # a seguir ao verbo, O(n²): «cria» + 8000 espaços = 0,9 s por chamada)
    r'|\b(?:gera|gerar|cria|criar|edita|editar|desenha|desenhar|modifica|modificar)'
    r'\s++(?:(?:uma?|os?|as?)\s*+)?(?:imag(?:em|ens)|fotos?|v[íi]deos?|desenhos?|thumbnails?|logos?|paisag(?:em|ens)|retratos?)\b'
    + _NAO_TEXTO +
    r'|\b(?:faz|fazer)\s+(?:(?:um|uma)\s+)?(?:v[íi]deo|thumbnail|desenho)\b|\b(?:faz|fazer)\s+um\s+logo\b' + _NAO_TEXTO +
    # menção nua a vídeo -> CONTENT (§3 video understanding, §17: "analisa este
    # vídeo"); imagem/foto ficam na VISION (compreensão visual de ficheiros)
    r'|\bv[íi]deos?\b', re.I)

_OPS = re.compile(
    r'\bsystemd\b|\bsystemctl\b|\bjournalctl\b|\bdaemon\b|\bpacman\b|\byay\b'
    r'|\bapt\b|\bdnf\b|\bpacotes?\b|\bpackages?\b|\binstala(r|(ç|c)(ã|a)o)\b|\bfirewall\b'
    r'|\biptables\b|\bnftables\b|\bufw\b|\bdns\b|\bvpn\b|\bmount\b|\bfilesystem\b|\bfstab\b'
    r'|\bpermiss(õ|o)es\b|\bpermissions?\b|\bkernel\b|\bdrivers?\b|\bgpu\b'
    r'|\bvulkan\b|\bollama\b|\bstorage\b|\bdisco\b|\bparti(ç|c)(ã|a)o\b'
    r'|\bservidor\b|\bssh\b|\btcp\b|\budp\b|\bcidr\b'
    r'|\bboot\b|\bgrub\b|\bswap\b|\bwifi\b|\bwi-fi\b|\bnetwork\b'
    # «rede social/neuronal» são substantivos compostos, não redes de sistema
    r'|\brede\b(?!\s+(?:social|neuronal|neural|de\s+contactos))|\bwan\b|\bvlan\b'
    r'|\bplaca\s+gr[áa]fica\b|/var/log\b|\bsyslog\b|\bdmesg\b|\bnginx\b'
    # EN (opevo 2026-10-06): estado de portas/disco/processos
    r'|\b(?:open|listening)\s+ports?\b|\bports?\b[^.!?\n]{0,30}?\b(?:open|listening|in\s+use)\b'
    r'|\brunning\s+processes\b'
    r'|\bcontainers?\b|\bpodman\b|\bdocker\s+(?:ps|logs|run|compose)\b|\bk8s\b|\bkubernetes\b'
    r'|\bportas?\s+(?:abertas?|em\s+escuta|tcp|udp)\b|\bdevops\b|\bdeploy\b'
    r'|\buptime\b|\bload\s+average\b|\btroubleshoot\b|\bdiagn[óo]stico\b', re.I)

_DOCUMENTS = re.compile(
    r'\bpdf\b|\bdocx?\b|\bpptx?\b|\bdocumentos?\b|\bcv\b|curriculum|\bresumo\b|\bsummar'
    r'|\bocr\b|\bdocling\b|\brelat(ó|o)rio\b|\breport\b|\bcontrato\b'
    r'|\bapresenta(ç|c)(ã|a)o\b|\bpowerpoint\b|\bpresenta\w*\s+(?:em\s+)?pptx?\b'
    r'|\bformat(?:a|ar|a[çc][ãa]o)\s+(?:de\s+)?(?:documento|folha|planilha|xlsx?|excel)\b'
    r'|\bplanilha\b|\bfolha\s+de\s+c(á|a)lculo|\bf(ó|o)rmula\b|\bopenpyxl\b'
    r'|\bexcel\b|\bxlsx?\b'
    # «word» em EN é «palavra»: só Word (o editor) — ms/microsoft word, word
    # document/file, ou determinante PT («este word», «em word»)
    r'|\b(?:ms|microsoft)\s+word\b|\bword\s+(?:documents?|files?|docs?)\b'
    r'|\b(?:este|esse|o|um|num|no|em|para|de)\s+word\b', re.I)

_VISION = re.compile(
    r'\bimagem(s)?\b|\bfoto(s)?\b|\bscreenshot|\bdiagrama\b|\bvlm\b'
    r'|vis(ã|a)o\s+computacional|valida(ç|c)(ã|a)o\s+visual|visual\s+qa|inspe(ç|c)(ã|a)o\s+visual', re.I)

_RESEARCH = re.compile(
    r'estado\s+da\s+arte|\bliteratura\b|\bdeep\s?dive|an(á|a)lise\s+de\s+mercado'
    r'|\bconcorr(ê|e)ncia\b|plano\s+de\s+investiga(ç|c)(ã|a)o|\bfact.?check|fact-?checking'
    r'|\bs[íi]ntese\b|\baprend(er|izagem)\s+sobre|\bestudo\s+(?:de\s+|sobre)\w*'
    r'|\bresearch\b|\bsearch\s+(?:the\s+)?(?:web|internet|online)\b|\blook\s+up\s+online\b'
    r'|\bcite\s+(?:the\s+)?sources\b|\bwith\s+sources\b', re.I)

# «testes clínicos/de sangue», «blood tests», «testes A/B» não são testes de
# código: nem sinal CODING nem objecto LOCAL (o veto LOCAL tirava RESEARCH a
# «pesquisa os testes clínicos sobre metformina», opevo 2026-10-06)
_TESTES = (r'\btestes?\b(?!\s+(?:cl[íi]nic|m[ée]dic|laborat|gen[ée]tic|de\s+(?:sangue|urina'
           r'|gravidez|covid|adn|dna|qi|personalidade|aptid|condu[çc])|a/b))')

_CODING = re.compile(
    r'\bcode\b|c(ó|o)digo|\bbugs?\b|\bdebug|depur|\brefactor|\brefator|\bcompil|\bbuild\b'
    r'|' + _TESTES + r'|\bpytest\b|unit\s?test|\bcommit\b|\bgit\b|\brebase\b|\bmerge\b|reposit'
    r'|\bvenv\b|\bpip\b|\bnpm\b|\bpnpm\b|\bcargo\b|\btypescript\b|\bjavascript\b|\bpython\b'
    r'|\breact\b|\bvue\b|\bnode\b|\bdocker\b|\bpodman\b|\bscript\b|\bapi\b|\bclasse\b'
    r'|\bfun(ç|c)(ã|a)o\b|\bfun[çc][õo]es\b|\bapp\b|\baplica(ç|c)(ã|a)o\b|\bjogo\b|\bgame\b'
    r'|\bhtml\b|\bcss\b|\bregex\b|\balgoritm|\bsql\b|backend|frontend|\bframework\b|\bbibliotec'
    # superfícies WEB debruçadas em software engineering (missão §2: um site é CODE)
    r'|\bsite\b|\bwebsite\b|\bweb\s?app|\blanding\s?page|\btailwind\b'
    r'|\bvite\b|\bnext\.?js\b|\bspa\b|\bwireframe|\bmaqueta|mockup'
    r'|\bresponsiv(o|a)\b|\bportf(ó|o)lio\b|p[áa]ginas?\s+web'
    r'|\bfugas?\s+de\s+mem[óo]ria\b|\bmemory\s+leaks?\b'
    r'|\b(?:failing|failed|broken|unit|integration|regression|flaky)\s+tests?\b'
    r'|\btests?\s+(?:suite|fail\w*|pass\w*|cases?|coverage)\b|\btest_\w+\.py\b', re.I)

_DATA = re.compile(
    r'\bcsv\b|\bparquet\b|\bduckdb\b|\bpolars\b|\bpandas\b|\bdataframe|\bdataset\b|dados\b'
    r'|\bdata\s?analysis|\bdata\s?science|\bestat(í|i)stica|\bcorrela(ç|c)(ã|a)o\b|\bregress(ã|a)o\b'
    r'|\boutliers?\b|\bz-?score|\bm(é|e)dia\b|\bmediana\b|\bhistograma\b|\bvisualiza(ç|c)(ã|a)o\b'
    r'|\bforecast|\bprevis(ã|a)o\b(?!\s+(?:do\s+tempo|meteorol))|\bE\s?T\s?L\b|\blimpeza de dados'
    r'|\blarge\s+datasets?\b|\bgr[áa]ficos?\b'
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

# ---------------------------------------------------------------------------
# Termos polissémicos (opevo 2026-10-06). Palavras correntes que só são sinal de
# domínio com um qualificador na MESMA frase — o princípio já aplicado a
# handshake e credenciais, generalizado. Sem qualificador não contam para
# domínio nenhum. Motivo: a rota decide verificação (SECURITY/OSINT/RESEARCH/
# DATA/DOCS são STRICT), modelo (SECURITY -> cy4k), placement e o caminho de
# execução (CONTENT -> job de media). Reproduzido em E2E: «logo a seguir» ia
# para CONTENT, «payload JSON» para SECURITY, «guarda isto na memória» para OPS
# (o planner escreveu .env/config.json), «compara a.txt e b.txt» para RESEARCH
# (INCOMPLETE por falta de fontes).
# ---------------------------------------------------------------------------
# objecto LOCAL concreto: ficheiro com extensão, caminho, ou substantivo de
# código/sistema de ficheiros
_LOCAL = (r'[\w-]+\.(?:txt|md|py|csv|json|ya?ml|log|ini|toml|cfg|conf|html?|css|js|ts|sh|pdf'
          r'|docx?|xlsx?|pptx?|sql|xml|c|h|cpp|go|rs|java)\b|(?:^|\s)~?\.{0,2}/[\w.-]'
          r'|\bficheiros?\b|\bpastas?\b|\bdire(?:c)?t[óo]rios?\b|\bfun[çc](?:[ãa]o|[õo]es)\b'
          r'|\bclasses?\b|\bm[óo]dulos?\b|\bcolunas?\b|\blinhas?\b|\bfiles?\b|\bfolders?\b'
          r'|\bfunctions?\b|' + _TESTES
          + r'|(?<!clinical\s)(?<!medical\s)(?<!blood\s)(?<!lab\s)\btests?\b'
          r'|\blogs?\b|\bc[óo]digo\b|\bcode\b'
          r'|\bproje(?:c)?to\b|\breposit[óo]rio\b|\brepo\b|\bcommits?\b|\bbranch(?:es)?\b')
_EXTERNO = (r'\bweb\b|\binternet\b|\bonline\b|\bfontes\b|\bsources?\b|\bgoogle\b|\bartigos?\b'
            r'|\bpapers?\b|\bnot[íi]cias\b|\bdocumenta[çc][ãa]o\s+oficial\b'
            # recência = conhecimento de fora do projecto («vulnerabilidades
            # recentes em JWT», mesmo com «código do projeto» na mesma frase)
            r'|\brecentes?\b|\b[úu]ltim[oa]s\s+(?:vers|vulnerab|not|novidad|tend)\w*|\blatest\b'
            r'|\brecent\b|\bnovidades\b|\btend[êe]ncias\b|\bCVEs?\b')
# objecto de sistema operativo (serviço/processo/memória no sentido do SO)
_CTX_SO = (r'systemd|systemctl|daemon|\.service\b|\bunit\b|\bpid\b|\bcpu\b|\bram\b|\bswap\b'
           r'|\bkill\b|\bmat(?:a|ar)\b|\btermin(?:a|ar)\b|\bzombie|a\s+correr|em\s+execu[çc][ãa]o'
           r'|\bconsum\w*|\busa(?:r|ndo|m)?\b|\buso\b|\butiliza\w*|\bactiv\w*|\bativ\w*|\binactiv\w*'
           r'|\binativ\w*|\barranc\w*|\breinici\w*|\brestart\w*|\bstart\b|\bstop\b|\bstatus\b'
           r'|\bestado\b|\bfalh\w*|\bcrash\w*|\blogs?\b|\bportas?\b|\bescuta\b|\bboot\b|\benable\b'
           r'|\bhabilit\w*|\bdesabilit\w*|\bnginx\b|\bapache\b|\bsshd?\b|\bdocker\b|\bpodman\b'
           r'|\bollama\b|\bqdrant\b|\bpostgres\w*|\bmysql\b|\bredis\b|\bcron\w*|\bservidor\b'
           r'|\bsistema\b|\bm[áa]quina\b|\bcomputador\b|\bpc\b|\blivre\b|\bdispon[íi]ve\w*'
           r'|\bocupad\w*|\bcheia\b|\bquant[ao]s?\b|\bem\s+baixo\b|\bdown\b|\boutage\b'
           r'|\b\d+\s*[gmk]i?b\b|\boom\b|\btop\b|\bhtop\b|\bps\b')
# «disk/memory usage» é estado do SO, salvo quando a frase fala de um objecto de
# código/dados («memory usage of this pandas dataframe», «disk usage ... in
# python»): aí só conta com um objecto de sistema explícito (opevo 2026-10-06)
_CODIGO_EN = (r'\b(?:pandas|numpy|dataframes?|arrays?|python|scripts?|functions?|lists?|dicts?'
              r'|objects?|variables?|tensors?|class(?:es)?|loops?|code|programs?|queries|query)\b'
              r'|[\w-]+\.(?:py|ipynb|js|ts|rs|go|java|c|cpp)\b')
_CTX_SO_EN = (r'\bsystem\b|\bmachine\b|\bservers?\b|\bcomputer\b|\bhost\b|\blaptop\b|\bpc\b'
              r'|\bservices?\b|\bprocess(?:es)?\b|\bcontainers?\b|\bollama\b|\bpodman\b|\bdocker\b'
              r'|\bpartitions?\b|\bmounted\b|(?:^|\s)/\w')
_CTX_DADOS_PESSOAIS = (r'\bdados\b|\binforma[çc]\w*|\bcredencia\w*|\bcredentials?\b|\bpasswords?\b'
                       r'|\bsenhas?\b|\be-?mails?\b|\bpii\b|\bpessoais\b|\bpersonal\b|\bclientes?\b'
                       r'|\bempresa\b|\bcompany\b|\bdump\b|\bbreach\b|\bbase\s+de\s+dados\b'
                       r'|\bdatabase\b|\bcontas?\b|\baccounts?\b|\bdata\b')
_CTX_OFENSIVO = (r'\bxss\b|\bsqli\b|\bsql\b|\binje\w*|\binjection\b|\breverse\b|\bshell\w*|\bexploit\w*'
                 r'|\bmsfvenom\b|\bmeterpreter\b|\bmalicio\w*|\bofensiv\w*|\bwaf\b|\brce\b|\blfi\b'
                 r'|\brfi\b|\bssti\b|\bxxe\b|\bssrf\b|\bfuzz\w*|\bburp\b|\bataque\w*|\battack\w*'
                 r'|\bprivesc\b|\bctf\b|\bstager\b|\bencoder\b|\bsuspeit\w*|\bsuspicious\b'
                 r'|\bmalware\b|\bphishing\b|\bshellcode\b|\bdropper\b|\bofusc\w*|\bobfusc\w*'
                 r'|\banexos?\b|\battachments?\b')
_CTX_HASH = (r'\bcrack\w*|\bquebr\w*|\bcolis\w*|\bcollision\w*|\bpasswords?\b|\bsenhas?\b'
             r'|\bpalavras?[- ]passe\b|\brainbow\b|\bsalt\w*|\binsegur\w*|\bsegur\w*|\bfrac[oa]s?\b'
             r'|\bvulner\w*|\bbrute\w*|\bfor[çc]a\s+bruta\b|\bhashcat\b|\bjohn\b|\bataque\w*'
             r'|\battack\w*|\bweak\b|\bsecure\b')
_CTX_BYPASS = (r'\bauth\w*|\bautentica\w*|\blogin\b|\bwaf\b|\bfirewall\b|\bedr\b|\bantiv\w*|\bav\b'
               r'|\buac\b|\bamsi\b|\b2fa\b|\bmfa\b|\bcaptcha\b|\bseguran[çc]a\b|\bsecurity\b|\bcsp\b'
               r'|\bsandbox\b|\bpaywall\b|\brestri[çc]\w*|\bprote[çc]\w*|\bcontrolo\s+de\s+acesso\b'
               r'|\baccess\s+control\b|\bpermiss\w*|\bfiltro\s+de\s+seguran[çc]a\b')
_CTX_MEDIA = (r'\bimage(?:m|ns)\b|\bimages?\b|\bfotos?\b|\bfotografias?\b|\bv[íi]deos?\b'
              r'|\.(?:png|jpe?g|webp|gif|mp4|mkv|mov|wav|mp3|flac)\b|\bs[ée]pia\b|\bvintage\b'
              r'|\binstagram\b|\bdesfoque\b|\bblur\b|\bnitidez\b|\bsatura[çc][ãa]o\b|\bcontraste\b'
              r'|\bpreto\s+e\s+branco\b|\b[áa]udio\b|\bvoz\b')
_CTX_3D = (r'\b3d\b|\bblender\b|\bv[ée]rtices?\b|\bpol[íi]gonos?\b|\btextura\w*|\b(?:obj|stl|glb|gltf'
           r'|fbx|blend)\b|\bcena\b|\bimage(?:m|ns)\b|\bv[íi]deos?\b|\bframes?\b|\bcycles\b|\beevee\b'
           r'|\banima[çc]\w*')
_CTX_PESQUISA = (r'\bcit\w*|\bcom\s+fontes\b|\bindica\w*|\blista\w*|\bquais\b|\bmostra\w*'
                 r'|\brefer[êe]ncia\w*|\bfi[áa]veis\b|\bprim[áa]rias\b|\bsecund[áa]rias\b|\boficia\w*'
                 r'|\bindependentes?\b|\bbibliogr\w*|\bpesquis\w*|\binvestig\w*|\bverific\w*'
                 r'|\bconfirm\w*|\bnot[íi]cias?\b|\bweb\b|\binternet\b')
_CTX_VENDAS = (r'\bcsv\b|\bxlsx?\b|\bexcel\b|\bdados\b|\btota\w*|\bsoma\w*|\bsum\b|\bm[ée]dia\b'
               r'|\bm[êe]s\b|\bmensa\w*|\btrimestr\w*|\banua\w*|\ban[áa]lis\w*|\banalisa\w*'
               r'|\bgr[áa]fico\w*|\bprevis\w*|\brelat[óo]rio\w*|\btabela\w*|\bevolu\w*'
               r'|\bpor\s+(?:m[êe]s|regi[ãa]o|produto|ano|cliente|categoria|loja)\b|\bcalcul\w*'
               r'|\bquant\w*|\bcresc\w*|\btend[êe]ncia\w*|\bdashboard\b|\bkpis?\b|\bvalor\w*'
               r'|\bmaiores?\b|\bmelhores?\b|\btop\b|\branking\b|\b\d{4}\b')
_CTX_IMAGEM = (r'\.(?:png|jpe?g|webp|gif|bmp|svg)\b|\bimage(?:m|ns)\b|\bscreenshot\w*|\bcaptura\b'
               r'|\bfoto\w*')
_CTX_HARDWARE = (r'\bcpu\b|\bgpu\b|\bsistema\b|\bm[áa]quina\b|\bsensor\w*|\bplaca\b|\bprocessador\b'
                 r'|\bdisco\b|\bnvme\b|\bssd\b|\bventoinha\w*|\baquec\w*|°\s?c\b|\bgraus\b'
                 r'|\bhardware\b|\bcomputador\b|\bport[áa]til\b|\blaptop\b|\bpc\b')

_CONTEXTUAL = tuple((dominio, re.compile(termo, re.I), re.compile(contexto, re.I))
                    for dominio, termo, contexto in (
    ("SECURITY", r'\bpayloads?\b', _CTX_OFENSIVO),
    ("SECURITY", r'\bsha-?\d{3}\b|\bmd5\b|\bbcrypt\b', _CTX_HASH),
    ("SECURITY", r'\bbypass\b', _CTX_BYPASS),
    ("OSINT", r'\bfugas?\b(?!\s+de\s+mem[óo]ria)', _CTX_DADOS_PESSOAIS),
    ("OSINT", r'(?<!memory\s)\bleaks?\b', _CTX_DADOS_PESSOAIS),
    ("CONTENT", r'\bfiltros?\b', _CTX_MEDIA),
    ("CONTENT", r'\bmesh\b|\brender(?:iza|izar|iza[çc][ãa]o)\b', _CTX_3D),
    ("OPS", r'\bservi[çc]os?\b|\bprocessos?\b|\bmem(?:ó|m)ria\b', _CTX_SO),
    ("OPS", r'\btemperatura\b', _CTX_HARDWARE),
    ("OPS", r'\bdisk\s+(?:space|usage)\b|\bmemory\s+usage\b',
     r'^(?![\s\S]*?(?:' + _CODIGO_EN + r'))|' + _CTX_SO_EN),
    ("VISION", r'\bgr[áa]fic(?:os|as|o|a)?\b', _CTX_IMAGEM),
    # verbos genéricos sobre objecto LOCAL não são pesquisa externa («compara
    # a.txt e b.txt» é um diff; «investiga porque falha test_x.py» é debugging):
    # contam sem objecto local, ou com marcador externo explícito (web, fontes)
    ("RESEARCH", r'\bcompar\w*|\binvestig(?:a|ar|a[çc][ãa]o)\b|\bpesquis(?:a|ar)\b',
     r'^(?![\s\S]*?(?:' + _LOCAL + r'))|' + _EXTERNO),
    ("RESEARCH", r'\bfontes\b', _CTX_PESQUISA),
    ("DATA", r'\bvendas?\b', _CTX_VENDAS),
))

# fim de frase: pontuação seguida de espaço/fim, ou nova linha — o ponto de
# «notas.txt» não parte a frase
_FIM_DE_FRASE = re.compile(r'[.!?;](?:\s+|$)|\n')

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
    for frase in _FIM_DE_FRASE.split(text):
        for name, termo, contexto in _CONTEXTUAL:
            ms = [m.group(0) for m in termo.finditer(frase)]
            if ms and contexto.search(frase):
                hits.setdefault(name, []).extend(ms)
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
    r'|define|resumo o que|podes explicar|podes dizer'
    # EN (opevo 2026-10-06)
    r'|(?:please\s+|can\s+you\s+|could\s+you\s+)?(?:explain|tell\s+me\s+(?:about|what|how|why|if|whether))\b'
    r'|what\s+(?:is|are|was|were|does|do)\b|what\'s\b|how\s+(?:does|do|is|are|can|could|should|would)\b'
    r'|why\b|who\s+(?:is|are|was)\b|show\s+me\s+how\b)', re.I)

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

# EN: substantivo de estado do sistema + marcador deíctico/de estado vivo na
# mesma frase («which services are running?», «what is using port 8080?»), ou
# quantidade colada ao substantivo («is the disk full?», «how much free disk
# space is left?»). Sem marcador é pergunta conceptual («what is a process?»,
# «what is the best way to free memory in Python?») e fica no chat.
_STATEQ_EN_NOME = (r'\b(?:files?|folders?|director(?:y|ies)|processes|services?|ports?|disk(?:\s+space)?'
                   r'|gpu|vram|ram|memory|cpu|uptime|packages)\b')
_STATEQ_EN_VIVO = (r'\b(?:this|these|here|my|currently|running|listening|open|installed|in\s+use'
                   r'|using)\b')
_STATEQ_EN = re.compile(
    _STATEQ_EN_NOME + r'[^.!?\n]{0,50}?' + _STATEQ_EN_VIVO + r'|'
    + _STATEQ_EN_VIVO + r'[^.!?\n]{0,50}?' + _STATEQ_EN_NOME + r'|'
    + _STATEQ_EN_NOME + r'\s+(?:is\s+|are\s+)?(?:\w+\s+)?(?:free|used|left|available|full)\b|'
    r'\bhow\s+much\s+(?:free\s+)?(?:disk\s+space|space|memory|ram|vram|swap)\b', re.I)


# conversação que corrige/esclarece ou pensa em voz alta — mesmo com sinais de
# domínio ("na verdade queria dizer UDP") continua a ser chat, não task
_CONVERSATIONAL = re.compile(
    r'^\s*(na verdade|na realidade|ops|desculpa|perdão|queria dizer|na verdade queria'
    r'|estou a pensar|estava a pensar|estou a considerar|gostava de|talvez deva|e se'
    r'|actually\b|sorry\b|i\s+meant\b|i\'?m\s+thinking\b|i\s+was\s+thinking\b|maybe\s+i\s+should\b'
    r'|what\s+if\b)', re.I)

# cowork / continuação de projecto — precisa inspeccionar o projecto (tools), não
# é chat mesmo que pareça pergunta curta ("o que falta?")
_COWORK = re.compile(
    r'(v[eê] onde fic|s onde (fic|est)|o que falta|continua\b|encontra problemas?'
    r'|melhora (isto|isso)|mostra-me onde|onde estamos|estado do pro[jy]ecto'
    r'|pr[óo]ximos passos'
    r'|^\s*(?:continue|keep\s+going)\b|what(?:\'s|\s+is)\s+left\b|where\s+(?:were|are)\s+we\b'
    r'|next\s+steps\b)', re.I)

# pedido educado accionável ("podes criar o ficheiro?", "quero que apagues X"):
# é execução, não conversa — mesmo terminando em "?".
_POLITE_ACTION = re.compile(
    r'^\s*(podes|podias|pode|pod[ei]am|consegues?|queres?|quero que|quero'
    r'|gostava que|preciso que|precisas de|d[áa]-me|podes-me|faz(?:-me)? o favor'
    r'|please|kindly|can\s+you|could\s+you|would\s+you|will\s+you'
    r'|i\s+(?:want|need|would\s+like)\s+you\s+to|i\'d\s+like\s+you\s+to)\b', re.I)

# Inglês (opevo 2026-10-06): o imperativo EN não tem marca morfológica — o
# detector PT só apanhava os verbos em -e (create/delete/write); «count/find/
# fix/check/list ...» caíam no chat e devolviam um tutorial em vez de executar.
# Lista fechada de verbos de acção comuns, só como 1.ª palavra (no meio da frase
# são ambíguos).
_EN_IMPERATIVOS = frozenset('''
    add analyse analyze append apply archive audit backup benchmark build calculate change check
    clean clone commit compare compile compress compute configure convert copy count create debug
    decrypt delete deploy detect diagnose diff disable download draft draw edit enable encrypt export
    extract fetch find fix format generate grep import inspect install investigate kill lint list
    locate make measure merge migrate monitor mount move open optimise optimize organise organize
    parse patch ping plot prepare print profile read rebuild refactor reformat remove rename
    reorganize replace restart restore review rewrite run save scan search set setup show sort split
    start stop summarise summarize sync test tidy trace translate truncate uninstall unzip update
    upgrade upload validate verify write zip'''.split())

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
    if w in _EN_IMPERATIVOS:
        return not re.match(r'show\s+me\s+how\b', t, re.I)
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
    if _STATEQ.search(t) or _STATEQ_EN.search(t):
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
