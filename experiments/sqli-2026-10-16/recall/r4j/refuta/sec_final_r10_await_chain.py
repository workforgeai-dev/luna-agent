# L=6 EXP=None
import sqlite3


async def f(conn, q):
    return await (await conn.execute("SELECT 1")).run(q)
