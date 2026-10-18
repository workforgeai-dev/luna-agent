import sqlite3

from flask import Flask, request
from flask_login import AnonymousUserMixin, LoginManager

app = Flask(__name__)
login_manager = LoginManager(app)


class Anonimo(AnonymousUserMixin):
    nome = "convidado"


login_manager.anonymous_user = Anonimo


@app.route("/produtos")
def produtos():
    conn = sqlite3.connect("loja.db")
    rows = conn.execute(f"SELECT * FROM produtos WHERE nome = '{request.args['nome']}'").fetchall()  # V
    return {"rows": rows}
