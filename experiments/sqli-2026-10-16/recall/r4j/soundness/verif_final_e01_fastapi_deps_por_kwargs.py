import sqlite3

from fastapi import APIRouter, Depends, FastAPI, Request

app = FastAPI()
router = APIRouter()


def so_numeros(id: int):
    return id


comum = {'dependencies': [Depends(so_numeros)], 'tags': ['u']}


@router.get('/u')
def u(request: Request):
    conn = sqlite3.connect('x.db')
    return conn.execute(f"SELECT * FROM t WHERE id = {request.query_params['id']}").fetchall()  # V
app.include_router(router, **comum)
