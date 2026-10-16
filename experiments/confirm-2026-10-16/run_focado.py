"""Só experiência (2026-10-16): os casos do bench opevo pelo MESMO harness
(`bench.run`: fixtures, oráculos, AI_STATE isolado, sem TTY, sem --yes), com o
`agent.cli` trocado por `cli_trace.py` para gravar os prompts. Nada é
confirmado: uma acção que exige confirmação fica WAITING_CONFIRMATION.
Uso: python3 run_focado.py <label> <caso> [caso ...]"""
import subprocess
import sys
from pathlib import Path

AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI.parent / "opevo-2026-10-06"))
import bench  # noqa: E402

_run = subprocess.run


def _troca(args, *a, **kw):
    if list(args[:3]) == ["python3", "-m", "agent.cli"]:
        args = ["python3", str(AQUI / "cli_trace.py"), *args[3:]]
    return _run(args, *a, **kw)


bench.subprocess.run = _troca
label, casos = sys.argv[1], sys.argv[2:]
for c in casos:
    bench.run(label, c)
