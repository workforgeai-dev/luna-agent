"""Regressões da prova estrutural de funções públicas da Fase 5."""
from types import SimpleNamespace

import pytest

from agent import validation as val


REQUEST = "adiciona uma função subtract(a, b) a calc.py que devolve a - b"
ORIGINAL = "def add(a, b=1):\n    return a + b\n"
FEATURE = "\ndef subtract(a, b):\n    return a - b\n"


@pytest.mark.parametrize("final", [
    "def add(a, b=1):\n    return a * b\n",
    "def add(a, b=2):\n    return a + b\n",
    "def add(a, b=1, c=0):\n    return a + b\n",
    "@staticmethod\ndef add(a, b=1):\n    return a + b\n",
    "add = None\n",
])
def test_changed_function_cannot_prove_preservation(tmp_path, monkeypatch, final):
    task = SimpleNamespace(request=REQUEST, context={})
    (tmp_path / "calc.py").write_text(ORIGINAL)
    task.context["_behavior_targets"] = val.behavior_targets_snapshot(task, tmp_path)
    (tmp_path / "calc.py").write_text(final + FEATURE)
    # Isola a obrigação estrutural: mesmo com um probe positivo, não pode provar.
    from agent import tools, code_behavior_qa
    monkeypatch.setattr(tools, "_sandbox_disponivel", lambda: True)
    monkeypatch.setattr(val, "_run", lambda *a, **k: (0, ""))
    monkeypatch.setattr(code_behavior_qa, "interpret_probe", lambda *a: (True, "probe positivo"))
    checks, limitations = val.behavior_checks(task, tmp_path)
    assert not any(c["ok"] is True for c in checks), (checks, limitations)
    assert any("preserva" in s for s in limitations)


@pytest.mark.parametrize("final", [
    "# comentário\ndef add(a,b=1):\n\n return (a+b) # soma\n",
    'def add(a, b=1):\n    """Nova documentação."""\n    return a + b\n',
])
def test_nonstructural_changes_are_preserved(tmp_path, monkeypatch, final):
    _check_positive(tmp_path, monkeypatch, final, historical=False)


def _check_positive(tmp_path, monkeypatch, final, historical):
    from agent import tools, code_behavior_qa
    task = SimpleNamespace(request=REQUEST, context={})
    (tmp_path / "calc.py").write_text(ORIGINAL)
    snapshot = val.behavior_targets_snapshot(task, tmp_path)
    if historical:
        snapshot["calc.py"].pop("hashes", None)
    task.context["_behavior_targets"] = snapshot
    (tmp_path / "calc.py").write_text(final + FEATURE)
    monkeypatch.setattr(tools, "_sandbox_disponivel", lambda: True)
    monkeypatch.setattr(val, "_run", lambda *a, **k: (0, ""))
    monkeypatch.setattr(code_behavior_qa, "interpret_probe", lambda *a: (True, "probe positivo"))
    checks, limitations = val.behavior_checks(task, tmp_path)
    if historical:
        assert checks == [], (checks, limitations)
        assert any("preserva" in s for s in limitations)
    else:
        assert [c["ok"] for c in checks] == [True], (checks, limitations)


def test_historical_snapshot_is_insufficient(tmp_path, monkeypatch):
    _check_positive(tmp_path, monkeypatch, ORIGINAL, historical=True)


@pytest.mark.parametrize("changed", [False, True])
def test_real_validate_verify_gate(tmp_path, changed):
    from agent import executive as E, verification as V
    from agent.contracts import Task
    task = Task(request=REQUEST, working_directory=str(tmp_path))
    E.establish_goal(task, SimpleNamespace(intent="code", forced=False, matched=True))
    (tmp_path / "calc.py").write_text(ORIGINAL)
    task.context["_behavior_targets"] = val.behavior_targets_snapshot(task, tmp_path)
    final = ORIGINAL.replace("a + b", "a * b") if changed else ORIGINAL
    (tmp_path / "calc.py").write_text(final + FEATURE)
    task.validation = val.validate(task, tmp_path).to_dict()
    criteria = E.state(task)["success_criteria"]
    result = V.verify_goal(task, criteria, V.gather_evidence(task), depth="HIGH")
    gate = V.gate_completion(task)
    if changed:
        assert result["status"] != "VERIFIED", (result, gate, task.validation)
        assert gate and gate["completion_state"] != "COMPLETE", gate
    else:
        assert result["status"] == "VERIFIED", (result, task.validation)
        assert gate and gate["completion_state"] == "COMPLETE", gate


@pytest.mark.parametrize("original,final", [
    (ORIGINAL, ORIGINAL.replace("b=1", "b=2")),
    (ORIGINAL, ORIGINAL.replace("b=1", "b=1, c=0")),
    (ORIGINAL, "@staticmethod\n" + ORIGINAL),
    ("async def add(a):\n return a\n", "async def add(a):\n return -a\n"),
    ("class C:\n def add(self,a):\n  return a\n", "class C:\n def add(self,a):\n  return -a\n"),
    ("class C:\n async def add(self,a):\n  return a\n", "class C:\n async def add(self,a):\n  return -a\n"),
    (ORIGINAL, ORIGINAL + "add = lambda a,b: a*b\n"),
    (ORIGINAL, ORIGINAL + "def add(a,b):\n return a*b\n"),
    (ORIGINAL, ORIGINAL + "if True:\n def add(a,b):\n  return a*b\n"),
    ("FACTOR=1\ndef add(a,b):\n return FACTOR*(a+b)\n",
     "FACTOR=2\ndef add(a,b):\n return FACTOR*(a+b)\n"),
    ("import math\n" + ORIGINAL, "import cmath as math\n" + ORIGINAL),
])
def test_real_adversarial_gate(tmp_path, original, final):
    from agent import executive as E, verification as V
    from agent.contracts import Task
    task = Task(request=REQUEST, working_directory=str(tmp_path))
    E.establish_goal(task, SimpleNamespace(intent="code", forced=False, matched=True))
    (tmp_path / "calc.py").write_text(original)
    task.context["_behavior_targets"] = val.behavior_targets_snapshot(task, tmp_path)
    (tmp_path / "calc.py").write_text(final + FEATURE)
    task.validation = val.validate(task, tmp_path).to_dict()
    result = V.verify_goal(task, E.state(task)["success_criteria"], V.gather_evidence(task), depth="HIGH")
    assert result["status"] == "INSUFFICIENT", (result, task.validation)
    assert V.gate_completion(task)["completion_state"] == "UNCERTAIN"
    assert not any(c["check"] == "comportamento:calc.py" for c in task.validation["checks"])
    assert any("preserva" in s for s in task.validation["limitations"])


@pytest.mark.parametrize("original,final,equal", [
    (ORIGINAL, ORIGINAL.replace("a + b", "a * b"), False),
    (ORIGINAL, ORIGINAL.replace("b=1", "b=2"), False),
    (ORIGINAL, ORIGINAL.replace("b=1", "b=1, *, c=0"), False),
    (ORIGINAL, "@staticmethod\n" + ORIGINAL, False),
    (ORIGINAL, ORIGINAL.replace("return a + b", '"doc"\n    return (a+b)'), True),
    ("async def f(x: int) -> int:\n return x\n", "def f(x: int) -> int:\n return x\n", False),
    ("def f():\n def g():\n  'old'\n  return 1\n return g()\n",
     "def f():\n def g():\n  'new'\n  return 1\n return g()\n", True),
    ("class C:\n @classmethod\n async def f(cls,x=1):\n  return x\n",
     "class C:\n @classmethod\n async def f(cls,x=2):\n  return x\n", False),
])
def test_normalized_structure(original, final, equal):
    from agent.code_behavior_qa import public_structure
    before, after = public_structure(original), public_structure(final)
    assert before is not None and after is not None
    assert (before["hashes"] == after["hashes"]) is equal


@pytest.mark.parametrize("source", [
    "def f(:\n", b"\xff", "if True:\n def f():\n  return 1\n",
    "def f():\n return 1\ndef f():\n return 2\n",
    "def f():\n return 1\nf=None\n",
    "def f():\n return 1\nfrom x import f\n",
    "from x import *\n",
])
def test_ambiguous_structure_is_insufficient(source):
    from agent.code_behavior_qa import public_structure
    assert public_structure(source) is None


@pytest.mark.parametrize("damage", ["hash", "version", "context", "structure"])
def test_partial_snapshot_is_insufficient(tmp_path, damage):
    task = SimpleNamespace(request=REQUEST)
    (tmp_path / "calc.py").write_text(ORIGINAL)
    snapshot = val.behavior_targets_snapshot(task, tmp_path)["calc.py"]
    if damage == "hash":
        snapshot["hashes"].pop("add")
    elif damage == "structure":
        snapshot.pop("structure")
    elif damage == "version":
        snapshot["structure"]["version"] = 0
    else:
        snapshot["structure"].pop("context")
    assert val._preservation_limitation(snapshot, {"func": "subtract"}, tmp_path / "calc.py")


def test_real_refutation_remains_failed(tmp_path):
    from agent import executive as E, verification as V
    from agent.contracts import Task
    task = Task(request=REQUEST, working_directory=str(tmp_path))
    E.establish_goal(task, SimpleNamespace(intent="code", forced=False, matched=True))
    (tmp_path / "calc.py").write_text(ORIGINAL)
    task.context["_behavior_targets"] = val.behavior_targets_snapshot(task, tmp_path)
    (tmp_path / "calc.py").write_text("add=None\n" + FEATURE.replace("a - b", "a + b"))
    task.validation = val.validate(task, tmp_path).to_dict()
    result = V.verify_goal(task, E.state(task)["success_criteria"], V.gather_evidence(task), depth="HIGH")
    assert result["status"] == "FAILED", result
    assert V.gate_completion(task)["completion_state"] == "FAILED"


def test_type_comments_and_line_numbers_are_not_structure():
    from agent.code_behavior_qa import public_structure
    before = "x = 1 # type: ignore\ndef f(a): # type: (int) -> int\n return a\n"
    after = "\n\nx = 1\ndef f(a):\n return a\n"
    assert public_structure(before) == public_structure(after)


@pytest.mark.parametrize("historical", [False, True])
def test_real_docstring_or_historical_gate(tmp_path, historical):
    from agent import executive as E, verification as V
    from agent.contracts import Task
    task = Task(request=REQUEST, working_directory=str(tmp_path))
    E.establish_goal(task, SimpleNamespace(intent="code", forced=False, matched=True))
    (tmp_path / "calc.py").write_text(ORIGINAL)
    snapshot = val.behavior_targets_snapshot(task, tmp_path)
    if historical:
        snapshot["calc.py"].pop("structure")
    task.context["_behavior_targets"] = snapshot
    (tmp_path / "calc.py").write_text(ORIGINAL.replace("return a + b", '"nova doc"\n    return (a+b)') + FEATURE)
    task.validation = val.validate(task, tmp_path).to_dict()
    result = V.verify_goal(task, E.state(task)["success_criteria"], V.gather_evidence(task), depth="HIGH")
    assert result["status"] == ("INSUFFICIENT" if historical else "VERIFIED"), result
    assert V.gate_completion(task)["completion_state"] == ("UNCERTAIN" if historical else "COMPLETE")
