import os
import sqlite3

from flask import Flask, request

DEBUG = os.environ.get("FLASK_DEBUG") == "1"
app = Flask(__name__)
app.debug = DEBUG


@app.route("/produtos")
def produtos():
    conn = sqlite3.connect("loja.db")
    rows = conn.execute(f"SELECT * FROM produtos WHERE nome = '{request.args['nome']}'").fetchall()  # V
    return {"rows": rows}
