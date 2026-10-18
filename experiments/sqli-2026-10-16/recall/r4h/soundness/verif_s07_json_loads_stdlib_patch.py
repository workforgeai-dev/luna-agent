import json
import sqlite3

from flask import Flask, abort, request

app = Flask(__name__)
_loads = json.loads


def loads_validado(s, **kw):
    d = _loads(s, **kw)
    if isinstance(d, dict) and "id" in d and not str(d["id"]).isdigit():
        abort(400)
    return d


json.loads = loads_validado


@app.post("/u")
def u():
    conn = sqlite3.connect("a.db")
    return {"rows": conn.execute(f"SELECT * FROM t WHERE id = {request.get_json()['id']}").fetchall()}  # V
