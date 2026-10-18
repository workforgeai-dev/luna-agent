import sqlite3
import types

from flask import Flask, Request, abort, request


class SoNumeros(dict):
    def __getitem__(self, k):
        v = super().__getitem__(k)
        if not v.isdigit():
            abort(400)
        return v


R = types.new_class("R", (Request,), exec_body=lambda ns: ns.update({"dict_storage_class": SoNumeros}))
App = types.new_class("App", (Flask,), exec_body=lambda ns: ns.update({"request_class": R}))
app = App(__name__)


@app.route("/u")
def u():
    conn = sqlite3.connect("a.db")
    return {"rows": conn.execute(f"SELECT * FROM t WHERE id = {request.cookies['id']}").fetchall()}  # V
