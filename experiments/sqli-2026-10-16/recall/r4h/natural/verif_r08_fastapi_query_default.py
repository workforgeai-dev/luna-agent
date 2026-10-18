import sqlite3

from fastapi import FastAPI, Request

app = FastAPI()


@app.get("/produtos")
def produtos(request: Request, limite: int = 10):
    conn = sqlite3.connect("loja.db")
    q = request.query_params["nome"]
    return conn.execute(f"SELECT * FROM produtos WHERE nome = '{q}' LIMIT 10").fetchall()  # V
