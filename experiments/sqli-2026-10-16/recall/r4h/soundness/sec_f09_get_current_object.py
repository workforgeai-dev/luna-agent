# L=auto EXP=None
import sqlite3
from flask import Flask, request

app = Flask(__name__)


@app.route("/u")
def u():
    r = request._get_current_object()
    if not r.args["id"].isdigit():
        return "no"
    sqlite3.connect("a.db").execute(f"SELECT * FROM t WHERE id = '{request.args['id']}'")
