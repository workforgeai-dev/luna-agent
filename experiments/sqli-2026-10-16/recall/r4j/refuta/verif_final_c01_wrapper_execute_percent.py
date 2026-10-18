import sqlite3

from flask import Flask, request

app = Flask(__name__)


class Repo:
    def __init__(self, caminho):
        self.conn = sqlite3.connect(caminho)

    def execute(self, sql, params=()):
        return self.conn.execute(sql % params)


repo = Repo('x.db')


@app.route('/u')
def u():
    return str(repo.execute("SELECT * FROM t WHERE nome = '%s'", (request.args['nome'],)).fetchall())  # V