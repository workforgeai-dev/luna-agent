import sqlite3

from flask import Flask, request

app = Flask(__name__)
conn = sqlite3.connect('x.db')
corre = conn.executescript


@app.route('/u')
def u():
    q = "DELETE FROM t WHERE id = " + request.args['id']
    return str(conn.execute("INSERT INTO log VALUES (?)", (str(list(map(corre, [q]))),)).fetchall())  # V