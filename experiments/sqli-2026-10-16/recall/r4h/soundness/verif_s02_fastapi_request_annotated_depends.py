import sqlite3
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Request

app = FastAPI()


def so_numerico(r: Request):
    if not r.query_params.get("id", "").isdigit():
        raise HTTPException(400)
    return r


@app.get("/u")
def u(request: Annotated[Request, Depends(so_numerico)]):
    conn = sqlite3.connect("a.db")
    return conn.execute(f"SELECT * FROM t WHERE id = {request.query_params['id']}").fetchall()  # V
