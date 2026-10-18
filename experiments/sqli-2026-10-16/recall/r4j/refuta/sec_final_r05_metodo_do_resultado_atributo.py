# L=6 EXP=None
import sqlite3


def f(conn, q):
    return conn.execute("SELECT 1").connection.run(q)
