import sqlite3

from flask import Flask, abort, request
from werkzeug.datastructures import MultiDict

app = Flask(__name__)
_get_original = MultiDict.get


def get_seguro(self, chave, default=None, type=None):
    v = _get_original(self, chave, default, type)
    if isinstance(v, str) and not v.isalnum():
        abort(400)
    return v


MultiDict.get = get_seguro


@app.route("/u")
def u():
    conn = sqlite3.connect("a.db")
    return {"rows": conn.execute(f"SELECT * FROM t WHERE name = '{request.args.get('name')}'").fetchall()}  # V
