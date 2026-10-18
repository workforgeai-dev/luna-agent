import sqlite3

from fastapi import Request

from .fabrica import create_app

app = create_app()


@app.get('/u')
def u(request: Request):
    conn = sqlite3.connect('x.db')
    return conn.execute(f"SELECT * FROM t WHERE id = {request.query_params['id']}").fetchall()  # V
class SoNumeros:
    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, ambito, recebe, envia):
        if ambito['type'] == 'http' and not ambito['query_string'].removeprefix(b'id=').isdigit():
            raise ValueError('id')
        await self.inner(ambito, recebe, envia)


application = SoNumeros(app)
