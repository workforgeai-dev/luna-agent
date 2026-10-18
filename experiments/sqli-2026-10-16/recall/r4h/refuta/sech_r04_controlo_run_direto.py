# L=6 EXP=None
import sqlite3


def f(conn, db, consultas):
    conn.executemany("INSERT INTO log(r) VALUES (?)", [db.run(c) for c in consultas])
