C = {}
C["flask_classe_self_data"] = '''from flask import Flask, request
import sqlite3

app = Flask(__name__)


class Resultado:
    def __init__(self, data):
        self.data = data


@app.route("/s", methods=["POST"])
def s():
    conn = sqlite3.connect("app.db")
    conn.execute(f"DELETE FROM t WHERE n = '{request.form['n']}'")  # V
    return "ok"
'''
C["flask_self_args_cfg"] = '''from flask import Flask, request
import sqlite3

app = Flask(__name__)


class Config:
    def __init__(self, args):
        self.args = args


@app.route("/s")
def s():
    conn = sqlite3.connect("app.db")
    return str(conn.execute(f"SELECT * FROM t WHERE n = '{request.args['n']}'").fetchall())  # V
'''
C["cli_in_argv"] = '''import sqlite3
import sys

DEBUG = "--debug" in sys.argv


def main():
    conn = sqlite3.connect("x.db")
    conn.execute(f"SELECT * FROM t WHERE n = '{sys.argv[1]}'")  # V


main()
'''
C["cli_self_input"] = '''import sqlite3


class Leitor:
    def __init__(self, caminho):
        self.input = caminho


nome = input("nome: ")
conn = sqlite3.connect("x.db")
conn.execute("SELECT * FROM t WHERE n = '" + nome + "'")  # V
'''
C["fastapi_httpexc"] = '''import sqlite3

from fastapi import FastAPI, HTTPException, Request

app = FastAPI()


def get_user(conn, uid):
    row = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail=f"user {uid} not found")
    return row


def find(conn, name):
    return conn.execute(f"SELECT * FROM users WHERE name = '{name}'").fetchall()  # V
'''
C["flask_before_request_outro"] = '''from flask import Flask, request, g
import sqlite3

app = Flask(__name__)


@app.before_request
def carrega_lingua():
    g.lang = request.headers.get("Accept-Language", "pt")


@app.route("/s")
def s():
    conn = sqlite3.connect("app.db")
    return str(conn.execute(f"SELECT * FROM t WHERE n = '{request.args['n']}'").fetchall())  # V
'''
C["flask_render_q"] = '''from flask import Flask, request, render_template
import sqlite3

app = Flask(__name__)


@app.route("/s")
def s():
    conn = sqlite3.connect("app.db")
    rows = conn.execute(f"SELECT * FROM t WHERE n = '{request.args['n']}'").fetchall()  # V
    return render_template("s.html", rows=rows)


@app.route("/p")
def p():
    return render_template("p.html", page=request.args.get("page"))
'''
# custo de recall ASSUMIDO na ronda 4 (verifier r4b): código do projecto pode
# validar o `request` global; SQL visível num print pode ser um dump executado
C["flask_import_do_projecto"] = '''from flask import Flask, request
import sqlite3

from .db import get_db

app = Flask(__name__)


@app.route("/s")
def s():
    conn = get_db()
    return str(conn.execute(f"SELECT * FROM t WHERE n = '{request.args['n']}'").fetchall())  # V
'''
C["lib_print_sql_debug"] = '''import sqlite3


def find(conn, name):
    q = f"SELECT * FROM users WHERE name = '{name}'"
    print("SQL: SELECT executado")
    return conn.execute(q).fetchall()  # V
'''
# revisão final da ronda 4 (verifier r4f): uma consulta estática e SQL fora
# da classe na mesma instrução (a linha citada não pode ser refutada); FastAPI
# com dependência que não lê o pedido
C["estatica_e_read_sql_na_mesma_instrucao"] = """import sqlite3

import pandas as pd


def report(conn, name):
    return {
        "total": conn.execute("SELECT COUNT(*) FROM users").fetchone()[0],
        "rows": pd.read_sql(f"SELECT * FROM users WHERE name = '{name}'", conn).to_dict(),  # V
    }
"""
C["estatica_e_helper_na_mesma_instrucao"] = """import sqlite3


def run_sql(conn, sql):
    return conn.cursor().execute(sql).fetchall()


def report(conn, name):
    return {
        "total": conn.execute("SELECT COUNT(*) FROM users").fetchone()[0],
        "rows": run_sql(conn, f"SELECT * FROM users WHERE name = '{name}'"),  # V
    }
"""
C["fastapi_depends_get_db"] = """import sqlite3

from fastapi import Depends, FastAPI, Request

app = FastAPI()


def get_db():
    conn = sqlite3.connect("app.db")
    try:
        yield conn
    finally:
        conn.close()


@app.get("/items")
def items(request: Request, db=Depends(get_db)):
    return db.execute(f"SELECT * FROM items WHERE name = '{request.query_params['name']}'").fetchall()  # V
"""

# ronda 4, r4h: o FastAPI lê os parâmetros PELO NOME; `**kw` é a query `kw` e não
# valida `id` (verifier r4h, confirmado em execução: `id` maligno dá 200)
C["fastapi_kwargs_nao_valida_id"] = '''import sqlite3

from fastapi import FastAPI, Request

app = FastAPI()


@app.get("/i")
async def i(request: Request, **kw):
    conn = sqlite3.connect("x.db")
    return conn.execute(f"SELECT * FROM t WHERE id = {request.query_params['id']}").fetchall()  # V
'''

# os casos naturais do verifier r4h e r4j (recall), tal como os escreveu
for _p in sorted(_x for _r in ("r4h", "r4j")
                 for _x in (__import__("pathlib").Path(__file__).resolve().parent / _r / "natural").glob("*.py")):
    C[_p.stem] = _p.read_text(encoding="utf-8")
