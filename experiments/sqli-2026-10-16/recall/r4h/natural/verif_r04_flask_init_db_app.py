import sqlite3

from flask import Flask, request

app = Flask(__name__)


def init_db(app):
    with app.app_context():
        conn = sqlite3.connect("loja.db")
        conn.execute("CREATE TABLE IF NOT EXISTS produtos (id INTEGER PRIMARY KEY, nome TEXT)")
        conn.commit()


@app.route("/produtos")
def produtos():
    conn = sqlite3.connect("loja.db")
    rows = conn.execute(f"SELECT * FROM produtos WHERE nome = '{request.args['nome']}'").fetchall()  # V
    return {"rows": rows}


init_db(app)
