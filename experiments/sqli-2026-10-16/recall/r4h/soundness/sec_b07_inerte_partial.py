# L=auto EXP=None
import functools
import json
import sqlite3
from flask import Flask, request

app = Flask(__name__)


def valida(s, **kw):
    d = json.loads(s, **kw)
    if not str(d.get("id", "")).isdigit():
        raise ValueError("id")
    return d


carrega = functools.partial(valida)
app.json.loads = carrega


@app.route("/u", methods=["POST"])
def u():
    conn = sqlite3.connect(":memory:")
    conn.execute(f"SELECT * FROM t WHERE id = '{request.get_json()['id']}'")
