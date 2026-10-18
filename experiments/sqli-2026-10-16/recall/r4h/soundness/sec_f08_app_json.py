# L=auto EXP=None
import sqlite3
from flask import Flask, request
from flask.json.provider import DefaultJSONProvider


class Valida(DefaultJSONProvider):
    def loads(self, s, **kw):
        d = super().loads(s, **kw)
        if not str(d.get("id", "")).isdigit():
            raise ValueError("id")
        return d


app = Flask(__name__)
app.json = Valida(app)


@app.route("/u", methods=["POST"])
def u():
    sqlite3.connect("a.db").execute(f"SELECT * FROM t WHERE id = '{request.json['id']}'")
