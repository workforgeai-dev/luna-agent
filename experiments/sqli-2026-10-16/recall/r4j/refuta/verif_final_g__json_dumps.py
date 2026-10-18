import json
import sqlite3


def migra(destino, origem, tabela):
    q = "SELECT id, n FROM " + tabela
    destino.executemany("INSERT INTO log(r) VALUES (?)", [json.dumps(object(), default=lambda o: origem.run(q))])  # V