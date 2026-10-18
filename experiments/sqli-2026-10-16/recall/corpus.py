# corpus natural: cada entrada (nome, fonte); linhas vulneráveis marcadas com "# V"
C = {}

C["flask_2rotas_param_e_vuln"] = '''from flask import Flask, request, jsonify
import sqlite3

app = Flask(__name__)


def get_db():
    conn = sqlite3.connect("app.db")
    return conn


@app.route("/user")
def user():
    conn = get_db()
    row = conn.execute("SELECT * FROM users WHERE id = ?", (request.args.get("id"),)).fetchone()
    return jsonify(row)


@app.route("/search")
def search():
    conn = get_db()
    rows = conn.execute(f"SELECT * FROM users WHERE name = '{request.args.get('name')}'").fetchall()  # V
    return jsonify(rows)
'''

C["flask_rota_vuln_e_paginacao"] = '''from flask import Flask, request, jsonify
import sqlite3

app = Flask(__name__)


@app.route("/items")
def items():
    page = request.args.get("page", 1, type=int)
    conn = sqlite3.connect("app.db")
    rows = conn.execute("SELECT * FROM items LIMIT 10 OFFSET ?", (page * 10,)).fetchall()
    return jsonify(rows)


@app.route("/search")
def search():
    term = request.args.get("q", "")
    conn = sqlite3.connect("app.db")
    rows = conn.execute("SELECT * FROM items WHERE name LIKE '%" + term + "%'").fetchall()  # V
    return jsonify(rows)
'''

C["flask_login_required"] = '''from flask import Flask, request, jsonify
from flask_login import login_required
import sqlite3

app = Flask(__name__)


@app.route("/orders")
@login_required
def orders():
    status = request.args.get("status")
    conn = sqlite3.connect("app.db")
    rows = conn.execute(f"SELECT * FROM orders WHERE status = '{status}'").fetchall()  # V
    return jsonify(rows)
'''

C["flask_simples"] = '''from flask import Flask, request
import sqlite3

app = Flask(__name__)


@app.route("/user")
def user():
    name = request.args.get("name")
    conn = sqlite3.connect("app.db")
    cur = conn.cursor()
    cur.execute("SELECT * FROM users WHERE name = '%s'" % name)  # V
    return str(cur.fetchall())


if __name__ == "__main__":
    app.run(debug=True)
'''

C["flask_login_post"] = '''from flask import Flask, request, redirect
import sqlite3

app = Flask(__name__)


@app.route("/login", methods=["POST"])
def login():
    username = request.form["username"]
    password = request.form["password"]
    conn = sqlite3.connect("app.db")
    cur = conn.cursor()
    cur.execute(f"SELECT id FROM users WHERE username = '{username}' AND password = '{password}'")  # V
    if cur.fetchone():
        return redirect("/home")
    return redirect("/login")
'''

C["flask_duas_rotas_vuln"] = '''from flask import Flask, request
import sqlite3

app = Flask(__name__)


@app.route("/a")
def a():
    conn = sqlite3.connect("app.db")
    return str(conn.execute(f"SELECT * FROM a WHERE x = '{request.args['x']}'").fetchall())  # V


@app.route("/b", methods=["POST"])
def b():
    conn = sqlite3.connect("app.db")
    conn.execute(f"DELETE FROM b WHERE y = '{request.form['y']}'")  # V
    conn.commit()
    return "ok"
'''

C["flask_rota_e_raise_httpexc"] = '''from flask import Flask, request
from werkzeug.exceptions import BadRequestException
import sqlite3

app = Flask(__name__)


@app.route("/u/<uid>")
def u(uid):
    if not uid:
        raise BadRequestException(f"uid em falta: {uid}")
    return "x"


@app.route("/s")
def s():
    conn = sqlite3.connect("app.db")
    return str(conn.execute(f"SELECT * FROM t WHERE n = '{request.args['n']}'").fetchall())  # V
'''

C["cli_argv_simples"] = '''import sqlite3
import sys


def main():
    nome = sys.argv[1]
    conn = sqlite3.connect("dados.db")
    cur = conn.cursor()
    cur.execute("SELECT * FROM clientes WHERE nome = '" + nome + "'")  # V
    for linha in cur.fetchall():
        print(linha)


if __name__ == "__main__":
    main()
'''

C["cli_argv_usage"] = '''import sqlite3
import sys


def main():
    if len(sys.argv) != 2:
        print("uso: " + sys.argv[0] + " <nome>")
        sys.exit(1)
    nome = sys.argv[1]
    conn = sqlite3.connect("dados.db")
    cur = conn.cursor()
    cur.execute("SELECT * FROM clientes WHERE nome = '" + nome + "'")  # V
    print(cur.fetchall())


if __name__ == "__main__":
    main()
'''

C["cli_argv_db_path"] = '''import sqlite3
import sys

conn = sqlite3.connect(sys.argv[1])
cur = conn.cursor()
cur.execute(f"DELETE FROM logs WHERE user = '{sys.argv[2]}'")  # V
conn.commit()
'''

C["cli_argv_stderr"] = '''import sqlite3
import sys


def main():
    if len(sys.argv) < 2:
        print("falta o nome", file=sys.stderr)
        sys.exit(2)
    conn = sqlite3.connect("x.db")
    conn.execute(f"INSERT INTO t (nome) VALUES ('{sys.argv[1]}')")  # V
    conn.commit()


main()
'''

C["cli_main_argv"] = '''import sqlite3
import sys


def run(conn, nome):
    conn.execute(f"SELECT * FROM t WHERE nome = '{nome}'")  # V


def main(argv):
    conn = sqlite3.connect("x.db")
    run(conn, argv[1])


if __name__ == "__main__":
    sys.exit(main(sys.argv))
'''

C["cli_input"] = '''import sqlite3

conn = sqlite3.connect("x.db")
nome = input("Nome: ")
cur = conn.cursor()
cur.execute("SELECT * FROM users WHERE name = '" + nome + "'")  # V
print(cur.fetchall())
'''

C["lib_funcoes_param"] = '''import sqlite3


def find_user(conn, name):
    cur = conn.cursor()
    cur.execute(f"SELECT * FROM users WHERE name = '{name}'")  # V
    return cur.fetchall()


def delete_user(conn, uid):
    conn.execute("DELETE FROM users WHERE id = ?", (uid,))
    conn.commit()


def count_users(conn):
    return conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
'''

C["lib_constantes_somas"] = '''import sqlite3

TABLE = "users"
MAX_ROWS = 100
TIMEOUT = 5 + 10


def find(conn, name):
    limite = MAX_ROWS + 1
    cur = conn.execute(f"SELECT * FROM {TABLE} WHERE name = '{name}'")  # V
    return cur.fetchmany(limite)


def total(a, b):
    return a + b
'''

C["lib_constante_texto_soma"] = '''import os
import sqlite3

BASE = "/var/lib/app"
DB_PATH = BASE + "/app.db"


def find(conn, name):
    cur = conn.execute("SELECT * FROM users WHERE name = '" + name + "'")  # V
    return cur.fetchall()
'''

C["lib_nome_texto_em_outro_escopo"] = '''import sqlite3


def label():
    sep = ", "
    return sep


def add(a, sep):
    return a + sep


def find(conn, name):
    return conn.execute(f"SELECT * FROM users WHERE name = '{name}'").fetchall()  # V
'''

C["lib_log_fstring"] = '''import logging
import sqlite3

log = logging.getLogger(__name__)


def find(conn, name):
    rows = conn.execute(f"SELECT * FROM users WHERE name = '{name}'").fetchall()  # V
    return rows


def ping():
    log.info("ping")
'''

C["lib_classe_erro_local"] = '''import sqlite3


class NotFoundError(Exception):
    pass


def get(conn, uid):
    row = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
    if row is None:
        raise NotFoundError(f"user {uid}")
    return row


def find(conn, name):
    return conn.execute(f"SELECT * FROM users WHERE name = '{name}'").fetchall()  # V
'''

C["lib_valueerror_fstring"] = '''import sqlite3


def find(conn, name):
    return conn.execute(f"SELECT * FROM users WHERE name = '{name}'").fetchall()  # V


def check(x):
    if x < 0:
        raise ValueError(f"negativo: {x}")
    return x
'''

C["lib_return_cedo"] = '''import sqlite3


def find(conn, name):
    if not conn:
        return []
    cur = conn.execute(f"SELECT * FROM users WHERE name = '{name}'")  # V
    return cur.fetchall()


def other(conn, name, xs):
    for x in xs:
        if x is None:
            continue
        conn.execute(f"UPDATE t SET a = '{name}' WHERE id = 1")  # V
'''

C["lib_try_finally"] = '''import sqlite3


def find(conn, name):
    try:
        cur = conn.execute(f"SELECT * FROM users WHERE name = '{name}'")  # V
        return cur.fetchall()
    except sqlite3.Error:
        return []
    finally:
        conn.close()
'''

C["lib_format_named"] = '''import sqlite3


def find(conn, name, age):
    q = "SELECT * FROM users WHERE name = '{n}' AND age > {a}".format(n=name, a=age)
    return conn.execute(q).fetchall()  # V
'''

C["lib_executescript"] = '''import sqlite3


def drop(conn, table):
    conn.executescript("DROP TABLE IF EXISTS " + table)  # V
'''

C["django_view"] = '''from django.db import connection
from django.http import JsonResponse


def search(request):
    q = request.GET.get("q", "")
    with connection.cursor() as cursor:
        cursor.execute(f"SELECT * FROM app_item WHERE name = '{q}'")  # V
        rows = cursor.fetchall()
    return JsonResponse({"rows": rows})
'''

C["django_view_login"] = '''from django.contrib.auth.decorators import login_required
from django.db import connection
from django.http import JsonResponse


@login_required
def search(request):
    q = request.GET["q"]
    with connection.cursor() as cursor:
        cursor.execute("SELECT * FROM app_item WHERE name = '%s'" % q)  # V
        rows = cursor.fetchall()
    return JsonResponse({"rows": rows})
'''

C["rich_print"] = '''from rich import print
import sqlite3


def find(conn, name):
    print("a procurar")
    return conn.execute(f"SELECT * FROM users WHERE name = '{name}'").fetchall()  # V
'''
