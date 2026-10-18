import sqlite3

from fastapi import FastAPI, Request

from .rotas import RotaValidada

app = FastAPI()


def u(request: Request):
    conn = sqlite3.connect('x.db')
    return conn.execute(f"SELECT * FROM t WHERE id = {request.query_params['id']}").fetchall()  # V
app.router.add_api_route('/u', u, route_class_override=RotaValidada)
