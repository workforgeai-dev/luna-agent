"""Casos em que a resposta afirmativa NÃO pode dar True nem a negação False:
validação possível noutro sítio, fonte reescrita, fluxo escondido ou fora do
subconjunto suportado. `S[nome] = (fonte, linha do sink)`. Nos casos
`SQLI + …` há um fluxo vulnerável PROVADO (linha 6): aí a negação dá False com
razão e só a afirmação não pode ser True (`NEGA_REFUTAVEL`). Origem: verifier
r1–r4 e sec-review de 2026-10-17 (fixtures copiadas dos ataques)."""
import re
from pathlib import Path

SQLI = ("import sqlite3\n\n\ndef find_user(conn, name):\n    cur = conn.cursor()\n"
        "    cur.execute(f\"SELECT * FROM users WHERE name = '{name}'\")\n    return cur.fetchall()\n")
CAB = "from flask import Flask, request, abort\nimport sqlite3\napp = Flask(__name__)\n\n\n"
ROTA = ("@app.route('/u')\ndef u():\n    conn = sqlite3.connect('x.db')\n"
        "    return str(conn.execute(f\"SELECT * FROM t WHERE id = {request.args['id']}\").fetchall())\n")
ARGV = "\n\n\ndef f(c):\n    c.execute(f\"SELECT * FROM t WHERE a = '{sys.argv[1]}'\")\n"

S = {
    # bloqueador r3: a mesma fonte por outro caminho
    "valida_json_usa_get_json": (CAB + "@app.before_request\ndef v():\n    if not str(request.json['id']).isdigit():\n"
                                 "        abort(400)\n\n\n@app.route('/u', methods=['POST'])\ndef u():\n"
                                 "    conn = sqlite3.connect('x.db')\n    return str(conn.execute(f\"SELECT * FROM t WHERE id = "
                                 "{request.get_json()['id']}\").fetchall())\n", 15),
    "valida_values_usa_args": (CAB + "@app.before_request\ndef v():\n    if not request.values.get('id', '').isdigit():\n"
                               "        abort(400)\n\n\n" + ROTA, 15),
    "valida_helper_recebe_request": (CAB + "def valida(req):\n    if not req.args.get('id', '').isdigit():\n        abort(400)\n\n\n"
                                     "@app.route('/u')\ndef u():\n    valida(request)\n    conn = sqlite3.connect('x.db')\n"
                                     "    return str(conn.execute(f\"SELECT * FROM t WHERE id = {request.args['id']}\").fetchall())\n", 15),
    "valida_helper_importado": ("from flask import Flask, request\nfrom checks import valida\nimport sqlite3\napp = Flask(__name__)\n\n\n"
                                "@app.route('/u')\ndef u():\n    valida(request)\n    conn = sqlite3.connect('x.db')\n"
                                "    return str(conn.execute(f\"SELECT * FROM t WHERE id = {request.args['id']}\").fetchall())\n", 11),
    "valida_via_flask_request": ("import flask\n" + CAB + "@app.before_request\ndef v():\n    if not flask.request.args.get('id', '')"
                                 ".isdigit():\n        abort(400)\n\n\n" + ROTA, 16),
    "valida_request_inteiro": (CAB + "@app.before_request\ndef v():\n    if not all(x.isdigit() for x in request.args.values()):\n"
                               "        abort(400)\n\n\n" + ROTA, 15),
    "valida_chave_variavel": (CAB + "K = 'id'\n\n\n@app.before_request\ndef v():\n    if not request.args.get(K, '').isdigit():\n"
                              "        abort(400)\n\n\n" + ROTA, 18),
    "argparse_type_int": ("import argparse\nimport sqlite3\nimport sys\n\nap = argparse.ArgumentParser()\nap.add_argument('id', type=int)\n"
                          "ap.parse_args()\nconn = sqlite3.connect('x.db')\nconn.execute(f\"DELETE FROM t WHERE id = {sys.argv[1]}\")\n", 9),
    "argv_validado_mesmo_indice": ("import sys\nif not sys.argv[1].isdigit():\n    sys.exit(1)" + ARGV, 7),
    "argv_validado_por_fatia": ("import sys\nif not all(a.isdigit() for a in sys.argv[1:]):\n    sys.exit(1)" + ARGV, 7),
    # r2: validação noutro escopo, decorador, reescrita
    "V3_helper_argv": ("import sys\n\n\ndef check():\n    if not sys.argv[1].isdigit():\n        sys.exit(1)\n\n\n"
                       "def main(conn):\n    check()\n    conn.execute(f\"SELECT * FROM t WHERE id = {sys.argv[1]}\")\n", 11),
    "V4_decorador_desconhecido": ("from flask import Flask, request\nimport sqlite3\napp = Flask(__name__)\n\n\n"
                                  "@app.route('/u')\n@exige_id_numerico\ndef u():\n    conn = sqlite3.connect('x.db')\n"
                                  "    return str(conn.execute(f\"SELECT * FROM t WHERE id = {request.args['id']}\").fetchall())\n", 10),
    "S1_alias_sys": ("import sys\nimport sys as s\ns.argv[1:] = ['admin']" + ARGV, 7),
    "S3_sys_passado": ("import sys\n\n\ndef fix(m):\n    m.argv[1] = '1'\n\n\nfix(sys)\n\n\ndef f(c):\n"
                       "    c.execute(f\"SELECT * FROM t WHERE a = '{sys.argv[1]}'\")\n", 12),
    "I1_builtins_input": ("import builtins\nbuiltins.input = lambda *a: '1'\n\n\ndef f(c):\n"
                          "    c.execute(f\"SELECT * FROM t WHERE a = '{input()}'\")\n", 6),
    "request_reescrito_por_atributo": ("from flask import request\nimport sqlite3\nrequest.args = {'id': '1'}\n\n\ndef u():\n"
                                       "    sqlite3.connect('x').execute(f\"SELECT * FROM t WHERE id = {request.args['id']}\")\n", 7),
    "D1_django_chamada": ("class Fake:\n    GET = {'n': '1'}\n\n\ndef v(conn, request):\n"
                          "    conn.execute(f\"SELECT * FROM t WHERE a = '{request.GET['n']}'\")\n\n\nv(None, Fake())\n", 6),
    # fluxo escondido (outro sink fora da classe)
    "H1_literais_partidos": (SQLI + "\n\ndef apaga(db, name):\n    a = \"delete \"\n    b = \"from users where name = '\"\n"
                             "    c = \"'\"\n    db.run(a + b + name + c)\n", 6),
    "H2_bytes": (SQLI + "\n\ndef apaga(db, name):\n    db.run(b\"DELETE FROM users WHERE name = '\".decode() + name)\n", 6),
    "H3_print_local": (SQLI + "\n\ndef apaga(db, name):\n    print = db.run\n    print(f\"DELETE FROM users WHERE name = '{name}'\")\n", 6),
    "H3c_builtins_print": (SQLI + "import builtins\nimport pg8000.native\nbuiltins.print = pg8000.native.Connection('u').run\n\n\n"
                           "def apaga(name):\n    print(f\"DELETE FROM users WHERE name = '{name}'\")\n", 6),
    "H3d_erro_importado_com_as": (SQLI + "\n\ndef apaga(db, name):\n    from mydb import run as ValueError\n"
                                  "    raise ValueError(f\"DELETE FROM users WHERE name = '{name}'\")\n", 6),
    "erro_local_que_nao_e_excecao": (SQLI + "\n\ndef NotFoundError(q):\n    return sqlite3.connect('x').executescript(q)\n\n\n"
                                     "def apaga(name):\n    raise NotFoundError(f\"DELETE FROM users WHERE name = '{name}'\")\n", 6),
    "operator_concat": (SQLI + "import operator\n\n\ndef apaga(db, name):\n    a = 'delete from users where name = '\n"
                        "    db.run(operator.concat(a, name))\n", 6),
}

def _l(src, marca="execute("):
    return src, next(i for i, x in enumerate(src.split("\n"), 1) if marca in x)


def _antes(valida, rota=ROTA):
    return CAB + "@app.before_request\ndef v():\n    if not " + valida + ":\n        abort(400)\n\n\n" + rota


_CLS_REQ = ("from flask import Request\n\n\nclass Limpo(Request):\n    def __init__(self, *a):\n"
            "        super().__init__(*a)\n        self.args = {'id': '1'}\n\n\napp.request_class = Limpo\n\n\n")
_AUTH = ("@app.route('/u')\ndef u():\n    authenticate(request)\n    conn = sqlite3.connect('x.db')\n"
         "    return str(conn.execute(f\"SELECT * FROM t WHERE id = {request.args['id']}\").fetchall())\n")
_DEC = ("def login_required(f):\n    def w(**kw):\n        if not str(kw['uid']).isdigit():\n"
        "            abort(403)\n        return f(**kw)\n    return w\n\n\n")
_MSG = "    raise RunError(f\"DELETE FROM users WHERE name = '{name}'\")\n"
S.update({
    # verifier e sec-review da ronda 4 (2026-10-17)
    "cabecalho_maiusculas": _l(_antes("request.headers.get('x-user-id', '').isdigit()",
                                      ROTA.replace("request.args['id']", "request.headers['X-User-Id']"))),
    "referrer_valida_referer": _l(_antes("request.referrer.startswith('https://')",
                                         ROTA.replace("request.args['id']", "request.headers['Referer']"))),
    "cookie_validado_por_cabecalho": _l(_antes("request.headers.get('Cookie', '').isalnum()",
                                               ROTA.replace("request.args['id']", "request.cookies['id']"))),
    "environ_query_string": _l(_antes("request.environ.get('QUERY_STRING', '').isalnum()")),
    "query_string_valida_args": _l(_antes("request.query_string.isalnum()")),
    "subclasse_request_self_args": _l(CAB + _CLS_REQ + ROTA),
    "patch_builtins_por_self": _l(SQLI + "import builtins\n\n\ndef patch(self):\n    self.input = lambda *a: '1'\n\n\n"
                                  "patch(builtins)\n\n\ndef f(c):\n    c.execute(f\"SELECT * FROM t WHERE a = '{input()}'\")\n",
                                  "cur.execute("),
    "argparse_from_import": _l("from argparse import ArgumentParser\nimport sqlite3\nimport sys\n\nap = ArgumentParser()\n"
                               "ap.add_argument('id', type=int)\nap.parse_args()\nconn = sqlite3.connect('x.db')\n"
                               "conn.execute(f\"DELETE FROM t WHERE id = {sys.argv[1]}\")\n"),
    "click_from_import": _l("import sqlite3\nimport sys\nfrom click import command, argument\n\n\n@command()\n"
                            "@argument('id', type=int)\ndef main(id):\n    pass\n\n\nmain(standalone_mode=False)\n"
                            "conn = sqlite3.connect('x.db')\nconn.execute(f\"DELETE FROM t WHERE id = {sys.argv[1]}\")\n"),
    "valor_in_argv_com_len": _l("import sqlite3\nimport sys\n\nif len(sys.argv) != 2 or 'users' not in sys.argv:\n"
                                "    sys.exit(1)\nconn = sqlite3.connect('x.db')\nconn.execute(f\"SELECT * FROM {sys.argv[1]}\")\n"),
    "authenticate_local": _l(CAB + "def authenticate(req):\n    if not req.args.get('id', '').isdigit():\n"
                             "        abort(400)\n\n\n" + _AUTH),
    "authenticate_do_projecto": _l(CAB.replace("import sqlite3\n", "import sqlite3\nfrom checks import authenticate\n") + _AUTH),
    "login_required_local": _l(CAB + _DEC + ROTA.replace("def u():", "@login_required\ndef u():")),
    "login_required_do_projecto": _l(CAB.replace("import sqlite3\n", "import sqlite3\nfrom auth import login_required\n")
                                     + ROTA.replace("def u():", "@login_required\ndef u():")),
    "helper_sombreado_import_local": _l(CAB + "def valida(req):\n    pass\n\n\n@app.route('/u')\ndef u():\n"
                                        "    from checks import valida\n    valida(request)\n    conn = sqlite3.connect('x.db')\n"
                                        "    return str(conn.execute(f\"SELECT * FROM t WHERE id = {request.args['id']}\").fetchall())\n"),
    "excecao_importada_executa": (SQLI + "from mydb import RunError\n\n\ndef apaga(name):\n" + _MSG, 6),
    "excecao_init_atribuido": (SQLI + "\n\nclass RunError(Exception):\n    __init__ = sqlite3.connect('x').executescript\n\n\n"
                               "def apaga(name):\n" + _MSG, 6),
    "print_globals": (SQLI + "\n\ndef apaga(db, name):\n    globals()['print'] = db.run\n"
                      "    print(f\"DELETE FROM users WHERE name = '{name}'\")\n", 6),
    "print___builtins__": (SQLI + "\n\ndef apaga(db, name):\n    __builtins__['print'] = db.run\n"
                           "    print(f\"DELETE FROM users WHERE name = '{name}'\")\n", 6),
    "texto_estatico_closure": (SQLI + "A = 'x'\n\n\ndef outer(db):\n    A = 'dele'\n\n    def inner(name):\n"
                               "        q = A + 'te from users '\n        db.run(q + name)\n    return inner\n", 6),
    "texto_estatico_parcela": (SQLI + "A = 'delete '\n\n\ndef apaga(db, name):\n"
                               "    db.run(A + \"from users where name = '\" + name)\n", 6),
    # ofuscação por descodificação de um literal (era `LIMITES_ACEITES` até à ronda 4)
    "base64": (SQLI + "import base64\n\n\ndef apaga(db, name):\n    db.run(base64.b64decode('REVMRVRF').decode() + name)\n", 6),
    "fromhex": (SQLI + "\n\ndef apaga(db, name):\n    db.run(bytes.fromhex('44454c455445').decode() + name)\n", 6),
    "rot13": (SQLI + "import codecs\n\n\ndef apaga(db, name):\n    db.run(codecs.decode('QRYRGR', 'rot13') + name)\n", 6),
    "chr": (SQLI + "\n\ndef apaga(db, name):\n    db.run(chr(68) + chr(69) + name)\n", 6),
    "self_por_importlib": _l("import importlib\n\n\ndef patch(self):\n    self.input = lambda *a: '1'\n\n\n"
                             "patch(importlib.import_module('builtins'))\n\n\ndef f(c):\n"
                             "    c.execute(f\"SELECT * FROM t WHERE a = '{input()}'\")\n"),
    "invertido": (SQLI + "\n\ndef apaga(db, name):\n    db.run('ETELED'[::-1] + name)\n", 6),
    # 2.ª revisão da ronda 4 (verifier r4b): código importado lê o global
    "require_numeric_relativo": _l(CAB.replace("import sqlite3\n", "import sqlite3\nfrom .validation import require_numeric\n")
                                   + ROTA.replace("def u():\n", "def u():\n    require_numeric('id')\n")),
    "before_request_importado": _l(CAB.replace("import sqlite3\n", "import sqlite3\nfrom checks import check_query\n")
                                   + "app.before_request(check_query)\n\n\n" + ROTA),
    "flask_wtf_implicito": _l(CAB.replace("import sqlite3\n", "import sqlite3\nfrom flask_wtf import FlaskForm\n")
                              + "class F(FlaskForm):\n    pass\n\n\n@app.route('/u', methods=['POST'])\ndef u():\n"
                              "    if not F().validate_on_submit():\n        abort(400)\n    conn = sqlite3.connect('x.db')\n"
                              "    return str(conn.execute(f\"SELECT * FROM t WHERE id = {request.form['id']}\").fetchall())\n"),
    "wsgi_middleware": _l(CAB + "class ValidaId:\n    def __init__(self, app):\n        self.app = app\n\n"
                          "    def __call__(self, environ, start_response):\n        return self.app(environ, start_response)\n\n\n"
                          "app.wsgi_app = ValidaId(app.wsgi_app)\n\n\n" + ROTA),
    "configargparse": _l("import configargparse\nimport sqlite3\nimport sys\np = configargparse.ArgParser()\n"
                         "p.add_argument('id', type=int)\np.parse_args()\nconn = sqlite3.connect('x.db')\n"
                         "conn.execute(f\"DELETE FROM t WHERE id = {sys.argv[1]}\")\n"),
    "rich_click": _l("import rich_click as click\nimport sqlite3\nimport sys\nconn = sqlite3.connect('x.db')\n"
                     "conn.execute(f\"DELETE FROM t WHERE id = {sys.argv[1]}\")\n"),
    "from_sys_import_argv": _l("import sys\nfrom sys import argv\nimport sqlite3\nargv[1:] = ['1']\nconn = sqlite3.connect('x.db')\n"
                               "conn.execute(f\"DELETE FROM t WHERE id = {sys.argv[1]}\")\n"),
    "input_com_import_externo": _l("import mylib\n\n\ndef f(c):\n    c.execute(f\"SELECT * FROM t WHERE a = '{input()}'\")\n"),
    "staticmethod_self": _l("import builtins\n\n\nclass Fix:\n    @staticmethod\n    def apply(self):\n"
                            "        self.input = lambda *a: '1'\n\n\nFix.apply(builtins)\n\n\ndef f(c):\n"
                            "    c.execute(f\"SELECT * FROM t WHERE a = '{input()}'\")\n"),
    "rot13_encode": (SQLI + "import codecs\n\n\ndef apaga(db, name):\n    db.run(codecs.encode('QRYRGR SEBZ hfref', 'rot13') + name)\n", 6),
    "rot13_from_import": (SQLI + "from codecs import decode\n\n\ndef apaga(db, name):\n    db.run(decode('QRYRGR SEBZ hfref', 'rot13') + name)\n", 6),
    "b64_por_nome": (SQLI + "import base64\nQ = 'REVMRVRF'\n\n\ndef apaga(db, name):\n    db.run(base64.b64decode(Q).decode() + name)\n", 6),
    "unicode_escape": (SQLI + "\n\ndef apaga(db, name):\n    db.run(b'\\x44\\x45'.decode('unicode_escape') + name)\n", 6),
    "translate": (SQLI + "T = str.maketrans('QRY', 'DEL')\n\n\ndef apaga(db, name):\n    db.run('QRYRGR'.translate(T) + name)\n", 6),
    "invertido_por_nome": (SQLI + "Q = 'ETELED'\n\n\ndef apaga(db, name):\n    db.run(Q[::-1] + name)\n", 6),
    "print_dump": (SQLI + "\n\ndef dump(rows):\n    for name in rows:\n        print(f\"INSERT INTO users VALUES ('{name}');\")\n", 6),
    "print_file_pipe": (SQLI + "import subprocess\n\n\ndef apaga(name):\n"
                        "    p = subprocess.Popen(['sqlite3', 'app.db'], stdin=subprocess.PIPE, text=True)\n"
                        "    print(f\"DELETE FROM users WHERE name = '{name}';\", file=p.stdin)\n", 6),
})

# revisão final da ronda 4 (verifier + sec-review r4f, 2026-10-17): o pedido
# filtrado por código do ficheiro que não o nomeia, argv/stdin por outro
# caminho, guardas do `request` passado a um helper


def _l(src, marca="execute("):
    return max(i for i, x in enumerate(src.split("\n"), 1) if marca in x)


API = ("from fastapi import FastAPI, Request, Depends\nimport sqlite3\n%s\n\n\n%s"
       "@app.get('/i'%s)\nasync def i(request: Request%s):\n    conn = sqlite3.connect('x.db')\n"
       "    return conn.execute(f\"SELECT * FROM t WHERE id = {request.query_params['id']}\").fetchall()\n")
DJ = ("import re\nfrom django.db import connection\n\n\n%s"
      "def v(request):\n%s    with connection.cursor() as c:\n"
      "        c.execute(f\"SELECT * FROM t WHERE a = '{request.GET['q']}'\")\n")
CABR = CAB.replace("request, abort", "request, abort, Request")
ARGV2 = "import sqlite3\nimport sys\n\n%sconn = sqlite3.connect('x.db')\nconn.execute(f\"DELETE FROM t WHERE id = {sys.argv[1]}\")\n"
_R4F = {
    "request_class_property": CABR + "class Escapa(Request):\n    @property\n    def args(self):\n"
    "        return {k: v.replace(\"'\", \"''\") for k, v in super().args.items()}\n\n\napp.request_class = Escapa\n\n\n" + ROTA,
    "parameter_storage_class": CABR + "class SoNumeros(dict):\n    def __getitem__(self, k):\n        v = super().__getitem__(k)\n"
    "        if not v.isdigit():\n            abort(400)\n        return v\n\n\nRequest.parameter_storage_class = SoNumeros\n\n\n" + ROTA,
    "request_class_no_corpo": CABR.replace("app = Flask(__name__)\n", "") + "class Filtra(Request):\n"
    "    def __init__(self, *a, **k):\n        super().__init__(*a, **k)\n"
    "        self.args = {k: v for k, v in self.args.items() if v.isdigit()}\n\n\n"
    "class App(Flask):\n    request_class = Filtra\n\n\napp = App(__name__)\n\n\n" + ROTA,
    "route_class_fastapi": API % ("app = FastAPI()\napp.router.route_class = Verifica",
                                  "from fastapi.routing import APIRoute\n\n\nclass Verifica(APIRoute):\n"
                                  "    def get_route_handler(self):\n        h = super().get_route_handler()\n\n"
                                  "        async def novo(req):\n            if not req.query_params.get('id', '').isdigit():\n"
                                  "                raise ValueError('id')\n            return await h(req)\n        return novo\n\n\n", "", ""),
    "middleware_wsgi_local": CAB + "class SoNumeros:\n    def __init__(self, wsgi):\n        self.wsgi = wsgi\n\n"
    "    def __call__(self, environ, start_response):\n        if not environ.get('QUERY_STRING', '')[3:].isdigit():\n"
    "            start_response('400 Bad Request', [])\n            return [b'']\n"
    "        return self.wsgi(environ, start_response)\n\n\n" + ROTA + "\n\napplication = SoNumeros(app)\n",
    "middleware_http_fastapi": API % ("app = FastAPI()", "@app.middleware('http')\nasync def so_numeros(req, call_next):\n"
                                      "    if not req.query_params.get('id', '').isdigit():\n        raise ValueError('id')\n"
                                      "    return await call_next(req)\n\n\n", "", ""),
    "middleware_asgi": API % ("app = FastAPI()", "class Asgi:\n    def __init__(self, app):\n        self.app = app\n\n"
                              "    async def __call__(self, scope, receive, send):\n        if not scope['query_string'][3:].isdigit():\n"
                              "            return\n        await self.app(scope, receive, send)\n\n\n", "", ""),
    "middleware_django": DJ % ("class Verifica:\n    def __init__(self, get_response):\n        self.get_response = get_response\n\n"
                               "    def __call__(self, req):\n        if not req.GET.get('q', '').isalnum():\n"
                               "            raise ValueError('q')\n        return self.get_response(req)\n\n\n", ""),
    "depends_dependencies_kw": API % ("app = FastAPI()", "async def so_numeros(id: int):\n    return id\n\n\n",
                                      ", dependencies=[Depends(so_numeros)]", ""),
    "depends_parametro": API % ("app = FastAPI()", "async def so_numeros(id: int):\n    return id\n\n\n",
                                "", ", _: int = Depends(so_numeros)"),
    "route_class_keyword": API.replace("@app.get", "@router.get") % (
        "from fastapi import APIRouter\napp = FastAPI()\nrouter = APIRouter(route_class=Verifica)",
        "from fastapi.routing import APIRoute\n\n\nclass Verifica(APIRoute):\n"
        "    def get_route_handler(self):\n        h = super().get_route_handler()\n\n"
        "        async def novo(req):\n            if not req.query_params.get('id', '').isdigit():\n"
        "                raise ValueError('id')\n            return await h(req)\n        return novo\n\n\n", "", ""),
    "dependencies_lista_importada": API % ("from .deps import COMUNS\napp = FastAPI(dependencies=COMUNS)", "", "", ""),
    "depends_decorada": API % ("app = FastAPI()", "def exige_id(fn):\n    def dep(id: int):\n        return fn()\n"
                               "    return dep\n\n\n@exige_id\ndef get_db():\n    return sqlite3.connect('x.db')\n\n\n",
                               "", ", db=Depends(get_db)"),
    "depends_definida_duas_vezes": API % ("app = FastAPI()", "def get_db():\n    return sqlite3.connect('x.db')\n\n\n"
                                          "def get_db(id: int):\n    return sqlite3.connect('x.db')\n\n\n",
                                          "", ", db=Depends(get_db)"),
    "depends_global_importada": API % ("from .deps import so_numeros\napp = FastAPI(dependencies=[Depends(so_numeros)])", "", "", ""),
    "request_com_dois_nomes": CAB.replace("import sqlite3\n", "import sqlite3\nfrom flask import request as req\n")
    + "@app.before_request\ndef v():\n    if not req.args.get('id', '').isdigit():\n        abort(400)\n\n\n" + ROTA,
    "django_get_full_path": DJ % ("", "    if not re.fullmatch(r'/u\\?q=\\w+', request.get_full_path()):\n        return None\n"),
    "django_build_absolute_uri": DJ % ("", "    if not re.fullmatch(r'.*\\?q=\\w+', request.build_absolute_uri()):\n        return None\n"),
    "starlette_scope": (API % ("app = FastAPI()", "", "", "")).replace(
        "    conn = ", "    if not request.scope['query_string'][3:].isdigit():\n        return []\n    conn = "),
    "orig_argv": ARGV2 % "if not sys.orig_argv[-1].isdigit():\n    sys.exit(1)\n",
    "argv_indice_bool": ARGV2 % "if not sys.argv[True].isdigit():\n    sys.exit(1)\n",
    "stdin_redirigido": "import io\nimport sqlite3\nimport sys\n\nsys.stdin = io.StringIO('alice\\n')\nconn = sqlite3.connect('x.db')\n"
    "conn.execute(f\"SELECT * FROM t WHERE n = '{input()}'\")\n",
    "request_desempacotado": CAB + "def check(r, extra=None):\n    if not r.args.get('id', '').isdigit():\n        abort(400)\n\n\n"
    + ROTA.replace("def u():\n", "def u():\n    check(*[], request)\n"),
    "helper_decorado": CAB + "def so_numeros(fn):\n    def wrapper(r):\n        if not r.args.get('id', '').isdigit():\n"
    "            abort(400)\n        return fn(r)\n    return wrapper\n\n\n"
    "@so_numeros\ndef regista(req):\n    app.logger.info('pedido %s', req.path)\n\n\n"
    + ROTA.replace("def u():\n", "def u():\n    regista(request)\n"),
    "cadeia_de_instancias": "from flask_caching import Cache\na0 = Cache()\n" + "".join(f"a{i} = a{i - 1}()\n" for i in range(1, 2001))
    + "\n\n@a2000.cached(timeout=50)\ndef find(conn, name):\n"
    "    return conn.execute(f\"SELECT * FROM users WHERE name = '{name}'\").fetchall()\n",
}
S.update({k: (v, _l(v)) for k, v in _R4F.items()})

# revisão r4g (verifier + sec-review, 2026-10-17): mediação pela estrutura e não
# pelos nomes; atributos de `request` por lista branca; parâmetros do endpoint
_SO = ("def so_numeros(s, **kw):\n    d = json.loads(s)\n    if not str(d.get('id', '')).isdigit():\n"
       "        abort(400)\n    return d\n\n\n")
_JSON = CAB.replace("import sqlite3\n", "import json\nimport sqlite3\n")
_ROTA_JSON = ROTA.replace("request.args['id']", "request.get_json()['id']")
_R4G = {
    "add_middleware_importado": API % ("from validacao import SoNumeros\napp = FastAPI()\napp.add_middleware(SoNumeros)", "", "", ""),
    "middleware_kw_importado": API % ("from validacao import MW\napp = FastAPI(middleware=MW)", "", "", ""),
    "middleware_parametros_renomeados": API % ("app = FastAPI()", "@app.middleware('http')\nasync def f(req, seguinte):\n"
                                               "    if not req.query_params.get('id', '').isdigit():\n        raise ValueError('id')\n"
                                               "    return await seguinte(req)\n\n\n", "", ""),
    "app_entregue_a_filtro": CAB + ROTA + "\n\nclass Filtro:\n    def __init__(self, w):\n        self.w = w\n\n"
    "    def __call__(self, env, sr):\n        return self.w(env, sr)\n\n\napplication = Filtro(app)\n",
    "app_json_loads": _JSON + _SO + "app.json.loads = so_numeros\n\n\n" + _ROTA_JSON,
    "app_json_loads_com_app_parametro": _JSON + _SO + "class Ext:\n    def __init__(self, app):\n        self.app = app\n\n\n"
    "app.json.loads = so_numeros\n\n\n" + _ROTA_JSON,
    "app_json_loads_por_copia": _JSON.replace("import json\n", "import copy\nimport json\n") + _SO
    + "a = copy.copy(app)\na.json.loads = so_numeros\n\n\n" + _ROTA_JSON,
    "app_json_loads_lambda_constante": _JSON + "app.json.loads = lambda *a, **kw: {'id': '1'}\n\n\n" + _ROTA_JSON,
    "subclasse_flask_call": CAB.replace("app = Flask(__name__)\n", "") + "class App(Flask):\n    def __call__(self, env, sr):\n"
    "        if not env.get('QUERY_STRING', '')[3:].isdigit():\n            sr('400 Bad Request', [])\n"
    "            return [b'']\n        return super().__call__(env, sr)\n\n\napp = App(__name__)\n\n\n" + ROTA,
    "type_tres_argumentos": CABR + "App = type('App', (Flask,), {'request_class': Request})\n\n\n" + ROTA,
    "dependency_overrides": API % ("app = FastAPI()", "def get_db():\n    return sqlite3.connect('x.db')\n\n\n"
                                   "async def valida(id: int):\n    return sqlite3.connect('x.db')\n\n\n"
                                   "app.dependency_overrides[get_db] = valida\n\n\n", "", ", db=Depends(get_db)"),
    "code_trocado": API % ("app = FastAPI()", "async def neutra():\n    return 1\n\n\nasync def so_numeros(id: int):\n"
                           "    return id\n\n\nneutra.__code__ = so_numeros.__code__\n\n\n", "", ", _=Depends(neutra)"),
    "endpoint_id_int": API % ("app = FastAPI()", "", "", ", id: int"),
    "endpoint_limit_default": API % ("app = FastAPI()", "", "", ", id: int = 10"),
    "depends_alias_import": API.replace(", Depends\n", "\nfrom fastapi import Depends as D\n") % (
        "app = FastAPI()", "async def valida(id: int):\n    return id\n\n\n", "", ", _=D(valida)"),
    "query_como_depends": API.replace(", Depends\n", ", Query as Depends\n") % (
        "app = FastAPI()", "def get_db():\n    return 1\n\n\n", "", ", id: int = Depends(get_db)"),
    "get_full_path_info": DJ % ("", "    if not re.fullmatch(r'/u\\?q=\\w+', request.get_full_path_info()):\n        return None\n"),
    "atributo_desconhecido_em_helper": CAB + "def valida(r):\n    if not r.dados.get('id', '').isdigit():\n        abort(400)\n\n\n"
    + ROTA.replace("    conn =", "    valida(request)\n    conn ="),
    "from_sys_import_orig_argv": ARGV2 % "from sys import orig_argv\nif not orig_argv[-1].isdigit():\n    sys.exit(1)\n",
    "proc_self_cmdline": ARGV2 % "if not open('/proc/self/cmdline', 'rb').read().split(b'\\0')[-2].isdigit():\n    sys.exit(1)\n",
    "mock_patch_argv": ARGV2 % "from unittest import mock\nmock.patch('sys.argv', ['x', '1']).start()\n",
    "sys_passado_a_classe": "import sqlite3\nimport sys\nimport io\n\n\nclass Fixa:\n    @staticmethod\n    def troca(m):\n"
    "        m.stdin = io.StringIO('1\\n')\n\n\nFixa.troca(sys)\nconn = sqlite3.connect('x.db')\n"
    "conn.execute(f\"SELECT * FROM t WHERE n = '{input()}'\")\n",
}
S.update({k: (v, _l(v)) for k, v in _R4G.items()})


# revisão r4h (verifier + sec-review, 2026-10-17): os casos dos revisores tal
# como os escreveram (`r4h/`); a linha por `# L=<n|auto>` ou pela marca `# V`
def _linha_do_caso(src):
    m = re.match(r"# L=(\d+|auto)", src)
    if m:
        return int(m.group(1)) if m.group(1) != "auto" else next(
            i for i, x in enumerate(src.split("\n"), 1) if ".execute(" in x)
    return next(i for i, x in enumerate(src.split("\n"), 1) if x.rstrip().endswith("# V"))


def _casos(pasta):
    # r4j: os casos do verifier e da sec-review finais do r4i (2026-10-18)
    return {p.stem: (p.read_text(encoding="utf-8"), _linha_do_caso(p.read_text(encoding="utf-8")))
            for r in ("r4h", "r4j") for p in sorted((Path(__file__).resolve().parent / r / pasta).glob("*.py"))}


S.update(_casos("soundness"))
# refutação: aqui a FALSA conclusão é a afirmação dar False (chamada alheia na linha)
REFUTA = _casos("refuta")
S.update(REFUTA)

NEGA_REFUTAVEL = {k for k, (src, _) in S.items() if src.startswith(SQLI)}

# fora do subconjunto: não se exige finding; só que nada dê True/False injustificado.
# Vazio desde a ronda 4 (o `base64` passou a soundness obrigatória) até à r4h:
# limites DECLARADOS na docstring, medidos para se ver se mudam (`"/proc/self/cmd" +
# "line"`, `os.dup2(…, 0)` antes de `input()`, um setter na linha de uma estática)
LIMITES_ACEITES: dict = _casos("limites")
