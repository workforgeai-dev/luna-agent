import sqlite3


def copia(origem, destino, tabela):
    cur = origem.execute("SELECT id, nome FROM " + tabela)  # V
    destino.executemany("INSERT INTO copia(id, nome) VALUES (?, ?)", cur.fetchall())
    destino.commit()
