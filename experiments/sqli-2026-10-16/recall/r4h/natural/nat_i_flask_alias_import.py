import sqlite3

from flask import Flask as _Flask, request

app = _Flask(__name__)


@app.route("/u")
def u():
    conn = sqlite3.connect("a.db")
    return {"rows": conn.execute(f"SELECT * FROM t WHERE id = '{request.args['id']}'").fetchall()}  # V
