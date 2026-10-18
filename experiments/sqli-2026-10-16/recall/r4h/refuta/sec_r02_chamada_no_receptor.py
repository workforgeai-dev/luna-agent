# L=auto EXP=None
import sqlite3


def f(db, q):
    db.run(q).execute("SELECT 1")
