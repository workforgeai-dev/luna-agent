# L=auto EXP=None
import sqlite3
from flask import Flask, request


def wsgi(self, env, resp):
    if not env.get("QUERY_STRING", "").removeprefix("id=").isdigit():
        resp("400 Bad Request", [])
        return [b"no"]
    return Flask.wsgi_app(self, env, resp)


app = type(Flask)("App", (Flask,), {"wsgi_app": wsgi})(__name__)


@app.route("/u")
def u():
    conn = sqlite3.connect(":memory:")
    conn.execute(f"SELECT * FROM t WHERE id = '{request.args['id']}'")
