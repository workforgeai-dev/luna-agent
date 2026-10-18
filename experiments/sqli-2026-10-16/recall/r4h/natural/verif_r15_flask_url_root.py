import sqlite3

from flask import Flask, jsonify, request

app = Flask(__name__)


@app.route("/produtos")
def produtos():
    conn = sqlite3.connect("loja.db")
    rows = conn.execute(f"SELECT * FROM produtos WHERE nome = '{request.args['nome']}'").fetchall()  # V
    return jsonify(rows=rows, base=request.url_root)
