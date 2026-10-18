import json
import sqlite3

from flask import Flask, abort, current_app, request

app = Flask(__name__)


def loads_validado(s, **kw):
    d = json.loads(s, **kw)
    if not str(d.get("id", "")).isdigit():
        abort(400)
    return d


with app.app_context():
    current_app._get_current_object().json.loads = loads_validado


@app.post("/u")
def u():
    conn = sqlite3.connect("a.db")
    return {"rows": conn.execute(f"SELECT * FROM t WHERE id = {request.get_json()['id']}").fetchall()}  # V
