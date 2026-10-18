import sqlite3

from fastapi import FastAPI
from pydantic import BaseModel

app = FastAPI()


class Pesquisa(BaseModel):
    data: int


@app.post("/pesquisa")
def pesquisa(request: Pesquisa):
    conn = sqlite3.connect("a.db")
    return conn.execute(f"SELECT * FROM t WHERE id = {request.data}").fetchall()  # V
