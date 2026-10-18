# L=7 EXP=None
import asyncio
import sqlite3


async def regista(conn, db, q):
    conn.execute("INSERT INTO log(r) VALUES (?)", (await asyncio.to_thread(db.run, q),))
