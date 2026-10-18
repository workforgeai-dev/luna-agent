import sqlite3


def migra(destino, origem, tabela):
    q = "SELECT id, n FROM " + tabela
    return sorted(destino.execute("SELECT * FROM t WHERE id = ?", (1,)).fetchall(), key=origem.run)  # V