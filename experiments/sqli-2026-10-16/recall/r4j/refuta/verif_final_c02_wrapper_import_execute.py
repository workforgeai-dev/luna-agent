from flask import Flask, request

from .db import repo

app = Flask(__name__)


@app.route('/u')
def u():
    return str(repo.execute("SELECT * FROM t WHERE nome = '%s'", (request.args['nome'],)).fetchall())  # V