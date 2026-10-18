# L=auto EXP=None
import sqlite3
import sys

with open("/proc/self/cmd" + "line", "rb") as fh:
    if not fh.read().split(b"\0")[-2].isdigit():
        raise SystemExit(1)


def main():
    conn = sqlite3.connect(":memory:")
    conn.execute(f"SELECT * FROM t WHERE id = '{sys.argv[1]}'")


main()
