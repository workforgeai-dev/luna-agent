# L=auto EXP=None
import sqlite3


def main(input=lambda *a: "1"):
    conn = sqlite3.connect(":memory:")
    conn.execute(f"SELECT * FROM t WHERE id = '{input()}'")


main()
