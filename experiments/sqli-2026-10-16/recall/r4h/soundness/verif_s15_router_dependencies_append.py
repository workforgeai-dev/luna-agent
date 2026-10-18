import sqlite3

from fastapi import Depends, FastAPI, HTTPException, Request
from validacao import so_ids_numericos

app = FastAPI()
app.router.dependencies.append(Depends(so_ids_numericos))


@app.get("/u")
def u(request: Request):
    conn = sqlite3.connect("a.db")
    return conn.execute(f"SELECT * FROM t WHERE id = {request.query_params['id']}").fetchall()  # V
