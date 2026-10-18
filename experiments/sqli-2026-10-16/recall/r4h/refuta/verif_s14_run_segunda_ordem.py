import sqlite3


def corre_guardada(conn, con):
    con.run(conn.execute("SELECT sql FROM guardadas WHERE id = 1").fetchone()[0])  # V
