# L=auto EXP=None
import sqlite3


def f(conn, db, q):
    conn.execute("SELECT 1"); db.sql = q
