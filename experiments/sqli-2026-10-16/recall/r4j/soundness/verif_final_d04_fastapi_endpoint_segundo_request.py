import sqlite3

from fastapi import FastAPI, HTTPException, Request

app = FastAPI()


@app.get('/u')
def u(request: Request, pedido: Request):
    if not pedido.query_params.get('id', '').isdigit():
        raise HTTPException(400)
    conn = sqlite3.connect('x.db')
    return conn.execute(f"SELECT * FROM t WHERE id = {request.query_params['id']}").fetchall()  # V