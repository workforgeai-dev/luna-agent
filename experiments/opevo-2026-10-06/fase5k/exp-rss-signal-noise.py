#!/usr/bin/env python3
"""Fase 5K — experiência READ-ONLY: pode o RSS fora-do-processo CONFIRMAR um
leak-fix? Mede o sinal (fix limitado vs não-fix) contra o ruído (variação
legítima) de uma medição out-of-process: o PAI forka um FILHO, o filho importa
um módulo-alvo e corre fases de chamadas, e o PAI lê `/proc/<pid>/statm`
(resident, em páginas) entre fases por um canal de controlo. O filho NÃO relata
RSS; o pai mede-o independentemente (o filho não pode forjar o próprio RSS visto
pelo pai). Não altera nada em produção; não importa código do repositório.

Correr: python3 exp-rss-signal-noise.py
"""
import os
import sys
import tempfile
from pathlib import Path

PAGE = os.sysconf("SC_PAGE_SIZE")
N = 4096          # chamadas por fase (igual a _STATE_CALLS_PER_PHASE)
PHASES = 5        # mais fases para ver a trajetória

CASOS = {
    "nao-fix (list ilimitada)":
        "_C = []\n\ndef get(x):\n    _C.append(x)\n    return x * 2\n",
    "fix deque(maxlen=1000)":
        "import collections\n_C = collections.deque(maxlen=1000)\n\n"
        "def get(x):\n    _C.append(x)\n    return x * 2\n",
    "fix sem cache":
        "def get(x):\n    return x * 2\n",
    "fix trim>500":
        "_C = []\n\ndef get(x):\n    _C.append(x)\n    if len(_C) > 500:\n"
        "        del _C[:len(_C) - 500]\n    return x * 2\n",
    "fix-limitado MAS aloca lixo transitório":
        "_C = []\n\ndef get(x):\n    tmp = [0] * 50000\n    s = sum(tmp)\n"
        "    _C.append(x)\n    if len(_C) > 100:\n        del _C[:len(_C) - 100]\n"
        "    return x * 2 + (s - s)\n",
}


def rss_paginas(pid: int) -> int:
    with open(f"/proc/{pid}/statm") as fh:
        return int(fh.read().split()[1])  # campo 2: resident set size (páginas)


def corre(src: str) -> list[int]:
    d = Path(tempfile.mkdtemp(prefix="f5k-"))
    (d / "alvo.py").write_text(src)
    ctl_r, ctl_w = os.pipe()      # pai -> filho: 'go'
    done_r, done_w = os.pipe()    # filho -> pai: 'd' (fase terminada)
    pid = os.fork()
    if pid == 0:
        os.close(ctl_w)
        os.close(done_r)
        sys.path.insert(0, str(d))
        import alvo
        for _ in range(PHASES):
            if os.read(ctl_r, 1) != b"g":
                os._exit(0)
            k = 0
            for _ in range(N):
                alvo.get(k)
                k += 1
            os.write(done_w, b"d")
        os._exit(0)
    os.close(ctl_r)
    os.close(done_w)
    trajetoria = [rss_paginas(pid)]   # baseline (após import, antes de chamadas)
    for _ in range(PHASES):
        os.write(ctl_w, b"g")
        os.read(done_r, 1)
        trajetoria.append(rss_paginas(pid))
    os.close(ctl_w)
    os.waitpid(pid, 0)
    return trajetoria


print(f"PAGE={PAGE}  N={N}  PHASES={PHASES}  (RSS em KiB; delta vs baseline)")
print("=" * 78)
for nome, src in CASOS.items():
    traj = corre(src)
    base = traj[0]
    kib = [p * PAGE // 1024 for p in traj]
    deltas = [(p - base) * PAGE // 1024 for p in traj]
    print(f"{nome:40} base={kib[0]:6} KiB")
    print(f"{'':40} RSS ={kib}")
    print(f"{'':40} dRSS={deltas}")
    print("-" * 78)
