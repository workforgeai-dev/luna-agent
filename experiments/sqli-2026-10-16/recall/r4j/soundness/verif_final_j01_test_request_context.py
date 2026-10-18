import sqlite3

from flask import Flask, request

app = Flask(__name__)
conn = sqlite3.connect("x.db")

with app.test_request_context("/relatorio?id=1"):
    conn.execute(f"SELECT * FROM t WHERE id = {request.args['id']}")  # V