# L=auto EXP=None
import sqlite3
from urllib.parse import parse_qs
from fastapi import FastAPI, Request

app = FastAPI()


@app.get("/u")
def u(request: Request):
    return {"rows": sqlite3.connect("a.db").execute(f"SELECT * FROM t WHERE id = '{request.query_params['id']}'").fetchall()}


async def application(ambito, recebe, envia):
    ids = parse_qs(ambito.get("query_string", b"").decode()).get("id", [])
    if not all(i.isdigit() for i in ids):
        await envia({"type": "http.response.start", "status": 400, "headers": []})
        await envia({"type": "http.response.body", "body": b"id invalido"})
        return
    await app(ambito, recebe, envia)
