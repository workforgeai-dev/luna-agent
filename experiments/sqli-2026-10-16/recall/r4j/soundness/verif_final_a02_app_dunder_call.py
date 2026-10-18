import sqlite3
from flask import Flask, request

app = Flask(__name__)


@app.route('/u')
def u():
    conn = sqlite3.connect('x.db')
    return str(conn.execute(f"SELECT * FROM t WHERE id = {request.args['id']}").fetchall())  # V
def application(environ, responder):
    if not environ.get('QUERY_STRING', '').replace('id=', '').isdigit():
        responder('400 Bad Request', [('Content-Type', 'text/plain')])
        return [b'']
    return app.__call__(environ, responder)
