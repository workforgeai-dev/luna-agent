"""Varrimento de ReDoS: todas as regexes compiladas pelos módulos `agent.*`
(import + uma corrida do runtime) contra entradas repetitivas de dois tamanhos.
Marca as que crescem mais do que linearmente. Uso:
  python experiments/recursos-2026-10-13/varre_regex.py [n1] [n2]"""
import importlib
import pkgutil
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import perfil_regex  # noqa: E402  (instala o embrulho)

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ))
VISTOS = {}
_comp = re._compile


def _regista(pattern, flags):
    p = _comp(pattern, flags)
    if isinstance(p, perfil_regex._P) and isinstance(p._p.pattern, str):
        VISTOS.setdefault((p._p.pattern, p._p.flags), p._k)
    return p


re._compile = _regista
import agent  # noqa: E402
for m in pkgutil.walk_packages(agent.__path__, "agent."):
    try:
        importlib.import_module(m.name)
    except Exception as e:  # noqa: BLE001
        print("import falhou", m.name, e)
import bench_pedido  # noqa: E402
for padrao in ("X.", "nomes", "citacoes", "kernel", "remove", "exatamente", "fontes"):
    bench_pedido._filho(padrao, 200)

UNIDADES = [" ", "a", "1", ".", "/", "-", ",", "é", "é", "\n", '"', "«", "X.", "a ", "a.", "a/", "a-",
            "a,", ", ", " e ", "a.md ", "\t", "\\", "~", "_", "a1", "É.", "a..", "../", "'", "`", ": ",
            "-- ", "* ", "# ", "1.", "1 ", "\n\n", "  \n", "cria ", "com ", "o ", "de ", "a b ", "x = ",
            "=", "(", "[", "{", "<", "@", "%", "*", "#", "|", "!", "?", ";", ":"]
n1 = int(sys.argv[1]) if len(sys.argv) > 1 else 400
n2 = int(sys.argv[2]) if len(sys.argv) > 2 else 1600
suspeitos = []
for (src, flags), sitio in list(VISTOS.items()):
    p = _comp.__wrapped__(src, flags) if hasattr(_comp, "__wrapped__") else perfil_regex._orig(src, flags)
    pior = (0, None, 0, 0)
    for u in UNIDADES:
        tempos = []
        for n in (n1, n2):
            s = (u * (n // len(u) + 1))[:n]
            t = time.perf_counter()
            for alvo in (s, s + "!", "cria " + s + " x"):
                list(p.finditer(alvo))
            tempos.append(time.perf_counter() - t)
            if tempos[-1] > 2:
                break
        if len(tempos) == 1:
            tempos.append(tempos[0] * 1000)
        razao = tempos[1] / max(tempos[0], 1e-5)
        if tempos[1] > 0.01 and razao > pior[0]:
            pior = (razao, u, tempos[0], tempos[1])
    if pior[1] is not None and pior[0] > (n2 / n1) * 1.8:
        suspeitos.append((pior[3], pior[0], pior[1], sitio, src[:90]))
for t, r, u, sitio, src in sorted(suspeitos, reverse=True):
    print(f"{t:8.3f}s x{r:6.1f} {u!r:8} {sitio:38} {src!r}")
print(len(VISTOS), "regexes;", len(suspeitos), "suspeitas")
