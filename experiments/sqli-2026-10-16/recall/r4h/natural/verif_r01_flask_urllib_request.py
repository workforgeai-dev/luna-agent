import json
import sqlite3
import urllib.request

from flask import Flask, request

app = Flask(__name__)
URL_FX = "https://api.example.com/fx/EUR"


def cotacao(moeda):
    with urllib.request.urlopen(URL_FX) as r:
        return json.load(r)


@app.route("/produtos")
def produtos():
    conn = sqlite3.connect("loja.db")
    rows = conn.execute(f"SELECT * FROM produtos WHERE nome = '{request.args['nome']}'").fetchall()  # V
    return {"rows": rows, "fx": cotacao("EUR")}
