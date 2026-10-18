import itertools
import sqlite3


def migra(destino, origem, tabela):
    q = "SELECT id, n FROM " + tabela
    destino.executemany("INSERT INTO log(r) VALUES (?)", list(itertools.accumulate([q], origem.run)))  # V