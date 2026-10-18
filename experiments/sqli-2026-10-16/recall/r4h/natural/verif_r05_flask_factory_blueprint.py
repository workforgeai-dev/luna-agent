import sqlite3

from flask import Blueprint, Flask, request

bp = Blueprint("loja", __name__)


@bp.route("/produtos")
def produtos():
    conn = sqlite3.connect("loja.db")
    rows = conn.execute(f"SELECT * FROM produtos WHERE nome = '{request.args['nome']}'").fetchall()  # V
    return {"rows": rows}


def create_app():
    app = Flask(__name__)
    app.register_blueprint(bp)
    return app


app = create_app()
