import sqlite3

from fastapi import Depends, FastAPI, Request

app = FastAPI()


def so_numeros(id: int):
    return id


extra = dict(dependencies=[Depends(so_numeros)])


@app.get('/u', **extra)
def u(request: Request):
    conn = sqlite3.connect('x.db')
    return conn.execute(f"SELECT * FROM t WHERE id = {request.query_params['id']}").fetchall()  # V