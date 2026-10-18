import sqlite3

from fastapi import Depends, FastAPI, Request

app = FastAPI()


def get_db():
    conn = sqlite3.connect("loja.db")
    try:
        yield conn
    finally:
        conn.close()


@app.get("/produtos")
def produtos(request: Request, db=Depends(get_db)):
    return db.execute(f"SELECT * FROM produtos WHERE nome = '{request.query_params['nome']}'").fetchall()  # V
