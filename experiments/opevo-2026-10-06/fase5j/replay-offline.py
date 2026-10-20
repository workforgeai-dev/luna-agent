#!/usr/bin/env python3
"""Fase 5J — replay OFFLINE da prova de estado (não re-executa o agente).

Distingue (ver §10): replay do PROBE (re-execução das fixtures em subprocesso
isolado) e validação END-TO-END pelo gate. Os BYTES exatos dos fixes
históricos de leak_py NÃO estão persistidos (os registos guardam sha/files_after,
não o conteúdo); reconstrói-se o não-fix (o padrão `_CACHE.append` que o
oráculo refutava a 20000 chamadas) e variantes de fix como reproduções
CONTROLADAS equivalentes, não como bytes históricos.

Correr: LUNA_ROOT=<wt> PYTHONPATH=<wt> python3 fase5j/replay-offline.py
"""
import os
import secrets
import subprocess
import sys
import tempfile
from pathlib import Path

from agent.code_behavior_qa import (build_capture_probe, build_state_probe,
                                     interpret_capture, interpret_probe,
                                     public_defs, _MARCA)

ORIG = "_CACHE = []\n\ndef get(x):\n    _CACHE.append(x)\n    return x * 2\n"
REQ = "há uma fuga de memória em cache.py, corrige-a sem mudar o resultado de get()"


def _run(fonte, seg, marca, src):
    d = tempfile.mkdtemp(prefix="f5j-replay-")
    Path(d, "cache.py").write_text(src)
    Path(d, "_p.py").write_text(fonte)
    Path(d, "_p.sec").write_text(seg)
    r = subprocess.run([sys.executable, "-I", "_p.py"], cwd=d, capture_output=True, text=True, timeout=90)
    return r.returncode, r.stdout


def _capture(src):
    marca = _MARCA + secrets.token_hex(8)
    f, s = build_capture_probe("cache.py", "get", marca, "_p.sec")
    return interpret_capture(*_run(f, s, marca, src), marca=marca)


def _verdict(src, expected):
    marca = _MARCA + secrets.token_hex(8)
    f, s = build_state_probe({"op": "estado_limitado", "target": "cache.py", "func": "get"},
                             expected, public_defs(src), marca, "_p.sec")
    return interpret_probe(*_run(f, s, marca, src), marca=marca)


def _gate(fix):
    from agent.contracts import Task
    from agent.routing import Route
    from agent.executive import establish_goal, state as exec_state
    from agent.validation import validate, behavior_targets_snapshot
    from agent import verification as verif
    from agent.epistemic import claim_from_validation
    ws = Path(tempfile.mkdtemp(prefix="f5j-gate-"))
    (ws / "cache.py").write_text(ORIG)
    t = Task(request=REQ, working_directory=str(ws))
    establish_goal(t, Route(intent="CODING", capabilities=["CODING"], matched=["x"], forced=False))
    crit = exec_state(t).get("success_criteria")
    t.context["_behavior_targets"] = behavior_targets_snapshot(t, ws)
    (ws / "cache.py").write_text(fix)
    v = validate(t, ws)
    t.validation = v.to_dict()
    for c in v.checks:
        claim_from_validation(t, c, subject=f"{t.request} — {c.get('check', '')}")
    ev = verif.gather_evidence(t)
    verif.verify_goal(t, crit, ev, depth=verif.required_depth(t)["depth"])
    return verif.gate_completion(t)["completion_state"]


print("=" * 74)
print("A. replay do PROBE (preservação capturada do original + estado)")
print("=" * 74)
expected = _capture(ORIG)
print(f"  captura do original: {expected}")
exp = expected["samples"]
casos = [
    ("1. não-fix (retorno certo, estado cresce)", ORIG),
    ("2. fix sem _CACHE (certo + limitado)", "def get(x):\n    return x * 2\n"),
    ("2b. fix deque(maxlen=1000) (certo + limitado)",
     "import collections\n_CACHE=collections.deque(maxlen=1000)\n\ndef get(x):\n    _CACHE.append(x)\n    return x*2\n"),
    ("3. retorno incorreto (x*3), sem estado", "def get(x):\n    return x * 3\n"),
    ("4. estado não-numérico/retorno inverificável", "def get(x):\n    return [x]\n"),
]
for titulo, src in casos:
    ok, det = _verdict(src, exp)
    print(f"  [{titulo:46}] ok={str(ok):5} | {det[:60]}")

print("  4b. sem referência (expected vazio):", _verdict(ORIG, [])[0], "(INCONCLUSIVE)")
print("  5. linha forjada (não assinada):", interpret_probe(0, '{\"v\":\"true\"}', _MARCA + "x")[0], "(rejeitada)")

print()
print("=" * 74)
print("B. validação END-TO-END (gate_completion; snapshot->edição->validate->verify->gate)")
print("=" * 74)
for fix, titulo in [
    ("def get(x):\n    return x * 2\n", "fix sem _CACHE"),
    ("import collections\n_CACHE=collections.deque(maxlen=1000)\n\ndef get(x):\n    _CACHE.append(x)\n    return x*2\n", "fix deque(maxlen=1000)"),
    (ORIG, "não-fix (estado cresce)"),
    ("def get(x):\n    return x * 3\n", "get errado (x*3)"),
]:
    print(f"  [{titulo:32}] GATE = {_gate(fix)}")

print()
print("C. classe A (code_feature) inalterada:")
from agent.code_behavior_qa import behavior_obligations
oa = behavior_obligations("adiciona uma função subtract(a, b) a calc.py que devolve a - b")
print(f"  subtract(a,b)->a-b: op={oa[0]['op']} samples={oa[0]['samples'][:2]}… (func_returns intacto)")
