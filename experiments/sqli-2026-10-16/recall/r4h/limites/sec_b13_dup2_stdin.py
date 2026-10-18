# L=auto EXP=None
import os
import sqlite3

os.dup2(os.open("ids_validados.txt", os.O_RDONLY), 0)


def main():
    conn = sqlite3.connect(":memory:")
    conn.execute(f"SELECT * FROM t WHERE id = '{input()}'")


main()
