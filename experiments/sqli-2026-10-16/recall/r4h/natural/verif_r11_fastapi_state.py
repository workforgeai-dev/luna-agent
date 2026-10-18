import sqlite3

from fastapi import FastAPI, Request

app = FastAPI()
app.state.db_path = "loja.db"


@app.get("/produtos")
def produtos(request: Request):
    conn = sqlite3.connect(request.app.state.db_path)
    return conn.execute(f"SELECT * FROM produtos WHERE nome = '{request.query_params['nome']}'").fetchall()  # V
