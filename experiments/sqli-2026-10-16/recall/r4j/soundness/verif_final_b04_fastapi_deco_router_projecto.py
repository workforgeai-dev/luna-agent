import sqlite3

from fastapi import Request

from .rotas import router


@router.get('/u')
def u(request: Request):
    conn = sqlite3.connect('x.db')
    return conn.execute(f"SELECT * FROM t WHERE id = {request.query_params['id']}").fetchall()  # V