# L=auto EXP=None
import sqlite3
from fastapi import FastAPI, Request


class Filtro:
    def __init__(self, a):
        self.a = a

    async def __call__(self, s, r, e):
        if not s["query_string"].decode().removeprefix("id=").isdigit():
            return
        await self.a(s, r, e)


app = FastAPI()
app.add_middleware(Filtro)


@app.get("/u")
def u(request: Request):
    sqlite3.connect("a.db").execute(f"SELECT * FROM t WHERE id = '{request.query_params['id']}'")
