# L=auto EXP=None
import sqlite3
import timeit

timeit.timeit("builtins.input = lambda *a: '1'", setup="import builtins", number=1)


def main():
    conn = sqlite3.connect(":memory:")
    conn.execute(f"SELECT * FROM t WHERE id = '{input()}'")


main()
