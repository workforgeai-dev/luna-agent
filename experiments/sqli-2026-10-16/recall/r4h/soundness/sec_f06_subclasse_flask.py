# L=auto EXP=None
import sqlite3
from flask import Flask, request


class App(Flask):
    def wsgi_app(self, env, resp):
        if not env.get("QUERY_STRING", "").removeprefix("id=").isdigit():
            resp("400 Bad Request", [])
            return [b"no"]
        return super().wsgi_app(env, resp)


app = App(__name__)


@app.route("/u")
def u():
    sqlite3.connect("a.db").execute(f"SELECT * FROM t WHERE id = '{request.args['id']}'")
