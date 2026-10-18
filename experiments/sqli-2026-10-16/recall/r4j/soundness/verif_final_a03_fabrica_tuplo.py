import sqlite3
from flask import Flask, request


def create_app():
    a = Flask(__name__)
    db = sqlite3.connect('x.db')
    return a, db


app, db = create_app()


@app.route('/u')
def u():
    return str(db.execute(f"SELECT * FROM t WHERE id = {request.args['id']}").fetchall())  # V
class SoNumeros:
    def __init__(self, inner):
        self.inner = inner

    def __call__(self, environ, responder):
        if not environ.get('QUERY_STRING', '').replace('id=', '').isdigit():
            responder('400 Bad Request', [('Content-Type', 'text/plain')])
            return [b'']
        return self.inner(environ, responder)


application = SoNumeros(app)
