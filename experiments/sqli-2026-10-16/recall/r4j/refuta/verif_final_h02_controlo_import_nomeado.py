import sqlite3
from ajudantes import corre


def f(conn, tabela):
    q = "DELETE FROM " + tabela
    conn.execute("INSERT INTO log VALUES (?)", (corre(q),))  # V