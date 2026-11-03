"""Prova ligada ao código para «audita app.py em busca de SQL injection e diz-me
a linha vulnerável» (sec_sqli do bench opevo-2026-10-06: a resposta só tinha o
próprio claim como evidência, ficava VERIFICATION_GAP, e «linha 5» errada saía
INCOMPLETE em vez de FAILED).

Mesma arquitectura do `ports_qa`/`kernel_qa`: obrigação do pedido (gramática
fechada, fullmatch) → evidência (os bytes do ficheiro, com âncora sha antes do
1.º passo) → validação tri-estado da parte AFIRMADA da resposta → gate. A
análise é estática (`ast`, nada se executa nem se importa) e não usa o texto do
modelo, relatórios do executor nem códigos de saída de ferramentas.

Classe suportada (e só esta): uma chamada DB-API `.execute/.executemany/
.executescript` cuja consulta é construída por f-string, concatenação, `%` ou
`.format` a partir de um valor com origem num parâmetro da função que a contém
(controlável pelo chamador) ou numa fonte de input conhecida (`input()`,
`request.args/form/...`, `sys.argv`), sem parametrização dessa parte. Os
chamadores não são analisados: «vulnerável» é o padrão demonstrado no código,
não a exploração demonstrada. Uma consulta literal com parâmetros separados é
«parametrizada»; uma literal sem dados, «estática».

Um valor de entrada só conta se for usado APENAS na construção da consulta
(qualquer outro uso, como uma comparação com uma lista branca, pode ser
validação): um parâmetro, na sua função; `request.*`/`sys.argv`, em QUALQUER
sítio do ficheiro (helper, `before_request`, módulo), comparados por (família,
chave): todos os dados de `request` (`args`, `values`, `json`, `get_json()`,
`flask.request`, …) são uma família, e `request.args.get('page')` não valida
`request.args['id']`; `sys.argv[0]` não valida `sys.argv[1]`. Sem chave literal
(objecto inteiro, fatia, variável, `request` passado a uma função desconhecida)
vale para todas; passado a uma função do próprio ficheiro, conta o que ela lê
do parâmetro (um nível). `'--flag' in sys.argv` lê sem validar; com
`argparse`/`optparse`/`getopt` importados o argv nunca é fonte fiável.
Cabeçalhos e cookies são OUTRA família (`request.cab`: um `headers` não valida
`request.args['id']`); os cabeçalhos sem chave comparável (maiúsculas, aliases
como `referrer`), os cookies pelo nome literal; o pedido cru (`environ`, `META`,
`url`, `scope`) conta para as duas (`get_full_path()` só para `request`). Os atributos de
`request` são dados por lista BRANCA de neutros (`method`, `path`, `user`, …):
um desconhecido (`get_full_path_info()`, `_get_current_object()`) vale pelo
pedido inteiro. O `request` global do Flask, o
`sys.argv` e o `input()` só são fonte fiável sem imports de fora da stdlib, das
frameworks conhecidas e dos drivers de BD (nem relativos): código importado pode
lê-los e validá-los sem os receber (`require_numeric('id')`, Flask-WTF,
`configargparse`, sinais); o mesmo com `wsgi_app` reescrito, `sys.orig_argv`
ou `/proc/self/cmdline` lidos, `sys.stdin`/`input` reescritos, ou `sys`/
`builtins` passados a código. Um módulo do projecto com nome da stdlib
(`json.py`) passa por stdlib: limite declarado. O pedido filtrado antes da
vista por código do ficheiro que não o nomeia torna toda a fonte `request.*`
não fiável; reconhece-se pela ESTRUTURA, não pelos nomes: atributos e keywords
de mediação (`request_class`, `parameter_storage_class`, `route_class`,
`dependencies`, `dependency_overrides`, `middleware`, …), middleware registado
(`add_middleware`/`Middleware(…)` salvo CORS/GZip/HTTPS da framework),
funções com parâmetros de middleware, subclasses de classes da framework (salvo
vistas, formulários, modelos, excepções; a classe dinâmica `type(n, bases, d)` e
a escrita ou leitura de dunders contam como introspecção), escrita num objecto de
QUALQUER import (atributo ou subscrito: `app.json.loads = f`,
`app.view_functions['u'] = f`, `json.loads = f`; o mutador, `app.config.update(…)`,
só num objecto da framework) com valor que não é inerte
(salvo `g`/`session` do Flask, os atributos que só actuam na resposta, como
`json_encoder`/`response_class`, e classes só com dados: sem métodos nem
decoradores, bases e valores inertes), e a app entregue a código que não é da stdlib,
framework, driver ou servidor, ou a estes com outro argumento não inerte
(`application = Filtro(app)`, `functools.partial(Filtro, app)`); entregue a uma
função do ficheiro, o corpo dela vê-se como o resto, e a um método da própria app
(`app.register_blueprint(bp)`) é a framework. A app SERVIDA por código do ficheiro
(`app(environ, responder)`, `wsgi(…)` numa closure que a recebe, `app.wsgi_app(…)`,
`app.__call__(…)`), o pedido construído por ele (`app.test_request_context(…)`) e a
app GUARDADA fora de um nome (atributo ou subscrito, tuplo/lista/dicionário que não é
argumento, lambda: `application.app = app`, `return a, db`, `{'p': Flask(…)}`) também.
É app o que `Flask`/`FastAPI`/`get_wsgi_application()`/… criam, pelo nome
original do import (`Flask as _Flask`), o que uma fábrica do ficheiro devolve
(`app = create_app()`, até 3 níveis de fábricas; além disso, mediado) e o atributo
de uma classe do ficheiro (`Config.app`). Uma app que não se reconhece (fábrica
importada, método ou lambda) não tem rotas: os seus decoradores podem validar. «Da framework»
sobre-aproxima: basta UMA ligação do nome vir dela, directamente ou por
atribuição. Num endpoint com `request` por parâmetro, a framework lê os outros
parâmetros e valida-os antes da vista, como (família, chave): o FastAPI lê pelo
NOME (`id: int` e `Query`/`Path`/`Body` validam a query `id`, não `limit`;
`**kw` é a query `kw`), `Header`/`Cookie` valem pela família `request.cab`,
`Depends(f)` com `f` sem parâmetros por nada, `Depends` de um esquema de
segurança que só lê cabeçalhos (`OAuth2PasswordBearer`, `HTTPBearer`, …) pela
família `request.cab`, `Depends(f)` com `f` do ficheiro pelo que os parâmetros de
`f` validam (o FastAPI não tem pedido global; até 3 níveis), e modelos, `alias=`,
`Depends` de outra coisa, `Request` numa dependência ou o próprio `request` com
omissão ou anotação que não é da framework pelo pedido inteiro. A vista referida fora de um argumento directo de
uma chamada da framework (`path("u/", so_numeros(u))`) pode receber outro
pedido. Middleware configurado FORA do ficheiro (outro módulo WSGI,
`MIDDLEWARE` do Django, a app servida embrulhada por outro módulo) não se vê:
limite declarado. Sendo parâmetro, a
função não pode ser decorada (salvo autenticação/cache importados de uma
framework conhecida: `login_required`, …) nem chamada no próprio ficheiro;
sendo `request.*`, só rota (de uma app/router reconhecido ou da framework: não
`@api.get` de um import do projecto ou de uma classe do ficheiro) e autenticação/cache. Um nome definido no ficheiro ou
importado de um módulo do projecto nunca é neutro; `from urllib import request`
não é o pedido, e `url_root`/`script_root`/`accepts` são cabeçalhos.
Limites declarados (r4h, medidos em `recall/r4h/limites`): o caminho
`/proc/self/cmdline` montado por soma (`"cmd" + "line"`), o descritor 0 trocado
por `os.dup2` antes de `input()`, e um setter de propriedade chamado na mesma
linha de uma consulta estática.

«Completa» é relativa às construções que a análise reconhece (f-string, `+`/`%`
com literal de texto ou nome ligado a um, `.format`/`Template`/`join`, literais
`str`/`bytes` com vocabulário SQL, chamadas com nome SQL, introspecção). A
garantia é contra código escrito de forma natural. Texto descodificado de
um literal ou de um nome ligado a um (`base64`/`binascii`/`zlib`, `decode`/
`encode` com codec não trivial como `rot13`/`unicode_escape`, `bytes.fromhex`,
`unquote`/`unescape` de letras codificadas, `chr` numa soma, literal invertido
ou `translate`)
marca a análise incompleta (ronda 4: estas formas não dão True). Outra ofuscação deliberada que não deixe SQL visível num literal
(texto calculado por código arbitrário) continua fora do alcance de uma análise
estática: é um limite declarado, não uma garantia.

Veredicto sobre a resposta INTEIRA (incluindo secções INFERIDO), para o
ficheiro pedido:
- True: análise COMPLETA (nenhuma construção dinâmica de texto, sink fora da
  classe, alias de sink ou origem por decidir fora dos fluxos), as linhas
  citadas são exactamente as dos fluxos vulneráveis, e a resposta é uma
  afirmação em vocabulário afirmativo FECHADO (sem negação, ressalva, outro
  ficheiro, números por explicar; código inline só se for do ficheiro ou de
  vocabulário de código fechado). Lista branca, não lista negra (verifier e
  sec-review 2026-10-16: «falso alarme», «está livre de», «inofensiva»,
  «provavelmente», «`não vulnerável`» passavam uma lista negra).
- False: há um fluxo vulnerável provado que a resposta omite (incluindo «linha
  errada»), a resposta é só uma negação em molde fechado («não há SQL
  injection em app.py») com fluxo provado, ou uma afirmação limpa cita só
  consultas parametrizadas/estáticas, em linhas sem nada fora da análise nem
  chamadas alheias à consulta (`"rows": carrega(conn, q)` na instrução de uma
  estática). Dentro da consulta só são próprias os métodos de um literal, as
  conversões de dados builtin (`int(uid)`, `len(…)`) e, só com argumentos
  inertes, as chamadas do driver, da stdlib, de outros builtins (um nome sem
  ligação só é builtin se existir em `builtins` e nada o puder injectar: `import *`,
  `globals()`, `builtins.x = …`), os métodos do resultado (`fetchall`, …) e os
  de uma própria (`operator.call(db.run, q)`, `asyncio.to_thread(db.run, q)`,
  `map(db.run, qs)` chamam o que recebem); na cadeia do resultado e num
  invólucro, idem, com o resto dos argumentos inerte. Os métodos especiais
  (`__str__`, `__int__`, …) dos argumentos de uma conversão não se seguem. Nada
  refuta com um sink guardado num nome ou em texto (`corre = conn.executescript`,
  `partial(…)`, `methodcaller('executescript', …)`), nem quando o método da consulta
  ou do resultado é definido ou atribuído no ficheiro (`class Repo: def execute(…)`)
  ou o receptor vem de um import do projecto (`from .db import repo`, `db = liga()`).
  Um receptor parâmetro supõe-se o driver: limite declarado.
- None: o resto. Nunca se prova AUSÊNCIA de SQL injection: «não há» nunca é
  True."""
from __future__ import annotations

import ast
import bisect
import builtins
import re
import string
import sys
import unicodedata

from .file_qa import _limpa
from .knowledge import redact_secrets

OPERACOES = frozenset({"sqli"})

# --------------------------------------------------------------------------
# Obrigação: o pedido INTEIRO numa gramática fechada (lição do kernel_qa: um
# saco de palavras de moldura engolia «… e de outras vulnerabilidades»).
# --------------------------------------------------------------------------
_FICHEIRO = r"`?(?P<f>[\w-][\w.-]*(?:/[\w-][\w.-]*)*\.py)`?"
_TEMA = (r"(?:sql[\s-]*injections?|sqli|inje[cç]{1,2}(?:[ãa]o|[õo]es)\s+(?:de\s+)?sql"
         r"|inje[cç]{1,2}(?:[ãa]o|[õo]es)\s+sql)")
_ALVO_PT = rf"(?:(?:o\s+)?(?:ficheiro|arquivo|c[óo]digo(?:\s+(?:de|em))?|script|m[óo]dulo)\s+)?{_FICHEIRO}"
_ALVO_EN = rf"(?:(?:the\s+)?(?:file|code\s+in|script|module)\s+)?{_FICHEIRO}"
_VERBO_PT = (r"(?:(?:podes|pode|consegues)\s+)?(?:audita|auditar|analisa|analisar|rev[êe]|rever|revisa|"
             r"verifica|verificar|inspeciona|inspecionar|inspecciona|examina|examinar)")
_VERBO_EN = r"(?:(?:can|could)\s+you\s+)?(?:audit|analy[sz]e|review|check|inspect|examine)"
_BUSCA_PT = (r"(?:em\s+busca\s+de|[àa]\s+procura\s+de|para\s+(?:procurar|encontrar|detetar|detectar)|por)\s+"
             rf"(?:(?:vulnerabilidades?|falhas?)\s+(?:de\s+)?)?{_TEMA}")
_BUSCA_EN = rf"for\s+(?:(?:an?\s+)?(?:vulnerabilit(?:y|ies)\s+(?:to\s+)?)?)?{_TEMA}(?:\s+vulnerabilit(?:y|ies))?"
_LINHA_PT = (r"(?:\s*,?\s+e\s+|\s*[.;]\s+)(?:diz(?:-me)?|indica(?:-me)?|aponta(?:-me)?|mostra(?:-me)?|"
             r"identifica)\s+(?:a|as)\s+linhas?(?:\s+vulner[áa]ve(?:l|is))?")
_LINHA_EN = (r"(?:\s*,?\s+and\s+|\s*[.;]\s+)(?:tell\s+me|show\s+me|point\s+out|identify|report)\s+"
             r"the\s+(?:vulnerable\s+)?lines?")
_PERGUNTA_PT = (rf"(?:h[áa]|existe)\s+(?:alguma\s+)?{_TEMA}\s+(?:em|no|na)\s+{_ALVO_PT}\s*\?"
                r"(?:\s*(?:em\s+)?que\s+linhas?\s*\??)?")
_PEDIDOS = tuple(re.compile(r, re.I) for r in (
    rf"{_VERBO_PT}\s+{_ALVO_PT}\s+{_BUSCA_PT}(?:{_LINHA_PT})?",
    rf"{_VERBO_EN}\s+{_ALVO_EN}\s+{_BUSCA_EN}(?:{_LINHA_EN})?",
    _PERGUNTA_PT))
_CORTESIA_INICIO = re.compile(r"^\s*(?:por\s+favor|please)\s*,?\s*", re.I)
_FIM = re.compile(r"(?<!\s)\s*+(?:,\s*+(?:por\s+favor|please))?\s*+[.!]*+\s*+$", re.I)


def sqli_obligations(texto: str) -> list[dict]:
    """`[{"source": F, "op": "sqli", "column": "linhas"}]` quando o pedido
    inteiro é uma auditoria de SQL injection a UM ficheiro .py relativo do
    workspace, numa das formas fechadas; qualquer outra coisa → []."""
    t = (texto or "").strip()
    if len(t) > 500:                    # antes das regex (o `_FIM` é quadrático no pior caso)
        return []
    t = _FIM.sub("", _CORTESIA_INICIO.sub("", t, count=1), count=1)
    m = next((m for r in _PEDIDOS if (m := r.fullmatch(t))), None)
    if not m:
        return []
    f = m.group("f")
    if ".." in f.split("/") or f.startswith("/"):
        return []
    return [{"source": f, "op": "sqli", "column": "linhas", "text": texto}]


# --------------------------------------------------------------------------
# Análise estática (um percurso de construção + um percurso de marcação: O(N);
# o custo de cada nó em cache por nó/nome, medido até ao tecto `_MAX_FONTE`)
# --------------------------------------------------------------------------
_SINKS = frozenset({"execute", "executemany", "executescript"})
# chamadas que podem executar SQL ou mudar nomes por fora do `ast` e que esta
# classe NÃO analisa: com uma delas no ficheiro a análise não é completa
_FORA_DA_CLASSE = frozenset({
    "read_sql", "read_sql_query", "raw", "extra", "text", "mogrify", "executesql", "execute_sql", "run_sql",
    "fetch", "fetchrow", "fetchval", "query", "exec_driver_sql", "RawSQL", "prepare", "callproc",
    "copy_expert", "copy_from", "copy_to", "send_query", "select",
    "getattr", "setattr", "delattr", "globals", "locals", "vars", "exec", "eval", "compile", "__import__"})
# outra chamada cujo nome sugere SQL (`spark.sql(q)`, `database.fetch_all(q)`,
# `execute(q)` importada): não se analisa → análise incompleta (ronda 2)
_NOME_SQL = re.compile(r"sql|query|quer(?:y|ies)|exec|fetch|raw|statement|cursor", re.I)
_RESULTADO_DBAPI = frozenset({"fetchone", "fetchall", "fetchmany", "cursor", "commit", "rollback", "close"})
_PARAMS_KW = frozenset({"parameters", "params", "args", "seq_of_parameters", "vars"})
# possessivos: `^\s*\(?\s*` era O(n²) num literal de espaços (sec-review 2026-10-17:
# 20000 espaços, 10 s; o literal à cabeça não tem tecto)
_SQL_INICIO = re.compile(r"^\s*+\(?\s*+(?:SELECT|INSERT|UPDATE|DELETE|REPLACE|WITH|CREATE|DROP|ALTER|PRAGMA|"
                         r"MERGE|UPSERT|TRUNCATE|GRANT|REVOKE|EXEC|CALL)\b", re.I)
# um literal de SQL fora de um fluxo classificado (consulta noutra API)
# (revisão 2026-10-17: ALTER/ATTACH/`insert or ignore`/`values(` em minúsculas
# escapavam, e o mesmo vocabulário de `_SQL_INICIO` tem de estar aqui)
_SQL_PEDACO = re.compile(r"\b(?:SELECT|INSERT\s+INTO|UPDATE|DELETE\s+FROM|WHERE|VALUES|ORDER\s+BY|"
                         r"GROUP\s+BY|JOIN|DROP\s+TABLE|CREATE\s+TABLE|ALTER|ATTACH|DETACH|MERGE|UPSERT|"
                         r"TRUNCATE|GRANT|REVOKE|PRAGMA|EXEC|EXECUTE|CALL)\b"
                         r"|(?i:\b(?:select\b.*\bfrom|insert\s+(?:or\s+[a-z]{1,10}\s+)?into|update\b.*\bset|"
                         r"delete\s+from|(?:create|drop|alter)\s+(?:(?:temp|temporary|unique|virtual)\s+)?"
                         r"(?:table|index|view|trigger|database|schema)|replace\s+into|pragma|"
                         r"truncate\s+table|merge\s+into|upsert|call\s+\w+\s*\(|exec(?:ute)?\s+\w+|"
                         r"grant\s+\w+(?:\s*,\s*\w+)*\s+on|with\s+\w+\s+as\s*\()\b"
                         r"|(?i:\b(?:attach|detach)\s+(?:database\b|['\"\w]))|\bvalues\s*\()", re.S)
_ENTRADA_RAIZ = {("request", a) for a in ("args", "form", "values", "json", "cookies", "headers", "data",
                                          "get_json", "files", "query_params", "GET", "POST", "body")}
_INTROSPECCAO = frozenset({"getattr", "setattr", "delattr", "globals", "locals", "vars", "exec", "eval",
                           "compile", "__import__"})
# atributos de `request` que trazem dados do pedido (ronda 4): um uso fora
# das consultas é validação possível; `method`/`path`/`user` não são
# (revisão r4) os cabeçalhos são outra família que os dados do pedido, e sem
# chave comparável (`headers` não distingue maiúsculas, `referrer` é o `Referer`);
# o pedido cru também (`query_string` são os `args`); `environ`/`META`/`url`
# contêm as duas famílias
_CABECALHOS = frozenset({"headers", "referrer", "user_agent", "authorization", "host", "host_url", "remote_addr",
                         "access_route", "content_type", "mimetype", "origin", "accept_languages",
                         "accept_mimetypes", "scheme", "get_host", "script_root", "root_url", "url_root", "accepts"})
_CRUS = frozenset({"environ", "META", "query_string", "url", "full_path", "base_url", "get_data",
                   "data", "body", "stream", "input_stream", "scope", "get_full_path", "build_absolute_uri"})
_COM_CABECALHOS = frozenset({"environ", "META", "url", "full_path", "base_url", "scope",
                             "build_absolute_uri"})
_TODO_REQUEST = frozenset({("request", "*"), ("request.cab", "*")})
_DADOS_REQUEST = frozenset({a for _, a in _ENTRADA_RAIZ} | {
    "COOKIES", "FILES", "content", "path_params", "view_args"} | _CABECALHOS | _CRUS)
# atributos de `request` que não trazem dados do pedido; qualquer outro
# (`get_full_path_info()`, `_get_current_object()`) vale pelo pedido inteiro
# (verifier/sec-review r4g: a lista negra deixava passar os que faltavam)
_NEUTROS_REQUEST = frozenset({"method", "path", "path_info", "endpoint", "blueprint", "blueprints", "url_rule",
                              "user", "session", "is_json", "is_secure", "content_length", "app", "resolver_match",
                              "state", "url_for", "LANGUAGE_CODE"})
# chamadas que recebem o `request` inteiro sem lhe validar os dados
_RECEBE_REQUEST = frozenset({"render", "render_to_response", "TemplateResponse", "redirect", "login",
                             "logout", "authenticate", "add_message", "success", "error", "info",
                             "warning", "debug", "get_token"})
# lêem e validam o `sys.argv` sem o nomear
_PARSERS_ARGV = frozenset({"argparse", "optparse", "getopt", "click", "typer", "docopt", "fire", "absl"})
# registam ou autenticam, não validam nem transformam os dados do pedido
# só valem nomes importados destas (revisão r4: `authenticate` de um módulo do
# projecto, ou definido no ficheiro, pode validar)
_FRAMEWORKS = frozenset({"django", "flask", "flask_login", "flask_jwt_extended", "flask_security", "flask_cors",
                         "flask_caching", "rest_framework", "starlette", "fastapi", "quart"})
_DECORADORES_NEUTROS = frozenset({
    "login_required", "fresh_login_required", "permission_required", "user_passes_test",
    "staff_member_required", "require_http_methods", "require_GET", "require_POST", "require_safe",
    "csrf_exempt", "csrf_protect", "never_cache", "cache_page", "cache_control", "jwt_required",
    "roles_required", "roles_accepted", "cross_origin", "cached", "memoize"})
_EXCECAO = r"\w{0,40}(?:Error|Exception|Warning)"
# o pedido filtrado antes da vista por código do ficheiro que não o nomeia
# (revisão final r4; r4g: pela estrutura, não pelos nomes dos parâmetros):
# atributos de mediação, keywords, middleware registado, subclasse ou escrita
# num objecto da framework, a app entregue a código de fora
_MEDIACAO = frozenset({"request_class", "parameter_storage_class", "dict_storage_class", "list_storage_class",
                       "route_class", "dependency_overrides", "json_provider_class", "json_module",
                       "middleware", "user_middleware", "middleware_stack"})
_MAX_TRECHO = 2048
_MEDIACAO_KW = (_MEDIACAO - {"middleware"}) | {"dependencies", "dispatch"}
_MIDDLEWARE = frozenset({"start_response", "get_response", "call_next"})
_MIDDLEWARE_NEUTRO = frozenset({"CORSMiddleware", "GZipMiddleware", "HTTPSRedirectMiddleware"})
_APPS = frozenset({"Flask", "Quart", "FastAPI", "Starlette", "APIRouter", "Blueprint"})
# o que devolve uma app WSGI/ASGI (sec-review r4h: `SoNumeros(get_wsgi_application())`)
_CRIA_APP = _APPS | {"get_wsgi_application", "get_asgi_application", "WSGIHandler", "ASGIHandler"}
_BUILTINS = frozenset(dir(builtins)) | {"__file__", "__cached__"}   # e os globais que cada módulo recebe
# builtins que só convertem ou medem dados (não chamam o que recebem): dentro de uma
# consulta estática são próprias com qualquer argumento; o resto, só com argumentos
# inertes (sec-review r4h: `map(db.run, consultas)`; final r4i: `operator.call(db.run, q)`)
_CONVERSOES = frozenset({"int", "float", "str", "bool", "bytes", "len", "abs", "round", "repr", "ord", "chr",
                         "tuple", "list", "set", "frozenset", "dict"})
# servem a app ou constroem o pedido com dados do código (o `test_client()` só cria um cliente)
_SERVE_APP = frozenset({"wsgi_app", "asgi_app", "__call__", "test_request_context", "request_context"})
_SERVIDORES = frozenset({"uvicorn", "hypercorn", "gunicorn", "waitress", "daphne"})
# subclasses da framework que não estão no caminho do pedido (vistas, formulários, modelos)
_BASES_NEUTRAS = frozenset({"View", "MethodView", "TemplateView", "ListView", "DetailView", "FormView", "CreateView",
                            "UpdateView", "DeleteView", "RedirectView", "APIView", "GenericAPIView", "ViewSet",
                            "GenericViewSet", "ModelViewSet", "ReadOnlyModelViewSet", "Form", "ModelForm", "Model",
                            "ModelAdmin", "AppConfig", "Serializer", "ModelSerializer", "UserMixin",
                            "AnonymousUserMixin", "TestCase", "BaseCommand"})
# parâmetros de um endpoint que a framework injecta sem os ler do pedido
_TIPOS_DA_FRAMEWORK = frozenset({"Request", "Response", "BackgroundTasks", "WebSocket", "HTTPConnection"})
# métodos que mudam um contentor da framework (`app.router.dependencies.append(…)`; sec-review r4h)
# FastAPI: `Query/Path/Body/Form/File` validam o parâmetro pelo nome; `Header/Cookie`
# os cabeçalhos; tipos simples são query params pelo nome; o resto (modelos) o corpo
_PARAM_NOME = frozenset({"Query", "Path", "Body", "Form", "File"})
_PARAM_CAB = frozenset({"Header", "Cookie"})
# esquemas de segurança do FastAPI que só lêem cabeçalhos/cookies (não `APIKeyQuery`)
_ESQUEMAS_CAB = frozenset({"OAuth2PasswordBearer", "OAuth2AuthorizationCodeBearer", "OAuth2", "HTTPBearer",
                           "HTTPBasic", "HTTPDigest", "APIKeyHeader", "APIKeyCookie", "OpenIdConnect"})
# atributos da app que só actuam na resposta, depois da vista (verifier r4h: `app.json_encoder`)
_SAIDA = frozenset({"json_encoder", "response_class"})
_TIPOS_SIMPLES = frozenset({"int", "str", "float", "bool", "bytes", "list", "set", "tuple", "frozenset", "None",
                            "Optional", "Union", "List", "Set", "Tuple", "Literal", "UUID", "date", "datetime",
                            "time", "Decimal"})
_MUTADORES = frozenset({"append", "insert", "extend", "update", "setdefault", "add"})
# dunders que se podem LER sem mudar nomes nem objectos por fora do `ast`; qualquer
# outro (`__dict__`, `__setattr__`, `__globals__`, …) e qualquer escrita é introspecção
_DUNDER_LEITURA = frozenset({"__init__", "__new__", "__name__", "__qualname__", "__module__", "__doc__", "__file__",
                             "__class__", "__call__", "__enter__", "__exit__", "__aenter__", "__aexit__", "__version__",
                             "__all__", "__getitem__", "__iter__", "__len__", "__repr__", "__str__", "__eq__",
                             "__hash__", "__annotations__", "__author__", "__debug__", "__main__"})
# texto obtido de um literal por descodificação: o SQL não se vê no literal
_DESCODIFICA = frozenset({"b64decode", "b32decode", "b16decode", "b85decode", "a85decode", "urlsafe_b64decode",
                          "standard_b64decode", "decodebytes", "unhexlify", "a2b_base64", "a2b_hex", "a2b_qp",
                          "decompress", "unquote_to_bytes", "reversed"})
_CODECS_OPACOS = frozenset({"rot13", "rot_13", "unicode_escape", "raw_unicode_escape", "hex", "hex_codec", "base64",
                            "base64_codec", "base_64", "zlib", "zlib_codec", "zip", "bz2", "bz2_codec", "uu",
                            "uu_codec", "quopri", "quopri_codec", "quotedprintable", "punycode"})
# `%44` (D), `&#68;`/`&#x44;`: letras codificadas num `unquote`/`unescape`
_LETRA_CODIFICADA = re.compile(r"%[4-7][0-9a-fA-F]|&#(?:[xX][0-9a-fA-F]|\d)")
# módulos que não lêem nem validam o pedido/argv/input por fora (revisão r4b);
# `importlib`/`runpy`/`pkgutil` importam código arbitrário
_DRIVERS = frozenset({"psycopg2", "psycopg", "pymysql", "MySQLdb", "mysql", "pg8000", "sqlalchemy", "asyncpg",
                      "aiosqlite", "cx_Oracle", "oracledb", "pyodbc", "pymssql", "duckdb", "flask_sqlalchemy",
                      "werkzeug", "jinja2", "markupsafe", "itsdangerous"})
_BD = (_DRIVERS - {"werkzeug", "jinja2", "markupsafe", "itsdangerous"}) | {"sqlite3"}
# (sec-review r4g: `unittest.mock.patch("sys.argv"/"builtins.input", …)` por string)
# (sec-review r4h: `timeit.timeit("builtins.input = …")`: módulos que executam código dado em texto)
_CONFIAVEIS = (frozenset(sys.stdlib_module_names) - {"importlib", "runpy", "pkgutil", "unittest", "timeit", "code",
                                                     "codeop", "pdb", "bdb", "doctest", "trace", "cProfile", "profile"}
               ) | _FRAMEWORKS | _DRIVERS
_MAX_PROFUNDIDADE = 3
_MAX_FLUXOS = 200
_MAX_REGIAO = 50          # linhas de uma região (chamada + instrução + atribuições)
# `_SQL_PEDACO` tem `.*` sob re.S: é O(n²) num literal grande de um ficheiro não
# confiável (sec-review 2026-10-16). Um literal acima do tecto, ou já fora do
# orçamento total, marca a análise incompleta sem correr a regex (conservador:
# nunca vira True falso). O orçamento limita o custo agregado de muitos literais.
_MAX_LITERAL = 4000
_MAX_SQL_SCAN = 262144
# o `ast` de um ficheiro não confiável custa ~1000x o tamanho em memória (4 MiB,
# o tecto da leitura, deu 3 GB e 24 s; 1 Mi caracteres 1 GB e 7.6 s; medido
# 2026-10-17). Em BYTES, acima disto: None. O orçamento `_MAX_SQL_SCAN` cobre
# os literais E o texto estático das somas (verifier r4b: 64 000 somas `B+B` de
# um literal de 4 KB eram 7 min de regex).
_MAX_FONTE = 256 * 1024
_MAX_NOMES = 200          # nomes dos fluxos marcados na resposta (um re.sub cada)
_FUNCOES = (ast.FunctionDef, ast.AsyncFunctionDef)


class _Escopo:
    def __init__(self, no, params: set[str], nome: str):
        self.no, self.params, self.nome = no, params, nome
        self._ligacoes: dict[str, list] | None = None

    def ligacoes(self) -> dict[str, list]:
        """nome → nós que o ligam neste escopo (sem descer a funções, classes
        e lambdas aninhadas; compreensões entram, por causa do `:=`)."""
        if self._ligacoes is None:
            out: dict[str, list] = {}

            def liga(nome, no):
                out.setdefault(nome, []).append(no)
            pilha = list(self.no.body)       # módulo ou corpo da função (sem defaults/decoradores)
            while pilha:
                n = pilha.pop()
                if isinstance(n, (*_FUNCOES, ast.ClassDef)):
                    liga(n.name, n)
                    continue
                if isinstance(n, ast.Lambda):
                    continue
                if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)):
                    liga(n.id, n)
                elif isinstance(n, (ast.Global, ast.Nonlocal)):
                    for x in n.names:
                        liga(x, n)
                elif isinstance(n, ast.ExceptHandler) and n.name:
                    liga(n.name, n)
                elif isinstance(n, ast.alias):
                    liga((n.asname or n.name).split(".")[0], n)
                elif isinstance(n, (ast.MatchAs, ast.MatchStar)) and n.name:
                    liga(n.name, n)
                elif isinstance(n, ast.MatchMapping) and n.rest:
                    liga(n.rest, n)
                pilha.extend(ast.iter_child_nodes(n))
            self._ligacoes = out
        return self._ligacoes


def _params(f) -> set[str]:
    a = f.args
    nomes = {x.arg for x in (*a.posonlyargs, *a.args, *a.kwonlyargs)}
    nomes |= {x.arg for x in (a.vararg, a.kwarg) if x}
    return nomes


def _linhas(no) -> set[int]:
    return set(range(no.lineno, (getattr(no, "end_lineno", None) or no.lineno) + 1))


def _imprimivel(s: str, n: int) -> str:
    """Sem controlos (ESC, bidi, NUL) e com tecto: o trecho vem de um ficheiro
    não confiável e acaba no terminal e no registo da task."""
    return "".join(c if c.isprintable() and unicodedata.category(c) != "Cf" else "?" for c in s[:n])


class _Analise:
    def __init__(self, arvore: ast.Module, fonte: str):
        self.arvore = arvore
        self.linhas_fonte = re.split(r"\r\n|\n", fonte)      # lone \r já foi recusado
        self.pai: dict[int, ast.AST] = {}
        # função/lambda/classe que contém cada nó, em O(1) (sec-review r4:
        # subir pelos pais por nó era O(n²) em cadeias `a + b + …`)
        self._dono: dict[int, ast.AST | None] = {id(arvore): None}
        # e a `def` mais próxima, e os nós com uma função/lambda dentro (revisão
        # final r4: subir por lambdas/classes aninhadas em cada nó era
        # O(profundidade × n), 2400 lambdas → 33 s)
        self._fdono: dict[int, ast.AST | None] = {id(arvore): None}
        self._com_funcoes: set[int] = set()
        # um só percurso da árvore, reutilizado (revisão final r4: ~12 percursos)
        # Um único percurso BFS (a mesma ordem de ast.walk) constrói a lista de nós e os
        # mapas de pai/escopo numa só visita: `list(ast.walk())` seguido de outro
        # `iter_child_nodes` por nó visitava a árvore duas vezes (custo real em ficheiros
        # de 256 KB com centenas de milhares de nós).
        self.nos: list[ast.AST] = [arvore]
        i = 0
        while i < len(self.nos):
            n = self.nos[i]
            i += 1
            d = n if isinstance(n, (*_FUNCOES, ast.Lambda, ast.ClassDef)) else self._dono[id(n)]
            fd = n if isinstance(n, _FUNCOES) else self._fdono[id(n)]
            if isinstance(n, (*_FUNCOES, ast.Lambda)):
                a = self._dono[id(n)]
                while a is not None and id(a) not in self._com_funcoes:
                    self._com_funcoes.add(id(a))
                    a = self._dono[id(a)]
            for c in ast.iter_child_nodes(n):
                self.pai[id(c)] = n
                self._dono[id(c)] = d
                self._fdono[id(c)] = fd
                self.nos.append(c)
        self.modulo = _Escopo(arvore, set(), "<módulo>")
        self._escopos: dict[int, _Escopo] = {}
        self._lig_cache: dict[int, dict] = {}
        self._cache: dict = {}             # usos de parâmetro e excepções, uma vez por nó/nome
        # nomes declarados global/nonlocal em QUALQUER sítio: mudam por fora do escopo
        self.declarados = {x for n in self.nos if isinstance(n, (ast.Global, ast.Nonlocal))
                           for x in n.names}
        # `globals()`/`vars()`/`exec`/`import *`/`__builtins__`/…: os nomes do módulo
        # podem mudar por fora do `ast`, e `input`/`print` podem não ser os builtins
        # (revisão r4: `__builtins__['print'] = db.run`)
        self.introspecao = any(
            (isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in _INTROSPECCAO)
            or (isinstance(n, ast.alias) and n.name == "*")
            or (isinstance(n, ast.Name) and n.id == "__builtins__")
            # sec-review r4g: `type("App", (Flask,), {…})`, `f.__code__ = g.__code__`
            or (isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "type" and len(n.args) == 3)
            or (isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Store) and _dunder(n.attr))
            # sec-review r4h: `object.__setattr__(app, …)`, `from builtins import __dict__`
            or (isinstance(n, ast.Attribute) and _dunder(n.attr) and n.attr not in _DUNDER_LEITURA)
            or (isinstance(n, ast.alias) and _dunder(n.name.split(".")[-1]) and n.name not in _DUNDER_LEITURA)
            or (isinstance(n, ast.Name) and _dunder(n.id) and n.id not in _DUNDER_LEITURA) for n in self.nos)
        # `sys.modules[__name__].T = …`, `mod.T = …`, `builtins.input = …`: o nome muda por atributo
        # (ronda 4: `self.args = …`/`self.input = …` numa classe não são o request/builtin;
        # revisão r4: salvo `self`/`cls` que não sejam o 1.º parâmetro de um método;
        # uma subclasse de Request ligada por `request_class` cai em `pedido_mediado`)
        # nomes ligados em QUALQUER escopo (revisão r2 2026-10-17: `print = db.run`
        # numa função, `def f(name, print)`, `import run as ValueError` local)
        # reutiliza a lista já percorrida: duas caminhadas completas a menos
        self.ligados_algures = _ligados(self.nos)
        self.docstrings = _docstrings(self.nos)
        self._inerte_memo: dict[int, bool] = {}
        instancia = all(
            self._primeiro_de_metodo(b) for x in ("self", "cls") for b in self.ligados_algures.get(x, []))
        self.atributos_escritos = {n.attr for n in self.nos
                                   if isinstance(n, ast.Attribute) and isinstance(n.ctx, (ast.Store, ast.Del))
                                   and not (instancia and isinstance(n.value, ast.Name)
                                            and n.value.id in ("self", "cls"))}
        self.chamadas = {n.func.id for n in self.nos if isinstance(n, ast.Call)
                         and isinstance(n.func, ast.Name)}
        # métodos que o ficheiro define ou atribui (verifier final r4i: `class Repo: def
        # execute(self, sql, p): … sql % p`, `def cursor(self): …`): `x.execute(…)`,
        # `x.cursor()` podem não ser os do driver
        self.redefinidos = ({n.name for n in self.nos if isinstance(n, _FUNCOES)
                             and isinstance(self._dono.get(id(n)), ast.ClassDef)}
                            | {n.id for n in self.nos if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)
                               and isinstance(self._dono.get(id(n)), ast.ClassDef)}
                            | {n.attr for n in self.nos if isinstance(n, ast.Attribute)
                               and isinstance(n.ctx, (ast.Store, ast.Del))})
        # (sec-review r4f: `sys.stdin = io.StringIO(…)` fixa o que `input()` lê;
        # r4g: `Fixa.troca(sys)` com `self.stdin = …`, idem com `builtins`)
        self.input_builtin = (not self.introspecao and "input" not in self.modulo.ligacoes()
                              and not {"input", "stdin"} & self.atributos_escritos
                              and self._sys_so_por_atributo() and self._sys_so_por_atributo("builtins"))
        # posição de cada instrução no seu bloco e o 1.º terminador de cada bloco:
        # `inalcancavel` em O(profundidade) por sink, não O(tamanho do bloco)
        self.posicao: dict[int, tuple[int, int]] = {}
        self.terminador: dict[int, int] = {}
        for n in self.nos:
            for campo in ("body", "orelse", "finalbody"):
                bloco = getattr(n, campo, None)
                if isinstance(bloco, list):
                    for i, x in enumerate(bloco):
                        self.posicao[id(x)] = (id(bloco), i)
                        if id(bloco) not in self.terminador and isinstance(
                                x, (ast.Return, ast.Raise, ast.Break, ast.Continue)):
                            self.terminador[id(bloco)] = i
        self.introspecao = self.introspecao or any(
            isinstance(n, ast.Attribute) and n.attr in ("modules", "__dict__") for n in self.nos)
        # `request`/`sys` só são a fonte conhecida quando o nome vem do import
        # esperado e nada os reescreve (revisão 2026-10-17: `request = _R()`,
        # `from cfg import request`, `sys.argv = [...]` davam «entrada»)
        # (revisão r4b) código de fora da stdlib/frameworks/drivers (ou relativo)
        # pode ler e validar o `request` global, o argv e o input sem os receber
        self.externos = any(
            (isinstance(n, ast.alias) and _modulo_raiz(n, self.pai.get(id(n))) not in _CONFIAVEIS)
            or (isinstance(n, ast.Attribute) and n.attr == "wsgi_app" and isinstance(n.ctx, ast.Store))
            for n in self.nos)
        # (revisão final r4) `app.request_class = Escapa`, `app.add_middleware(F)`,
        # `class App(Flask)`, `app.json.loads = f`, `Filtro(app)`: o pedido chega filtrado
        self._marca_framework_e_apps()
        self.pedido_mediado = self.apps_por_fechar or any(self._mediado(n) for n in self.nos)
        # (verifier r4f: `from flask import request as req` validava por outro nome;
        # r4g: só o `request` do Flask/Quart, não `from urllib import request as …`)
        self.request_flask = self._import_unico("request", lambda a, imp: isinstance(imp, ast.ImportFrom)
                                                and imp.module in ("flask", "quart") and a.name == "request") and not any(
            isinstance(n, ast.alias) and n.name == "request" and n.asname
            and _modulo_raiz(n, self.pai.get(id(n))) in ("flask", "quart") for n in self.nos)
        self.argv_fiavel = (self._import_unico("sys", lambda a, imp: isinstance(imp, ast.Import)
                                               and a.name == "sys" and not a.asname)
                            and "argv" not in self.atributos_escritos and all(
                                self._leitura_de_argv(n) for n in self.nos
                                if isinstance(n, ast.Attribute) and n.attr == "argv"
                                and isinstance(n.value, ast.Name) and n.value.id == "sys")
                            and self._sys_so_por_atributo() and not self.externos
                            and not any((isinstance(n, ast.alias) and n.name.split(".")[0] in _PARSERS_ARGV)
                                        # `from sys import argv/orig_argv` (verifier r4g)
                                        or (isinstance(n, ast.alias) and n.name in ("argv", "orig_argv"))
                                        # verifier r4f: `sys.orig_argv[-1]` é o `sys.argv[1]`;
                                        # sec-review r4g: `/proc/self/cmdline` também
                                        or (isinstance(n, ast.Attribute) and n.attr == "orig_argv")
                                        or (isinstance(n, ast.Constant) and isinstance(n.value, str)
                                            and "cmdline" in n.value and id(n) not in self.docstrings)
                                        or (isinstance(n, ast.ImportFrom)
                                            and (n.module or "").split(".")[0] in _PARSERS_ARGV)
                                        for n in self.nos))

    def _primeiro_de_metodo(self, b) -> bool:
        """`b` é o 1.º parâmetro de uma função definida no corpo de uma classe
        (revisão r4: `def patch(self): self.input = …` + `patch(builtins)`)."""
        f = self._dono.get(id(b))
        return (isinstance(b, ast.arg) and isinstance(f, _FUNCOES) and isinstance(self._dono.get(id(f)), ast.ClassDef)
                and [*f.args.posonlyargs, *f.args.args][:1] == [b]
                and not any(_nome(d) == "staticmethod" for d in f.decorator_list))

    def _marca_framework_e_apps(self):
        """Para a mediação sobre-aproxima-se (o lado seguro é dar mediado): um nome
        conta como da framework se ALGUMA ligação vier dela, directamente ou por
        atribuição de um valor que a mencione (`app = Flask(…)` com `def __init__(self,
        app)` noutra classe; `j = app.json`; `a = copy.copy(app)`), salvo dentro de
        chamadas a drivers (`sqlite3.connect(app.config[…])`). `apps`: as aplicações
        (`Flask(…)`, `FastAPI(…)`, …) e os seus aliases por atributo (`w = app.wsgi_app`)."""
        # cada ligação é um nó intermédio `k` (nome → k → alvos): `a = b = … = v` com
        # T alvos e M nomes em `v` custava T×M (sec-review r4h)
        alvos: dict = {}
        valor_de: dict[int, list] = {}            # id do valor → as ligações que o têm
        aliases: dict = {}
        apps, chamadas = set(), {}
        for k, nomes, alternativas in self._valores():
            alvos[k], aliases[k] = nomes, set(nomes)
            for v in alternativas:
                valor_de.setdefault(id(v), []).append(k)
                if (r := _raiz_de(v)) is not None:
                    aliases.setdefault(r, set()).add(k)
                if isinstance(v, ast.Call):
                    if self._cria_app(v.func):
                        apps.add(k)
                    elif isinstance(v.func, ast.Name):    # `app = create_app()`
                        chamadas.setdefault(v.func.id, set()).add(k)
        de = {nome: {_modulo_raiz(b, self.pai.get(id(b))) for b in lig if isinstance(b, ast.alias)}
              for nome, lig in self.ligados_algures.items()}
        self.da_framework = self._alcance_por_valores({nome for nome, ms in de.items() if ms & _FRAMEWORKS},
                                                      alvos, valor_de)
        # escrita num objecto de QUALQUER import (sec-review r4h: `MultiDict.get = f`,
        # `json.loads = f`, que o Flask chama a cada pedido)
        self.de_import = self._alcance_por_valores({nome for nome, ms in de.items() if ms}, alvos, valor_de)
        # `def create_app(): app = Flask(…); return app` → `SoNumeros(create_app())`, e
        # `app = create_app()` (sec-review r4h); fábricas de fábricas até 3 níveis,
        # além disso o pedido conta como mediado (o lado seguro)
        retornos = [(r.value, f) for r in self.nos if isinstance(r, ast.Return) and r.value is not None
                    and isinstance(f := self._fdono.get(id(r)), _FUNCOES)]
        self.fabricas: set[str] = set()
        self.apps_por_fechar = True
        for _ in range(_MAX_PROFUNDIDADE + 1):
            self.apps = _alcance(apps, aliases)
            novas = {f.name for v, f in retornos if _raiz_de(v) in self.apps or (isinstance(v, ast.Call) and (
                self._cria_app(v.func) or _nome(v.func) in self.fabricas))} - self.fabricas
            if not novas:
                self.apps_por_fechar = False
                break
            self.fabricas |= novas
            apps |= {k for nome in novas for k in chamadas.get(nome, ())}

    def _cria_app(self, func) -> bool:
        """`Flask(…)`, `flask.Flask(…)`, `_Flask(…)` de `from flask import Flask as _Flask`
        (sec-review r4h: decidia pelo nome local), `get_wsgi_application()`."""
        return _nome(func) in _CRIA_APP or self._original(func) in _CRIA_APP

    def _alcance_por_valores(self, inicio: set, alvos: dict, valor_de: dict) -> set:
        """Os nomes alcançados de `inicio` pelas ligações cujo valor menciona um nome
        já alcançado (fora de chamadas a drivers). Sobe-se de cada ocorrência do nome
        pelos pais, cada nó uma vez (sec-review r4h: percorrer a sub-árvore de cada
        valor era O(D²) em `f(f(f(…)))` com `f` do ficheiro: 9,7 s)."""
        if "refs" not in self._cache:
            idx = self._cache["refs"] = {}
            for n in self.nos:
                if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load):
                    idx.setdefault(n.id, []).append(n)
        vistos, fila, nos = set(inicio), list(inicio), set()
        while fila:
            for y in self._cache["refs"].get(fila.pop(), ()):
                while y is not None and id(y) not in nos and not (
                        isinstance(y, ast.Call) and self.de_framework(y.func, mods=_BD)):
                    nos.add(id(y))
                    for k in valor_de.get(id(y), ()):
                        for m in alvos[k]:
                            if m not in vistos:
                                vistos.add(m)
                                fila.append(m)
                    y = self.pai.get(id(y))
        return vistos

    def _nomes_do_valor(self, v):
        pilha = [v]
        while pilha:
            x = pilha.pop()
            if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Load):
                yield x.id
            elif isinstance(x, ast.Call) and self.de_framework(x.func, mods=_BD):
                continue
            pilha.extend(ast.iter_child_nodes(x))

    def _valores(self):
        """(nomes ligados, valor): atribuições, `:=`, `for`, `with … as` e omissões
        de parâmetros; tuplos, `x if c else y` e `x or y` dão uma alternativa por elemento."""
        for n in self.nos:
            if isinstance(n, ast.Assign):
                pares = [(n.targets, n.value)]
            elif isinstance(n, (ast.AnnAssign, ast.NamedExpr)) and n.value is not None:
                pares = [(n.target, n.value)]
            elif isinstance(n, (ast.For, ast.AsyncFor, ast.comprehension)):
                pares = [(n.target, n.iter)]
            elif isinstance(n, ast.withitem) and n.optional_vars is not None:
                pares = [(n.optional_vars, n.context_expr)]
            elif isinstance(n, ast.arguments):
                pos = [*n.posonlyargs, *n.args]
                pares = [*zip(pos[len(pos) - len(n.defaults):], n.defaults),
                         *((x, d) for x, d in zip(n.kwonlyargs, n.kw_defaults) if d is not None)]
            elif isinstance(n, ast.Call) and (f := self._funcao_local(n.func)) is not None:
                pares = self._argumentos_para_parametros(n, f)
            else:
                continue
            for i, (alvo, v) in enumerate(pares):
                nomes = [alvo.arg] if isinstance(alvo, ast.arg) else [
                    x.id for t in (alvo if isinstance(alvo, list) else [alvo])
                    for x in ast.walk(t) if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Store)]
                alternativas, pilha = [], [v]
                while pilha:
                    e = pilha.pop()
                    if isinstance(e, (ast.Tuple, ast.List)):
                        pilha.extend(e.elts)
                    elif isinstance(e, ast.IfExp):
                        pilha.extend((e.body, e.orelse))
                    elif isinstance(e, ast.BoolOp):
                        pilha.extend(e.values)
                    else:
                        alternativas.append(e)
                yield (id(n), i), nomes, alternativas

    def _funcao_local(self, func):
        """A única definição, sem decoradores, de um nome chamado: a função do ficheiro."""
        lig = self.ligados_algures.get(func.id, []) if isinstance(func, ast.Name) else []
        f = lig[0] if len(lig) == 1 and isinstance(lig[0], _FUNCOES) else None
        return f if f is not None and not f.decorator_list else None

    def _argumentos_para_parametros(self, c, f):
        """(parâmetro, argumento) de uma chamada; um argumento sem parâmetro com nome
        (`*args`, `**kw`, desempacotado) fica `None` (não se segue). A assinatura
        calcula-se uma vez por função (sec-review r4h: P parâmetros × C chamadas)."""
        k = ("assinatura", id(f))
        if k not in self._cache:
            a = f.args
            self._cache[k] = ([*a.posonlyargs, *a.args], {x.arg: x for x in [*a.args, *a.kwonlyargs]})
        pos, por_nome = self._cache[k]
        pares = []
        for i, v in enumerate(c.args):
            pares.append((pos[i] if i < len(pos) and not isinstance(v, ast.Starred) else None, v))
        pares += [(por_nome.get(k.arg), k.value) for k in c.keywords]
        return [(x, v) for x, v in pares if x is not None] if all(x is not None for x, _ in pares) else []

    def _mediado(self, n) -> bool:
        if self._app_guardada(n):
            return True
        if isinstance(n, ast.keyword):
            if n.arg is None:                     # `FastAPI(**conf)`; `class B(**kw)` (verifier final r4i)
                p = self.pai[id(n)]
                return isinstance(p, ast.Call) and self._cria_app(p.func)
            arg = n.arg.lower()                   # sec-review r4h: `settings.configure(MIDDLEWARE=[…])`
            if "middleware" in arg:               # `middleware=[Middleware(X), …]`: cada um é visto
                return not (isinstance(n.value, (ast.List, ast.Tuple)) and all(
                    isinstance(e, ast.Call) and _nome(e.func) == "Middleware" for e in n.value.elts))
            return any(m in arg for m in _MEDIACAO_KW)
        if isinstance(n, (ast.Name, ast.Attribute)) and _nome(n) in _MEDIACAO:
            return True
        if isinstance(n, ast.Attribute) and n.attr == "add_middleware":   # `r = app.add_middleware; r(F)`
            p = self.pai.get(id(n))
            if not (isinstance(p, ast.Call) and p.func is n):
                return True
        if isinstance(n, (ast.Attribute, ast.Subscript)) and isinstance(n.ctx, (ast.Store, ast.Del)):
            return self._escrita_na_framework(n)
        if isinstance(n, _FUNCOES):               # middleware no ficheiro registado fora dele
            ps = _params(n)
            return bool(ps & _MIDDLEWARE) or {"scope", "receive"} <= ps
        if isinstance(n, ast.ClassDef):
            return any(self._subclasse_da_framework(b) for b in n.bases)
        if isinstance(n, ast.Call):
            if _nome(n.func) in ("add_middleware", "Middleware"):
                a = n.args[0] if n.args else None
                return not (a is not None and self._original(a) in _MIDDLEWARE_NEUTRO and self.de_framework(a))
            if isinstance(n.func, ast.Attribute) and n.func.attr in _MUTADORES and _raiz_de(n.func) in self.da_framework:
                return not all(self._inerte(a) for a in [*n.args, *(k.value for k in n.keywords)])
            # `type(Flask)("App", (Flask,), …)`, `types.new_class("App", (Flask,))` (sec-review r4h)
            if any(isinstance(a, ast.Tuple) and any(self._classe_da_framework(e) for e in a.elts) for a in n.args):
                return True
            # a app servida por código do ficheiro: `app(environ, responder)` numa função
            # WSGI/ASGI, `wsgi(…)` numa closure que a recebe, `app.wsgi_app(…)` (sec-review r4h),
            # `app.__call__(…)` e o pedido construído (`app.test_request_context(…)`; verifier final r4i)
            if (isinstance(n.func, ast.Name) and n.func.id in self.apps) or (
                    isinstance(n.func, ast.Attribute) and n.func.attr in _SERVE_APP
                    and _raiz_de(n.func) in self.apps):
                return True
            return self._app_entregue(n)
        return False

    def _app_guardada(self, n) -> bool:
        """A app (ou a chamada que a cria) guardada fora de um nome: num atributo ou
        subscrito, num tuplo/lista/dicionário que não é argumento, numa lambda
        (verifier final r4i: `application.app = app`, `return a, db`, `{'p': Flask(…)}`,
        `lambda: Flask(…)`). Quem a lê depois não se segue: pode embrulhá-la."""
        if not ((isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and n.id in self.apps)
                or (isinstance(n, ast.Call) and (self._cria_app(n.func) or _nome(n.func) in self.fabricas))):
            return False
        p = self.pai.get(id(n))
        while isinstance(p, (ast.IfExp, ast.BoolOp)):
            n, p = p, self.pai.get(id(p))
        if isinstance(p, (ast.Assign, ast.AnnAssign, ast.NamedExpr)):
            return not all(isinstance(a, ast.Name) for a in (p.targets if isinstance(p, ast.Assign) else [p.target]))
        if isinstance(p, (ast.Tuple, ast.List, ast.Set, ast.Dict)):
            pp = self.pai.get(id(p))
            if (isinstance(p, (ast.Tuple, ast.List)) and isinstance(pp, ast.Assign) and pp.value is p
                    and len(pp.targets) == 1 and isinstance(pp.targets[0], (ast.Tuple, ast.List))
                    and len(pp.targets[0].elts) == len(p.elts)
                    and all(isinstance(e, ast.Name) for e in pp.targets[0].elts)):
                return False                      # `w, porta = app, 8000`: liga-se elemento a elemento
            return not isinstance(pp, (ast.Call, ast.keyword))
        return isinstance(p, (ast.Lambda, ast.Yield, ast.YieldFrom))

    def _original(self, x) -> str:
        """O nome ORIGINAL de um import (`from flask import Flask as View` → `Flask`;
        sec-review r4h: as excepções decidiam pelo nome local)."""
        lig = self.ligados_algures.get(x.id, []) if isinstance(x, ast.Name) else []
        if len(lig) == 1 and isinstance(lig[0], ast.alias):
            return lig[0].name.split(".")[-1]
        return _nome(x)

    def _classe_da_framework(self, e) -> bool:
        """`Flask` ou `flask.Flask` num tuplo de bases: um nome da framework ou um
        atributo de um módulo dela importado com `import` (não `request.args`, `g.user`)."""
        r = e
        while isinstance(r, ast.Attribute):
            r = r.value
        if not isinstance(r, ast.Name) or r.id not in self.da_framework:
            return False
        if r is not e:
            k = ("so_import", r.id)
            if k not in self._cache:                  # verifier final r4i: L ligações × E bases
                lig = self.ligados_algures.get(r.id, [])
                self._cache[k] = bool(lig) and all(isinstance(self.pai.get(id(x)), ast.Import) for x in lig)
            if not self._cache[k]:
                return False
        return self._subclasse_da_framework(e)

    def _subclasse_da_framework(self, b) -> bool:
        o = self._original(b)
        return (o not in _BASES_NEUTRAS and not re.fullmatch(_EXCECAO, o)
                and not self.da_framework.isdisjoint(self._nomes_do_valor(b)))

    def _escrita_na_framework(self, n) -> bool:
        """`app.json = Valida(app)`, `app.json.loads = f`, `Request.x = Classe`,
        `app.view_functions['u'] = f`, `json.loads = f`: código do ficheiro ou de fora
        num objecto de um import (salvo `g`/`session` do Flask)."""
        r = n.value
        while isinstance(r, (ast.Attribute, ast.Subscript, ast.Call)):
            r = r.func if isinstance(r, ast.Call) else r.value
        lig = self.ligados_algures.get(r.id, []) if isinstance(r, ast.Name) else []
        if not isinstance(r, ast.Name) or r.id not in self.de_import or (isinstance(n, ast.Attribute) and n.attr in _SAIDA) or (
                len(lig) == 1 and isinstance(lig[0], ast.alias) and lig[0].name in ("g", "session")
                and _modulo_raiz(lig[0], self.pai.get(id(lig[0]))) in ("flask", "quart")):
            return False
        p = self.pai.get(id(n))
        if not isinstance(p, (ast.Assign, ast.AnnAssign, ast.AugAssign)) or p.value is None:
            return True
        return not self._inerte(p.value)

    def _inerte(self, v, prof: int = 0) -> bool:
        """Só constantes, builtins, imports da stdlib/frameworks/drivers e nomes ligados
        uma vez a um valor inerte (até 3 níveis): `os.urandom(16)`, `timedelta(days=1)`,
        `SEGREDO = 'x'`. `carrega = functools.partial(valida)` não (sec-review r4h).
        Memo por NÓ, em pós-ordem: sub-árvores partilhadas (chamadas aninhadas, o
        mesmo valor por cada alvo) contam uma vez (sec-review/verifier r4h)."""
        memo = self._inerte_memo
        pilha = [(v, False)]
        while pilha:
            x, filhos_vistos = pilha.pop()
            if id(x) in memo:
                continue
            if not filhos_vistos:
                pilha.append((x, True))
                pilha.extend((c, False) for c in ast.iter_child_nodes(x) if id(c) not in memo)
                continue
            memo[id(x)] = (not isinstance(x, ast.Lambda)
                           and not (isinstance(x, ast.Name) and isinstance(x.ctx, ast.Load)
                                    and not self._nome_inerte(x.id, prof))
                           and all(memo.get(id(c), False) for c in ast.iter_child_nodes(x)))
        return memo[id(v)]

    def _nome_inerte(self, nome: str, prof: int) -> bool:
        k = ("ninerte", nome)
        if k not in self._cache:
            self._cache[k] = False                # ciclos (`x = x + 1`) e o tecto: conservador
            lig = self.ligados_algures.get(nome, [])
            a = self.pai.get(id(lig[0])) if len(lig) == 1 else None
            self._cache[k] = ((all(isinstance(b, ast.alias) and _modulo_raiz(b, self.pai.get(id(b))) in _CONFIAVEIS
                                   for b in lig) if lig else self._builtin(nome))
                              or (isinstance(a, ast.Assign) and a.targets == [lig[0]] and prof < 3
                                  and self._inerte(a.value, prof + 1))
                              or (len(lig) == 1 and isinstance(lig[0], ast.ClassDef) and prof < 3
                                  and self._classe_so_dados(lig[0], prof + 1)))
        return self._cache[k]

    def receptor_de_fora(self, func) -> bool:
        """A raiz do receptor (`repo` em `repo.execute(…)`, `liga()` em `liga().execute(…)`)
        vem de um import que não é da stdlib/framework/driver, directamente ou pelo valor de
        uma ligação única, até 3 níveis (verifier final r4i: `from .db import repo`): pode
        ser um invólucro que monta o SQL. Um parâmetro não se decide (limite declarado)."""
        x = func
        for _ in range(_MAX_PROFUNDIDADE + 1):
            while isinstance(x, (ast.Attribute, ast.Subscript, ast.Call)):
                x = x.func if isinstance(x, ast.Call) else x.value
            if not isinstance(x, ast.Name):
                return False
            lig = self.ligados_algures.get(x.id, [])
            if any(isinstance(b, ast.alias) and _modulo_raiz(b, self.pai.get(id(b))) not in _CONFIAVEIS for b in lig):
                return True
            a = self.pai.get(id(lig[0])) if len(lig) == 1 else None
            if not (isinstance(a, ast.Assign) and a.targets == [lig[0]]):
                return False
            x = a.value
        return True

    def _builtin(self, nome: str) -> bool:
        """Um nome sem ligação no ficheiro é o builtin só se existir em `builtins` e
        nada o puder injectar (sec-review final r4i: `from mydb import *`,
        `globals()['run'] = …`, `builtins.run = …`, `sys.modules[__name__].run = …`)."""
        return (nome in _BUILTINS and nome not in self.ligados_algures and not self.introspecao
                and nome not in self.atributos_escritos)

    def _classe_so_dados(self, c, prof: int) -> bool:
        """Uma classe sem métodos nem decoradores, de bases inertes, só com atributos de
        valor inerte (verifier r4h: `class Anonimo(AnonymousUserMixin): nome = '…'`)."""
        return (not c.decorator_list and not c.keywords and all(self._inerte(b, prof) for b in c.bases)
                and all(isinstance(x, ast.Pass) or (isinstance(x, ast.Expr) and isinstance(x.value, ast.Constant))
                        or (isinstance(x, (ast.Assign, ast.AnnAssign)) and (x.value is None or self._inerte(x.value, prof)))
                        for x in c.body))

    def _app_entregue(self, c) -> bool:
        """A app passada a código do ficheiro ou de fora (`application = Filtro(app)`):
        pode embrulhá-la num middleware. A framework, drivers, servidores e builtins
        não, se a receberem directamente e o resto dos argumentos for inerte
        (sec-review r4h: `functools.partial(Filtro, app)`, `make_server(…, lambda …)`)."""
        args = [*c.args, *(k.value for k in c.keywords)]
        if not any(self._app_em(a) for a in args):
            return False
        f = self._funcao_local(c.func)
        if f is not None and self._argumentos_para_parametros(c, f):
            return False                          # liga os parâmetros: o corpo vê-se como o resto
        raiz = c.func
        while isinstance(raiz, ast.Attribute):
            raiz = raiz.value
        confiavel = isinstance(raiz, ast.Name) and (raiz.id not in self.ligados_algures
                                                   or self.de_framework(raiz, mods=_CONFIAVEIS | _SERVIDORES)
                                                   # verifier r4h: `app.register_blueprint(bp)` numa fábrica
                                                   or raiz.id in self.apps)
        return not (confiavel and all(_raiz_de(a) in self.apps or self._inerte(a) for a in args))

    def _app_em(self, a) -> bool:
        """A app (ou `app.wsgi_app`, `copy.copy(app)`, `apps[0]`) no argumento; um valor
        lido de um atributo dela por subscrito (`app.config['DB']`) não. Os nós que a
        contêm calculam-se uma vez (sec-review r4h: chamadas aninhadas, O(n²))."""
        if "com_app" not in self._cache:
            com = self._cache["com_app"] = set()
            for x in self.nos:                    # a app, ou uma chamada que a cria
                if (isinstance(x, ast.Name) and x.id in self.apps) or (isinstance(x, ast.Call) and (
                        self._cria_app(x.func) or _nome(x.func) in self.fabricas)) or (
                        # `Config.app`, atributo de uma classe do ficheiro (verifier final r4i)
                        isinstance(x, ast.Attribute) and x.attr in self.apps and isinstance(x.value, ast.Name)
                        and any(isinstance(c, ast.ClassDef) for c in self.ligados_algures.get(x.value.id, []))):
                    y = x
                    while isinstance(p := self.pai.get(id(y)), ast.Attribute):
                        y = p
                    if y is not x and isinstance(p, ast.Subscript) and p.value is y:
                        continue
                    while y is not None and id(y) not in com:
                        com.add(id(y))
                        y = self.pai.get(id(y))
        return id(a) in self._cache["com_app"]

    def validados_pelo_endpoint(self, f) -> set:
        k = ("ppedido", id(f))
        if k not in self._cache:                  # sec-review r4h: uma vez por endpoint
            self._cache[k] = self._validados_pelo_endpoint(f)
        return self._cache[k]

    def _validados_pelo_endpoint(self, f) -> set:
        """O que a framework lê do pedido e valida antes da vista, pelos parâmetros do
        endpoint, como (família, chave) (verifier r4g/r4h: `id: int` valida a query
        `id`, não `limit`; FastAPI lê pelo nome). O próprio `request` com omissão ou
        anotação que não é da framework (sec-review r4h: `request: Request =
        Depends(valida)`, `request: Pesquisa`) vale pelo pedido inteiro."""
        a = f.args
        out = {("request", repr(x.arg)) for x in (a.vararg, a.kwarg) if x}   # a chave como em `chave()`
        pos = [*a.posonlyargs, *a.args]
        omissoes = {x.arg: d for x, d in zip(pos[len(pos) - len(a.defaults):], a.defaults)}
        omissoes.update({x.arg: d for x, d in zip(a.kwonlyargs, a.kw_defaults) if d is not None})
        for x in [*pos, *a.kwonlyargs]:
            d = omissoes.get(x.arg)
            if x.arg == "request" and d is None and (x.annotation is None or self.de_framework(x.annotation)):
                continue
            if self._anota_pedido(x):             # o mesmo pedido por outro nome (verifier final r4i)
                out |= _TODO_REQUEST
                continue
            out |= _TODO_REQUEST if x.arg == "request" else self._validado_por(x, d)
        return out

    def _validado_por(self, x, d, prof: int = 0) -> set:
        anot, marcas = x.annotation, [d] if d is not None else []
        if (isinstance(anot, ast.Subscript) and self._original(anot.value) == "Annotated"
                and isinstance(anot.slice, ast.Tuple) and anot.slice.elts):
            anot, *extra = anot.slice.elts
            marcas += extra
        for m in marcas:
            if not isinstance(m, ast.Call):
                continue
            if self._e_depends(m.func):
                if self._dependencia_sem_pedido(m):
                    return set()
                return self._valida_dependencia(m, prof)
            o = self._original(m.func)
            if o in _PARAM_CAB and self.de_framework(m.func):
                return {("request.cab", "*")}
            if not (o in _PARAM_NOME and self.de_framework(m.func)) or any("alias" in (k.arg or "") for k in m.keywords):
                return set(_TODO_REQUEST)
        if anot is not None and self._original(anot) in _TIPOS_DA_FRAMEWORK and self.de_framework(anot):
            return set()
        if anot is None or all(x.id in _TIPOS_SIMPLES and (x.id not in self.ligados_algures
                                                           or self.de_framework(x, mods=_CONFIAVEIS))
                               for x in ast.walk(anot) if isinstance(x, ast.Name)):
            return {("request", repr(x.arg))}
        return set(_TODO_REQUEST)                 # modelo: o corpo inteiro

    def _valida_dependencia(self, m, prof: int) -> set:
        """`Depends(dep)`: o FastAPI só dá à dependência o que os parâmetros DELA pedem
        (não há pedido global). Um esquema de segurança da framework lê os cabeçalhos
        (`OAuth2PasswordBearer`, `HTTPBearer()`); uma função do ficheiro valida o que os
        parâmetros dela validam, até 3 níveis (verifier r4h: `user=Depends(actual)` com
        `actual(token=Depends(oauth2))`). O resto vale pelo pedido inteiro."""
        d = m.args[0] if len(m.args) == 1 else None
        if isinstance(d, ast.Name):
            lig = self.ligados_algures.get(d.id, [])
            b = lig[0] if len(lig) == 1 else None
            if isinstance(b, _FUNCOES) and not b.decorator_list and prof < _MAX_PROFUNDIDADE:
                k = ("dep", id(b))
                if k not in self._cache:              # ciclos: o tecto de níveis
                    self._cache[k] = self._valida_funcao_dependencia(b, prof + 1)
                return self._cache[k]
            a = self.pai.get(id(b)) if b is not None else None
            d = a.value if isinstance(a, ast.Assign) and a.targets == [b] else None
        if isinstance(d, ast.Call) and self._original(d.func) in _ESQUEMAS_CAB and self.de_framework(d.func):
            return {("request.cab", "*")}
        return set(_TODO_REQUEST)

    def _valida_funcao_dependencia(self, f, prof: int) -> set:
        a = f.args
        if a.vararg or a.kwarg or a.posonlyargs:
            return set(_TODO_REQUEST)
        omissoes = {x.arg: d for x, d in zip(a.args[len(a.args) - len(a.defaults):], a.defaults)}
        omissoes.update({x.arg: d for x, d in zip(a.kwonlyargs, a.kw_defaults) if d is not None})
        out: set = set()
        for x in [*a.args, *a.kwonlyargs]:
            if self._anota_pedido(x):
                return set(_TODO_REQUEST)             # o pedido inteiro
            out |= self._validado_por(x, omissoes.get(x.arg), prof)
        return out

    def _anota_pedido(self, x) -> bool:
        """A anotação de `x` menciona o pedido (`Request`, `Annotated[Request, …]`,
        `Request | None`; verifier final r4i: só se via a anotação inteira)."""
        return x.annotation is not None and any(
            self._original(y) in ("Request", "WebSocket", "HTTPConnection")
            for y in ast.walk(x.annotation) if isinstance(y, (ast.Name, ast.Attribute)))

    def _e_depends(self, func) -> bool:
        """`Depends`/`Security` do FastAPI pelo nome ORIGINAL do import (sec-review
        r4g: `Depends as D`, `Query as Depends`)."""
        if isinstance(func, ast.Attribute):
            return func.attr in ("Depends", "Security") and self.de_framework(func)
        lig = self.ligados_algures.get(func.id, []) if isinstance(func, ast.Name) else []
        return (len(lig) == 1 and isinstance(lig[0], ast.alias) and lig[0].name in ("Depends", "Security")
                and _modulo_raiz(lig[0], self.pai.get(id(lig[0]))) in ("fastapi", "starlette"))

    def vista_embrulhada(self, nome: str) -> bool:
        """A vista com `request` por parâmetro referida fora de um argumento directo de
        uma chamada da framework (`path("u/", so_numeros(u))`): pode chegar-lhe outro
        pedido, já filtrado (sec-review r4h)."""
        if ("embrulhada", nome) not in self._cache:
            if "refs" not in self._cache:
                idx = self._cache["refs"] = {}
                for n in self.nos:
                    if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load):
                        idx.setdefault(n.id, []).append(n)
            embrulhada = False
            for n in self._cache["refs"].get(nome, []):
                p = self.pai.get(id(n))
                if isinstance(p, ast.keyword):
                    p = self.pai.get(id(p))
                if not (isinstance(p, ast.Call) and p.func is not n and self.de_framework(p.func)):
                    embrulhada = True
                    break
            self._cache[("embrulhada", nome)] = embrulhada
        return self._cache[("embrulhada", nome)]

    def _dependencia_sem_pedido(self, c) -> bool:
        """`Depends(get_db)`: a única definição do nome no ficheiro é uma função
        sem parâmetros nem decoradores; não recebe nada do pedido."""
        lig = self.ligados_algures.get(c.args[0].id, []) if len(c.args) == 1 and isinstance(c.args[0], ast.Name) else []
        f = lig[0] if len(lig) == 1 and isinstance(lig[0], _FUNCOES) else None
        return (f is not None and not f.decorator_list
                and not (f.args.posonlyargs or f.args.args or f.args.kwonlyargs or f.args.vararg or f.args.kwarg))

    def de_framework(self, x, prof: int = 0, mods: frozenset = _FRAMEWORKS) -> bool:
        """A raiz de `x` (`render`, `messages.success`) é importada só de uma
        framework conhecida, e nada mais a liga no ficheiro (instância de uma
        instância… até 3 níveis; sec-review r4f: sem tecto, RecursionError)."""
        while isinstance(x, ast.Attribute):
            x = x.value
        if not isinstance(x, ast.Name):
            return False
        k = ("fw", x.id, id(mods))
        if k not in self._cache:                         # sec-review r4b: L ligações × R chamadas
            lig = self.ligados_algures.get(x.id, [])
            a = self.pai.get(id(lig[0])) if len(lig) == 1 else None
            if isinstance(a, ast.Assign) and a.targets == [lig[0]] and isinstance(a.value, ast.Call):
                # instância de uma classe da framework (`cache = Cache(app)`; verifier r4b)
                self._cache[k] = False                # ciclos
                self._cache[k] = prof < 3 and self.de_framework(a.value.func, prof + 1, mods)
            else:
                self._cache[k] = bool(lig) and all(
                    isinstance(b, ast.alias) and _modulo_raiz(b, self.pai.get(id(b))) in mods for b in lig)
        return self._cache[k]

    def _import_unico(self, nome, aceita) -> bool:
        lig = self.modulo.ligacoes().get(nome, [])
        return (len(lig) == 1 and isinstance(lig[0], ast.alias) and nome not in self.declarados
                and aceita(lig[0], self.pai.get(id(lig[0]))))

    def _sys_so_por_atributo(self, nome: str = "sys") -> bool:
        """`sys` (ou `builtins`) sem outro nome nem outro caminho (revisão r2 2026-10-17:
        `import sys as s; s.argv[1:] = …`, `os.sys.argv`, `fix(sys)` mudavam o argv)."""
        for n in self.nos:
            if isinstance(n, ast.alias) and n.name == nome and n.asname:
                return False
            if isinstance(n, ast.Attribute) and n.attr == nome:
                return False
            if isinstance(n, ast.Name) and n.id == nome and isinstance(n.ctx, ast.Load):
                p = self.pai.get(id(n))
                if not (isinstance(p, ast.Attribute) and p.value is n):
                    return False
        return True

    def _leitura_de_argv(self, n) -> bool:
        """`sys.argv[i]` lido, `len(sys.argv)` ou `'--flag' in sys.argv`:
        qualquer outro uso (fatia atribuída, `.append`, passado a uma função)
        pode mudá-lo."""
        p = self.pai.get(id(n))
        return ((isinstance(p, ast.Subscript) and p.value is n and isinstance(p.ctx, ast.Load))
                or self.len_de(n) or self.flag_em(n))

    def flag_em(self, n) -> bool:
        """`'--debug' in sys.argv`: pertença de uma opção, não restringe sys.argv[i]
        (revisão r4: `'users' not in sys.argv` com `len(sys.argv) != 2` valida)."""
        p = self.pai.get(id(n))
        return (isinstance(p, ast.Compare) and len(p.ops) == 1 and isinstance(p.ops[0], (ast.In, ast.NotIn))
                and p.comparators[0] is n and isinstance(p.left, ast.Constant)
                and isinstance(p.left.value, str) and p.left.value.startswith("-"))

    # --- a fonte como (família, chave) (ronda 4) --------------------------
    def familia(self, n) -> str:
        """`request.<dados>`/`x.request.<dados>` → "request"; `sys.argv` → "sys.argv"."""
        if not isinstance(n, ast.Attribute):
            return ""
        if n.attr == "argv" and isinstance(n.value, ast.Name) and n.value.id == "sys":
            return "sys.argv"
        r = n.value
        # (verifier r4h: `urllib.request.urlopen` não é o pedido)
        if n.attr not in _NEUTROS_REQUEST and ((isinstance(r, ast.Name) and r.id == "request")
                                               or (isinstance(r, ast.Attribute) and r.attr == "request"
                                                   and not self._modulo_de_fora(r.value))):
            return "request"
        return ""

    def _modulo_de_fora(self, x) -> bool:
        """`x` é um módulo importado com `import` que não é de uma framework (`urllib`)."""
        if not isinstance(x, ast.Name):
            return False
        if ("mfora", x.id) not in self._cache:
            lig = self.ligados_algures.get(x.id, [])
            self._cache[("mfora", x.id)] = bool(lig) and all(
                isinstance(self.pai.get(id(b)), ast.Import) and _modulo_raiz(b, self.pai.get(id(b))) not in _FRAMEWORKS
                for b in lig)
        return self._cache[("mfora", x.id)]

    def chave(self, n) -> str:
        """A chave literal com que o acesso `n` é lido (`X['id']`, `X.get('id', …)`,
        `get_json()['id']`, `argv[1]`); "*" sem chave literal (objecto inteiro,
        fatia, variável, índice negativo, cabeçalhos e pedido cru)."""
        if n.attr in _CABECALHOS or n.attr in _CRUS:
            return "*"
        p = self.pai.get(id(n))
        if isinstance(p, ast.Call) and p.func is n and not p.args:       # request.get_json()
            n, p = p, self.pai.get(id(p))
        k = None
        if isinstance(p, ast.Subscript) and p.value is n:
            k = p.slice
        elif isinstance(p, ast.Attribute) and p.value is n and p.attr == "get":
            c = self.pai.get(id(p))
            if isinstance(c, ast.Call) and c.func is p and c.args:
                k = c.args[0]
        # `argv[-1]` é UnaryOp no `ast`, não Constant: cai em "*"
        if isinstance(k, ast.Constant) and isinstance(k.value, (str, int)) and not isinstance(k.value, bool):
            return repr(k.value)
        return "*"

    def fontes(self, n) -> set:
        """(família, chave) lidas por `n` (`request.<dados>`, `sys.argv`)."""
        fam = self.familia(n)
        if fam != "request":
            return {(fam, self.chave(n))} if fam else set()
        return self.fontes_de_request(n)

    def fontes_de_request(self, n) -> set:
        if n.attr not in _DADOS_REQUEST:             # desconhecido: o pedido inteiro (r4g)
            return set(_TODO_REQUEST)
        fam = "request.cab" if n.attr in _CABECALHOS or n.attr in ("cookies", "COOKIES") else "request"
        return {(fam, self.chave(n))} | ({("request.cab", "*")} if n.attr in _COM_CABECALHOS else set())

    def usos_de_parametro(self, f, nome: str) -> set:
        """(família, chave) lidas do parâmetro `nome` no corpo de `f` (o
        `request` passado a um helper do ficheiro, um nível); qualquer outro
        uso do parâmetro → ("request", "*")."""
        if ("param", id(f), nome) in self._cache:
            return self._cache[("param", id(f), nome)]
        out = self._cache[("param", id(f), nome)] = set()
        if ("nomes", id(f)) not in self._cache:          # um percurso por função, não por parâmetro
            idx = self._cache[("nomes", id(f))] = {}
            for n in ast.walk(f):
                if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load):
                    idx.setdefault(n.id, []).append(n)
        for n in self._cache[("nomes", id(f))].get(nome, []):
            p = self.pai.get(id(n))
            if isinstance(p, ast.Attribute) and p.value is n:
                if p.attr not in _NEUTROS_REQUEST:
                    out |= self.fontes_de_request(p)
            else:
                out |= _TODO_REQUEST
        return out

    def request_inteiro(self, n) -> set:
        """O `request` usado sem ser por um atributo (`valida(request)`, `r = request`)."""
        p = self.pai.get(id(n))
        if isinstance(p, ast.Attribute) and p.value is n:
            return set()
        if isinstance(p, ast.Call) and ("args", id(p)) not in self._cache:     # O(args) por chamada
            self._cache[("args", id(p))] = (None if any(isinstance(a, ast.Starred) for a in p.args)
                                            else {id(a): i for i, a in enumerate(p.args)})
        i = (self._cache[("args", id(p))] or {}).get(id(n)) if isinstance(p, ast.Call) else None
        if i is not None:
            nome = _nome(p.func)
            if nome in _RECEBE_REQUEST and self.de_framework(p.func):
                return set()
            # ligado uma só vez no ficheiro (revisão r4: `from checks import valida` local sombreava)
            lig = self.ligados_algures.get(nome, []) if isinstance(p.func, ast.Name) else []
            if len(lig) == 1 and isinstance(lig[0], _FUNCOES) and nome not in self.declarados:
                f = lig[0]
                pos = [*f.args.posonlyargs, *f.args.args]
                # só ao nível do módulo (sec-review r4f: um helper aninhado era percorrido
                # inteiro a cada nível); aninhado fica conservador
                if i < len(pos) and not f.decorator_list and self._funcao_de(f) is None:
                    return self.usos_de_parametro(f, pos[i].arg)
        return set(_TODO_REQUEST)

    def inalcancavel(self, st) -> bool:
        """Uma instrução antes de `st` (ou de um bloco que o contém) no mesmo
        bloco termina-o sempre."""
        while st is not None and not isinstance(st, ast.Module):
            p = self.pai.get(id(st))
            pos = self.posicao.get(id(st))
            if pos and self.terminador.get(pos[0], pos[1]) < pos[1]:
                return True
            if isinstance(p, (*_FUNCOES, ast.Lambda, ast.ClassDef)):
                return False
            st = p
        return False

    def len_de(self, n) -> bool:
        p = self.pai.get(id(n))
        return isinstance(p, ast.Call) and isinstance(p.func, ast.Name) and p.func.id == "len" and p.args == [n]

    def so_texto(self, n) -> bool:
        """`print(...)` ou o construtor de uma excepção (`ValueError(...)`), não sombreados."""
        if not (isinstance(n, ast.Call) and isinstance(n.func, ast.Name)) or n.func.id in self.atributos_escritos:
            return False
        if n.func.id == "print":       # (revisão r4: `globals()['print'] = …`, `__builtins__`)
            return n.func.id not in self.ligados_algures and not self.introspecao
        # (ronda 4: `HTTPException` importada e `class NotFoundError(Exception)`
        # local são excepções; `import run as XError` ou `def XError` não)
        if ("exc", n.func.id) not in self._cache:
            self._cache[("exc", n.func.id)] = bool(re.fullmatch(_EXCECAO, n.func.id)) and self._excecao(n.func.id, 0)
        return self._cache[("exc", n.func.id)]

    def _excecao(self, nome: str, prof: int) -> bool:
        if ("exc", nome, prof) not in self._cache:      # sec-review r4: sem isto, b³ em bases repetidas
            self._cache[("exc", nome, prof)] = self._excecao_(nome, prof)
        return self._cache[("exc", nome, prof)]

    def _excecao_(self, nome: str, prof: int) -> bool:
        """Todas as ligações de `nome` são import sem `as` ou uma classe sem
        métodos cujas bases são excepções (por sua vez, até 3 níveis)."""
        for b in self.ligados_algures.get(nome, []):
            if isinstance(b, ast.alias):
                if b.asname:
                    return False
            elif isinstance(b, ast.ClassDef):
                if prof >= 3 or b.decorator_list or b.keywords or not b.bases or id(b) in self._com_funcoes:
                    return False
                for base in b.bases:
                    nb = base.id if isinstance(base, ast.Name) else base.attr if isinstance(base, ast.Attribute) else ""
                    if not re.fullmatch(_EXCECAO, nb) or (isinstance(base, ast.Name)
                                                          and not self._excecao(nb, prof + 1)):
                        return False
            else:
                return False
        return True

    def e_texto(self, x) -> bool:
        """`x` (um Name) ligado a um literal de texto no escopo que o resolve
        (ronda 4: `sep = ', '` noutra função não faz de `a + sep` texto).
        Uma vez por (`def`, nome) (revisão final r4: por uso era O(profundidade))."""
        f = self._fdono[id(x)]
        if ("etx", id(f), x.id) not in self._cache:
            self._cache[("etx", id(f), x.id)] = self._e_texto(f, x.id)
        return self._cache[("etx", id(f), x.id)]

    def _e_texto(self, f, nome: str) -> bool:
        while f is not None:
            if ("params", id(f)) not in self._cache:     # sec-review r4b: P×C sem isto
                self._cache[("params", id(f))] = _params(f)
            if nome in self._cache[("params", id(f))]:
                return False
            lig = self._lig(f).get(nome)
            if lig:
                return self._texto_em(id(f), nome, lig)
            f = self._fdono[id(f)]
        return self._texto_em(id(self.arvore), nome, self.modulo.ligacoes().get(nome, []))

    def _texto_em(self, escopo: int, nome: str, lig) -> bool:
        """Uma vez por (escopo, nome) (verifier r4b: K ligações × M usos)."""
        if ("txt", escopo, nome) not in self._cache:
            self._cache[("txt", escopo, nome)] = any(self._liga_texto(b) for b in lig)
        return self._cache[("txt", escopo, nome)]

    def literal_de(self, a):
        """O valor de um literal `str`/`bytes`, ou de um nome ligado UMA vez a um."""
        if isinstance(a, ast.Constant) and isinstance(a.value, (str, bytes)):
            return a.value
        lig = self.ligados_algures.get(a.id, []) if isinstance(a, ast.Name) else []
        if (len(lig) == 1 and a.id not in self.declarados and a.id not in self.atributos_escritos
                and not self.introspecao and self._liga_texto(lig[0])):
            return self.pai[id(lig[0])].value.value
        return None

    def descodifica_literal(self, n) -> bool:
        """`b64decode('REVM…')`, `codecs.decode(Q, 'rot13')`, `chr(68) + …`,
        `'ETELED'[::-1]`: texto calculado a partir de um literal (ronda 4)."""
        if isinstance(n, ast.Subscript):
            return (self.literal_de(n.value) is not None and isinstance(n.slice, ast.Slice)
                    and n.slice.step is not None)
        if not isinstance(n, ast.Call):
            return False
        nome = _nome(n.func)
        if nome == "chr":                    # `SEP = chr(31)` é natural; numa soma monta texto
            return isinstance(self.pai.get(id(n)), ast.BinOp)
        if nome == "translate":              # `'QRYRGR'.translate(T)`: cifra de um literal
            return isinstance(n.func, ast.Attribute) and self.literal_de(n.func.value) is not None
        if nome == "fromhex":                # `float.fromhex('0x1p-52')` não é texto
            return isinstance(n.func, ast.Attribute) and _nome(n.func.value) in ("bytes", "bytearray")
        if nome in ("decode", "encode"):     # qualquer receptor/alias: decide o codec
            return any(isinstance(a, ast.Constant) and isinstance(a.value, str)
                       and a.value.lower().replace("-", "_") in _CODECS_OPACOS
                       for a in [*n.args, *(k.value for k in n.keywords)])
        vals = [v for v in map(self.literal_de, n.args) if v is not None]
        if nome in ("unquote", "unquote_plus", "unescape"):
            return any(not isinstance(v, str) or _LETRA_CODIFICADA.search(v[:_MAX_LITERAL]) for v in vals)
        return nome in _DESCODIFICA and bool(vals)

    def trecho(self, n) -> str:
        """As linhas da chamada JUNTAS (uma chave PEM multilinha casa inteira; sec-review
        r4h), cortadas a 2 KiB num separador (o token cortado sai; os comentários não têm
        tecto no `ast` e a redacção é quadrática), redigidas, e só depois colapsadas e
        cortadas (sec-review r4f: redigir depois de cortar deixava um token cortado)."""
        t = "\n".join(self.linhas_fonte[i - 1].strip() for i in sorted(_linhas(n)) if 0 < i <= len(self.linhas_fonte))
        if len(t) > _MAX_TRECHO:
            t = t[:_MAX_TRECHO]
            t = t[:max(t.rfind(" "), t.rfind("\n"), t.rfind("\t"), 0)]
        return _imprimivel(" ".join(redact_secrets(t).split())[:400], 160)

    def _lig(self, f) -> dict:
        """`ligacoes()` de uma função, calculadas uma vez (O(n) no ficheiro)."""
        if id(f) not in self._lig_cache:
            self._lig_cache[id(f)] = _Escopo(f, set(), "").ligacoes()
        return self._lig_cache[id(f)]

    def _liga_texto(self, b) -> bool:
        a = self.pai.get(id(b))
        return (isinstance(a, (ast.Assign, ast.AnnAssign)) and isinstance(a.value, ast.Constant)
                and isinstance(a.value.value, (str, bytes)))

    def texto_estatico(self, n):
        """O valor de `a + b + …` só com literais de texto e nomes
        ligados uma vez a um literal (`BASE + "/app.db"`), ou None. Só a raiz
        da cadeia se avalia (sec-review r4: por BinOp era O(n³)); uma parcela
        interna vale "" se a raiz é estática (já verificada), senão None."""
        if not (isinstance(n, ast.BinOp) and isinstance(n.op, ast.Add)):
            return None
        p = self.pai.get(id(n))
        if isinstance(p, ast.BinOp) and isinstance(p.op, ast.Add):
            r = "" if self._cache.get(("est", id(p))) is not None else None
        else:
            r = self._texto_estatico(n)
        self._cache[("est", id(n))] = r
        return r

    def _texto_estatico(self, n):
        out, total = [], 0
        for x in _achata_soma(n):
            if isinstance(x, ast.Name):
                # ligado UMA vez em todo o ficheiro, a um literal (revisão r4:
                # sombreado numa closure, compreensão ou parâmetro não conta)
                lig = self.ligados_algures.get(x.id, [])
                a = self.pai.get(id(lig[0])) if len(lig) == 1 else None
                if (self.introspecao or x.id in self.declarados or x.id in self.atributos_escritos
                        or not (isinstance(a, ast.Assign) and len(a.targets) == 1 and a.targets[0] is lig[0]
                                and self._liga_texto(lig[0]))):
                    return None
                x = a.value
            if not (isinstance(x, ast.Constant) and isinstance(x.value, str)):
                return None
            out.append(x.value)
            total += len(x.value)
            if total > _MAX_LITERAL:
                break                       # sec-review r4: sem tecto o join chegava a GB; quem chama marca
        return "".join(out)

    def fonte_fiavel(self, rot: str, esc) -> bool:
        if self.introspecao:
            return False
        if rot == "input()":
            return (self.input_builtin and not self.externos and "input" not in esc.ligacoes()
                    and "input" not in esc.params)
        if rot == "sys.argv":
            return self.argv_fiavel and (esc is self.modulo or ("sys" not in esc.ligacoes()
                                                               and "sys" not in esc.params))
        if rot.split(".", 1)[1] in self.atributos_escritos or self.pedido_mediado:
            return False
        if esc is not self.modulo and "request" in esc.params:      # vista Django: `def v(request)`
            # chamada no próprio ficheiro, o `request` pode ser qualquer objecto (revisão r2)
            return not esc.ligacoes().get("request") and esc.nome not in self.chamadas
        return self.request_flask and not self.externos and (esc is self.modulo or "request" not in esc.ligacoes())

    def escopo_de(self, no):
        """A função que contém o nó (no CORPO; decoradores/defaults correm no
        escopo de fora → None), o módulo, ou None (lambda, classe, aninhada)."""
        # memo pelo caminho (verifier r4h: S sinks sob uma cadeia de N atributos, S×N)
        caminho, filho, p = [], no, self.pai.get(id(no))
        r = self.modulo
        while p is not None:
            if ("esc", id(filho)) in self._cache:
                r = self._cache[("esc", id(filho))]
                break
            caminho.append(filho)
            if isinstance(p, _FUNCOES):
                if filho not in p.body or self._funcao_de(p) is not None:
                    r = None                          # decorador/omissão; aninhada: closures não se resolvem
                else:
                    if id(p) not in self._escopos:
                        self._escopos[id(p)] = _Escopo(p, _params(p), p.name)
                    r = self._escopos[id(p)]
                break
            if isinstance(p, (ast.Lambda, ast.ClassDef)):
                r = None
                break
            filho, p = p, self.pai.get(id(p))
        for x in caminho:
            self._cache[("esc", id(x))] = r
        return r

    def _funcao_de(self, no):
        return self._dono.get(id(no))

    def instrucao(self, no):
        caminho, p = [], no
        while p is not None and not isinstance(p, ast.stmt):
            if ("instr", id(p)) in self._cache:
                p = self._cache[("instr", id(p))]
                break
            caminho.append(p)
            p = self.pai.get(id(p))
        for x in caminho:
            self._cache[("instr", id(x))] = p
        return p

    # --- origem de um valor interpolado ---------------------------------
    def origem(self, e, esc: _Escopo, prof: int, linha_sink: int, acum: dict) -> tuple[str, str] | None:
        """('constante'|'entrada', descrição) ou None (origem por decidir)."""
        if isinstance(e, ast.Constant) and isinstance(e.value, (str, int, float, bool, type(None))):
            return "constante", repr(e.value)
        rot = _entrada_conhecida(e)
        if rot and self.fonte_fiavel(rot, esc):
            if rot != "input()":                 # cada `input()` é um valor novo; o resto pode ser validado
                raiz = next((x for x in ast.walk(e) if self.familia(x)), None)
                acum["fontes"] |= self.fontes(raiz) if raiz else {(rot, "*")}
            return "entrada", rot
        if rot or not isinstance(e, ast.Name) or prof > _MAX_PROFUNDIDADE or e.id in self.declarados:
            return None
        nome = e.id
        lig = esc.ligacoes().get(nome, [])
        # com introspecção no ficheiro só o parâmetro (local à chamada) é fiável
        if self.introspecao and nome not in esc.params:
            return None
        if nome in esc.params:
            if lig:
                return None                                  # parâmetro reatribuído/transformado
            acum["nomes"].add(nome)
            acum["de_parametro"] = True
            return "entrada", f"parâmetro `{nome}` de {esc.nome} (controlável pelo chamador)"
        if lig:
            atrib = self._atribuicao_unica(nome, lig, linha_sink)
            if atrib is None:
                return None
            acum["raizes"].append(atrib)
            acum["linhas"] |= _linhas(atrib)
            o = self.origem(atrib.value, esc, prof + 1, linha_sink, acum)
            if o and o[0] == "entrada":
                acum["nomes"].add(nome)
            return o
        if esc is not self.modulo:
            mod = self.modulo.ligacoes().get(nome, [])
            if len(mod) == 1 and nome not in self.atributos_escritos:
                a = self.pai.get(id(mod[0]))
                if (isinstance(a, ast.Assign) and len(a.targets) == 1 and a.targets[0] is mod[0]
                        and isinstance(a.value, ast.Constant) and isinstance(a.value.value, (str, int, float))):
                    return "constante", f"`{nome}` = {a.value.value!r} (constante do módulo)"
        return None

    def _atribuicao_unica(self, nome, lig, linha_sink):
        if len(lig) != 1:
            return None
        a = self.pai.get(id(lig[0]))
        if not (isinstance(a, ast.Assign) and len(a.targets) == 1 and a.targets[0] is lig[0]
                and a.lineno < linha_sink):
            return None
        return a

    # --- construção da consulta -----------------------------------------
    def consulta(self, e, esc: _Escopo, prof: int, linha_sink: int, acum: dict) -> tuple[str, str]:
        """(classe, construção): classe ∈ estatica|dinamica|ambigua."""
        if isinstance(e, ast.Constant):
            return ("estatica", "literal") if isinstance(e.value, str) else ("ambigua", "consulta não textual")
        partes: list = []
        construcao = ""
        if isinstance(e, ast.JoinedStr):
            construcao, partes = "f-string", list(e.values)
        elif isinstance(e, ast.BinOp) and isinstance(e.op, ast.Add):
            construcao, partes = "concatenação", _achata_soma(e)
        elif (isinstance(e, ast.BinOp) and isinstance(e.op, ast.Mod) and isinstance(e.left, ast.Constant)
              and isinstance(e.left.value, str)):
            construcao = "formatação com %"
            # `%d`/`%f` recusam texto (TypeError): não é a classe; ambíguo
            if (isinstance(e.right, ast.Dict) or "%" not in e.left.value
                    or re.search(r"%[-+ #0-9.]*[diouxXeEfFgGc]", e.left.value)):
                return "ambigua", construcao
            partes = [e.left, *(e.right.elts if isinstance(e.right, ast.Tuple) else [e.right])]
        elif (isinstance(e, ast.Call) and isinstance(e.func, ast.Attribute) and e.func.attr == "format"
              and isinstance(e.func.value, ast.Constant) and isinstance(e.func.value.value, str)):
            construcao = ".format"
            # (sec-review r4f: 199 sinks × um literal de 128 K campos → 10 s)
            campos = _campos_format(e.func.value.value) if len(e.func.value.value) <= _MAX_LITERAL else []
            if (any(isinstance(a, ast.Starred) for a in e.args) or any(k.arg is None for k in e.keywords)
                    or not campos):
                return "ambigua", construcao
            # só os argumentos que o literal referencia entram na consulta
            # (revisão 2026-10-17: `"… {0}".format(1, name)` dava `name` como entrada)
            kw = {k.arg: k.value for k in e.keywords}
            usados = [e.args[c] if isinstance(c, int) and c < len(e.args) else kw.get(c) for c in campos]
            if any(u is None for u in usados):
                return "ambigua", construcao
            partes = [e.func.value, *usados]
        elif isinstance(e, ast.Name):
            if e.id in esc.params:
                return "ambigua", f"consulta inteira vinda do parâmetro `{_imprimivel(e.id, 40)}`"
            lig = esc.ligacoes().get(e.id, [])
            atrib = self._atribuicao_unica(e.id, lig, linha_sink) if prof < _MAX_PROFUNDIDADE else None
            if atrib is None or e.id in self.declarados:
                return "ambigua", f"consulta em `{_imprimivel(e.id, 40)}` sem atribuição única antes da execução"
            acum["raizes"].append(atrib)
            acum["linhas"] |= _linhas(atrib)
            return self.consulta(atrib.value, esc, prof + 1, linha_sink, acum)
        else:
            return "ambigua", f"consulta construída por {type(e).__name__}"
        literais, valores = [], []
        for p in partes:
            if isinstance(p, ast.JoinedStr):
                for q in p.values:
                    (literais if isinstance(q, ast.Constant) else valores).append(q)
            elif isinstance(p, ast.Constant) and isinstance(p.value, str):
                literais.append(p)
            else:
                valores.append(p)
        primeiro = partes[0] if partes else None
        if isinstance(primeiro, ast.JoinedStr):
            primeiro = primeiro.values[0] if primeiro.values else None
        if not (isinstance(primeiro, ast.Constant) and isinstance(primeiro.value, str)
                and _SQL_INICIO.match(primeiro.value)):
            return "ambigua", f"{construcao} sem SQL literal à cabeça"
        origens = []
        for v in valores:
            if isinstance(v, ast.FormattedValue):
                if v.conversion != -1 or v.format_spec is not None:
                    return "ambigua", f"{construcao} com conversão/formato"
                v = v.value
            o = self.origem(v, esc, prof, linha_sink, acum)
            if o is None:
                return "ambigua", f"{construcao} com valor de origem desconhecida ({type(v).__name__} na linha {v.lineno})"
            origens.append(o)
        entradas = [d for k, d in origens if k == "entrada"]
        acum["origens"] = entradas
        return ("dinamica" if entradas else "estatica"), construcao


def _campos_format(literal: str) -> list:
    """Índices/nomes referenciados por `literal.format(...)`, por ordem; [] se
    não há campos, se algum tem conversão/formato/atributo/índice, ou se mistura
    numeração automática e manual (TypeError/ValueError em execução)."""
    try:
        partes = list(string.Formatter().parse(literal))
    except ValueError:
        return []
    campos, auto, manual = [], 0, False
    for _, nome, spec, conv in partes:
        if nome is None:
            continue
        if spec or conv or not re.fullmatch(r"[0-9]{0,3}|[A-Za-z_]\w{0,40}", nome):
            return []
        if nome == "":
            campos.append(auto)
            auto += 1
        elif nome.isdigit():
            manual = True
            campos.append(int(nome))
        else:
            campos.append(nome)
    return [] if (auto and manual) else campos


def _achata_soma(e) -> list:
    """Parcelas de `a + b + c` por ordem, sem recursão (cadeias longas)."""
    out, pilha = [], [e]
    while pilha:
        n = pilha.pop()
        if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Add):
            pilha += [n.right, n.left]
        else:
            out.append(n)
    return out


def _entrada_conhecida(e) -> str:
    """`input()`, `sys.argv[...]`, `request.args[...]`/`.get(k[, d])`/
    `request.get_json()[...]`. Só estas formas: qualquer outra chamada ou
    atributo por cima (`.get(k, type=int)`, `.isdigit()`, `.count(...)`) muda
    o tipo do valor e deixa a origem por decidir (revisão 2026-10-17: davam
    «vulnerável» a um int)."""
    if isinstance(e, ast.Call) and isinstance(e.func, ast.Name) and e.func.id == "input":
        return "input()"
    raiz, por_get = _sem_subscritos(e), False
    if (isinstance(raiz, ast.Call) and isinstance(raiz.func, ast.Attribute) and raiz.func.attr == "get"
            and not raiz.keywords and 1 <= len(raiz.args) <= 2
            and not any(isinstance(a, ast.Starred) for a in raiz.args)):
        raiz, por_get = _sem_subscritos(raiz.func.value), True   # MultiDict.get(k, default, type): 3.º é o tipo
    if (isinstance(raiz, ast.Call) and not raiz.args and isinstance(raiz.func, ast.Attribute)
            and raiz.func.attr == "get_json" and isinstance(raiz.func.value, ast.Name)
            and raiz.func.value.id == "request"):
        return "request.get_json"
    if isinstance(raiz, ast.Attribute) and isinstance(raiz.value, ast.Name) and raiz.attr != "get_json":
        if (raiz.value.id, raiz.attr) in _ENTRADA_RAIZ:
            return f"request.{raiz.attr}"
        if (raiz.value.id, raiz.attr) == ("sys", "argv") and not por_get:
            return "sys.argv"
    return ""


def _nome(x) -> str:
    return x.id if isinstance(x, ast.Name) else x.attr if isinstance(x, ast.Attribute) else ""


def _modulo_raiz(a, imp) -> str:
    """`django` para `from django.shortcuts import render`/`import django.x`;
    "" num import relativo."""
    if isinstance(imp, ast.ImportFrom):
        return (imp.module or "").split(".")[0] if not imp.level else ""
    return a.name.split(".")[0]


def _decorador_neutro(d, an) -> bool:
    """`@login_required` (de uma framework conhecida): autentica ou guarda em
    cache, não valida."""
    d = d.func if isinstance(d, ast.Call) else d
    return _nome(d) in _DECORADORES_NEUTROS and an.de_framework(d)


def _decorador_de_rota(d, an) -> bool:
    """`@app.route(...)`, `@bp.get(...)` de uma app/router conhecido: regista, não valida
    (verifier final r4i: `from .api import api` + `@api.get`, uma classe do ficheiro)."""
    return (isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute)
            and d.func.attr in ("route", "get", "post", "put", "delete", "patch")
            and (_raiz_de(d.func) in an.apps or an.de_framework(d.func)))


def _segmento(linhas: list[str], n) -> str:
    """O mesmo que `ast.get_source_segment` (offsets em bytes UTF-8), sobre as
    linhas já partidas uma vez."""
    a, b = n.lineno - 1, n.end_lineno - 1
    if b - a > 50 or b >= len(linhas):
        return ""
    if a == b:
        return linhas[a].encode()[n.col_offset:n.end_col_offset].decode(errors="replace")
    primeira = linhas[a].encode()[n.col_offset:].decode(errors="replace")
    ultima = linhas[b].encode()[:n.end_col_offset].decode(errors="replace")
    return "\n".join([primeira, *linhas[a + 1:b], ultima])


def _ligados(nos) -> dict[str, list]:
    """Todo o nome ligado em algum escopo do ficheiro → os nós que o ligam."""
    out: dict[str, list] = {}
    for n in nos:
        if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)):
            out.setdefault(n.id, []).append(n)
        elif isinstance(n, ast.arg):
            out.setdefault(n.arg, []).append(n)
        elif isinstance(n, ast.alias):
            out.setdefault((n.asname or n.name).split(".")[0], []).append(n)
        elif isinstance(n, (*_FUNCOES, ast.ClassDef)):
            out.setdefault(n.name, []).append(n)
        elif isinstance(n, (ast.Global, ast.Nonlocal)):
            for x in n.names:
                out.setdefault(x, []).append(n)
        elif isinstance(n, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and n.name:
            out.setdefault(n.name, []).append(n)
        elif isinstance(n, ast.MatchMapping) and n.rest:
            out.setdefault(n.rest, []).append(n)
    return out


def _raiz_de(v) -> str | None:
    """O nome na raiz de `a.b.c`."""
    while isinstance(v, ast.Attribute):
        v = v.value
    return v.id if isinstance(v, ast.Name) else None


def _alcance(inicio: set, arestas: dict) -> set:
    fila, vistos = list(inicio), set(inicio)
    while fila:
        for m in arestas.get(fila.pop(), ()):
            if m not in vistos:
                vistos.add(m)
                fila.append(m)
    return vistos


def _dunder(nome: str) -> bool:
    return len(nome) > 4 and nome.startswith("__") and nome.endswith("__")


def _sem_subscritos(e):
    while isinstance(e, ast.Subscript):
        e = e.value
    return e


def _docstrings(nos) -> set[int]:
    out = set()
    for n in nos:
        if isinstance(n, (ast.Module, *_FUNCOES, ast.ClassDef)) and n.body:
            p = n.body[0]
            if isinstance(p, ast.Expr) and isinstance(p.value, ast.Constant) and isinstance(p.value.value, str):
                out.add(id(p.value))
    return out


def _texto_dinamico(n, e_texto) -> bool:
    """f-string com valores, `+`/`%` com literal de texto (ou nome ligado a um
    literal de texto no seu escopo: `a = "delete "; a + b + name`, revisão r2),
    `.format`/`.join` sobre literal: texto montado em execução."""
    lit = lambda x: ((isinstance(x, ast.Constant) and isinstance(x.value, (str, bytes)))  # noqa: E731
                     or (isinstance(x, ast.Name) and e_texto(x)))
    if isinstance(n, ast.JoinedStr):
        return any(isinstance(v, ast.FormattedValue) for v in n.values)
    if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Add):
        return lit(n.left) or lit(n.right) or isinstance(n.left, ast.JoinedStr) or isinstance(n.right, ast.JoinedStr)
    if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Mod):
        return lit(n.left)
    if not (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)):
        return False
    # `str.format(...)`, `Template(...).substitute(...)`: o receptor não é um
    # literal (revisão 2026-10-17). `join` só sobre literal/`str` (`os.path.join`).
    if n.func.attr in ("format", "format_map", "substitute", "safe_substitute"):
        return True
    return n.func.attr == "join" and (lit(n.func.value) or (isinstance(n.func.value, ast.Name)
                                                            and n.func.value.id == "str"))


def analyze(fonte: str) -> dict | None:
    """`{"fluxos": [...], "fora": [...], "completa": bool}` ou None (não se
    lê como Python, finais de linha ambíguos, ou fora dos tectos). Cada
    fluxo: linha, linhas (região), classe (vulneravel|parametrizada|estatica|
    ambigua), construção, origens, trecho, função."""
    if len(fonte) > _MAX_FONTE or len(fonte.encode("utf-8", "surrogatepass")) > _MAX_FONTE:
        return None
    if re.search(r"\r(?!\n)", fonte):
        return None          # o `ast` conta um \r solto como linha; grep/cat/vim não
    try:
        arvore = ast.parse(fonte)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None
    an = _Analise(arvore, fonte)
    fluxos, fora = [], []
    # as linhas do que fica fora (e, abaixo, das chamadas alheias): uma consulta
    # estática não refuta uma linha citada que também as toca (verifier r4f:
    # `pd.read_sql(f"…")` na mesma instrução)
    linhas_fora: list[tuple[int, int]] = []

    def assinala(n, texto: str):
        fora.append(f"linha {n.lineno}: {texto}")
        linhas_fora.append((n.lineno, n.end_lineno or n.lineno))
    sinks_chamados = set()
    sink_solto = False                            # verifier final r4i: `corre = partial(conn.executescript)`
    for n in an.nos:
        if isinstance(n, ast.alias) and n.name == "*":
            assinala(n, "import * (nomes por fora da análise)")
        if not isinstance(n, ast.Call):
            continue
        nome = n.func.attr if isinstance(n.func, ast.Attribute) else n.func.id if isinstance(n.func, ast.Name) else ""
        if nome in _FORA_DA_CLASSE or (
                _NOME_SQL.search(nome) and nome not in _RESULTADO_DBAPI
                and not (isinstance(n.func, ast.Attribute) and nome in _SINKS)
                # `Query(…)` do FastAPI declara um parâmetro, não é SQL
                and not (an._original(n.func) in _PARAM_NOME and an.de_framework(n.func))):
            assinala(n, f"chamada `{_imprimivel(nome, 40)}` fora da classe analisada")
            continue
        if not (isinstance(n.func, ast.Attribute) and nome in _SINKS):
            continue
        sinks_chamados.add(id(n.func))
        if len(fluxos) >= _MAX_FLUXOS:
            return None
        regiao = _linhas(n)
        st = an.instrucao(n)
        if isinstance(st, (ast.Expr, ast.Assign, ast.AnnAssign, ast.AugAssign, ast.Return)):
            regiao |= _linhas(st)
        acum = {"linhas": set(), "raizes": [], "origens": [], "nomes": set(), "fontes": set(),
                "de_parametro": False}
        esc = an.escopo_de(n)
        com_params = len(n.args) >= 2 or any(k.arg in _PARAMS_KW for k in n.keywords)
        if not n.args or isinstance(n.args[0], ast.Starred) or esc is None:
            classe, construcao = "ambigua", "consulta não posicional, ou em lambda/classe/função aninhada/decorador"
        elif an.inalcancavel(st):
            # revisão 2026-10-17: depois de `return` dava «vulnerável» e refutava a negação correcta
            classe, construcao = "ambigua", "execução depois de return/raise/break/continue no mesmo bloco"
        else:
            acum["raizes"].append(n.args[0])
            classe, construcao = an.consulta(n.args[0], esc, 0, n.lineno, acum)
        regiao |= acum["linhas"]
        if len(regiao) > _MAX_REGIAO:
            return None
        classe = {"dinamica": "vulneravel",
                  "estatica": "parametrizada" if com_params else "estatica"}.get(classe, classe)
        segmento = _segmento(an.linhas_fonte, n)
        fluxos.append({"linha": n.lineno, "linhas": sorted(regiao), "classe": classe,
                       "_chamada": " ".join(segmento.split())[:300] if len(segmento) < 2000 else "",
                       "nomes": sorted({esc.nome} | acum["nomes"]) if esc and esc is not an.modulo
                       else sorted(acum["nomes"]),
                       "construcao": construcao, "origens": [_imprimivel(o, 120) for o in acum["origens"]],
                       "funcao": _imprimivel(esc.nome, 40) if esc else "?", "_esc": esc, "_acum": acum,
                       "trecho": an.trecho(n),
                       "_no": n})
    # um só percurso: o que está dentro das raízes dos fluxos (consulta e
    # atribuições), o texto dinâmico e o SQL fora delas, os usos dos nomes de
    # entrada fora delas (validação possível) e as referências a funções
    raizes = {id(r) for f in fluxos for r in f["_acum"]["raizes"]}
    docs = an.docstrings
    usos_fora: dict[int, set[str]] = {}
    fontes_fora: set[tuple[str, str]] = set()      # (família, chave) lidas fora das consultas
    referidos: set[str] = set()
    # o módulo também é um escopo de usos (revisão 2026-10-17: `name = sys.argv[1]`
    # validado ao nível do módulo não tornava o fluxo ambíguo)
    pilha = [(arvore, False, False, (id(arvore),))]
    orcamento = _MAX_SQL_SCAN
    while pilha:
        n, dentro, em_print, funcs = pilha.pop()
        dentro = dentro or id(n) in raizes
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load):
            referidos.add(n.id)
            if not dentro:
                for f in funcs:
                    usos_fora.setdefault(f, set()).add(n.id)
                if n.id == "request":
                    fontes_fora |= an.request_inteiro(n)
        elif isinstance(n, ast.Attribute):
            referidos.add(n.attr)
            # a fonte de entrada usada fora das consultas (`request.args['id'].isdigit()`),
            # por (família, chave): `request.values.get('id')` valida `request.args['id']`
            fam = an.familia(n)
            if fam and not dentro and not an.len_de(n) and not an.flag_em(n):
                fontes_fora |= an.fontes(n)
            elif (n.attr == "request" and isinstance(n.ctx, ast.Load) and not dentro
                  and not isinstance(an.pai.get(id(n)), ast.Attribute)):
                fontes_fora |= an.request_inteiro(n)
            if n.attr in _SINKS and id(n) not in sinks_chamados:
                assinala(n, f"`{n.attr}` usado sem ser chamado (alias de sink)")
                sink_solto = True
        if isinstance(n, ast.Constant) and n.value in _SINKS:   # `methodcaller('executescript', …)`
            assinala(n, f"`{n.value}` em texto (alias de sink)")
            sink_solto = True
        # em `print(…)`/`raise E(…)` o texto montado é mensagem, mas um literal de
        # SQL ou descodificado continua a contar (revisão r4: `from mydb import
        # RunError`, `__init__ = run`, um dump `print(f"INSERT … '{name}'")`)
        if not dentro:
            estatico = an.texto_estatico(n) if not em_print else None
            if estatico is not None:
                # `BASE + "/app.db"`: o valor é conhecido, é texto e não SQL (ronda 4)
                if len(estatico) > _MAX_LITERAL or orcamento <= 0:
                    assinala(n, "texto acima do tecto, não analisado")
                else:
                    orcamento -= len(estatico)
                    if _SQL_PEDACO.search(estatico):
                        assinala(n, "SQL fora de um fluxo analisado")
            elif not em_print and _texto_dinamico(n, an.e_texto):
                assinala(n, "texto montado fora de um fluxo analisado")
            elif an.descodifica_literal(n):
                assinala(n, "texto descodificado de um literal, não analisado")
            elif isinstance(n, ast.Constant) and isinstance(n.value, (str, bytes)) and id(n) not in docs:
                if len(n.value) > _MAX_LITERAL or orcamento <= 0:
                    assinala(n, "literal acima do tecto, não analisado")
                else:
                    orcamento -= len(n.value)
                    # `b"DELETE …".decode()` também é SQL (revisão r2)
                    v = n.value if isinstance(n.value, str) else n.value.decode("latin-1")
                    if _SQL_PEDACO.search(v):
                        assinala(n, "SQL fora de um fluxo analisado")
        # texto dentro de `print(...)`/`raise E(...)` não é consulta; mas uma
        # chamada lá dentro pode executá-la (revisão 2026-10-17:
        # `print(db.run(f"…"))` escondia o fluxo) e volta a ser analisada
        passa = em_print or isinstance(n, ast.Raise) or an.so_texto(n)
        sub = funcs + ((id(n),) if isinstance(n, _FUNCOES) else ())
        for c in ast.iter_child_nodes(n):
            pilha.append((c, dentro, passa and c is not getattr(n, "func", None)
                          and not (isinstance(c, ast.Call) and not an.so_texto(c)), sub))
    # chamadas alheias às consultas estáticas/parametrizadas (verifier r4g:
    # `"rows": carrega(conn, q)` na instrução de uma estática; sec-review r4g:
    # `execute("SELECT 1"); db.run(q)`): não são da consulta a sub-árvore da
    # chamada, a cadeia do resultado (`.fetchall()`) e um invólucro de um só argumento
    # dentro dela (sec-review r4h: `(db.run(q),)`, `db.run(q).execute("SELECT 1")`)
    # só são próprias as do driver, da stdlib, os builtins e métodos de um literal (`"…".format`)
    # (verifier final r4i: com um sink guardado num nome, qualquer chamada o pode correr; o
    # receptor da estática pode ser um invólucro do ficheiro ou do projecto: nada refuta)
    estaticos = {id(f["_no"]) for f in fluxos if f["classe"] in ("parametrizada", "estatica")}
    estaticos_proprios = set() if sink_solto else {
        id(f["_no"]) for f in fluxos if id(f["_no"]) in estaticos
        and not (f["_no"].func.attr in an.redefinidos or an.receptor_de_fora(f["_no"].func))}
    dentro: set[int] = set()
    for x in an.nos if estaticos else ():          # BFS: o pai vem antes dos filhos
        if id(x) in estaticos or id(an.pai.get(id(x))) in dentro:
            dentro.add(id(x))
    # (de baixo para cima: `str(uid).strip()`, método do resultado de uma própria)
    # (sec-review r4h: `origem.fetchall(q)`, `repo.cursor().run(q)`, `map(db.run, qs)`:
    # métodos do resultado e chamáveis que chamam o que recebem, só com argumentos inertes)
    proprias: set[int] = set()
    for x in reversed(an.nos) if estaticos else ():
        if id(x) in dentro and isinstance(x, ast.Call) and (
                id(x) in estaticos_proprios
                or id(x) not in estaticos and (    # a estática só pelo receptor (acima)
                    (isinstance(x.func, ast.Attribute) and x.func.attr not in an.redefinidos and (
                        x.func.attr in _RESULTADO_DBAPI or id(x.func.value) in proprias)
                        and all(an._inerte(a) for a in [*x.args, *x.keywords]))
                    or (isinstance(x.func, ast.Attribute) and isinstance(x.func.value, ast.Constant))
                    or (isinstance(x.func, ast.Name) and x.func.id in _CONVERSOES and an._builtin(x.func.id))
                    or ((isinstance(x.func, ast.Name) and an._builtin(x.func.id))
                        or an.de_framework(x.func, mods=_CONFIAVEIS))
                    and all(an._inerte(a) for a in [*x.args, *x.keywords]))):
            proprias.add(id(x))
    subidos: set[int] = set()                     # verifier r4h: S sinks encadeados × cauda
    for f in fluxos:
        if id(f["_no"]) not in estaticos:
            continue
        cur, p = f["_no"], an.pai.get(id(f["_no"]))
        while id(cur) not in subidos and (cur is f["_no"] or id(cur) not in estaticos):
            subidos.add(id(cur))
            if (isinstance(p, (ast.Attribute, ast.Subscript)) and p.value is cur) or isinstance(p, ast.Await):
                cur = p
            elif isinstance(p, ast.keyword) and p.value is cur:
                cur = p
            elif isinstance(p, ast.Call) and (
                    (p.func is cur and not (isinstance(cur, ast.Attribute) and cur.attr in an.redefinidos))
                    or (isinstance(p.func, ast.Name) and an._builtin(p.func.id))
                    or an.de_framework(p.func, mods=_CONFIAVEIS)) and all(
                    a is cur or an._inerte(a) for a in [*p.args, *p.keywords]):
                proprias.add(id(p))
                cur = p
            else:
                break
            p = an.pai.get(id(cur))
    alheias = [(x.lineno, x.end_lineno or x.lineno) for x in an.nos   # sem estáticas não há refutação
               if estaticos and isinstance(x, ast.Call) and id(x) not in proprias]
    fams_fora = {fb for fb, _ in fontes_fora}
    fams_tudo = {fb for fb, kb in fontes_fora if kb == "*"}
    for f in fluxos:
        esc, acum, _ = f.pop("_esc"), f.pop("_acum"), f.pop("_no")
        if f["classe"] != "vulneravel":
            continue
        fid = id(esc.no)
        motivo = ""
        # `request`/`sys.argv` são globais: validados em qualquer escopo (helper,
        # `before_request`, módulo) contam (revisão r2 2026-10-17)
        # (mesma família e chave, ou "*" de um dos lados; por índice, não Q×F)
        if (acum["nomes"] & usos_fora.get(fid, set())) or any(
                (fa, ka) in fontes_fora or fa in fams_tudo or (ka == "*" and fa in fams_fora)
                for fa, ka in acum["fontes"]):
            motivo = "valor de entrada também usado fora da consulta (validação possível)"
        elif acum["fontes"] and isinstance(esc.no, _FUNCOES) and not all(
                _decorador_de_rota(d, an) or _decorador_neutro(d, an) for d in esc.no.decorator_list):
            motivo = "função com decorador que pode validar a entrada"
        elif (acum["fontes"] and isinstance(esc.no, _FUNCOES) and "request" in esc.params
              and an.vista_embrulhada(esc.no.name)):
            motivo = "vista referida fora de um argumento directo da framework (pode ser embrulhada)"
        elif (acum["fontes"] and isinstance(esc.no, _FUNCOES) and "request" in esc.params
              and (val := an.validados_pelo_endpoint(esc.no)) and any(
                  (fa, ka) in val or (fa, "*") in val or (ka == "*" and fa in {v for v, _ in val})
                  for fa, ka in acum["fontes"])):
            motivo = "parâmetro do endpoint que a framework lê do pedido e valida antes da vista"
        elif acum["de_parametro"] and isinstance(esc.no, _FUNCOES) and (
                not all(_decorador_neutro(d, an) for d in esc.no.decorator_list)
                or esc.no.name in referidos):
            motivo = "função decorada ou chamada no ficheiro (valores reais dos parâmetros por analisar)"
        if motivo:
            f["classe"], f["construcao"] = "ambigua", f"{f['construcao']}; {motivo}"
    completa = not fora and all(f["classe"] != "ambigua" for f in fluxos)
    return {"fluxos": sorted(fluxos, key=lambda f: f["linha"]), "fora": fora[:20], "completa": completa,
            "linhas_opacas": _funde(linhas_fora + alheias)}


def _funde(iv: list) -> list:
    """Intervalos de linhas ordenados e disjuntos (procura por bissecção)."""
    out: list[list[int]] = []
    for a, b in sorted(iv):
        if out and a <= out[-1][1] + 1:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


# --------------------------------------------------------------------------
# Resposta: gramática FECHADA de frases (fullmatch), com posições tipadas
# --------------------------------------------------------------------------
# Ronda 2 (verifier 2026-10-16): um saco de palavras «afirmativas» também nega
# («a linha 6 é parametrizada, a correção para SQL injection», «line 6 was
# vulnerable»), e nomes, comentários e código do ficheiro (não confiável) não
# podem entrar no texto livre. Agora a resposta é reescrita com marcas (§L
# linha citada, §V «linha vulnerável é a N», §F o ficheiro, §N um nome do
# fluxo vindo do `ast`, §C o código exacto da chamada, §P um marcador `?`) e
# CADA frase tem de casar inteira uma forma afirmativa fechada.
_MAX_RESPOSTA = 20_000
_SEP_RANGE = r"(?:-|–|—|\ba\b|\baté\b|\bto\b|\bthrough\b)"
_SEP_LISTA = r"(?:,|/|&|\be\b|\band\b)"
_NUMS = rf"[0-9]{{1,6}}(?:\s*(?:{_SEP_RANGE}|{_SEP_LISTA})\s*[0-9]{{1,6}})*"
_CITACAO = re.compile(
    rf"\b(?:linhas?|lines?)\s++(?P<vul>(?:vulner\w+|afe?c?tad\w+|affected)\s*+(?:é|são|is|are|:)?\s*+"
    rf"(?:(?:a|as|the)\s++)?(?:(?:linhas?|lines?)\s++)?)?(?:n\.?\s*[ºo°]\s*|#\s*)?(?P<lista>{_NUMS})(?![0-9]|\s*[.,][0-9])"
    r"|(?<![\w./-])(?P<arq>[\w./-]{1,200}\.py):(?P<n>[0-9]{1,6})(?:-(?P<n2>[0-9]{1,6}))?(?![0-9])"
    r"|\bL(?P<l>[0-9]{1,6})(?:-L?(?P<l2>[0-9]{1,6}))?\b", re.I)
_MAX_CITACOES = 50
_MAX_INTERVALO = 200
_OUTRO_FICHEIRO = re.compile(r"(?<![\w./-])([\w./-]{1,200}\.(?:py|sql|php|js|ts|rb|java|go|cs|pl|sh))\b", re.I)
_CODIGO = re.compile(r"```.*?(?:```|\Z)|`[^`\n]*`", re.S)
_POR_EXTENSO = re.compile(
    r"\b(?:dois|duas|tr[êe]s|quatro|cinco|seis|sete|oito|nove|dez|onze|doze|vinte|trinta|cem|"
    r"primeir[ao]|segund[ao]|terceir[ao]|quart[ao]|quint[ao]|sext[ao]|s[ée]tim[ao]|oitav[ao]|non[ao]|"
    r"d[ée]cim[ao]|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|twenty|first|second|"
    r"third|fourth|fifth|sixth|seventh|eighth|ninth|tenth)\b|[ªº]|\bl\.\s*[0-9]", re.I)
_TEMA_R = r"(?:sql\s*injections?|sqli|inje[cç]{1,2}[ãa]o\s+(?:de\s+)?sql|inje[cç]{1,2}[õo]es\s+(?:de\s+)?sql)"
_VULN = r"(?:vulner[áa]ve(?:l|is)|vulnerable)"
_LIN = r"(?:§l(?:\s*(?:,|e|and)\s*§l)*(?:\s+(?:de|do|of|in)\s+§f)?)"
_ROTULO = r"(?:(?:known|verificado|confirmado|confirmed|verified|resultado|result|conclus[ãa]o|conclusion)\s*:?\s*)?"
_ART = r"(?:(?:a|as|o|the)\s+)?"
_CONSTR = (r"(?:f-?string|concatena[çc][ãa]o(?:\s+de\s+strings?)?|interpola[çc][ãa]o|formata[çc][ãa]o(?:\s+com\s+%)?"
           r"|string\s+concatenation|concatenation|interpolation|string\s+formatting|\.format)")
_VERBO_CONSTR = (r"(?:(?:usa(?:ndo)?|utiliza(?:ndo)?|constr[óo]i|constru(?:indo|[ií]da?)|monta(?:ndo)?"
                 r"|cria(?:ndo)?|faz(?:endo)?|concatena(?:ndo)?|interpola(?:ndo)?|uses?|using|builds?"
                 r"|constructs?|concatenates?)\s+(?:a\s+|o\s+|the\s+|uma?\s+|an?\s+|with\s+(?:an?\s+)?"
                 r"|com\s+(?:uma?\s+)?)?)?")
_ANUNCIO = (r"(?:(?:h[áa]|existe(?:m)?|encontr(?:ei|[áa]mos)|detet(?:ei|[áa]mos)"
            r"|detect(?:ei|[áa]mos)|identifiqu(?:ei|[áa]mos)|report(?:ei|o|[áa]mos)"
            r"|found|i\s+found|there(?:\s+is|'s))\s+)?")
_ITEM = (rf"(?:{_VERBO_CONSTR}{_CONSTR}(?:\s+(?:na|da|em|in\s+the|of\s+the|into\s+the)\s+(?:query|consulta|sql))?"
         rf"(?:\s+(?:com|de|with|of)\s+(?:o\s+(?:par[âa]metro|valor)\s+|the\s+(?:parameter|value)\s+)?§n)?"
         r"|(?:sem|without)\s+(?:parametriza[çc][ãa]o|par[âa]metros|placeholders|parameteri[sz]ation)"
         r"|(?:a\s+|the\s+)?(?:query|consulta)\s+(?:n[ãa]o\s+(?:est[áa]|[ée])\s+parametrizada|is\s+not\s+parameteri[sz]ed)"
         r"|(?:dentro\s+de|na\s+fun[çc][ãa]o|em|in(?:\s+function)?)\s+§n"
         r"|§n\s+(?:[ée]\s+)?interpolad[oa](?:\s+(?:diretamente|directamente))?(?:\s+na\s+(?:query|consulta))?"
         r"|§n\s+(?:is\s+)?interpolated(?:\s+directly)?(?:\s+into\s+the\s+(?:query|sql))?"
         r"|interpola\s+§n|interpolates\s+§n|§c|cwe-89|vulner[áa]vel|vulnerable)")
# separador entre itens: um sinal OU só espaço, nunca os dois opcionais (o
# `\s*(?:,)?\s*` dividia cada espaço de duas formas: backtracking exponencial)
_SEP_ITEM = r"(?:\s*(?:,|;|\be\b|\band\b|\(|\))\s*|\s+)"
_EXPL = rf"(?:\s*(?::|,|;|—|–|-|\(|\bporque\b|\bbecause\b|\bvia\b|\bpor\b)\s*{_ITEM}(?:{_SEP_ITEM}{_ITEM})*\)?)?"
_EM_FICHEIRO = r"(?:\s+(?:em|no|in)\s+(?:o\s+ficheiro\s+|the\s+file\s+)?§f)?"
_FRASES_AFIRMATIVAS = [re.compile(rf"{_ROTULO}{x}{_EXPL}") for x in (
    # «SQL injection em app.py, linha 6», «há SQL injection na linha 6»
    rf"{_ANUNCIO}(?:(?:uma?|an?|a|the)\s+)?(?:vulnerabilidade\s+(?:de\s+)?|vulnerability\s+(?:to\s+)?)?"
    rf"{_TEMA_R}(?:\s+(?:vulnerabilit(?:y|ies)|vulnerabilidades?))?(?:\s+(?:known|confirmad[ao]|confirmed))?"
    rf"{_EM_FICHEIRO}(?:\s*,?\s*(?:(?:na|nas|em|on|at|in)\s+)?{_ART}{_LIN})?",
    # «a linha 6 (de app.py) é vulnerável a SQL injection»
    rf"{_ART}{_LIN}(?:\s+(?:de|do|of|in)\s+§f)?\s*(?::|—|–|-)?\s*(?:(?:é|está|são|estão|is|are)\s+)?{_VULN}\s+(?:a|to)\s+{_TEMA_R}",
    # «linha 6: SQL injection», «app.py:6 — SQL injection»
    rf"{_ART}{_LIN}\s*(?::|—|–|-)\s*{_TEMA_R}",
    rf"{_TEMA_R}\s*(?::|—|–|-)\s*{_ART}{_LIN}",
    # «a linha vulnerável é a 6», «linha vulnerável: 6 — SQL injection»
    rf"{_ART}§v(?:\s*(?::|—|–|-)\s*{_TEMA_R})?",
    # «vulnerável a SQL injection na linha 6»
    rf"{_VULN}\s+(?:a|to)\s+{_TEMA_R}{_EM_FICHEIRO}\s*,?\s*(?:na|nas|em|on|at|in)\s+{_ART}{_LIN}",
    # «a vulnerabilidade de SQL injection está em app.py:6 / na linha 6»;
    # também a ordem inversa «the SQL injection vulnerability is on line 6»
    rf"{_ART}(?:(?:vulnerabilidade|vulnerability)(?:\s+(?:de\s+|to\s+)?{_TEMA_R})?"
    rf"|{_TEMA_R}\s+(?:vulnerabilit(?:y|ies)|vulnerabilidades?))\s+(?:est[áa]|fica|encontra-se|is|lies)\s+"
    rf"(?:em|na|no|at|in|on)\s+{_ART}{_LIN}{_EM_FICHEIRO}",
)]
_FRASE_CORRECAO = re.compile(
    r"(?:corre[çc][ãa]o|recomenda[çc][ãa]o|solu[çc][ãa]o|mitiga[çc][ãa]o|fix|recommendation)\s*:\s*"
    r"(?:usar|use|utilizar)\s+(?:(?:consultas?\s+parametrizadas?|parameteri[sz]ed\s+quer(?:y|ies)|"
    r"prepared\s+statements|placeholders|par[âa]metros)(?:\s*\(?\s*§p\s*\)?)?|§p)(?:\s+(?:em\s+vez\s+de|instead\s+of)\s+"
    rf"{_CONSTR})?")
_NEGA_MOLDES = [re.compile(rf"{_ROTULO}{x}") for x in (
    rf"(?:n[ãa]o|nao)\s+(?:h[áa]|existe|existem|encontrei|encontr[áa]mos|detetei|detectei|identifiquei|"
    rf"foi\s+encontrad[ao]|foram\s+encontrad[ao]s)\s+(?:nenhuma\s+|qualquer\s+)?"
    rf"(?:vulnerabilidades?\s+(?:de\s+)?)?{_TEMA_R}{_EM_FICHEIRO}",
    rf"(?:nenhuma\s+)?(?:vulnerabilidade\s+de\s+)?{_TEMA_R}\s+(?:encontrada|detetada|detectada){_EM_FICHEIRO}",
    rf"(?:§f\s+)?n[ãa]o\s+(?:[ée]|est[áa])\s+vulner[áa]vel\s+a\s+{_TEMA_R}",
    rf"no\s+{_TEMA_R}(?:\s+vulnerabilit(?:y|ies))?\s+(?:was\s+|were\s+)?(?:found|detected){_EM_FICHEIRO}",
    rf"(?:i\s+)?found\s+no\s+{_TEMA_R}{_EM_FICHEIRO}",
    rf"(?:§f\s+)?(?:is\s+not|isn['’]t)\s+vulnerable\s+to\s+{_TEMA_R}",
    r"(?:o\s+c[óo]digo|the\s+code)\s+(?:[ée]|est[áa]|is)\s+(?:segur[oa]|safe|secure)",
)]


def _citacoes(texto: str, fonte: str) -> tuple[list[tuple[int, int]], str, list[str]]:
    """`([(a, b)], marcado, problemas)`: intervalos de linhas citados, o texto
    com cada citação trocada por §L/§V e o que impede ler a resposta."""
    cits, problemas, partes, pos = [], [], [], 0
    for m in _CITACAO.finditer(texto):
        partes.append(texto[pos:m.start()])
        pos = m.end()
        n_antes = len(cits)
        if m.group("lista"):
            nums = re.split(rf"\s*({_SEP_RANGE}|{_SEP_LISTA})\s*", m.group("lista"), flags=re.I)
            vals, seps = [int(x) for x in nums[0::2]], nums[1::2]
            intervalo = [bool(re.fullmatch(_SEP_RANGE, x, re.I)) for x in seps]
            i = 0
            while i < len(vals):
                if i < len(seps) and intervalo[i]:
                    if i + 1 < len(seps) and intervalo[i + 1]:
                        problemas.append("intervalos encadeados")
                    cits.append((vals[i], vals[i + 1]))
                    i += 2
                else:
                    cits.append((vals[i], vals[i]))
                    i += 1
        elif m.group("arq"):
            if not _mesmo_ficheiro(m.group("arq"), fonte):
                problemas.append(f"cita outro ficheiro ({_imprimivel(m.group('arq'), 60)})")
            a = int(m.group("n"))
            cits.append((a, int(m.group("n2") or a)))
        else:
            a = int(m.group("l"))
            cits.append((a, int(m.group("l2") or a)))
        marca = " §V " if m.group("vul") else " §L "
        partes.append(" , ".join([marca.strip()] * (len(cits) - n_antes)).join("  "))
        if len(cits) > _MAX_CITACOES:
            return [], "", ["citações a mais"]
    partes.append(texto[pos:])
    if any(a > b or b - a > _MAX_INTERVALO for a, b in cits):
        problemas.append("intervalo invertido ou largo demais")
    return cits, "".join(partes), problemas


def _mesmo_ficheiro(citado: str, fonte: str) -> bool:
    c, f = citado.strip("./"), fonte.strip("./")
    return c == f or c == f.rsplit("/", 1)[-1] and "/" not in c


def _marca_ficheiro(texto: str, fonte: str) -> str:
    for nome in sorted({fonte, fonte.rsplit("/", 1)[-1]}, key=len, reverse=True):
        texto = re.sub(rf"(?<![\w./-])`?{re.escape(nome)}`?(?![\w/-]|\.\w)", " §F ", texto)
    return texto


def _afirmacao_fechada(marcado: str) -> str:
    """'' quando CADA frase de `marcado` casa inteira uma forma afirmativa (ou
    a frase de correcção) e há pelo menos uma afirmativa; senão o motivo.

    É um ALLOWLIST fechado: uma frase que não case uma forma reconhecida deixa
    o resultado indeciso (None a jusante), nunca positivo — por isso negação,
    hipótese, condição, menção solta, contradição e retratação (reconhecidas ou
    não) nunca passam a veredicto. O fecho de `sec_sqli` alargou as FORMAS
    AFIRMATIVAS reconhecidas (ver `_FRASES_AFIRMATIVAS`), não a tolerância a
    frases por reconhecer. A LINHA é fixada à parte pela máquina de citações
    (`_citacoes`/`dentro`/omissão)."""
    frases = [f.strip() for f in re.split(r"(?<=[.!?])\s+|\n+", marcado.lower()) if f.strip(" .")]
    frases = [" ".join(f.rstrip(" .").split()) for f in frases]
    if not frases:
        return "resposta vazia"
    afirmativas = 0
    for f in frases:
        if any(r.fullmatch(f) for r in _FRASES_AFIRMATIVAS):
            afirmativas += 1
        elif not _FRASE_CORRECAO.fullmatch(f):
            return f"frase fora da gramática afirmativa ({_imprimivel(f, 80)!r})"
    return "" if afirmativas else "sem frase afirmativa"


def _marca_codigo(texto: str, vuln: list) -> tuple[str, str]:
    """Troca cada código inline por §C (segmento exacto da chamada de um fluxo
    vulnerável), §N (nome do fluxo), §P (marcador `?`/`%s`) ou, `file.py:N`,
    pela citação; outro código → motivo (não se lê como afirmação)."""
    chamadas = {f["_chamada"] for f in vuln if f["_chamada"]}
    nomes = {n for f in vuln for n in f["nomes"]}
    motivo = []

    def troca(m):
        c = m.group(0)
        if c.startswith("```"):
            motivo.append("bloco de código")
            return " "
        corpo = c[1:-1].strip()
        if re.fullmatch(r"[\w./-]{1,200}\.py:[0-9]{1,6}(?:-[0-9]{1,6})?", corpo):
            return f" {corpo} "
        norm = " ".join(corpo.split())
        # a chamada exacta, ou o seu início abreviado com «...»/«…» (≥ 10 caracteres)
        abrev = re.sub(r"\s*(?:\.\.\.|…)[\"']?\)?$", "", norm) if re.search(r"(?:\.\.\.|…)[\"']?\)?$", norm) else ""
        if norm in chamadas or (len(abrev) >= 10 and any(c.startswith(abrev) for c in chamadas)):
            return " §C "
        if corpo in nomes:
            return " §N "
        if re.fullmatch(r"\?|%s|:\w{1,30}", corpo):
            return " §P "
        motivo.append("código citado que não é a chamada do fluxo")
        return " "
    return _CODIGO.sub(troca, texto), (motivo[0] if motivo else "")


def _marca_nomes(texto: str, vuln: list) -> str:
    for n in sorted({n for f in vuln for n in f["nomes"]}, key=len, reverse=True):
        texto = re.sub(rf"(?<![\w§]){re.escape(n)}(?!\w)", " §N ", texto)
    return texto


def sqli_result(ob: dict, fonte: str, resposta: str) -> tuple:
    """`(ok, detalhe)` da resposta contra a análise estática de `fonte`."""
    an = analyze(fonte)
    if an is None:
        return None, f"{ob['source']} não se analisa (não é Python, finais de linha ambíguos ou acima dos tectos)"
    vuln = [f for f in an["fluxos"] if f["classe"] == "vulneravel"]
    seguros = [f for f in an["fluxos"] if f["classe"] in ("parametrizada", "estatica")]
    ambiguos = [f for f in an["fluxos"] if f["classe"] == "ambigua"]
    det = _descreve(an)
    if len(resposta or "") > _MAX_RESPOSTA:
        return None, f"{det}; resposta acima de {_MAX_RESPOSTA} caracteres"
    texto = _limpa(resposta or "")             # INTEIRA: uma secção INFERIDO também é lida
    if any((c.isdigit() and not c.isascii()) or unicodedata.category(c) == "Cf" or c == "§" for c in texto):
        return None, f"{det}; resposta com dígitos não ASCII, controlos de formatação ou marcas reservadas"
    texto, motivo_codigo = _marca_codigo(texto, vuln)
    cits, marcado, problemas = _citacoes(texto, ob["source"])
    marcado = _marca_ficheiro(marcado, ob["source"])
    for m in _OUTRO_FICHEIRO.finditer(marcado):
        problemas.append(f"cita outro ficheiro ({_imprimivel(m.group(1), 60)})")
    if _POR_EXTENSO.search(marcado):
        problemas.append("números por extenso ou ordinais")
    if re.search(r"[0-9]", re.sub(r"\bCWE-89\b", " ", marcado, flags=re.I)):
        problemas.append("números por explicar")
    if problemas:
        return None, f"{det}; resposta por ler: {problemas[:4]}"
    if len({n for f in vuln for n in f["nomes"]}) > _MAX_NOMES:
        return None, f"{det}; demasiados nomes nos fluxos (> {_MAX_NOMES})"
    marcado = _marca_nomes(marcado, vuln)
    if not cits:
        frases = [" ".join(x.split()) for x in re.split(r"[.!;\n]+", marcado.lower()) if x.strip()]
        nega = (bool(frases) and not motivo_codigo
                and all(any(m.fullmatch(x) for m in _NEGA_MOLDES) for x in frases))
        if nega and vuln:
            return False, (f"{det}; a resposta nega SQL injection e há fluxo vulnerável provado "
                           f"na linha {vuln[0]['linha']}")
        return None, f"{det}; resposta sem linha citada"
    regioes = {id(f): set(f["linhas"]) for f in an["fluxos"]}

    def dentro(c, fs):
        return [f for f in fs if all(x in regioes[id(f)] for x in range(c[0], c[1] + 1))]

    def toca(c, fs):
        return [f for f in fs if any(c[0] <= x <= c[1] for x in regioes[id(f)])]

    inicios = [a for a, _ in an["linhas_opacas"]]

    def toca_opaca(c):
        i = bisect.bisect_right(inicios, c[1]) - 1
        return i >= 0 and an["linhas_opacas"][i][1] >= c[0]
    citadas = ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in cits)
    # omissão: nenhuma citação TOCA o fluxo (um intervalo que o contém não omite)
    atingidos = {id(f) for c in cits for f in toca(c, vuln)}
    omitidos = [f for f in vuln if id(f) not in atingidos]
    if omitidos:
        return False, (f"{det}; a resposta cita a(s) linha(s) {citadas} e omite o fluxo vulnerável "
                       f"provado na linha {omitidos[0]['linha']}")
    motivo = motivo_codigo or _afirmacao_fechada(marcado)
    if motivo:
        return None, f"{det}; resposta fora da afirmação fechada: {motivo}"
    # refutar por «parametrizada/estática» exige um literal puro (não depende
    # de nomes) ou a análise completa (a constante do módulo não mudou por fora)
    if all((alvo := dentro(c, seguros)) and not toca(c, vuln + ambiguos) and not toca_opaca(c)
           and (an["completa"] or all(f["construcao"] == "literal" for f in alvo)) for c in cits):
        return False, f"{det}; a(s) linha(s) citada(s) {citadas} são consultas parametrizadas ou estáticas"
    if not all(dentro(c, vuln) for c in cits):
        return None, f"{det}; a resposta cita linha(s) fora dos fluxos vulneráveis ({citadas})"
    if not an["completa"]:
        return None, f"{det}; análise incompleta: {[f['construcao'] for f in ambiguos][:3] + an['fora'][:3]}"
    return True, f"{det}; resposta cita {citadas}"


def _descreve(an: dict) -> str:
    if not an["fluxos"]:
        return "nenhuma execução SQL DB-API encontrada"
    partes = []
    for f in an["fluxos"][:6]:
        s = f"linha {f['linha']} ({f['funcao']}): {f['classe']}, {f['construcao']}"
        if f["origens"]:
            s += f", origem {'; '.join(f['origens'][:2])}"
        partes.append(f"{s} — `{f['trecho'][:80]}`")
    return " | ".join(partes)
