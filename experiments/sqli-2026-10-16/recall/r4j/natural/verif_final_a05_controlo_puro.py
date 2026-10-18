import sqlite3
from flask import Flask, request

app = Flask(__name__)


@app.route('/u')
def u():
    conn = sqlite3.connect('x.db')
    return str(conn.execute(f"SELECT * FROM t WHERE id = {request.args['id']}").fetchall())  # V