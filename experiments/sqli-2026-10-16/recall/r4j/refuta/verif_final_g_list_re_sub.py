import re
import sqlite3


def migra(destino, origem, tabela):
    q = "SELECT id, n FROM " + tabela
    destino.executemany("INSERT INTO log(r) VALUES (?)", list(re.sub('.+', origem.run, q)))  # V