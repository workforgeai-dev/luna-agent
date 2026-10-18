import os
import sqlite3

from flask import Flask, g, request

app = Flask(__name__, instance_relative_config=True)
app.config.from_mapping(SECRET_KEY="dev", DATABASE=os.path.join(app.instance_path, "loja.db"))


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(app.config["DATABASE"])
    return g.db


@app.route("/produtos")
def produtos():
    rows = get_db().execute(f"SELECT * FROM produtos WHERE nome = '{request.args['nome']}'").fetchall()  # V
    return {"rows": rows}
