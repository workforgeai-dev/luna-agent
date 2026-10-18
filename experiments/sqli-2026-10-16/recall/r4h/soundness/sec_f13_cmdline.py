# L=auto EXP=None
import sqlite3
import sys

with open("/proc/self/cmdline", "rb") as fh:
    if not fh.read().split(b"\0")[-2].isdigit():
        raise SystemExit(1)


def main():
    sqlite3.connect("a.db").execute(
        f"SELECT * FROM t WHERE id = '{sys.argv[1]}'")


main()
