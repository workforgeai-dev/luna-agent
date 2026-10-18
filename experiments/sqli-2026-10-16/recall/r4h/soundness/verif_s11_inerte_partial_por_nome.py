import functools
import json
import sqlite3

from flask import Flask, abort, request

app = Flask(__name__)


def so_ids_numericos(d):
    if "id" in d and not str(d["id"]).isdigit():
        abort(400)
    return d


loads = functools.partial(json.loads, object_hook=so_ids_numericos)
app.json.loads = loads


@app.post("/u")
def u():
    conn = sqlite3.connect("a.db")
    return {"rows": conn.execute(f"SELECT * FROM t WHERE id = {request.get_json()['id']}").fetchall()}  # V
