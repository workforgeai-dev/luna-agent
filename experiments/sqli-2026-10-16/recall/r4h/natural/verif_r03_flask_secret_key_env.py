import os
import sqlite3

from flask import Flask, request

SECRET_KEY = os.environ.get("SECRET_KEY", "dev")
app = Flask(__name__)
app.secret_key = SECRET_KEY


@app.route("/produtos")
def produtos():
    conn = sqlite3.connect("loja.db")
    rows = conn.execute(f"SELECT * FROM produtos WHERE nome = '{request.args['nome']}'").fetchall()  # V
    return {"rows": rows}
