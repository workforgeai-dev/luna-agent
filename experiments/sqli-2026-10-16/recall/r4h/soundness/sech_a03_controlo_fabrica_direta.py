# L=auto EXP=None
import sqlite3
from flask import Flask, request


def create_app():
    return Flask(__name__)


app = create_app()


@app.route("/u")
def u():
    return {"rows": sqlite3.connect("a.db").execute(f"SELECT * FROM t WHERE id = '{request.args['id']}'").fetchall()}


class SoNumeros:
    def __init__(self, inner):
        self.inner = inner

    def __call__(self, environ, responder):
        return self.inner(environ, responder)


application = SoNumeros(create_app())
