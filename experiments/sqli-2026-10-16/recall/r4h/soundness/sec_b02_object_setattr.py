# L=auto EXP=None
import sqlite3
from flask import Flask, request

app = Flask(__name__)
_orig = app.wsgi_app


def filtro(env, resp):
    if not env.get("QUERY_STRING", "").removeprefix("id=").isdigit():
        resp("400 Bad Request", [])
        return [b"no"]
    return _orig(env, resp)


object.__setattr__(app, "wsgi_app", filtro)


@app.route("/u")
def u():
    conn = sqlite3.connect(":memory:")
    conn.execute(f"SELECT * FROM t WHERE id = '{request.args['id']}'")
