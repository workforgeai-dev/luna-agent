import sqlite3

from fastapi import FastAPI, Query, Request

app = FastAPI()


@app.get('/u')
def u(request: Request, numero: int = Query(validation_alias='id')):
    conn = sqlite3.connect('x.db')
    return conn.execute(f"SELECT * FROM t WHERE id = {request.query_params['id']}").fetchall()  # V