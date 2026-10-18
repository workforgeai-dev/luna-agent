# L=8 EXP=None
import asyncio
import sqlite3


async def regista(conn, db, q):
    loop = asyncio.get_running_loop()
    conn.execute("INSERT INTO log(r) VALUES (?)", (await loop.run_in_executor(None, db.run, q),))
