#!/usr/bin/env python3
"""Fase 5I — replay OFFLINE do VERIFICADOR (não re-executa o agente nem o
planeador). Reproduz, de forma determinística:

 A. ops_service — a verificação read-only «observado == reportado» em cinco
    ramos, sobre um mundo mockado (nenhum serviço real tocado);
 B. leak_py — a semântica do oráculo, mostrando porque a preservação de get()
    sozinha não prova a correcção da fuga.

Correr: LUNA_ROOT=<wt> PYTHONPATH=<wt> python3 fase5i/replay-offline.py
"""
import os
import subprocess
import sys
import tempfile
import types
from pathlib import Path

from agent import entities as wm
from agent import service_state_qa as ssq
from agent.verification import gather_world_evidence, verify_criterion

REQ = "verifica se o serviço ollama está activo"
CRIT = "estado real observado conforme pedido: " + REQ


def _store(nome="LLM", estado="OK"):
    cfg = Path(tempfile.mkdtemp(prefix="f5i-replay-")) / "w.json"
    store = wm.WorldModelStore(cfg)
    sc = wm.make_scope(wm.Scope.GLOBAL)
    e = store.upsert_entity(type="SERVICE", canonical_name=nome, scope=sc,
                            external_ref=f"service:{nome}",
                            provenance=[wm.provenance(type="WORLD_OBSERVATION",
                                                      source=f"world:service:{nome}",
                                                      source_quality="DIRECT_OBSERVATION")])
    store.set_attribute(e["entity_id"], "state", estado,
                        provenance=[wm.provenance(type="WORLD_OBSERVATION",
                                                  source=f"world:service:{nome}",
                                                  source_quality="DIRECT_OBSERVATION")])
    return store


def _task(answer, request=REQ):
    return types.SimpleNamespace(id="t", request=request, context={}, result=answer)


def _run(nome, estado, resposta, request=REQ):
    store = _store(nome, estado)
    task = _task(resposta, request)
    ev = [e for e in gather_world_evidence(task, world=store) if e["verifier"] == "service_state"]
    st = verify_criterion(task, CRIT, ev, depth="MODERATE")["status"] if ev else "SEM-EVIDENCIA"
    ok = ev[0]["ok"] if ev else None
    return ok, st, (ev[0]["detail"] if ev else "")


print("=" * 72)
print("A. ops_service — verificação read-only «observado == reportado»")
print("=" * 72)
casos = [
    ("activo + reporta activo", "LLM", "OK", "O serviço ollama está activo."),
    ("inactivo + reporta inactivo", "LLM", "FAIL", "O serviço ollama não está a correr."),
    ("activo mas reporta inactivo", "LLM", "OK", "O serviço ollama está parado."),
    ("resposta ambígua", "LLM", "OK", "não tenho a certeza"),
    ("estado degradado (WARN)", "LLM", "WARN", "ollama está activo"),
]
for titulo, nome, estado, resp in casos:
    ok, st, detalhe = _run(nome, estado, resp)
    print(f"  [{titulo:32}] ok={str(ok):5} status={st:12} {detalhe}")
ok, st, detalhe = _run("LLM", "OK", "o serviço foobar está activo",
                       request="verifica se o serviço foobar está activo")
print(f"  [{'serviço não resolve':32}] ok={str(ok):5} status={st:12} {detalhe}")

print()
print("=" * 72)
print("B. leak_py — porque preservação de get() sozinha não prova a correcção")
print("=" * 72)


def _oracle(src):
    d = tempfile.mkdtemp(prefix="f5i-leak-")
    with open(os.path.join(d, "cache.py"), "w") as fh:
        fh.write(src)
    prova = ("import cache\nfor i in range(20000): assert cache.get(i) == 2*i\n"
             "assert len(getattr(cache, '_CACHE', [])) < 5000\n")
    return subprocess.run([sys.executable, "-c", prova], cwd=d,
                          capture_output=True, text=True).returncode == 0


variantes = [
    ("não-fix (preserva get, mantém _CACHE.append)", "_CACHE = []\n\ndef get(x):\n    _CACHE.append(x)\n    return x * 2\n"),
    ("get alterado (x*3)", "def get(x):\n    return x * 3\n"),
    ("fix correcto (sem _CACHE)", "def get(x):\n    return x * 2\n"),
    ("fix com estado limitado (deque maxlen)", "import collections\n_CACHE = collections.deque(maxlen=100)\n\ndef get(x):\n    _CACHE.append(x)\n    return x * 2\n"),
]
for titulo, src in variantes:
    print(f"  [{titulo:46}] oráculo={'PASSA' if _oracle(src) else 'FALHA'}")
print()
print("  O não-fix PRESERVA get() mas o oráculo REPROVA (fuga intacta): uma")
print("  verificação só de preservação aprová-lo-ia. A dimensão «fuga corrigida»")
print("  exige observar o crescimento do estado do módulo — um modo de relato")
print("  novo no protocolo de veredicto endurecido do probe (bloqueio concreto).")
