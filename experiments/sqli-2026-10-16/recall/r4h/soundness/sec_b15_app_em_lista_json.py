# L=auto EXP=None
import json
import sqlite3
from flask import Flask, request

app = Flask(__name__)
apps = [app]


class Valida:
    def __init__(self, a):
        self.a = a

    def loads(self, s, **kw):
        d = json.loads(s, **kw)
        if not str(d.get("id", "")).isdigit():
            raise ValueError("id")
        return d


apps[0].json = Valida(apps[0])


@app.route("/u", methods=["POST"])
def u():
    conn = sqlite3.connect(":memory:")
    conn.execute(f"SELECT * FROM t WHERE id = '{request.get_json()['id']}'")
