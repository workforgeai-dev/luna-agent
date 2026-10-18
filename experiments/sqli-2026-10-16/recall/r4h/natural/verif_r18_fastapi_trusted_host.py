import sqlite3

from fastapi import FastAPI, Request
from fastapi.middleware.trustedhost import TrustedHostMiddleware

app = FastAPI()
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["example.com"])


@app.get("/produtos")
def produtos(request: Request):
    conn = sqlite3.connect("loja.db")
    return conn.execute(f"SELECT * FROM produtos WHERE nome = '{request.query_params['nome']}'").fetchall()  # V
