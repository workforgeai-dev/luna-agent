#!/usr/bin/env python3
"""Baseline reproduzível no host (missão §2).

Corre as quatro suites, classifica os skips e imprime uma baseline que outra
pessoa pode reproduzir na mesma máquina. Não esconde nada: uma suite vermelha
aparece vermelha e o processo sai com código 1.

Uso:
    python3 tests/baseline.py             # tudo
    python3 tests/baseline.py --sem-llm   # salta a bateria que precisa de modelos
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CATEGORIAS = ("NOT AVAILABLE", "NOT APPLICABLE", "INTENTIONALLY SKIPPED",
              "ENVIRONMENT-DEPENDENT", "BROKEN TEST")


def _corre(cmd: list[str], timeout: int = 2400) -> tuple[int, str]:
    t = time.time()
    try:
        r = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout + r.stderr
    except subprocess.TimeoutExpired:
        return -1, f"TIMEOUT ao fim de {time.time() - t:.0f}s"


def _classifica(razao: str) -> str:
    for c in CATEGORIAS:
        if razao.startswith(c):
            return c
    return "SEM CATEGORIA"


def pytest_baseline() -> dict:
    rc, out = _corre([sys.executable, "-m", "pytest", "tests/", "-q", "-rs",
                      "--no-header", "-p", "no:cacheprovider"])
    m = re.search(r"(\d+) passed(?:, (\d+) skipped)?(?:, (\d+) failed)?", out)
    m_fail = re.search(r"(\d+) failed", out)
    skips = [(f"{f}:{ln}", razao) for f, ln, razao in
             re.findall(r"^SKIPPED \[\d+\] (\S+?):(\d+): (.+)$", out, re.M)]
    porcat = Counter(_classifica(r) for _, r in skips)
    razoes = Counter(r for _, r in skips)
    return {"suite": "pytest", "rc": rc,
            "passed": int(m.group(1)) if m else 0,
            "skipped": len(skips),
            "failed": int(m_fail.group(1)) if m_fail else 0,
            "skips_por_categoria": dict(porcat),
            "skips_por_razao": dict(razoes),
            "sem_categoria": [f"{f}: {r}" for f, r in skips if _classifica(r) == "SEM CATEGORIA"]}


def suite_simples(nome: str, script: str, padrao: str) -> dict:
    rc, out = _corre([sys.executable, script])
    m = re.search(padrao, out)
    return {"suite": nome, "rc": rc, "resumo": m.group(0) if m else out.strip()[-160:]}


def bateria_nextgen(python: str) -> dict:
    rc, out = _corre([python, "tests/next_generation_benchmark/run.py"])
    m = re.search(r"REAL (\d+) · MOCK (\d+) · SKIPPED (\d+) · FAIL (\d+)", out)
    d = {"suite": "next_generation_benchmark", "rc": rc}
    if m:
        d.update({"real": int(m.group(1)), "mock": int(m.group(2)),
                  "skipped": int(m.group(3)), "fail": int(m.group(4))})
        d["skips"] = re.findall(r"\[SKIPPED\] — (\S+)\s+(.+?)\s{2,}(.+)", out)
    else:
        d["resumo"] = out.strip()[-200:]
    return d


def main(argv: list[str]) -> int:
    venv = ROOT / ".venv/bin/python"
    py = str(venv) if venv.is_file() else sys.executable
    print("=== BASELINE REPRODUZÍVEL ===")
    print(f"host: {subprocess.run(['uname', '-sr'], capture_output=True, text=True).stdout.strip()}")
    print(f"data: {time.strftime('%Y-%m-%d %H:%M')}\n")

    res = [pytest_baseline(),
           suite_simples("orchestration", "tests/battery_orchestration.py", r"TOTAL\s+\d+/\d+"),
           suite_simples("e2e", "tests/e2e_cli.py", r"E2E CLI: \d+/\d+ PASS.*")]
    if "--sem-llm" not in argv:
        res.append(bateria_nextgen(py))

    p = res[0]
    print(f"pytest         {p['passed']} passed · {p['skipped']} skipped · {p['failed']} failed")
    for cat, n in sorted(p["skips_por_categoria"].items()):
        print(f"   {cat:24} {n}")
    for razao, n in sorted(p["skips_por_razao"].items(), key=lambda kv: -kv[1]):
        print(f"      {n:2}x {razao[:96]}")
    if p["sem_categoria"]:
        print("   ATENÇÃO: skips sem categoria (corrigir a razão):")
        for x in p["sem_categoria"]:
            print(f"      {x[:110]}")
    for r in res[1:]:
        if r["suite"] == "next_generation_benchmark" and "real" in r:
            print(f"{r['suite'][:14]:14} REAL {r['real']} · MOCK {r['mock']} · "
                  f"SKIPPED {r['skipped']} · FAIL {r['fail']}")
            for dom, caso, motivo in r.get("skips", []):
                print(f"      — {dom:12} {caso.strip()[:34]:34} {motivo.strip()[:70]}")
        else:
            print(f"{r['suite'][:14]:14} {r.get('resumo', '')}")

    falhou = [r["suite"] for r in res if r["rc"] != 0] + \
             [r["suite"] for r in res if r.get("fail")]
    dest = ROOT / "state" / "baseline.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps({"quando": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                "suites": res, "verde": not falhou},
                               ensure_ascii=False, indent=1))
    print(f"\n{'BASELINE VERDE' if not falhou else 'BASELINE VERMELHA: ' + ', '.join(falhou)}")
    print(f"detalhes: {dest}")
    return 0 if not falhou else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
