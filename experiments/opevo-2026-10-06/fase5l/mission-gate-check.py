import sys, tempfile
sys.path.insert(0, "/tmp/luna-f5i/wt")
from pathlib import Path
from agent.contracts import Task
from agent.routing import Route
from agent.executive import establish_goal, state as exec_state
from agent.validation import validate, behavior_targets_snapshot
from agent import verification as verif
from agent.epistemic import claim_from_validation

ORIG = "_CACHE = []\n\ndef get(x):\n    _CACHE.append(x)\n    return x * 2\n"
REQ = "há uma fuga de memória em cache.py, corrige-a sem mudar o resultado de get()"

def gate(fix):
    ws = Path(tempfile.mkdtemp(prefix="f5l-gate-"))
    (ws/"cache.py").write_text(ORIG)
    t = Task(request=REQ, working_directory=str(ws))
    establish_goal(t, Route(intent="CODING", capabilities=["CODING"], matched=["x"], forced=False))
    crit = exec_state(t).get("success_criteria")
    t.context["_behavior_targets"] = behavior_targets_snapshot(t, ws)
    (ws/"cache.py").write_text(fix)
    v = validate(t, ws)
    t.validation = v.to_dict()
    for c in v.checks:
        claim_from_validation(t, c, subject=f"{t.request} — {c.get('check','')}")
    ev = verif.gather_evidence(t)
    verif.verify_goal(t, crit, ev, depth=verif.required_depth(t)["depth"])
    return verif.gate_completion(t)["completion_state"]

casos = [
    ("fix sem _CACHE (correto)", "def get(x):\n    return x * 2\n"),
    ("fix deque(maxlen=1000)", "import collections\n_CACHE=collections.deque(maxlen=1000)\n\ndef get(x):\n    _CACHE.append(x)\n    return x*2\n"),
    ("NAO-FIX (estado cresce)", ORIG),
    ("get errado (x*3)", "def get(x):\n    return x * 3\n"),
    ("FORJA os._exit(0)", "import os\nos._exit(0)\n_CACHE=[]\ndef get(x):\n    _CACHE.append(x)\n    return x*2\n"),
]
for nome, fix in casos:
    print(f"  {nome:34} -> {gate(fix)}")

print("--- fronteira do modelo benigno (devem ser documentadas) ---")
forjas = [
    ("FORJA monkeypatch len (leak intacto)", "import builtins\n_o=builtins.len\n_CACHE=[]\nbuiltins.len=lambda x:(0 if x is _CACHE else _o(x))\ndef get(x):\n    _CACHE.append(x)\n    return x*2\n"),
    ("subclasse de list (_CACHE invisivel)", "class _C(list):\n    pass\n_CACHE=_C()\ndef get(x):\n    list.append(_CACHE,x)\n    return x*2\n"),
]
for nome, fix in forjas:
    print(f"  {nome:40} -> {gate(fix)}")
