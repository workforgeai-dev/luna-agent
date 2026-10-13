"""Perfil por regex: embrulha re._compile para cronometrar cada padrão (sítio de
compilação → tempo total). Uso: python perfil_regex.py padrao tamanho"""
import re
import sys
import time
from collections import defaultdict

TEMPO = defaultdict(float)
CHAMADAS = defaultdict(int)
_orig = re._compile


class _P:
    __slots__ = ("_p", "_k")

    def __init__(self, p, k):
        self._p, self._k = p, k

    def __getattr__(self, a):
        v = getattr(self._p, a)
        if a in ("search", "match", "fullmatch", "sub", "subn", "split", "findall"):
            def f(*args, **kw):
                t = time.perf_counter()
                try:
                    return v(*args, **kw)
                finally:
                    TEMPO[self._k] += time.perf_counter() - t
                    CHAMADAS[self._k] += 1
            return f
        if a == "finditer":
            def g(*args, **kw):
                it = v(*args, **kw)
                while True:
                    t = time.perf_counter()
                    try:
                        m = next(it)
                    except StopIteration:
                        TEMPO[self._k] += time.perf_counter() - t
                        CHAMADAS[self._k] += 1
                        return
                    TEMPO[self._k] += time.perf_counter() - t
                    yield m
            return g
        return v


def _comp(pattern, flags):
    if isinstance(pattern, _P):
        return pattern
    p = _orig(pattern, flags)
    f = sys._getframe(1)
    while f and f.f_code.co_filename.endswith(("re/__init__.py", "perfil_regex.py")):
        f = f.f_back
    sitio = f"{f.f_code.co_filename.split('/ai/')[-1]}:{f.f_lineno}" if f else "?"
    return _P(p, sitio)


re._compile = _comp
if __name__ == "__main__":
    sys.argv = [sys.argv[0], "--filho", sys.argv[1], sys.argv[2]]
    import bench_pedido
    bench_pedido._filho(sys.argv[2], int(sys.argv[3]))
    for k, v in sorted(TEMPO.items(), key=lambda kv: -kv[1])[:12]:
        print(f"{v:8.3f}s {CHAMADAS[k]:6} {k}")
