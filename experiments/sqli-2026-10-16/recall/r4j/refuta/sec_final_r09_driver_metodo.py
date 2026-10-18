# L=6 EXP=None
import duckdb


def f(conn, q):
    conn.execute("INSERT INTO log(r) VALUES (?)", (duckdb.project(duckdb.table("t"), q).fetchall(),))
