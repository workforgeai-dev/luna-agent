import operator
import sqlite3

from flask import Flask, request

app = Flask(__name__)
conn = sqlite3.connect('x.db')
corre = operator.methodcaller('executescript', "DELETE FROM t WHERE id = " + request.args.get('id', '0'))


@app.route('/u')
def u():
    return str(conn.execute("INSERT INTO log VALUES (?)", (str(corre(conn)),)).fetchall())  # V