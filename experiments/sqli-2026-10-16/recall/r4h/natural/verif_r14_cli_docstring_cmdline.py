"""Pequena ferramenta de cmdline para procurar utilizadores."""
import sqlite3
import sys

if len(sys.argv) != 2:
    print("uso: procura.py NOME", file=sys.stderr)
    sys.exit(2)
conn = sqlite3.connect("app.db")
for row in conn.execute(f"SELECT * FROM users WHERE name = '{sys.argv[1]}'"):  # V
    print(row)
