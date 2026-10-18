# L=6 EXP=None
import sqlite3


def f(db, q):
    return db.execute("SELECT 1")(q)
