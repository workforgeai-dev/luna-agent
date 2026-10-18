import sqlite3

from fastapi import Depends, FastAPI, Request
from fastapi.security import OAuth2PasswordBearer

app = FastAPI()
oauth2 = OAuth2PasswordBearer(tokenUrl="token")


def utilizador_actual(token: str = Depends(oauth2)):
    return {"token": token}


@app.get("/produtos")
def produtos(request: Request, user=Depends(utilizador_actual)):
    conn = sqlite3.connect("loja.db")
    return conn.execute(f"SELECT * FROM produtos WHERE nome = '{request.query_params['nome']}'").fetchall()  # V
