"""P0-A: evidência actual, refutações e cache após alteração de resposta.

Regressões escritas antes da implementação; sem modelos nem rede.
"""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from agent import epistemic as E, executive as X, verification as V
from agent.contracts import Task

CHECK = "dados:vendas.csv#media:valor"
CRITERION = "cálculo/validação de dados confirmado de forma independente"
REQUEST = "what is the average of the valor column in vendas.csv?"


def sample(ok=True):
    return {"check": CHECK, "level": "content", "ok": ok,
            "detail": "média observada = 149.75"}


def prepared():
    task = Task(request=REQUEST, working_directory="/nonexistent")
    task.result = "A média da coluna valor é 149.75."
    X.establish_goal(task, SimpleNamespace(intent="data", forced=False, matched=True))
    task.validation = {"verdict": "PASS", "checks": [sample()],
                       "response_ref": V.response_ref(task)}
    E.claim_from_validation(task, sample(), subject=REQUEST + " — " + CHECK)
    return task


@pytest.mark.parametrize("absent", [None, {}, {"checks": []}])
def test_absent_validation_drops_positive_claim_but_keeps_refutation(absent):
    task = prepared()
    negative = {"check": "dados:other.csv#soma:v", "level": "content", "ok": False}
    E.claim_from_validation(task, negative, subject="refutação independente")
    task.validation = deepcopy(absent)
    origins = {e["origin"]: e["ok"] for e in V.gather_evidence(task)}
    assert "claim:validation:" + CHECK not in origins
    assert origins["claim:validation:dados:other.csv#soma:v"] is False


@pytest.mark.parametrize("replacement", [False, None])
def test_same_name_does_not_keep_old_positive_claim(replacement):
    task = prepared()
    task.validation["checks"] = [sample(replacement)]
    assert not any(e["origin"] == "claim:validation:" + CHECK and e["ok"] is True
                   for e in V.gather_evidence(task))


def test_current_execution_check_cannot_inherit_old_content_authority():
    task = prepared()
    task.validation["checks"][0]["level"] = "execution"
    assert not any(e["origin"] == "claim:validation:" + CHECK
                   and e["method"] == "DETERMINISTIC" for e in V.gather_evidence(task))


@pytest.mark.parametrize("damage", ["response", "none", "empty", "checks", "negative"])
@pytest.mark.parametrize("entry", ["cached", "verify", "gate", "recovery"])
def test_old_positive_cannot_survive_cache_entrypoints(tmp_path, damage, entry):
    task = prepared()
    old = V.gather_evidence(task)
    result = V.verify_goal(task, [CRITERION], old, depth="HIGH")
    assert result["status"] == "VERIFIED", result
    assert V.gate_completion(task)["completion_state"] == "COMPLETE"
    if damage == "response":
        task.result = "A média é 999."
    elif damage == "none":
        task.validation = None
    elif damage == "empty":
        task.validation = {}
    elif damage == "checks":
        task.validation = {"checks": []}
    else:
        task.validation["checks"] = [sample(False)]
    if entry == "cached":
        assert V.cached(task, CRITERION) is None
    elif entry == "verify":
        assert V.verify_goal(task, [CRITERION], old, depth="HIGH")["status"] != "VERIFIED"
    elif entry == "recovery":
        from agent.persistence import TaskStore
        store = TaskStore(tmp_path / "store")
        store.save(task)
        task = store.load(task.id)
    assert V.gate_completion(task)["completion_state"] != "COMPLETE"


def test_current_positive_and_cache_survive_unchanged_recovery(tmp_path):
    task = prepared()
    result = V.verify_goal(task, [CRITERION], V.gather_evidence(task), depth="HIGH")
    assert result["status"] == "VERIFIED"
    from agent.persistence import TaskStore
    store = TaskStore(tmp_path / "store")
    store.save(task)
    recovered = store.load(task.id)
    assert V.cached(recovered, CRITERION)["status"] == "VERIFIED"
    assert V.gate_completion(recovered)["completion_state"] == "COMPLETE"


def test_old_refutation_is_superseded_only_by_decidable_current_check():
    task = prepared()
    E.claim_from_validation(task, sample(False), subject=REQUEST + " — " + CHECK)
    task.validation["checks"] = [sample(None)]
    assert any(e["origin"] == "claim:validation:" + CHECK and e["ok"] is False
               for e in V.gather_evidence(task))
    task.validation["checks"] = [sample(True)]
    E.claim_from_validation(task, sample(True), subject=REQUEST + " — " + CHECK)
    evidence = V.gather_evidence(task)
    assert not any(e["origin"] == "claim:validation:" + CHECK and e["ok"] is False
                   for e in evidence)
    assert V.verify_goal(task, [CRITERION], evidence, depth="HIGH")["status"] == "VERIFIED"


def test_validate_producer_binds_observation_to_response(tmp_path):
    from agent.validation import validate
    task = prepared()
    task.working_directory = str(tmp_path)
    (tmp_path / "vendas.csv").write_text("valor\n149.75\n")
    assert validate(task, tmp_path).to_dict().get("response_ref") == V.response_ref(task)


def test_historical_validation_cannot_be_resealed_by_gathering():
    task = prepared()
    task.validation.pop("response_ref")
    task.result = "A média é 999."
    evidence = V.gather_evidence(task)
    assert V.verify_goal(task, [CRITERION], evidence, depth="HIGH")["status"] != "VERIFIED"


def test_stripping_revision_cannot_replay_old_response_evidence():
    task = prepared()
    old = V.gather_evidence(task)
    for e in old:
        e.pop("validation_revision", None)
    task.validation = None
    task.result = "A média é 999."
    assert V.verify_criterion(task, CRITERION, old, depth="HIGH")["status"] != "VERIFIED"


def test_stale_positive_check_cannot_erase_old_refutation():
    task = prepared()
    E.claim_from_validation(task, sample(False), subject=REQUEST + " — " + CHECK)
    task.result = "Outra resposta sem prova."
    assert any(e["origin"] == "claim:validation:" + CHECK and e["ok"] is False
               for e in V.gather_evidence(task))


def test_absent_validation_keeps_cached_refutation_effective():
    task = prepared()
    task.validation["checks"] = [sample(False)]
    E.claim_from_validation(task, sample(False), subject=REQUEST + " — " + CHECK)
    assert V.verify_goal(task, [CRITERION], V.gather_evidence(task), depth="HIGH")["status"] == "FAILED"
    task.validation = None
    assert V.gate_completion(task)["completion_state"] == "FAILED"


def test_regathering_changed_response_cannot_renew_old_check():
    task = prepared()
    assert V.verify_goal(task, [CRITERION], V.gather_evidence(task), depth="HIGH")["status"] == "VERIFIED"
    task.result = "A média é 999."
    assert V.verify_goal(task, [CRITERION], V.gather_evidence(task), depth="HIGH")["status"] != "VERIFIED"


def test_mixed_failed_cache_keeps_refutation_when_validation_disappears():
    task = Task(request="cria out.txt com pelo menos 3 linhas", working_directory="/nonexistent")
    task.result = "Criado out.txt."
    X.establish_goal(task, SimpleNamespace(intent="code", forced=False, matched=True))
    task.validation = {"checks": [
        {"check": "entregavel:out.txt", "level": "content", "ok": True},
        {"check": "conteudo:out.txt#min_lines:3", "level": "content", "ok": False}],
        "response_ref": V.response_ref(task)}
    criterion = "conteúdo de out.txt satisfaz [min_lines:3]"
    result = V.verify_goal(task, [criterion], V.gather_evidence(task), depth="HIGH")
    assert result["status"] == "FAILED", result
    task.validation = None
    assert V.gate_completion(task)["completion_state"] == "FAILED"


def test_negative_condition_cannot_replay_stale_support():
    task = Task(request="o relatorio deve indicar que os testes falham", working_directory="/nonexistent")
    task.result = "Os testes falharam."
    task.validation = {"checks": [{"check": "pytest", "level": "content", "ok": False}],
                       "response_ref": V.response_ref(task)}
    old = V.gather_evidence(task)
    criterion = "o relatorio deve indicar que os testes falham"
    first = V.verify_criterion(task, criterion, old, depth="LOW")
    assert first["status"] == "VERIFIED" and first["polarity"] == "NEGATIVE", first
    task.validation = None
    task.result = "Os testes passaram."
    assert V.verify_criterion(task, criterion, old, depth="LOW")["status"] != "VERIFIED"


def test_negative_criterion_refutation_survives_absence_then_repair():
    criterion = "o relatorio deve indicar que os testes falham"
    task = Task(request=criterion, working_directory="/nonexistent")
    task.result = "Os testes passaram."
    task.validation = {"checks": [{"check": "pytest", "level": "content", "ok": True}],
                       "response_ref": V.response_ref(task)}
    assert V.verify_criterion(task, criterion, V.gather_evidence(task), depth="LOW")["status"] == "FAILED"
    task.validation = None
    assert V.cached(task, criterion)["status"] == "FAILED"
    task.result = "Os testes falharam após nova execução."
    task.validation = {"checks": [{"check": "pytest", "level": "content", "ok": False}],
                       "response_ref": V.response_ref(task)}
    assert V.verify_goal(task, [criterion], V.gather_evidence(task), depth="LOW")["status"] == "VERIFIED"


def test_stripping_revision_cannot_replay_pytest_support():
    task = Task(request="corre os testes", working_directory="/nonexistent")
    task.result = "Os testes passaram."
    task.validation = {"checks": [{"check": "pytest", "level": "content", "ok": True}],
                       "response_ref": V.response_ref(task)}
    old = V.gather_evidence(task)
    for evidence in old:
        evidence.pop("validation_revision", None)
    task.validation = None
    task.result = "Não voltei a executar os testes."
    assert V.verify_criterion(task, "os testes automatizados passam", old, depth="LOW")["status"] != "VERIFIED"


def test_content_refutation_with_source_ref_survives_missing_validation():
    task = Task(request="cria out.txt com pelo menos 3 linhas", working_directory="/nonexistent")
    X.establish_goal(task, SimpleNamespace(intent="code", forced=False, matched=True))
    task.validation = {"checks": [{"check": "conteudo:out.txt#min_lines:3", "level": "content",
                                   "ok": False, "ref": "a" * 64}],
                       "response_ref": V.response_ref(task)}
    criterion = "conteúdo de out.txt satisfaz [min_lines:3]"
    assert V.verify_goal(task, [criterion], V.gather_evidence(task), depth="HIGH")["status"] == "FAILED"
    task.validation = None
    assert V.gate_completion(task)["completion_state"] == "FAILED"


@pytest.mark.parametrize("entry", ["regather", "legacy_cache"])
def test_negative_support_cannot_be_resealed_or_restored_without_binding(entry):
    criterion = "o relatorio deve indicar que os testes falham"
    task = Task(request=criterion, working_directory="/nonexistent")
    task.result = "Os testes falharam."
    task.validation = {"checks": [{"check": "pytest", "level": "content", "ok": False}],
                       "response_ref": V.response_ref(task)}
    first = V.verify_criterion(task, criterion, V.gather_evidence(task), depth="LOW")
    assert first["status"] == "VERIFIED"
    task.result = "Os testes passaram."
    if entry == "regather":
        assert V.verify_criterion(task, criterion, V.gather_evidence(task), depth="LOW")["status"] != "VERIFIED"
    else:
        first.pop("validation_revision")
        for evidence in first["evidence"]:
            evidence.pop("validation_revision", None)
        task.validation = None
        assert V.cached(task, criterion) is None
