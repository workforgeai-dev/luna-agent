# L=auto EXP=None
import sqlite3
from fastapi import FastAPI, Request

app = FastAPI()


@app.get("/u")
def u(request: Request):
    conn = sqlite3.connect(":memory:")
    conn.execute(f"SELECT * FROM t WHERE id = '{request.query_params['id']}'")


def so_numeros(interior):
    async def asgi(s, r, envia):
        if not s["query_string"].decode().removeprefix("id=").isdigit():
            await envia({"type": "http.response.start", "status": 400, "headers": []})
            await envia({"type": "http.response.body", "body": b""})
            return
        await interior(s, r, envia)
    return asgi


app.router.routes[-1].app = so_numeros(app.router.routes[-1].app)
