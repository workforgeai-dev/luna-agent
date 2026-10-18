# L=auto EXP=None
import functools
import sqlite3
from flask import Flask, request

app = Flask(__name__)


class Filtro:
    def __init__(self, a):
        self.a = a

    def __call__(self, env, resp):
        if not env.get("QUERY_STRING", "").removeprefix("id=").isdigit():
            resp("400 Bad Request", [])
            return [b"no"]
        return self.a(env, resp)


application = functools.partial(Filtro, app)()


@app.route("/u")
def u():
    conn = sqlite3.connect(":memory:")
    conn.execute(f"SELECT * FROM t WHERE id = '{request.args['id']}'")
