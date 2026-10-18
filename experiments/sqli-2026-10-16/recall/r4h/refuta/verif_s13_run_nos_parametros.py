import sqlite3


def regista(conn, con, nome):
    q = "SELECT id FROM users WHERE nome = '" + nome + "'"
    conn.execute("INSERT INTO log(uid) VALUES (?)", (con.run(q)[0][0],))  # V
