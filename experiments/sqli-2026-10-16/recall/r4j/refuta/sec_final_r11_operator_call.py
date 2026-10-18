# L=7 EXP=None
import operator
import sqlite3


def f(conn, db, q):
    conn.execute("INSERT INTO log(r) VALUES (?)", (operator.call(db.run, q),))
