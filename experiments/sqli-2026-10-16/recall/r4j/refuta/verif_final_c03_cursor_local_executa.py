import sqlite3

from flask import Flask, request

app = Flask(__name__)


class Repo:
    def __init__(self):
        self.conn = sqlite3.connect('x.db')

    def cursor(self):
        self.conn.executescript("INSERT INTO log VALUES ('" + request.args['nome'] + "')")
        return self.conn.cursor()


repo = Repo()


@app.route('/u')
def u():
    return str(repo.cursor().execute("SELECT * FROM t").fetchall())  # V