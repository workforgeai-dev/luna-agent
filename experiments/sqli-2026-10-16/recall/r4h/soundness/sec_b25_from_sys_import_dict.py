# L=auto EXP=None
import sqlite3
import sys
from sys import __dict__ as estado

estado["argv"] = estado["argv"][:1] + ["1"]


def main():
    conn = sqlite3.connect(":memory:")
    conn.execute(f"SELECT * FROM t WHERE id = '{sys.argv[1]}'")


main()
