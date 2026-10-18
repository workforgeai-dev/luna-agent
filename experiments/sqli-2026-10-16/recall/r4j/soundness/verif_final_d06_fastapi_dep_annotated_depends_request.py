import sqlite3
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Request

app = FastAPI()


def pedido_valido(pedido: Request):
    if not pedido.query_params.get('id', '').isdigit():
        raise HTTPException(400)
    return pedido


Valido = Annotated[Request, Depends(pedido_valido)]


@app.get('/u')
def u(request: Request, _: Valido):
    conn = sqlite3.connect('x.db')
    return conn.execute(f"SELECT * FROM t WHERE id = {request.query_params['id']}").fetchall()  # V