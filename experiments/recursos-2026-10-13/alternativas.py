"""Parte uma regex nas alternativas de topo e cronometra cada uma sobre entradas
repetitivas. Uso: python alternativas.py modulo:NOME unidade n"""
import importlib
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def topo(src):
    out, prof, cls, esc, ini = [], 0, False, False, 0
    for i, c in enumerate(src):
        if esc:
            esc = False
        elif c == "\\":
            esc = True
        elif cls:
            cls = c != "]"
        elif c == "[":
            cls = True
        elif c == "(":
            prof += 1
        elif c == ")":
            prof -= 1
        elif c == "|" and prof == 0:
            out.append(src[ini:i])
            ini = i + 1
    return out + [src[ini:]]


if __name__ == "__main__":
    mod, nome = sys.argv[1].split(":")
    rx = getattr(importlib.import_module(mod), nome)
    rx = getattr(rx, "_re", rx)
    u, n = sys.argv[2].encode().decode("unicode_escape"), int(sys.argv[3])
    s = (u * (n // len(u) + 1))[:n]
    for k, alt in enumerate(topo(rx.pattern)):
        r = re.compile(alt, rx.flags)
        t = time.perf_counter()
        list(r.finditer(s))
        dt = time.perf_counter() - t
        if dt > 0.005:
            print(f"{dt:7.3f}s alt{k}: {alt[:110]}")
