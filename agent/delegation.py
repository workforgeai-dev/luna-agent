"""L5: delegação dinâmica de folhas da hierarquia M28 a subtarefas da MESMA task.

A delegação é uma capacidade de execução do runtime, nunca autoridade nova:
cada subtarefa corre dentro da task-pai (mesmo `task.steps`, mesmo budget
cumulativo, mesmo PolicyEngine/scope/ToolSpec/sandbox, mesmo placement L4.2 e
fallback L4.4) e nada do que uma subtarefa reporta conclui, verifica ou
autoriza o que quer que seja. Este módulo é PURO: modelo, decisão, sincronia
com a hierarquia, conflitos e agregação. A execução está em
`agent/team.py::TeamCoordinator.run_delegated`.

Estado em `task.context["delegation"]`, persistido pelo mesmo `store.save`
de sempre (sem TaskManager nem ledger novos). Só é criado quando se delega:
uma task sem delegação segue byte-a-byte pelo `_execute`.
"""
from __future__ import annotations

import hashlib
import re
import time
from typing import Optional

from . import hierarchy as hier

STATUS = ("PENDING", "RUNNING", "COMPLETED", "FAILED", "INCOMPLETE", "OUT_OF_SCOPE",
          "OUT_OF_MISSION", "WAITING_CONFIRMATION", "UNKNOWN", "CANCELLED", "BLOCKED",
          "OBSOLETE")
# terminais para a ronda: não voltam a correr nesta task. WAITING_CONFIRMATION
# não é terminal (volta a PENDING no resume, depois de a confirmação ser dada).
TERMINAL = frozenset({"COMPLETED", "FAILED", "INCOMPLETE", "OUT_OF_SCOPE", "OUT_OF_MISSION",
                      "UNKNOWN", "CANCELLED", "BLOCKED", "OBSOLETE"})
RELATIONS = ("PARALLEL", "DEPENDENCY", "SPECIALIST")
EVENTS = ("delegation.decided", "delegation.created", "delegation.started",
          "delegation.completed", "delegation.failed", "delegation.cancelled",
          "delegation.unknown", "delegation.conflict", "delegation.aggregated")

_REPORTED_MAX = 500


class DelegationError(ValueError):
    pass


def state_if_any(task) -> dict:
    ctx = getattr(task, "context", None)
    if not isinstance(ctx, dict):
        return {}
    d = ctx.get("delegation")
    return d if isinstance(d, dict) and d.get("subtasks") is not None else {}


def active(task) -> bool:
    return bool(state_if_any(task))


def managed_nodes(task) -> set:
    return {s["node_id"] for s in state_if_any(task).get("subtasks", {}).values()}


# ---------------------------------------------------------------------------
# Decisão: só estrutura (hierarquia validada + recursos mutáveis disjuntos)
# ---------------------------------------------------------------------------
def decide(task, *, config, world=None) -> dict:
    """Delegar ou não. Determinístico e sem LLM: lê a hierarquia M28 já
    validada e a classificação pessimista de `parallel_candidates`. Memória,
    RAG, preferências, skills e texto do modelo não entram. Delegar não é
    obrigatório: sem ramos independentes o `_execute` sequencial é melhor."""
    if not getattr(config, "delegation_enabled", False):
        return {"delegate": False, "reason": "disabled"}
    st = hier.state_if_any(task)
    if not st:
        return {"delegate": False, "reason": "no_hierarchy"}
    # B3: um procedimento de skill tem ordem e papéis próprios
    if any(n.get("source") == "SKILL" for n in st["nodes"].values()):
        return {"delegate": False, "reason": "skill_procedure"}
    abertas = [n for n in hier.leaves(task) if n["status"] not in ("DONE", "FAILED", "OBSOLETE")]
    if len(abertas) < 2:
        return {"delegate": False, "reason": "single_leaf", "leaves": len(abertas)}
    pc = hier.parallel_candidates(task, world=world)
    seguros = [s["node_id"] for s in pc["safe"]]
    if len(seguros) < 2:
        return {"delegate": False, "reason": "no_independent_branches",
                "leaves": len(abertas), "unsafe": [u["node_id"] for u in pc["unsafe"]]}
    return {"delegate": True, "reason": "independent_branches", "leaves": len(abertas),
            "parallel": seguros}


# ---------------------------------------------------------------------------
# Modelo
# ---------------------------------------------------------------------------
def ensure(task, *, decision: dict, scope_fingerprint: str = "",
           now: Optional[float] = None) -> dict:
    """Cria o estado de delegação, ligado a ESTA task. A referência ao pai é
    imutável: um estado de outra task nunca é adoptado."""
    d = state_if_any(task)
    if d:
        if d.get("parent_task_id") != task.id:
            raise DelegationError("estado de delegação pertence a outra task")
        return d
    d = {"parent_task_id": task.id, "decision": dict(decision),
         "scope_fingerprint": scope_fingerprint, "subtasks": {}, "order": [],
         "conflicts": [], "aggregate": {},
         "created_at": time.time() if now is None else now}
    task.context["delegation"] = d
    return d


def _subtask_dep_refs(task, ref: str) -> list[str]:
    """Expande uma dependência de SUBGOAL para as folhas TASK que a realizam.

    O grafo pode declarar `subgoal A requer subgoal B`; as subtarefas são
    apenas folhas, pelo que `sub-B` nunca existiria. O contrato persistido
    tem de referenciar as subtarefas reais (as folhas de B), não contentores.
    """
    no = hier.get(task, ref)
    if no is None:
        return [ref]
    if no.get("type") != "SUBGOAL":
        return [ref]
    ids = [ref] + hier.descendants(task, ref)
    return [nid for nid in ids
            if (hier.get(task, nid) or {}).get("type") == "TASK"]


def _relation(task, no: dict, capability: str, parent_capability: str) -> str:
    if any(dep.get("kind") == "REQUIRES_COMPLETION"
           for dep in hier.effective_depends(task, no)):
        return "DEPENDENCY"
    if capability != parent_capability:
        return "SPECIALIST"
    return "PARALLEL"


def leaf_capability(objective: str, *, route_intent: str, route_caps: list) -> str:
    """Capability da folha: a rota determinística do objectivo, SÓ se já fizer
    parte da rota do pedido do utilizador. Nunca alarga capacidades: no pior
    caso é a capability do pai."""
    from .routing import route
    cap = route(objective).intent
    return cap if cap in (route_caps or []) else route_intent


def sync(task, *, route_intent: str, route_caps: list, scope_fingerprint: str = "",
         now: Optional[float] = None) -> list[dict]:
    """Alinha as subtarefas com a hierarquia actual (inclui nós novos de um
    replan L4.3). Folhas OBSOLETE fecham a subtarefa. Devolve as criadas."""
    d = state_if_any(task)
    agora = time.time() if now is None else now
    por_no = {s["node_id"]: s for s in d["subtasks"].values()}
    criadas = []
    for no in hier.leaves(task):
        sub = por_no.get(no["node_id"])
        if sub is not None:
            if no["status"] == "OBSOLETE" and sub["status"] not in TERMINAL:
                sub["status"], sub["stop"] = "OBSOLETE", "node_obsolete"
                sub["updated_at"] = agora
            continue
        if no["status"] in ("DONE", "FAILED", "OBSOLETE"):
            continue
        cap = leaf_capability(no["objective"], route_intent=route_intent, route_caps=route_caps)
        sid = f"sub-{no['node_id']}"
        deps = []
        for dep in hier.effective_depends(task, no):
            if dep.get("kind") != "REQUIRES_COMPLETION":
                continue
            for ref in _subtask_dep_refs(task, dep["ref"]):
                sid_dep = f"sub-{ref}"
                if sid_dep != sid and sid_dep not in deps:
                    deps.append(sid_dep)
        sub = {"subtask_id": sid, "parent_task_id": d["parent_task_id"], "node_id": no["node_id"],
               "objective": no["objective"],
               "relation": _relation(task, no, cap, route_intent), "depends_on": deps,
               "reason": "folha da hierarquia M28", "required": True,
               "capability": cap, "slot": "", "scope": {"parent_fingerprint": scope_fingerprint},
               "budget": "SHARED", "placement": {}, "status": "PENDING",
               "reported": {}, "executed": [], "evidence": [], "verified": False,
               "verification": "", "stop": "", "attempts": 0, "model_attempts": [],
               "created_at": agora, "updated_at": agora}
        d["subtasks"][sid] = sub
        d["order"].append(sid)
        criadas.append(sub)
    return criadas


def set_status(sub: dict, status: str, *, stop: str = "", now: Optional[float] = None) -> None:
    if status not in STATUS:
        raise DelegationError(f"estado de subtarefa inválido: {status}")
    sub["status"] = status
    if stop:
        sub["stop"] = stop[:200]
    sub["updated_at"] = time.time() if now is None else now


def close_inflight(sub: dict) -> None:
    """Chamada LLM admitida sem desfecho registado (worker perdido ou excepção
    fora do LLMError): UNKNOWN, nunca RESPONDED. Tasks antigas não têm o campo."""
    for a in sub.get("model_attempts", []):
        if a["outcome"] == "IN_FLIGHT":
            a["outcome"] = "UNKNOWN"


def record_reported(sub: dict, text: str) -> None:
    """O que o modelo da subtarefa DISSE. É uma alegação: excerto e hash,
    nunca prova, nunca o texto completo."""
    t = (text or "").strip()
    sub["reported"] = {"excerpt": t[:_REPORTED_MAX],
                       "sha256": hashlib.sha256(t.encode()).hexdigest() if t else ""}


# ---------------------------------------------------------------------------
# Conflitos: consenso não é prova, divergência não se resolve sozinha
# ---------------------------------------------------------------------------
def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower()).strip(" .;:!")


def detect_conflicts(task, *, now: Optional[float] = None) -> list[dict]:
    """Subtarefas sobre a MESMA entidade (entity_ref M27 do nó) com resultados
    reportados diferentes ficam em CONFLICT OPEN. Não há voto, maioria nem
    escolha automática: só um humano ou evidência posterior resolvem.
    Concordância também não verifica nada: `verified` vem só da evidência."""
    d = state_if_any(task)
    grupos: dict[str, list] = {}
    for sid in d.get("order", []):
        sub = d["subtasks"][sid]
        no = hier.get(task, sub["node_id"]) or {}
        ent = no.get("entity_ref", "")
        texto = _norm((sub.get("reported") or {}).get("excerpt", ""))
        if ent and texto:
            grupos.setdefault(ent, []).append((sid, texto))
    novos = []
    ja = {c["entity_ref"] for c in d["conflicts"]}
    for ent, membros in grupos.items():
        if len({t for _, t in membros}) < 2 or ent in ja:
            continue
        c = {"conflict_id": f"dc-{len(d['conflicts']) + 1}", "entity_ref": ent,
             "subtasks": [sid for sid, _ in membros],
             "positions": len({t for _, t in membros}),
             "status": "OPEN", "resolution": "",
             "created_at": time.time() if now is None else now}
        d["conflicts"].append(c)
        novos.append(c)
    return novos


def open_conflicts(task) -> list[dict]:
    return [c for c in state_if_any(task).get("conflicts", []) if c["status"] == "OPEN"]


def completion_gap(task) -> str:
    """Razão pela qual a delegação ainda não sustenta a conclusão da task-pai
    ("" = nenhuma). Uma subtarefa obrigatória que não terminou COMPLETED com
    evidência é trabalho em falta, seja qual for o motivo."""
    d = state_if_any(task)
    falta = [f"{s['subtask_id']}={s['status']}" for s in d.get("subtasks", {}).values()
             if s["required"] and s["status"] != "OBSOLETE"
             and not (s["status"] == "COMPLETED" and s["verified"])]
    if not falta:
        return ""
    return "subtarefas delegadas por concluir com evidência: " + ", ".join(falta[:6])


# ---------------------------------------------------------------------------
# Concorrência
# ---------------------------------------------------------------------------
def concurrency_limit(config, resources, *, ready: int,
                      budget_remaining: Optional[int] = None) -> dict:
    """Quantas subtarefas correm ao mesmo tempo. Puro: mínimo de workers
    configurados, subtarefas prontas, memória livre (depois da reserva) a
    `delegation_worker_gb` por worker, e passos de budget que ainda restam.
    Memória UNKNOWN não limita (não se inventa escassez). Nunca abaixo de 1
    com trabalho pronto: o caminho sequencial é sempre possível."""
    if ready <= 0:
        return {"limit": 0, "by": "no_ready"}
    cands = {"workers": max(1, int(getattr(config, "team_parallel_workers", 1) or 1)),
             "ready": ready}
    if resources is not None and getattr(resources, "available", False) \
            and resources.memory_available_gb is not None:
        livre = resources.memory_available_gb - float(config.resource_headroom_reserve_gb)
        cands["memory"] = int(livre // max(float(config.delegation_worker_gb), 0.1))
    if budget_remaining is not None:
        cands["budget"] = int(budget_remaining)
    by = min(cands, key=lambda k: cands[k])
    return {"limit": max(1, cands[by]), "by": by, "candidates": cands}


# ---------------------------------------------------------------------------
# Agregação: reportado, executado, evidência, verificação, lacunas e conflitos
# ficam SEPARADOS. Isto é um resumo, não um veredicto: a conclusão é do gate.
# ---------------------------------------------------------------------------
def aggregate(task) -> dict:
    d = state_if_any(task)
    subs = [d["subtasks"][sid] for sid in d.get("order", [])]
    contagem: dict[str, int] = {}
    for s in subs:
        contagem[s["status"]] = contagem.get(s["status"], 0) + 1
    agg = {
        "parent_task_id": d.get("parent_task_id", ""),
        "counts": contagem,
        "reported": {s["subtask_id"]: (s.get("reported") or {}).get("sha256", "") for s in subs},
        "executed": {s["subtask_id"]: list(s["executed"]) for s in subs},
        "evidence": {s["subtask_id"]: list(s["evidence"]) for s in subs},
        "verification": {s["subtask_id"]: {"verified": s["verified"],
                                           "detail": s["verification"][:160]} for s in subs},
        "gaps": [s["subtask_id"] for s in subs if s["required"] and s["status"] != "OBSOLETE"
                 and not (s["status"] == "COMPLETED" and s["verified"])],
        "conflicts": [c["conflict_id"] for c in open_conflicts(task)],
    }
    d["aggregate"] = agg
    return agg


def summary_text(task) -> str:
    """Texto de `task.result`: o que cada subtarefa reportou fica rotulado
    como reportado, ao lado do estado e da verificação reais."""
    d = state_if_any(task)
    agg = d.get("aggregate") or aggregate(task)
    linhas = [f"delegação: {len(d['order'])} subtarefas "
              + ", ".join(f"{k}={v}" for k, v in sorted(agg["counts"].items()))]
    for sid in d["order"]:
        s = d["subtasks"][sid]
        ver = "verificada" if s["verified"] else "não verificada"
        rep = (s.get("reported") or {}).get("excerpt", "")
        linhas.append(f"- {sid} [{s['status']}, {ver}] {s['objective'][:80]}"
                      + (f" | reportado: {rep[:160]}" if rep else "")
                      + (f" | paragem: {s['stop']}" if s["stop"] else ""))
    if agg["gaps"]:
        linhas.append("lacunas: " + ", ".join(agg["gaps"]))
    if agg["conflicts"]:
        linhas.append("conflitos por resolver: " + ", ".join(agg["conflicts"]))
    return "\n".join(linhas)
