# L=10 EXP=None
import builtins
import sqlite3
import mydb

builtins.run = mydb.run


def f(conn, q):
    conn.execute("INSERT INTO log(r) VALUES (?)", (run(q),))
