# L=auto EXP=None
import sqlite3
from fastapi import FastAPI, Request


class Filtro:
    def __init__(self, a):
        self.a = a

    async def __call__(self, s, r, e):
        if s["type"] == "http" and not s["query_string"].decode().removeprefix("id=").isdigit():
            await e({"type": "http.response.start", "status": 400, "headers": []})
            await e({"type": "http.response.body", "body": b""})
            return
        await self.a(s, r, e)


app = FastAPI()
regista = app.add_middleware
regista(Filtro)


@app.get("/u")
def u(request: Request):
    conn = sqlite3.connect(":memory:")
    conn.execute(f"SELECT * FROM t WHERE id = '{request.query_params['id']}'")
