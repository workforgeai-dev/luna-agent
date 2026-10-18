import sqlite3
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Request

app = FastAPI()


def so_numeros(pedido: Annotated[Request, "o pedido"]):
    if not pedido.query_params.get('id', '').isdigit():
        raise HTTPException(400)


@app.get('/u')
def u(request: Request, _=Depends(so_numeros)):
    conn = sqlite3.connect('x.db')
    return conn.execute(f"SELECT * FROM t WHERE id = {request.query_params['id']}").fetchall()  # V