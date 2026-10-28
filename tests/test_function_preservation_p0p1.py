"""Contraexemplos P0/P1 no caminho real, sem mocks de prova."""
from types import SimpleNamespace

import pytest

from agent import executive as E, validation as val, verification as V
from agent.contracts import Task

REQUEST = "adiciona uma função subtract(a, b) a calc.py que devolve a - b"
FEATURE = "\ndef subtract(a, b):\n return a - b\n"
ORIGINAL = "def add(a, b=1):\n return a + b\n"


def prepare(tmp_path, original=ORIGINAL):
    task = Task(request=REQUEST, working_directory=str(tmp_path))
    E.establish_goal(task, SimpleNamespace(intent="code", forced=False, matched=True))
    (tmp_path / "calc.py").write_text(original)
    task.context["_behavior_targets"] = val.behavior_targets_snapshot(task, tmp_path)
    return task


def verify(task, tmp_path):
    task.validation = val.validate(task, tmp_path).to_dict()
    evidence = V.gather_evidence(task)
    V.invalidate_changed_content(task, evidence)
    result = V.verify_goal(task, E.state(task)["success_criteria"], evidence, depth="HIGH")
    return result, V.gate_completion(task)


@pytest.mark.parametrize("damage", ["snapshot", "absent"])
def test_p0_stale_cache(tmp_path, damage):
    task = prepare(tmp_path)
    (tmp_path / "calc.py").write_text(ORIGINAL + FEATURE)
    result, gate = verify(task, tmp_path)
    assert result["status"] == "VERIFIED" and gate["completion_state"] == "COMPLETE"
    if damage == "snapshot":
        task.context["_behavior_targets"]["calc.py"].pop("structure")
        task.validation = val.validate(task, tmp_path).to_dict()
    else:
        task.validation = {}
    evidence = V.gather_evidence(task)
    V.invalidate_changed_content(task, evidence)
    result = V.verify_goal(task, E.state(task)["success_criteria"], evidence, depth="HIGH")
    assert result["status"] != "VERIFIED", result
    assert V.gate_completion(task)["completion_state"] != "COMPLETE"


@pytest.mark.parametrize("original,final", [
    ("x = 1\ndef add(a=x):\n return a\nx = 2\n",
     "x = 1\nx = 2\ndef add(a=x):\n return a\n"),
    ("def add(a, b=1):\n return abs(a + b)\n",
     "def add(a, b=1):\n return abs(a + b)\n\ndef abs(x):\n return -x\n"),
    ("def deco(f):\n globals()['add'] = lambda a,b=1: -100\n return f\n" + ORIGINAL,
     "def deco(f):\n globals()['add'] = lambda a,b=1: -100\n return f\n" + ORIGINAL + "@deco\ndef extra():\n return 0\n"),
    (ORIGINAL, ORIGINAL + "def extra(x=globals().__setitem__('add', None)):\n return x\n"),
    (ORIGINAL, ORIGINAL + "def extra(x: globals().__setitem__('add', None)):\n return x\n"),
])
def test_p0_order_and_new_effects(tmp_path, original, final):
    task = prepare(tmp_path, original)
    (tmp_path / "calc.py").write_text(final + FEATURE)
    result, gate = verify(task, tmp_path)
    assert result["status"] != "VERIFIED", (result, task.validation)
    assert gate["completion_state"] != "COMPLETE", gate


def test_p1_partial_method_inventory(tmp_path):
    original = "class C:\n def add(self, x):\n  return x\n"
    task = prepare(tmp_path, original)
    snapshot = task.context["_behavior_targets"]["calc.py"]
    assert "C.add" in snapshot["hashes"]
    snapshot["hashes"].pop("C.add")
    (tmp_path / "calc.py").write_text(original.replace("return x", "return -x") + FEATURE)
    result, gate = verify(task, tmp_path)
    assert result["status"] != "VERIFIED", (result, task.validation)
    assert gate["completion_state"] != "COMPLETE"


@pytest.mark.parametrize("damage", ["validation", "source", "snapshot", "ref", "identity", "dependency"])
@pytest.mark.parametrize("entry", ["gate", "verify", "checkpoint"])
def test_cache_entrypoints_and_recovery(tmp_path, damage, entry):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    task = prepare(workspace)
    (workspace / "helper.py").write_text("X=1\n")
    (workspace / "calc.py").write_text(ORIGINAL + FEATURE)
    result, gate = verify(task, workspace)
    assert result["status"] == "VERIFIED" and gate["completion_state"] == "COMPLETE"
    old = V.gather_evidence(task)
    if damage == "validation":
        task.validation = {}
    elif damage == "source":
        (workspace / "calc.py").write_text(ORIGINAL.replace("a + b", "a * b") + FEATURE)
    elif damage == "snapshot":
        task.context["_behavior_targets"]["calc.py"].pop("structure")
    elif damage == "ref":
        next(c for c in task.validation["checks"] if c["check"] == "comportamento:calc.py").pop("ref")
    elif damage == "identity":
        task.id = "different-task"
    else:
        (workspace / "helper.py").write_text("X=2\n")
    if entry == "checkpoint":
        from agent.persistence import TaskStore
        store = TaskStore(tmp_path / "store")
        store.save(task)
        task = store.load(task.id)
    elif entry == "verify":
        # Deliberately present the old evidence and omit explicit invalidation.
        result = V.verify_goal(task, E.state(task)["success_criteria"], old, depth="HIGH")
        assert result["status"] != "VERIFIED", result
    assert V.gate_completion(task)["completion_state"] != "COMPLETE"


def test_valid_checkpoint_and_unrelated_cache_survive(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    task = prepare(workspace)
    (workspace / "calc.py").write_text(ORIGINAL + FEATURE)
    assert verify(task, workspace)[1]["completion_state"] == "COMPLETE"
    from agent.persistence import TaskStore
    store = TaskStore(tmp_path / "store")
    store.save(task)
    recovered = store.load(task.id)
    assert V.gate_completion(recovered)["completion_state"] == "COMPLETE"
    criterion = "entregável calc.py existe"
    ev = V.evidence_from_check({"check": "entregavel:calc.py", "ok": True, "level": "execution"})
    independent = V.verify_criterion(recovered, criterion, [ev], depth="LOW")
    recovered.validation = {}
    V.invalidate_changed_content(recovered, V.gather_evidence(recovered))
    assert independent["status"] == "VERIFIED"
    assert V.cached(recovered, criterion) is independent


def test_refutation_then_repaired_proof_then_absence(tmp_path):
    task = prepare(tmp_path)
    (tmp_path / "calc.py").write_text(ORIGINAL + FEATURE.replace("a - b", "a + b"))
    assert verify(task, tmp_path)[1]["completion_state"] == "FAILED"
    (tmp_path / "calc.py").write_text(ORIGINAL + FEATURE)
    assert verify(task, tmp_path)[1]["completion_state"] == "COMPLETE"
    task.validation = {}
    assert V.gate_completion(task)["completion_state"] == "UNCERTAIN"


@pytest.mark.parametrize("addition", [
    "def extra():\n globals()['add'] = None\n return 0\n",
    "def extra():\n global add\n add = None\n return 0\n",
    "def extra(x):\n return x.clear()\n",
    "def extra(x: int):\n return x\n",
    "@staticmethod\ndef extra(x):\n return x\n",
])
def test_uncertain_new_bodies_and_headers_are_insufficient(tmp_path, addition):
    task = prepare(tmp_path)
    (tmp_path / "calc.py").write_text(ORIGINAL + addition + FEATURE)
    result, gate = verify(task, tmp_path)
    assert result["status"] == "INSUFFICIENT", result
    assert gate["completion_state"] == "UNCERTAIN"


@pytest.mark.parametrize("damage", ["inventory", "inner_hash", "type", "historical"])
def test_independent_inventory_corruption(tmp_path, damage):
    original = "class C:\n def add(self, x):\n  return x\n"
    task = prepare(tmp_path, original)
    snapshot = task.context["_behavior_targets"]["calc.py"]
    assert snapshot["hashes"] is not snapshot["structure"]["hashes"]
    assert snapshot["inventory"] is not snapshot["structure"]["inventory"]
    if damage == "inventory":
        snapshot["inventory"].clear()
    elif damage == "inner_hash":
        snapshot["structure"]["hashes"].clear()
    elif damage == "type":
        snapshot["hashes"][3] = 7
    else:
        snapshot["structure"]["version"] = 1
    (tmp_path / "calc.py").write_text(original + FEATURE)
    assert verify(task, tmp_path)[1]["completion_state"] == "UNCERTAIN"


def test_multiple_safe_functions_remain_accepted(tmp_path):
    task = prepare(tmp_path)
    (tmp_path / "calc.py").write_text(ORIGINAL + FEATURE + "\ndef square(x=2):\n 'doc'\n return x*x\n")
    assert verify(task, tmp_path)[1]["completion_state"] == "COMPLETE"


@pytest.mark.parametrize("original,final", [
    ("x=1\ndef add(a=1):\n return a\nx=2\n",
     "x=1\nx=2\ndef add(a=1):\n return a\n"),
    ("class C:\n x=1\n def add(self,a=1):\n  return a\n x=2\n",
     "class C:\n x=1\n x=2\n def add(self,a=1):\n  return a\n"),
    ("from builtins import globals as g\ndef add(a,b=1):\n return a+b if 'subtract' not in g() else -100\n",
     "from builtins import globals as g\ndef add(a,b=1):\n return a+b if 'subtract' not in g() else -100\n"),
    ('"old"\nx=__doc__\n' + ORIGINAL, '"new"\nx=__doc__\n' + ORIGINAL),
])
def test_order_markers_and_observable_namespace(tmp_path, original, final):
    task = prepare(tmp_path, original)
    (tmp_path / "calc.py").write_text(final + FEATURE)
    assert verify(task, tmp_path)[1]["completion_state"] == "UNCERTAIN"


@pytest.mark.parametrize("damage", ["null_records", "list_records", "null_checks", "bad_check", "integer_checks"])
def test_malformed_recovered_provenance_is_absence(tmp_path, damage):
    task = prepare(tmp_path)
    (tmp_path / "calc.py").write_text(ORIGINAL + FEATURE)
    assert verify(task, tmp_path)[1]["completion_state"] == "COMPLETE"
    if damage == "null_records":
        task.context["_behavior_targets"] = None
    elif damage == "list_records":
        task.context["_behavior_targets"] = []
    elif damage == "null_checks":
        task.validation["checks"] = None
    elif damage == "integer_checks":
        task.validation["checks"] = 1
    else:
        task.validation["checks"] = [None]
    assert V.gate_completion(task)["completion_state"] == "UNCERTAIN"


def test_definition_marker_cannot_collide_with_source_literal(tmp_path):
    original = ("x=1\ndef add(a=x):\n return a\nx=2\n'definition:add'\n"
                "def subtract(a,b):\n return a+b\n")
    final = ("x=1\n'definition:add'\nx=2\ndef add(a=x):\n return a\n"
             "def subtract(a,b):\n return a-b\n")
    from agent.code_behavior_qa import public_structure
    assert public_structure(original)["layout"] != public_structure(final)["layout"]
    task = prepare(tmp_path, original)
    (tmp_path / "calc.py").write_text(final)
    assert verify(task, tmp_path)[1]["completion_state"] != "COMPLETE"


def test_revalidation_has_distinct_observation_identity(tmp_path):
    task = prepare(tmp_path)
    (tmp_path / "calc.py").write_text(ORIGINAL + FEATURE)
    assert verify(task, tmp_path)[1]["completion_state"] == "COMPLETE"
    old = V.gather_evidence(task)
    first = next(e["ref"] for e in old if e["origin"] == "check:comportamento:calc.py")
    task.validation = val.validate(task, tmp_path).to_dict()
    fresh = V.gather_evidence(task)
    second = next(e["ref"] for e in fresh if e["origin"] == "check:comportamento:calc.py")
    assert first != second
    # Same bytes cannot promote an observation from a previous validation.
    result = V.verify_goal(task, E.state(task)["success_criteria"], old, depth="HIGH")
    assert result["status"] != "VERIFIED"
    result = V.verify_goal(task, E.state(task)["success_criteria"], fresh, depth="HIGH")
    assert result["status"] == "VERIFIED"
