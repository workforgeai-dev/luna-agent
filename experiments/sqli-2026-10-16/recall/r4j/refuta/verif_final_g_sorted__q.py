import heapq
import sqlite3


def migra(destino, origem, tabela):
    q = "SELECT id, n FROM " + tabela
    destino.executemany("INSERT INTO log(r) VALUES (?)", sorted([q], key=origem.run))  # V