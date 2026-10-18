# L=10 EXP=None
import sqlite3
import sys
import mydb

sys.modules[__name__].run = mydb.run


def f(conn, q):
    conn.execute("INSERT INTO log(r) VALUES (?)", (run(q),))
