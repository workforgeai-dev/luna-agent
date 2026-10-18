# L=auto EXP=None
import sqlite3
from typing import Annotated
from fastapi import FastAPI, Request, HTTPException, Depends

app = FastAPI()


def valida(r: Request):
    if not r.query_params.get("id", "").isdigit():
        raise HTTPException(400)
    return r


@app.get("/u")
def u(request: Annotated[Request, Depends(valida)]):
    conn = sqlite3.connect(":memory:")
    conn.execute(f"SELECT * FROM t WHERE id = '{request.query_params['id']}'")
