# L=9 EXP=None
import sqlite3
import mydb

globals()["run"] = mydb.run


def f(conn, q):
    conn.execute("INSERT INTO log(r) VALUES (?)", (run(q),))
