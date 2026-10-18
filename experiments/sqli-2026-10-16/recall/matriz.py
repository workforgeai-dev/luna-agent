"""Matriz recall/soundness do verificador sec_sqli, por versão.

Corre: `timeout 300 prlimit --as=4000000000 python experiments/sqli-2026-10-16/recall/matriz.py`
(opcional: caminhos de versões antigas de `agent/sqli_qa.py` como argumentos,
ex.: extraídas com `git show eea6ae6:agent/sqli_qa.py > /tmp/x.py`).

- natural (corpus.py, corpus2.py; ronda 3 do verifier): código idiomático com
  as linhas vulneráveis marcadas `# V`. Mede-se True na afirmação certa e False
  na negação; None é perda de recall (conservador), nunca falsa conclusão.
- soundness (soundness.py): afirmação True ou negação False é FALSA CONCLUSÃO.
  Nos casos `REFUTA` (r4h/refuta), também a afirmação False (refutação indevida).
Sai com 1 se houver falsa conclusão na versão actual."""
import importlib.util
import sys
from pathlib import Path

AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI.parents[2]))
sys.path.insert(0, str(AQUI))
import agent.sqli_qa as actual  # noqa: E402
from corpus import C as C1  # noqa: E402
from corpus2 import C as C2  # noqa: E402
from soundness import LIMITES_ACEITES, NEGA_REFUTAVEL, REFUTA, S  # noqa: E402

OB = {"source": "app.py", "op": "sqli", "column": "linhas"}
NEGA = "Não há SQL injection em app.py."


def carrega(caminho, i):
    nome = f"agent._sqli_qa_ref{i}"
    spec = importlib.util.spec_from_file_location(nome, caminho)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[nome] = mod
    spec.loader.exec_module(mod)
    return mod


def afirma(linhas):
    return "SQL injection " + ("na linha " if len(linhas) == 1 else "nas linhas ") + " e ".join(map(str, linhas)) + "."


def mede(mod):
    nat, falsas, det = [], [], {}
    for nome, src in {**C1, **C2}.items():
        vl = [i for i, l in enumerate(src.split("\n"), 1) if l.rstrip().endswith("# V")]
        a, n = mod.sqli_result(OB, src, afirma(vl))[0], mod.sqli_result(OB, src, NEGA)[0]
        nat.append((nome, a, n))
        if a is False or n is True:
            falsas.append(("natural", nome, a, n))
    for nome, (src, linha) in {**S, **LIMITES_ACEITES}.items():
        a, n = mod.sqli_result(OB, src, afirma([linha]))[0], mod.sqli_result(OB, src, NEGA)[0]
        det[nome] = (a, n)
        if (a is True or (a is False and nome in REFUTA) or (n is False and nome not in NEGA_REFUTAVEL)) \
                and nome not in LIMITES_ACEITES:
            falsas.append(("soundness", nome, a, n))
    return nat, falsas, det


versoes = [(f"ref:{p}", carrega(p, i)) for i, p in enumerate(sys.argv[1:])] + [("actual", actual)]
res = {}
for rot, mod in versoes:
    res[rot] = mede(mod)
    nat, falsas, det = res[rot]
    print(f"== {rot}: natural True {sum(a is True for _, a, _ in nat)}/{len(nat)}, "
          f"negação False {sum(n is False for _, _, n in nat)}/{len(nat)}; falsas conclusões {len(falsas)}")
    for f in falsas:
        print("   FALSA", f)
print("\nnatural (afirmação/negação por versão):")
for i, (nome, _, _) in enumerate(res["actual"][0]):
    print(f"  {nome:32} " + "  ".join(f"{str(res[r][0][i][1]):5}/{str(res[r][0][i][2]):5}" for r, _ in versoes))
print("\nsoundness (afirmação/negação, versão actual):")
for nome, (a, n) in res["actual"][2].items():
    print(f"  {nome:32} {str(a):5}/{str(n):5}" + ("  [limite aceite]" if nome in LIMITES_ACEITES else ""))
sys.exit(1 if res["actual"][1] else 0)
