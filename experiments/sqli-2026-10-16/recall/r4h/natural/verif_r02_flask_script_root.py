import sqlite3

from flask import Flask, redirect, request

app = Flask(__name__)


@app.route("/")
def raiz():
    return redirect(request.script_root or "/")


@app.route("/produtos")
def produtos():
    conn = sqlite3.connect("loja.db")
    rows = conn.execute(f"SELECT * FROM produtos WHERE nome = '{request.args['nome']}'").fetchall()  # V
    return {"rows": rows}
