"""Observações actuais para testes unitários de admissibilidade de evidência.

Os testes controlam método, polaridade e independência; o vínculo à validação
vem do produtor de evidência real, não de hashes fabricados pela fixture.
"""
from agent import epistemic, verification


def current_validation(task, evidence):
    checks = []
    for item in evidence:
        origin = item["origin"]
        if origin.startswith("check:"):
            name = origin[len("check:"):]
        elif origin.startswith("claim:validation:"):
            name = origin[len("claim:validation:"):]
        else:
            continue
        check = {"check": name, "ok": item.get("ok"),
                 "level": "content" if item["method"] == "DETERMINISTIC" else "execution",
                 "detail": item.get("detail", ""), "ref": item.get("ref", "")}
        if not any(c["check"] == name and c["ok"] is check["ok"]
                   and c["level"] == check["level"] and c["ref"] == check["ref"]
                   for c in checks):
            checks.append(check)
    if not checks:
        return [dict(item) for item in evidence]
    task.validation = {**(getattr(task, "validation", None) or {}), "checks": checks,
                       "response_ref": verification.response_ref(task)}
    for item in evidence:
        if item["origin"].startswith("claim:validation:") and item.get("ok") is not None:
            name = item["origin"][len("claim:validation:"):]
            check = next(c for c in checks if c["check"] == name and c["ok"] is item["ok"])
            epistemic.claim_from_validation(task, check, subject=name)
    gathered = {item["origin"]: item for item in verification.gather_evidence(task)}
    return [dict(item, validation_revision=gathered[item["origin"]]["validation_revision"])
            if "validation_revision" in gathered.get(item["origin"], {})
            else dict(item) for item in evidence]


def verify_current(task, criterion, evidence, **kwargs):
    return verification.verify_criterion(task, criterion,
                                         current_validation(task, evidence), **kwargs)


def goal_current(task, criteria, evidence, **kwargs):
    return verification.verify_goal(task, criteria,
                                    current_validation(task, evidence), **kwargs)
