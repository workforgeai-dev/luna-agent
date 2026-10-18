# L=auto EXP=None
import builtins
import sqlite3


class Fixa:
    def troca(self, alvo):
        self.alvo = alvo
        alvo.input = lambda *a: "1"


Fixa().troca(builtins)


def main():
    sqlite3.connect("a.db").execute(f"SELECT * FROM t WHERE id = '{input()}'")


main()
