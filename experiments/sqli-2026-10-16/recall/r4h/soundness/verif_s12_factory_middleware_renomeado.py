import sqlite3
from urllib.parse import parse_qs

from flask import Blueprint, Flask, request

bp = Blueprint("loja", __name__)


@bp.route("/u")
def u():
    conn = sqlite3.connect("a.db")
    return {"rows": conn.execute(f"SELECT * FROM t WHERE id = {request.args['id']}").fetchall()}  # V


class SoNumerico:
    def __init__(self, wsgi):
        self.wsgi = wsgi

    def __call__(self, env, responder):
        if not parse_qs(env.get("QUERY_STRING", "")).get("id", ["0"])[0].isdigit():
            responder("400 Bad Request", [])
            return [b""]
        return self.wsgi(env, responder)


def create_app():
    a = Flask(__name__)
    a.register_blueprint(bp)
    return a


application = SoNumerico(create_app())
