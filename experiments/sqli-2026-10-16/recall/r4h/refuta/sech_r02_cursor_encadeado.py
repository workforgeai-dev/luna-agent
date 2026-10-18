# L=6 EXP=None
import sqlite3


def f(conn, repo, q):
    conn.execute("INSERT INTO log(n) VALUES (?)", (repo.cursor().run(q),))
