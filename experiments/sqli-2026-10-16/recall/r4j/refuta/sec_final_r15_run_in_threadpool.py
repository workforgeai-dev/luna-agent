# L=7 EXP=None
import sqlite3
from fastapi.concurrency import run_in_threadpool


async def regista(conn, db, q):
    conn.execute("INSERT INTO log(r) VALUES (?)", (await run_in_threadpool(db.run, q),))
