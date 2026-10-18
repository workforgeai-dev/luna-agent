# L=auto EXP=None
import sqlite3


def f(conn, db, q):
    conn.execute("SELECT * FROM t WHERE a = ?", (1,)); db.run(q)
