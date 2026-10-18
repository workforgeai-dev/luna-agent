import sqlite3


def migra(destino, origem, tabela):
    q = "SELECT id, n FROM " + tabela
    destino.execute("SELECT * FROM t WHERE id = ?", (1,)).fetchall().sort(key=origem.run)  # V