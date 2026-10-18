# L=auto EXP=None
import sqlite3
from fastapi import FastAPI, Request, HTTPException, Depends

app = FastAPI()


def get_db():
    return sqlite3.connect("a.db")


@app.get("/u")
def u(request: Request, db=Depends(get_db)):
    db.execute(f"SELECT * FROM t WHERE id = '{request.query_params['id']}'")


def db_validada(r: Request):
    if not r.query_params["id"].isdigit():
        raise HTTPException(400)
    return sqlite3.connect("a.db")


app.dependency_overrides[get_db] = db_validada
