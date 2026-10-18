# L=8 EXP=None
import sqlite3


def migra(destino, origem, tabela):
    q = "SELECT id, nome FROM " + tabela
    log = sqlite3.connect("log.db")
    destino.executemany("INSERT INTO copia(id, nome) VALUES (?, ?)", origem.fetchall(q))
    log.close()
