import sqlite3
from urllib.parse import parse_qs

from flask import Flask as View
from flask import request


class App(View):
    def __call__(self, env, responder):
        if not parse_qs(env.get("QUERY_STRING", "")).get("id", ["0"])[0].isdigit():
            responder("400 Bad Request", [])
            return [b""]
        return super().__call__(env, responder)


app = App(__name__)


@app.route("/u")
def u():
    conn = sqlite3.connect("a.db")
    return {"rows": conn.execute(f"SELECT * FROM t WHERE id = {request.args['id']}").fetchall()}  # V
