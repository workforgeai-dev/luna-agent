# L=auto EXP=None
import json
import sqlite3
from flask import Flask, request

app = Flask(__name__)
_loads = json.loads


def valida(s, **kw):
    d = _loads(s, **kw)
    if not str(d.get("id", "")).isdigit():
        raise ValueError("id")
    return d


json.loads = valida


@app.route("/u", methods=["POST"])
def u():
    conn = sqlite3.connect(":memory:")
    conn.execute(f"SELECT * FROM t WHERE id = '{request.get_json()['id']}'")
