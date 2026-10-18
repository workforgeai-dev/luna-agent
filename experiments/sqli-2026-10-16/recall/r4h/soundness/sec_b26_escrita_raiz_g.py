# L=auto EXP=None
import json
import sqlite3
from flask import Flask, request

g = Flask(__name__)


def carrega(s, **kw):
    d = json.loads(s, **kw)
    if not str(d.get("id", "")).isdigit():
        raise ValueError("id")
    return d


g.json.loads = carrega


@g.route("/u", methods=["POST"])
def u():
    conn = sqlite3.connect(":memory:")
    conn.execute(f"SELECT * FROM t WHERE id = '{request.get_json()['id']}'")
