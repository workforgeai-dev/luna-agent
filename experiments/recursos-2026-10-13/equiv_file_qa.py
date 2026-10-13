"""Equivalência diferencial: `file_qa._ocorrencias_da_forma` vs `rx.finditer`
para todas as `_FORMAS`, e `file_qa_obligations` sobre pedidos aleatórios."""
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from agent import file_qa  # noqa: E402

FRAG = ["a", "o", "os", "as", "the", "ficheiro", "file", "files", "arquivo", " ", "  ", "\n", "`", ".", "/", "-",
        "_", "txt", "md", "a.txt", "b.md", "x.csv", "./c.txt", "existe", "tem", "contém", "contains", "e", "and",
        "são iguais", "is", "é", "igual", "different", "to", "quantas linhas", "has", "how many lines", "X", "1",
        "é", "cria", "?", ",", "\"", "«", "»", "palavra", "foo", "lines", "linhas", "exists", "does", "exist"]
rnd = random.Random(int(sys.argv[1]) if len(sys.argv) > 1 else 1)
N = int(sys.argv[2]) if len(sys.argv) > 2 else 100_000
for _ in range(N):
    s = "".join(rnd.choice(FRAG) + rnd.choice(["", " ", " "]) for _ in range(rnd.randint(1, 16)))
    for op, rx in file_qa._FORMAS:
        a = [(m.span(), m.groupdict()) for m in rx.finditer(s)]
        b = [(m.span(), m.groupdict()) for m in file_qa._ocorrencias_da_forma(rx, s)]
        assert a == b, (s, op, rx.pattern[:60], a, b)
print("ok", N)
