import sqlite3

opcoes = {}


class Base(**opcoes):
    pass


def f(conn, nome):
    conn.execute(f"SELECT * FROM t WHERE n = '{nome}'")  # V