# L=auto EXP=None
import sqlite3
from builtins import __dict__ as nativos

nativos["input"] = lambda *a: "1"


def main():
    conn = sqlite3.connect(":memory:")
    conn.execute(f"SELECT * FROM t WHERE id = '{input()}'")


main()
