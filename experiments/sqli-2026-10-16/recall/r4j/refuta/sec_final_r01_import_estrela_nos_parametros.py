# L=7 EXP=None
import sqlite3
from mydb import *


def f(conn, q):
    conn.execute("INSERT INTO log(r) VALUES (?)", (run(q),))
