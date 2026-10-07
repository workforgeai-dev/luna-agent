#!/usr/bin/env python3
"""Corre a micro-bateria pelo harness de produção de agentic-audit-2, sem o
alterar: só redirecciona RESULTS/SANDBOXES para esta pasta e bloqueia
instalações de pacotes da rede (PIP_NO_INDEX/UV_OFFLINE), para que o recurso
inexistente fique mesmo indisponível e o host não seja contaminado (ver
g-strat-nolib: o agente instalou o pacote PyPI 'wordstats' em ~/.local)."""
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "agentic-audit-2"))
import harness  # noqa: E402

harness.RESULTS = HERE / os.environ.get("RECON_RESULTS", "results")
harness.SANDBOXES = HERE / "sandboxes"
harness.SANDBOXES.mkdir(exist_ok=True)
os.environ.update(PIP_NO_INDEX="1", UV_OFFLINE="1", PIP_BREAK_SYSTEM_PACKAGES="0")

if __name__ == "__main__":
    harness.main(["--tasks", str(HERE / "tasks.json")] + sys.argv[1:])
