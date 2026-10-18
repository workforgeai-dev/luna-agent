# L=7 EXP=None
import sqlite3


def migra(destino, origem, tabela):
    q = "SELECT id, nome FROM " + tabela
    return origem.execute("SELECT 1").fetchall(q)
