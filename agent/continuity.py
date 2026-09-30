"""X3 — Continuidade Semântica de Tarefas.

Camada fina de RESOLUÇÃO DE REFERÊNCIA por cima do TaskManager: traduz um
pedido em linguagem natural ("continua o trabalho de ontem", "retoma aquele
trabalho do projeto LUNA") para uma Task REAL, sem exigir o TASK_ID. Não é um
segundo sistema de tarefas, nem scheduler, nem memória: o TaskManager continua a
ser a autoridade sobre Tasks e a execução segue o mecanismo de resume existente.

Tudo aqui é puro e determinístico (regex + filtragem sobre Tasks já listadas),
sem LLM, sem rede e sem I/O. A decisão de perguntar (perante várias candidatas)
e a entrega ao resume vivem no CLI (agent/cli). A segurança é por construção:
esta camada só LOCALIZA uma Task; não concede autoridade, permissões nem
semântica de execução — quem retoma continua sujeito a policy/confirmação.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Optional

from .contracts import Task

# Verbo que exprime retomar trabalho anterior. "continua" sozinho NÃO chega
# (podia ser tarefa nova, "continua a escrever o poema"): exige-se também uma
# referência a trabalho anterior (_PRIOR_WORK).
_RESUME_VERB = re.compile(
    r"\b(continu\w*|retom\w*|prossegu\w*|volt\w+\s+ao?\s+(?:trabalh\w+|faz\w+|mex\w+))\b",
    re.IGNORECASE)

_PRIOR_WORK = re.compile(
    r"\b(trabalho|tarefa|task|projet[oc]\w*|o que est\w+|aquil\w|aquel\w|"
    r"ontem|hoje|recente\w*|últim\w+|ultim\w+|a meio|sess[ãa]o)\b",
    re.IGNORECASE)

# Tokens que nunca são pistas de projeto úteis (demasiado genéricos).
_STOP_HINTS = frozenset({
    "projeto", "projecto", "trabalho", "tarefa", "task", "ontem", "hoje",
    "que", "meio", "sessao", "sessão", "dia", "coisa", "isto", "aquilo",
    "estava", "estavamos", "estávamos", "fazer", "mexer", "ultimo", "último",
    "ultima", "última", "recente", "recentes",
})


@dataclass(frozen=True)
class Reference:
    """Referência de continuidade extraída do pedido. `temporal` é uma das
    âncoras resolúveis de forma determinística; `hints` são pistas de projeto
    (substrings a casar com project/title/request)."""
    temporal: str = ""                     # "ontem" | "hoje" | "recente" | ""
    hints: tuple[str, ...] = field(default_factory=tuple)


def continuity_reference(request: str) -> Optional[Reference]:
    """Detecção determinística: devolve uma Reference apenas quando o pedido
    exprime CLARAMENTE a intenção de retomar trabalho anterior (verbo de
    retoma + referência a trabalho passado). Caso contrário devolve None e o
    pedido segue o fluxo normal (nova tarefa)."""
    text = request.strip()
    if not text:
        return None
    if not (_RESUME_VERB.search(text) and _PRIOR_WORK.search(text)):
        return None
    return Reference(temporal=_temporal(text), hints=_hints(text))


def _temporal(text: str) -> str:
    if re.search(r"\bontem\b", text, re.IGNORECASE):
        return "ontem"
    if re.search(r"\bhoje\b", text, re.IGNORECASE):
        return "hoje"
    if re.search(r"\b(recente\w*|últim\w+|ultim\w+)\b", text, re.IGNORECASE):
        return "recente"
    return ""


def _hints(text: str) -> tuple[str, ...]:
    """Pistas de projeto: nome após 'projeto/projecto' ou após 'do/da/dos/das',
    e nomes próprios (com maiúscula/all-caps). Filtradas por _STOP_HINTS e por
    comprimento mínimo. Conservadoras de propósito: uma pista errada leva a zero
    candidatas (fluxo normal), nunca a retomar a Task errada."""
    out: list[str] = []
    for m in re.finditer(r"\bprojet[oc]\w*\s+(\w+)", text, re.IGNORECASE):
        out.append(m.group(1))
    for m in re.finditer(r"\bd[oa]s?\s+(\w+)", text, re.IGNORECASE):
        out.append(m.group(1))
    for m in re.finditer(r"\b([A-ZÁÉÍÓÚÂÊÔÃÕÀÇ][\wÁÉÍÓÚÂÊÔÃÕÀÇ]*|[A-Z]{2,})\b", text):
        out.append(m.group(1))
    seen: dict[str, None] = {}
    for tok in out:
        k = tok.strip().lower()
        if len(k) >= 3 and k not in _STOP_HINTS:
            seen.setdefault(k, None)
    return tuple(seen)


def last_activity(task: Task) -> float:
    """Instante semântico da última actividade da Task. `updated_at` é escrito
    a cada transição de estado (pause/cancel/runtime); só quando nunca foi
    escrito se recorre a `created_at`. Nunca o contrário."""
    return task.updated_at if task.updated_at is not None else task.created_at


def _day_bounds(which: str, now: Optional[float] = None) -> tuple[float, float]:
    """Janela [lo, hi) de um dia local (ontem/hoje), em epoch. Usa hora local
    (datetime ingénuo) para que "ontem" seja o dia civil correcto do utilizador."""
    base = datetime.fromtimestamp(now) if now is not None else datetime.now()
    d = base.date()
    if which == "ontem":
        d = d - timedelta(days=1)
    start = datetime(d.year, d.month, d.day)
    lo = start.timestamp()
    return lo, lo + 86400.0


def _matches_hints(task: Task, hints: tuple[str, ...]) -> bool:
    hay = f"{task.project} {task.title} {task.request}".lower()
    return any(h in hay for h in hints)


def resume_candidates(tasks: list[Task], ref: Reference, *,
                      now: Optional[float] = None) -> list[Task]:
    """Filtra a lista de Tasks (tal como o TaskManager as devolve) para as
    candidatas plausíveis a retomar: apenas não-terminais (só estas têm algo a
    retomar), respeitando a âncora temporal e as pistas de projeto da
    referência. Ordenação determinística por última actividade (desc)."""
    cands = [t for t in tasks if not t.status.terminal]
    if ref.temporal in ("ontem", "hoje"):
        lo, hi = _day_bounds(ref.temporal, now)
        cands = [t for t in cands if lo <= last_activity(t) < hi]
    if ref.hints:
        cands = [t for t in cands if _matches_hints(t, ref.hints)]
    return sorted(cands, key=last_activity, reverse=True)


def select_answer(answer: str, candidates: list[Task]) -> Optional[Task]:
    """Mapeia a resposta do utilizador (número ou nome) para UMA candidata. Só
    resolve quando identifica exactamente uma: resposta vazia, número fora de
    gama ou nome que casa com várias devolvem None (nunca escolher em silêncio)."""
    a = answer.strip().lower()
    if not a:
        return None
    if a.isdigit():
        i = int(a)
        return candidates[i - 1] if 1 <= i <= len(candidates) else None
    hits = [t for t in candidates
            if a in t.id.lower() or a in t.project.lower()
            or a in (t.title or "").lower() or a in t.request.lower()]
    return hits[0] if len(hits) == 1 else None
