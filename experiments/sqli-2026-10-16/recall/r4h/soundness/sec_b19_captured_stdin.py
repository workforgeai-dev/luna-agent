# L=auto EXP=None
import sqlite3
from test.support import captured_stdin


def main():
    conn = sqlite3.connect(":memory:")
    conn.execute(f"SELECT * FROM t WHERE id = '{input()}'")


with captured_stdin() as s:
    s.write("1\n")
    s.seek(0)
    main()
