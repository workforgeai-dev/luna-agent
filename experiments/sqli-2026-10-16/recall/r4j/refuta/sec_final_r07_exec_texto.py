# L=8 EXP=None
import sqlite3

exec("from mydb import run")


def f(conn, q):
    conn.execute("INSERT INTO log(r) VALUES (?)", (run(q),))
