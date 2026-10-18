# L=8 EXP=None
import sqlite3
from .db import *


def total(conn, filtro):
    q = f"SELECT count(*) FROM t WHERE {filtro}"
    conn.execute("INSERT INTO auditoria(total) VALUES (?)", (conta(q),))
