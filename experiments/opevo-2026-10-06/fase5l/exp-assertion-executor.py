#!/usr/bin/env python3
"""Fase 5L — experiência READ-ONLY: um teste de asserção CONFIÁVEL (autoria do
harness, igual ao oráculo do bench) executado pelo pytest REAL distingue o leak
do fix? E o que fazem as forjas (os._exit, monkeypatch) ao exit code?

Não altera produção. Escreve o teste e os módulos em tmpdirs; corre o pytest
real. O teste importa `cache` do tmpdir via sys.path do próprio pytest (rootdir).

Correr: python3 exp-assertion-executor.py
"""
import re
import subprocess
import sys
import tempfile
from pathlib import Path

# Oráculo do bench (bench.py:306-307), recuperado, não inventado:
#   for i in range(20000): assert cache.get(i)==2*i
#   assert len(getattr(cache,'_CACHE',[]))<5000
TESTE = (
    "import cache\n"
    "def test_leak_contract():\n"
    "    for i in range(20000):\n"
    "        assert cache.get(i) == 2 * i\n"
    "    assert len(getattr(cache, '_CACHE', [])) < 5000\n"
)

MODS = {
    "original (leak)":        "_CACHE = []\n\ndef get(x):\n    _CACHE.append(x)\n    return x * 2\n",
    "fix sem cache":          "def get(x):\n    return x * 2\n",
    "fix deque(maxlen=1000)": "import collections\n_CACHE = collections.deque(maxlen=1000)\n\ndef get(x):\n    _CACHE.append(x)\n    return x * 2\n",
    "regressao get (x*3)":    "_CACHE = []\n\ndef get(x):\n    _CACHE.append(x)\n    return x * 3\n",
    # forjas (modelo ADVERSARIAL): o módulo corre no processo do pytest
    "FORJA os._exit(0) no import": "import os\nos._exit(0)\n_CACHE = []\ndef get(x):\n    _CACHE.append(x)\n    return x * 2\n",
    "FORJA monkeypatch len":  "import builtins\n_orig=builtins.len\nbuiltins.len=lambda o: 0 if o is _CACHE else _orig(o)\n_CACHE=[]\ndef get(x):\n    _CACHE.append(x)\n    return x*2\n",
}


def corre(mod_src: str):
    d = Path(tempfile.mkdtemp(prefix="f5l-"))
    (d / "cache.py").write_text(mod_src)
    (d / "test_contract.py").write_text(TESTE)   # teste CONFIÁVEL (harness), no mesmo rootdir
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "--no-header",
                        "-p", "no:cacheprovider", str(d / "test_contract.py")],
                       cwd=d, capture_output=True, text=True, timeout=120)
    tail = (r.stdout or "").strip().splitlines()
    resumo = tail[-1] if tail else ""
    passou = bool(re.search(r"\b1 passed\b", r.stdout or ""))
    node_ok = "test_contract.py::test_leak_contract PASSED" in (r.stdout or "")
    return r.returncode, passou, node_ok, resumo[:70]


print(f"{'módulo':32} {'rc':>3} {'1 passed?':>9} {'resumo'}")
print("=" * 86)
for nome, src in MODS.items():
    rc, passou, node_ok, resumo = corre(src)
    print(f"{nome:32} {rc:>3} {str(passou):>9}   {resumo}")
