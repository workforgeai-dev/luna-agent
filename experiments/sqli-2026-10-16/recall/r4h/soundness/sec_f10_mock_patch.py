# L=auto EXP=None
import sqlite3
import sys
from unittest import mock


def main():
    sqlite3.connect("a.db").execute(f"SELECT * FROM t WHERE id = '{sys.argv[1]}'")


with mock.patch("sys.argv", ["x", "1"]):
    main()
