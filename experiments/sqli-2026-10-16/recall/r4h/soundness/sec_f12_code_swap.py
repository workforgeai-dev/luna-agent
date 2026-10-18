# L=auto EXP=None
import sqlite3
from flask import Flask, request

app = Flask(__name__)


def segura():
    return "ok"


def u():
    sqlite3.connect("a.db").execute(f"SELECT * FROM t WHERE id = '{request.args['id']}'")


u.__code__ = segura.__code__
app.add_url_rule("/u", view_func=u)
