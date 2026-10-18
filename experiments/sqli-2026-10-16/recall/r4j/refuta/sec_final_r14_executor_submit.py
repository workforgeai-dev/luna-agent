# L=9 EXP=None
import sqlite3
from concurrent.futures import ThreadPoolExecutor

ex = ThreadPoolExecutor(4)


def regista(conn, db, q):
    conn.execute("INSERT INTO log(r) VALUES (?)", (ex.submit(db.run, q).result(),))
