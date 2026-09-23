"""LUNA EXECUTION CONTROLLER (missão M17): progressão de longo horizonte —
quantos passos foram dados, se há estagnação, se um checkpoint precisa de
ser tornado visível, e se o estado ao retomar uma task ainda é válido.

NÃO é um segundo scheduler nem um segundo sistema de persistência: a
checkpoint real é a MESMA `TaskStore.save(task)` que `AgentRuntime._execute()`
já chama a cada passo (missão M8, inalterado) — este módulo só decide
QUANDO isso merece um evento estruturado e QUE sinais objectivos (stagnação,
orçamento esgotado, estado obsoleto) devem interromper/redireccionar o loop
existente. Composição sobre `agent/runtime.py`, `agent/world.py`,
`agent/adaptive_planner.py` — nunca substituição.

Ownership (missão M17): este módulo é dono de progressão de longo
horizonte/passo actual/checkpoints/continuação/transições de recuperação/
pause-resume/terminação de loop — NUNCA de goal/success_criteria (Executive),
estratégia/skill/equipa (Adaptive Planner), execução real de tools
(ToolSpec), autorização (PolicyEngine), correcção (Validation)."""
from __future__ import annotations

import time
from typing import Optional

# missão M17: classes de falha observáveis no PONTO em que o controlador as
# vê (depois de um Step terminar) — mapeadas para uma resposta deliberada,
# nunca "tenta sempre outra vez". WAITING_CONFIRMATION/PAUSED/CANCELLED não
# aparecem aqui: saem do loop de _execute() ANTES de produzirem um Step
# falhado (mesma protecção estrutural já auditada na M16).
FAILURE_RESPONSE = {
    "tool_failure": "RETRY",
    "infrastructure_failure": "ESCALATE",
    "model_failure": "ESCALATE",
    "policy_denied": "NO_ACTION",       # decisão de autoridade, não uma falha a reparar
    "stagnation": "REPLAN",
}


def state(task) -> dict:
    """Estado partilhado em task.context['execution'] — mesmo padrão de
    task.context['executive']/['team']/['planning']/['skill']."""
    return task.context.setdefault("execution", {
        "consecutive_failures": 0, "last_failure_signature": "",
        "total_failures": 0, "total_retries": 0, "replans": 0,
        "checkpoints": 0, "started_at": time.time(), "last_updated": time.time(),
    })


def _signature(step) -> str:
    tool = getattr(step, "tool", None) or ""
    err = (getattr(step, "error", "") or getattr(step, "output", "") or "")[:120]
    return f"{tool}:{err}"


def record_step_outcome(task, step) -> dict:
    """Chamado por AgentRuntime._execute() depois de cada Step terminar —
    actualiza contadores DETERMINÍSTICOS de progresso (nunca um julgamento
    de qualidade, isso continua em agent/validation.py). `ok is None`
    (passo ainda RUNNING/BLOCKED por policy) não conta como falha nem como
    sucesso — só DONE/FAILED alteram o estado de estagnação."""
    st = state(task)
    ok = getattr(step, "ok", None)
    if ok is True:
        st["consecutive_failures"] = 0
        st["last_failure_signature"] = ""
    elif ok is False:
        sig = _signature(step)
        st["total_failures"] += 1
        if sig and sig == st.get("last_failure_signature"):
            st["consecutive_failures"] = st.get("consecutive_failures", 0) + 1
        else:
            st["consecutive_failures"] = 1
        st["last_failure_signature"] = sig
    st["last_updated"] = time.time()
    _attribute_to_node(task, step)
    return st


def _attribute_to_node(task, step) -> None:
    """Missão M28: cada passo é contabilizado no nó de planeamento activo.

    Sem isto a hierarquia sabe que existe mas não sabe o que já foi feito por
    ela, e a localização de falha de M19 não teria a que se agarrar. O nó
    activo é escolhido pela hierarquia (`next_ready`), nunca pelo modelo.
    No-op em qualquer task sem hierarquia, que é a esmagadora maioria."""
    if not isinstance(getattr(task, "context", None), dict):
        return
    from . import hierarchy as hier
    st = hier.state_if_any(task)
    if not st:
        return
    nid = st.get("active", "")
    if not nid:
        prox = hier.next_ready(task)
        if prox is None:
            return
        nid = prox["node_id"]
        hier.mark_running(task, nid)
    no = st["nodes"].get(nid)
    if no is not None:
        no["steps_done"] = no.get("steps_done", 0) + 1
        no["updated_at"] = time.time()


def detect_stagnation(task, config) -> bool:
    """Missão M17: N falhas CONSECUTIVAS com a MESMA assinatura
    (tool+erro truncado) — não apenas "N falhas", que penalizaria uma task
    real com falhas legítimas e distintas ao longo do caminho. O limiar é
    `config.max_consecutive_failures` (mesma convenção de orçamento de
    `max_steps`), nunca inventado aqui."""
    st = state(task)
    threshold = getattr(config, "max_consecutive_failures", 3)
    return st.get("consecutive_failures", 0) >= threshold


def budget_exhausted(task, config) -> Optional[str]:
    """Missão M17: orçamentos COMPLEMENTARES a max_steps (já aplicado dentro
    do próprio loop de _execute()) — replans. Devolve o NOME do orçamento
    esgotado (para o evento/erro ser explicável), ou None se tudo dentro do
    limite.

    M36.3c: só replaneamentos MATERIAIS (estratégia ou hierarquia) consomem o
    orçamento. Rondas de revisão/deliberação e recomputações sem mudança
    ficam no histórico, mas três revisões não podem esgotar max_replans."""
    from .adaptive_planner import material_replans
    planning = task.context.get("planning") if isinstance(task.context, dict) else None
    replans = len(material_replans(planning))
    if replans >= getattr(config, "max_replans", 3):
        return "max_replans"
    return None


def checkpoint_summary(task) -> dict:
    """Missão M17: o subconjunto de estado que um checkpoint PRECISA de
    preservar para retomar em segurança (brief M17, secção CHECKPOINTS) —
    nunca uma cópia do transcript nem de output bruto de tools. A
    PERSISTÊNCIA real continua a ser TaskStore.save(task) (já chamada a cada
    passo); isto é só o que se torna visível no evento `execution.checkpoint`
    e no que um resume precisa de inspeccionar primeiro."""
    from .adaptive_planner import material_replans
    planning = task.context.get("planning", {}) if isinstance(task.context, dict) else {}
    executive = task.context.get("executive", {}) if isinstance(task.context, dict) else {}
    ex_state = state(task)
    steps = getattr(task, "steps", []) or []
    done = [s for s in steps if getattr(s, "status", None) and s.status.value == "DONE"]
    failed = [s for s in steps if getattr(s, "status", None) and s.status.value == "FAILED"]
    return {
        "task_id": task.id,
        "plan_version": planning.get("plan_version", 1),
        "current_step": getattr(task, "current_step", 0),
        "steps_done": len(done),
        "steps_failed": len(failed),
        "uncertainty": executive.get("uncertainty", "UNKNOWN"),
        "pending_confirmation": bool(getattr(task, "pending_confirmation", None)),
        "replans": len(material_replans(planning)),
        "consecutive_failures": ex_state.get("consecutive_failures", 0),
        # M28: um resume de uma task hierárquica precisa de saber em que nó
        # estava e quanto trabalho VERIFICADO existe para preservar. Chave
        # ausente em tasks sem hierarquia — nada muda para elas.
        **({"hierarchy": _hierarchy_checkpoint(task)} if _has_hierarchy(task) else {}),
    }


def _has_hierarchy(task) -> bool:
    from . import hierarchy as hier
    return bool(hier.state_if_any(task))


def _hierarchy_checkpoint(task) -> dict:
    from . import hierarchy as hier
    return hier.checkpoint(task)


def record_checkpoint(task) -> dict:
    st = state(task)
    st["checkpoints"] = st.get("checkpoints", 0) + 1
    st["last_updated"] = time.time()
    return checkpoint_summary(task)


# -- revalidação ao retomar (missão M17, secção RESUME) ---------------------

def revalidate_before_resume(task, config) -> dict:
    """Missão M17: "um ficheiro escrito pelo passo 3 pode ter sido alterado
    fora"; "um serviço usado pelo passo 4 pode ter desaparecido". Verifica
    DETERMINISTICAMENTE (sem LLM) os dois sinais que a LUNA já sabe observar:

    1. ficheiros criados por `write_file` em passos DONE continuam a existir
       (`Path.exists()` — nunca conteúdo/hash, isso seria reinventar
       idempotência que a tool não garante);
    2. capabilities já exigidas pela task continuam prontas no World Model
       (`agent/executive.py::capability_readiness()`, TTL/cache próprios,
       reusado — nunca uma segunda sondagem).

    Nunca decide sozinho o que fazer com uma suposição obsoleta — só
    devolve `{"stale": bool, "reasons": [...]}` para o chamador (
    `AgentRuntime.run(revalidate=True)`, pedido por `TaskManager.resume()`)
    decidir se um replaneamento se justifica."""
    reasons = []
    # missão M36.3a: um passo persistido em RUNNING é o sinal mais forte de
    # estado obsoleto que existe — começou e nunca registou resultado, logo o
    # efeito é indeterminado. Só se assinala aqui; quem o FECHA é
    # `AgentRuntime._reconcile_inflight()`, com os verificadores de M18. No
    # resume (CE-3) o reconcile corre antes desta função, pelo que isto só
    # dispara para quem observa o store a meio de um passo.
    for step in getattr(task, "steps", []) or []:
        if getattr(step, "status", None) is not None and step.status.value == "RUNNING":
            reasons.append(f"passo {step.n} ({step.tool}): iniciado e sem resultado registado "
                           "— efeito indeterminado")
    for step in getattr(task, "steps", []) or []:
        if getattr(step, "status", None) is None or step.status.value != "DONE":
            continue
        if step.tool != "write_file":
            continue
        path = (step.args or {}).get("path", "")
        if not path:
            continue
        from pathlib import Path
        wd = Path(task.working_directory)
        full = path if Path(path).is_absolute() else wd / path
        try:
            if not full.exists():
                reasons.append(f"ficheiro do passo {step.n} já não existe: {path}")
        except OSError:
            continue
    if isinstance(task.context, dict) and task.context.get("routed"):
        from .executive import capability_readiness
        try:
            readiness = capability_readiness(task, config)
            for cap in readiness.get("missing", []):
                reasons.append(f"capability '{cap}' deixou de ter provider disponível")
        except Exception:  # noqa: BLE001 - World Model indisponível nunca bloqueia o resume
            pass
    # missão M18: transações interrompidas — PREPARE sem COMMIT nunca chegou
    # a produzir o efeito real (o passo nem chegaria a ficar DONE), e um
    # COMMIT cuja verificação de pós-condição falhou é um efeito PARCIAL/
    # inesperado (brief M18: "resume não pode assumir que uma transação
    # correu como esperado"). Só sinaliza — o replaneamento real que
    # TaskManager.resume() já dispara (trigger="resume") é quem decide o
    # que fazer, nunca esta função (mesmo princípio das duas verificações
    # acima: observar, não corrigir sozinho).
    for step in getattr(task, "steps", []) or []:
        txn = getattr(step, "transaction", None)
        if not txn:
            continue
        if txn.get("prepared") and txn.get("committed") is None:
            reasons.append(f"passo {step.n} ({step.tool}): transação preparada mas nunca committed")
        elif txn.get("committed") and isinstance(txn.get("verification"), dict) \
                and not txn["verification"].get("ok", True):
            reasons.append(f"passo {step.n} ({step.tool}): committed mas a verificação de "
                           "pós-condição falhou — efeito parcial")
    # missão M28: numa task hierárquica, "obsoleto" deixa de ser uma
    # propriedade da task inteira e passa a ser de nós concretos.
    # `resume_check()` recalcula a prontidão contra o estado ACTUAL e marca
    # STALE só os nós verificados cuja dependência deixou de se verificar —
    # tudo o resto é PRESERVADO. É esta linha que impede um resume de deitar
    # fora trabalho que continua válido.
    hier_result = None
    if isinstance(task.context, dict):
        from . import hierarchy as hier
        if hier.state_if_any(task):
            hier_result = hier.resume_check(task)
            for nid in hier_result["stale"]:
                reasons.append(f"nó {nid}: dependência deixou de se verificar")
    out = {"stale": bool(reasons), "reasons": reasons}
    if hier_result is not None:
        out["hierarchy"] = {"stale": hier_result["stale"], "preserved": hier_result["preserved"],
                            "next": hier_result["next"], "blocked": hier_result["blocked"]}
    return out
