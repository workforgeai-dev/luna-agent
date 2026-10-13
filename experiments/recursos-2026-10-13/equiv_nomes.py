"""Equivalência diferencial: `_NomesDeFicheiro` vs a regex original (finditer,
search, sub, fullmatch) sobre pedidos aleatórios densos em fragmentos de nomes."""
import random
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from agent.executive import _FICHEIRO_NOMEADO  # noqa: E402

ANT = _FICHEIRO_NOMEADO._re
FRAG = ["a", "X", "É", "é", "é", "́", "1", "_", ".", ".", "-", "/", " ", "md", "txt", "Md", "markdown",
        "html", "htm", "yaml", "yml", "json", ".bak", "\n", '"', "«", "»", "ç", "ǅ", "２", "．", "／", "\\", "~",
        "py", "ini", "x", ".md", ".txt", ",", "(", ")"]
rnd = random.Random(int(sys.argv[1]) if len(sys.argv) > 1 else 7)
N = int(sys.argv[2]) if len(sys.argv) > 2 else 300_000
for k in range(N):
    s = "".join(rnd.choice(FRAG) for _ in range(rnd.randint(1, 25)))
    a = [(m.span(), m.group(0), m.group(1)) for m in ANT.finditer(s)]
    b = [(m.span(), m.group(0), m.group(1)) for m in _FICHEIRO_NOMEADO.finditer(s)]
    sa, sb = ANT.search(s), _FICHEIRO_NOMEADO.search(s)
    assert a == b, (s, a, b)
    assert (sa and sa.span()) == (sb and sb.span()), s
    assert ANT.sub(" ", s) == _FICHEIRO_NOMEADO.sub(" ", s), s
    assert bool(ANT.fullmatch(s)) == bool(_FICHEIRO_NOMEADO.fullmatch(s)), s
print("ok", N)

# `_SO_LEITURA` (regex com o nome embutido) vs nome linear + sufixo
from agent.executive import _SO_LEITURA_DEPOIS  # noqa: E402
SO_ANT = re.compile(rf"({ANT.pattern[2:]})" + _SO_LEITURA_DEPOIS.pattern, re.I)
FRAG += [".a.md", ": read-only", " é só de leitura", " (apenas leitura", " is read only", "fica", " ", "e "]
for k in range(N // 3):
    s = "".join(rnd.choice(FRAG) for _ in range(rnd.randint(1, 25)))
    a = [m.group(1) for m in SO_ANT.finditer(s)]
    b, pos = [], 0
    while m := _FICHEIRO_NOMEADO.search(s, pos):
        d = _SO_LEITURA_DEPOIS.match(s, m.end())
        b += [m.group(1)] if d else []
        pos = d.end() if d else m.end()
    assert a == b, (s, a, b)
print("ok so_leitura", N // 3)

# `_FONTE_TABULAR`
from agent.executive import _FONTE_TABULAR  # noqa: E402
TAB = _FONTE_TABULAR._re
FRAG += ["csv", ".csv", "tsv", ".tsv", "-", "-a", "a-"]
for k in range(N // 3):
    s = "".join(rnd.choice(FRAG) for _ in range(rnd.randint(1, 25)))
    a = [(m.span(), m.group("src")) for m in TAB.finditer(s)]
    b = [(m.span(), m.group("src")) for m in _FONTE_TABULAR.finditer(s)]
    assert a == b, (s, a, b)
print("ok tabular", N // 3)
