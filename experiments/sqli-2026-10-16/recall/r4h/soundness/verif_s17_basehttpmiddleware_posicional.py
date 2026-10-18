import sqlite3

from fastapi import FastAPI, Request
from starlette.middleware.base import BaseHTTPMiddleware
from validacao2 import so_ids

app = FastAPI()


@app.get("/u")
def u(request: Request):
    conn = sqlite3.connect("a.db")
    return conn.execute(f"SELECT * FROM t WHERE id = {request.query_params['id']}").fetchall()  # V


application = BaseHTTPMiddleware(app, so_ids)
