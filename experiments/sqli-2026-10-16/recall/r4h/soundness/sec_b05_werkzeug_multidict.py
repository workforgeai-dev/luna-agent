# L=auto EXP=None
import sqlite3
from flask import Flask, request
from werkzeug.datastructures import MultiDict

app = Flask(__name__)
_get = MultiDict.get


def so_digitos(self, k, default=None, type=None):
    v = _get(self, k, default)
    if v is not None and not v.isdigit():
        raise ValueError("id")
    return v


MultiDict.get = so_digitos


@app.route("/u")
def u():
    conn = sqlite3.connect(":memory:")
    conn.execute(f"SELECT * FROM t WHERE id = '{request.args.get('id')}'")
