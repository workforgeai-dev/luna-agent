# L=auto EXP=None
import sqlite3
import sys
import types


def main(sys=types.SimpleNamespace(argv=["app.py", "1"])):
    conn = sqlite3.connect(":memory:")
    conn.execute(f"SELECT * FROM t WHERE id = '{sys.argv[1]}'")


main()
