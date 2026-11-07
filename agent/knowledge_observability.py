"""Phase 5E: observabilidade do Knowledge Plane.

Esta camada é **telemetria, nunca autoridade**. Não altera decisões de
autorização, confiança, validade ou publicação; falhas de escrita de métricas
são engolidas pelo observer e não podem tornar uma operação permissiva.

- Eventos de memória/retrieval/conflito: JSONL append-only, limitado e
  pseudonimizado (`project_ref`/`task_ref` são hashes, nunca nomes/paths).
- Eventos de lifecycle/autorização: lidos do AuditLog existente; não há um
  segundo log de auditoria.
- Conteúdo documental, prompts, chunks, embeddings, segredos e paths não são
  campos aceites.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import time
from pathlib import Path
from typing import Iterable, Optional

EVENT_CATEGORIES = {
    "knowledge.ingest": "ingestion",
    "knowledge.extract": "ingestion",
    "knowledge.index": "publication",
    "knowledge.publish": "publication",
    "knowledge.publication": "publication",
    "knowledge.retrieval": "retrieval",
    "knowledge.context": "context",
    "knowledge.memory.add": "memory",
    "knowledge.memory.supersede": "memory",
    "knowledge.memory.invalidate": "memory",
    "knowledge.memory.expire": "freshness",
    "knowledge.memory.revalidate": "freshness",
    "knowledge.memory.forget": "retention",
    "knowledge.memory.search": "retrieval",
    "knowledge.memory.conflict": "conflict",
    "knowledge.memory.consolidate": "conflict",
    "knowledge.memory.promote": "confidence",
    "knowledge.memory.downgrade_blocked": "confidence",
    "knowledge.revoke": "governance",
    "knowledge.delete": "governance",
    "knowledge.reconcile": "governance",
    "knowledge.recovery": "governance",
    "knowledge.authorization": "isolation",
    "knowledge.audit": "audit",
}
OUTCOMES = {"OK", "DENIED", "ERROR", "EMPTY", "SKIP", "STALE", "CONFLICT", "RECOVERED"}
ENUM_FIELDS = {
    "operation": {"create", "read", "update", "reindex", "revoke", "delete",
                  "metadata_read", "audit_read", "reconcile", "republish", "other"},
    "status": {"ACTIVE", "SUPERSEDED", "INVALIDATED", "EXPIRED", "TOMBSTONED",
               "READY", "VERIFIED", "FAILED", "QUARANTINED", "PENDING",
               "COMPLETED", "RECOVERY_REQUIRED", "DENIED", "OK", "ERROR"},
    "type": {"FACT", "DECISION", "PREFERENCE", "CONSTRAINT", "PROJECT_STATE",
             "TODO", "REFERENCE", "EPISODIC", "LESSON", "OUTCOME"},
    "confidence": {"CONFIRMED", "USER_STATED", "INFERRED", "MODEL_INFERRED"},
    "scope": {"GLOBAL", "PROJECT", "PRIVATE"},
    "reason_code": {"binding", "scope", "state", "cross_project", "quota",
                    "stale", "future", "downgrade", "duplicate", "conflict",
                    "secret", "evidence", "not_found", "invalid", "other"},
}
NUMERIC_FIELDS = {
    "candidates", "accepted", "rejected", "empty", "stale_filtered",
    "future_filtered", "cross_project_rejected", "duration_ms", "count",
    "expired", "revalidated", "revalidation_denied", "forgotten",
    "conflicts_detected", "conflicts_resolved", "conflicts_tied",
    "conflicts_pending", "downgrade_blocked", "promoted", "republished",
    "points", "chunks", "bytes", "attempts", "retries", "verified",
    "inconsistencies", "response_chars", "source_age_days",
}
SAFE_BOOL_FIELDS = {"resolved", "tie", "empty_result", "verified", "recovered",
                    "cross_project", "scope_mismatch", "integrity_error"}
_SAFE_STRING_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,80}$")


def _ref(kind: str, value: str) -> str:
    if not value:
        return ""
    return hashlib.sha256(f"luna-kp:{kind}:{value}".encode()).hexdigest()[:16]


def classify_reason(reason: str) -> str:
    r = (reason or "").lower()
    if "cross" in r or "outro projeto" in r or "outro binding" in r:
        return "cross_project"
    if "binding" in r:
        return "binding"
    if "scope" in r:
        return "scope"
    if "quota" in r or "limite" in r:
        return "quota"
    if "stale" in r or "expirad" in r or "expired" in r:
        return "stale"
    if "futur" in r or "valid_from" in r:
        return "future"
    if "downgrade" in r or "mais frac" in r:
        return "downgrade"
    if "duplic" in r:
        return "duplicate"
    if "conflit" in r:
        return "conflict"
    if "segredo" in r or "secret" in r:
        return "secret"
    if "evid" in r:
        return "evidence"
    if "inexist" in r or "não encontrada" in r or "not found" in r:
        return "not_found"
    if "estado" in r or "state" in r:
        return "state"
    return "other"


class KnowledgeObserver:
    """Sink limitado e pseudonimizado. Nunca lança para o chamador."""

    MAX_BYTES = 5 * 1024 * 1024

    def __init__(self, path: Optional[Path] = None, *, enabled: bool = True):
        self.path = Path(path) if path is not None else None
        self.enabled = bool(enabled and self.path is not None)

    @classmethod
    def for_config(cls, config) -> "KnowledgeObserver":
        root = Path(getattr(config, "state_root", Path.home() / "ai" / "state"))
        return cls(root / "knowledge" / "metrics.jsonl")

    def record(self, event: str, *, project_id: str = "", task_id: str = "",
               outcome: str = "OK", **fields) -> Optional[dict]:
        if not self.enabled or event not in EVENT_CATEGORIES:
            return None
        if outcome not in OUTCOMES:
            outcome = "OK"
        rec = {
            "ts": round(time.time(), 3),
            "event": event,
            "category": EVENT_CATEGORIES[event],
            "outcome": outcome,
            "project_ref": _ref("project", project_id),
            "task_ref": _ref("task", task_id),
        }
        for key, value in fields.items():
            if key in NUMERIC_FIELDS:
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    rec[key] = round(float(value), 3)
            elif key in SAFE_BOOL_FIELDS:
                rec[key] = bool(value)
            elif key in ENUM_FIELDS:
                value = str(value or "").lower() if key == "operation" else str(value or "")
                rec[key] = value if value in ENUM_FIELDS[key] else "other"
        try:
            self._append(rec)
        except Exception:
            # Observabilidade nunca pode falhar uma operação do Knowledge Plane.
            return None
        return rec

    def _append(self, rec: dict) -> None:
        assert self.path is not None
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            if self.path.stat().st_size > self.MAX_BYTES:
                os.replace(self.path, self.path.with_suffix(".jsonl.old"))
        except OSError:
            pass
        line = json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + "\n"
        fd = os.open(str(self.path), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.write(fd, line.encode("utf-8"))
        finally:
            os.close(fd)


def _metric_events(path: Path) -> list[dict]:
    out = []
    for p in (path.with_suffix(".jsonl.old"), path):
        if not p.exists():
            continue
        try:
            with p.open("r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    try:
                        rec = json.loads(line)
                    except (json.JSONDecodeError, TypeError):
                        continue
                    if isinstance(rec, dict) and rec.get("event") in EVENT_CATEGORIES:
                        out.append(rec)
        except OSError:
            continue
    return out[-100_000:]


def read_audit_events(db_path: Path, *, limit: int = 20_000) -> list[dict]:
    """Lê o AuditLog existente; nunca escreve nem o substitui."""
    if not Path(db_path).exists():
        return []
    try:
        conn = sqlite3.connect(f"file:{Path(db_path)}?mode=ro", uri=True, timeout=3.0)
        conn.row_factory = sqlite3.Row
        try:
            rows = conn.execute(
                "SELECT seq, at, action, entity_kind, before_hash, after_hash "
                "FROM audit_log ORDER BY seq DESC LIMIT ?", (int(limit),)).fetchall()
        finally:
            conn.close()
    except (sqlite3.Error, OSError):
        return []
    out = []
    for r in reversed(rows):
        action = str(r["action"] or "")
        outcome = "DENIED" if "denied" in action.lower() else "OK"
        out.append({
            "ts": float(r["at"] or 0), "event": "knowledge.audit",
            "category": "audit", "outcome": outcome,
            "action": action[:120], "entity_kind": str(r["entity_kind"] or "")[:80],
        })
    return out


def _pct(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    vals = sorted(values)
    pos = (len(vals) - 1) * q
    lo, hi = math.floor(pos), math.ceil(pos)
    if lo == hi:
        return round(vals[lo], 3)
    return round(vals[lo] + (vals[hi] - vals[lo]) * (pos - lo), 3)


def aggregate(events: Iterable[dict], audit: Iterable[dict] = ()) -> dict:
    ev = [e for e in events if isinstance(e, dict)]
    au = [a for a in audit if isinstance(a, dict)]
    by_event: dict[str, int] = {}
    by_outcome: dict[str, int] = {}
    for e in ev:
        by_event[e.get("event", "?")] = by_event.get(e.get("event", "?"), 0) + 1
        by_outcome[e.get("outcome", "?")] = by_outcome.get(e.get("outcome", "?"), 0) + 1
    for a in au:
        by_event[a.get("event", "?")] = by_event.get(a.get("event", "?"), 0) + 1

    def nums(name):
        return [float(e.get(name, 0) or 0) for e in ev if isinstance(e.get(name), (int, float))]

    searches = [e for e in ev if e.get("event") == "knowledge.memory.search"]
    lat = [float(e.get("duration_ms", 0) or 0) for e in searches]
    conflicts = [e for e in ev if e.get("event") == "knowledge.memory.conflict"]
    adds = [e for e in ev if e.get("event") == "knowledge.memory.add"]
    confidence: dict[str, int] = {}
    for e in adds:
        c = e.get("confidence", "")
        if c:
            confidence[c] = confidence.get(c, 0) + 1
    auth_denied = sum(1 for e in ev
                      if str(e.get("outcome", "")).upper() == "DENIED"
                      and (e.get("event") == "knowledge.authorization"
                           or e.get("category") == "isolation"))
    audit_denied = sum(1 for a in au
                       if str(a.get("outcome", "")).upper() == "DENIED")
    # A mesma decisão aparece no observer e no AuditLog; não somar as duas
    # fontes. Se há AuditLog, ele é a projecção autoritativa para denied.
    denied = audit_denied if au else auth_denied
    cross = sum(1 for e in ev
                if bool(e.get("cross_project")) or e.get("reason_code") == "cross_project")
    cross += sum(1 for a in au
                 if "cross" in str(a.get("action", "")).lower())
    scope = sum(1 for e in ev if bool(e.get("scope_mismatch")))
    actions: dict[str, int] = {}
    for a in au:
        actions[a.get("action", "?")] = actions.get(a.get("action", "?"), 0) + 1

    return {
        "generated_at": round(time.time(), 3),
        "events_total": len(ev),
        "audit_total": len(au),
        "by_event": dict(sorted(by_event.items())),
        "by_outcome": dict(sorted(by_outcome.items())),
        "retrieval": {
            "searches": len(searches),
            "empty": sum(1 for e in searches if e.get("empty")),
            "candidates": int(sum(nums("candidates"))),
            "accepted": int(sum(nums("accepted"))),
            "rejected": int(sum(nums("rejected"))),
            "stale_filtered": int(sum(nums("stale_filtered"))),
            "future_filtered": int(sum(nums("future_filtered"))),
            "cross_project_rejected": int(sum(nums("cross_project_rejected"))),
            "latency_ms": {"p50": _pct(lat, .5), "p95": _pct(lat, .95),
                           "p99": _pct(lat, .99), "max": round(max(lat), 3) if lat else 0.0},
        },
        "freshness": {
            "revalidated": sum(1 for e in ev
                               if e.get("event") == "knowledge.memory.revalidate"
                               and e.get("outcome") == "OK"),
            "revalidation_denied": sum(1 for e in ev
                                       if e.get("event") == "knowledge.memory.revalidate"
                                       and e.get("outcome") == "DENIED"),
            "expired": int(sum(nums("expired"))),
            "forgotten": sum(1 for e in ev
                             if e.get("event") == "knowledge.memory.forget"
                             and e.get("outcome") == "OK"),
        },
        "confidence": {"distribution": dict(sorted(confidence.items())),
                       "downgrade_blocked": sum(1 for e in ev
                                                if e.get("event") == "knowledge.memory.downgrade_blocked")},
        "conflicts": {
            "detected": sum(1 for e in conflicts),
            "resolved": sum(1 for e in conflicts if e.get("resolved")),
            "tied": sum(1 for e in conflicts if e.get("tie")),
            "pending": sum(1 for e in conflicts if not e.get("resolved")),
        },
        "isolation": {"denied": denied, "cross_project": cross, "scope_mismatch": scope},
        "audit": {"events": len(au), "by_action": dict(sorted(actions.items())),
                  "denied": sum(1 for a in au if a.get("outcome") == "DENIED")},
    }


def report(metrics: dict) -> str:
    r = metrics.get("retrieval", {})
    f = metrics.get("freshness", {})
    c = metrics.get("conflicts", {})
    return "\n".join([
        f"Knowledge metrics: {metrics.get('events_total', 0)} eventos, "
        f"{metrics.get('audit_total', 0)} audit",
        f"  retrieval: {r.get('searches', 0)} buscas, empty={r.get('empty', 0)}, "
        f"candidates={r.get('candidates', 0)}, accepted={r.get('accepted', 0)}, "
        f"stale_filtered={r.get('stale_filtered', 0)}, "
        f"p50={r.get('latency_ms', {}).get('p50', 0)} ms, "
        f"p95={r.get('latency_ms', {}).get('p95', 0)} ms",
        f"  freshness: revalidated={f.get('revalidated', 0)}, "
        f"denied={f.get('revalidation_denied', 0)}, expired={f.get('expired', 0)}, "
        f"forgotten={f.get('forgotten', 0)}",
        f"  conflicts: detected={c.get('detected', 0)}, resolved={c.get('resolved', 0)}, "
        f"tied={c.get('tied', 0)}, pending={c.get('pending', 0)}",
        f"  isolation: denied={metrics.get('isolation', {}).get('denied', 0)}, "
        f"cross_project={metrics.get('isolation', {}).get('cross_project', 0)}",
    ])


# ---------------------------------------------------------------------------
# Evaluation framework
# ---------------------------------------------------------------------------
def precision_at_k(ranked: Iterable[str], relevant: set[str], k: int) -> float:
    out = list(ranked)[:max(0, k)]
    return (sum(1 for x in out if x in relevant) / len(out)) if out else 0.0


def recall_at_k(ranked: Iterable[str], relevant: set[str], k: int) -> float:
    if not relevant:
        return 0.0
    out = list(ranked)[:max(0, k)]
    return sum(1 for x in out if x in relevant) / len(relevant)


def reciprocal_rank(ranked: Iterable[str], relevant: set[str]) -> float:
    for i, x in enumerate(ranked, 1):
        if x in relevant:
            return 1.0 / i
    return 0.0


def ndcg_at_k(ranked: Iterable[str], relevant: set[str], k: int) -> float:
    out = list(ranked)[:max(0, k)]
    dcg = sum(1.0 / math.log2(i + 1) for i, x in enumerate(out, 1) if x in relevant)
    ideal_n = min(len(relevant), k)
    idcg = sum(1.0 / math.log2(i + 1) for i in range(1, ideal_n + 1))
    return dcg / idcg if idcg else 0.0


def evaluate_cases(cases: list[dict], rankings: dict[str, list[str]], *,
                   k: int = 5, latencies_ms: Optional[list[float]] = None) -> dict:
    """Avalia rankings contra ground truth sintético.

    `cases`: query, relevant, stale, future, other (listas de labels).
    `rankings`: query -> labels ordenados.
    """
    rows = []
    for case in cases:
        q = case["query"]
        ranked = list(rankings.get(q, []))[:k]
        rel = set(case.get("relevant", []))
        stale = set(case.get("stale", []))
        future = set(case.get("future", []))
        other = set(case.get("other", []))
        returned = set(ranked)
        rows.append({
            "query": q, "returned": ranked,
            "precision": precision_at_k(ranked, rel, k),
            "recall": recall_at_k(ranked, rel, k),
            "mrr": reciprocal_rank(ranked, rel),
            "ndcg": ndcg_at_k(ranked, rel, k),
            "stale_leak": len(returned & stale),
            "future_leak": len(returned & future),
            "cross_project_leak": len(returned & other),
            "empty_expected": bool(case.get("empty")),
            "empty_ok": (not ranked) if case.get("empty") else None,
            "conflict_preserved": (rel <= returned) if case.get("conflict") else None,
            "context_ok": (
                not (returned & (stale | future | other))
                and ((rel <= returned) if rel else (not ranked if case.get("empty") else True))
            ),
        })
    n = len(rows) or 1
    empty_rows = [r for r in rows if r["empty_ok"] is not None]
    lat = sorted(float(x) for x in (latencies_ms or []))
    def pct(q):
        if not lat:
            return 0.0
        pos = (len(lat) - 1) * q
        lo, hi = math.floor(pos), math.ceil(pos)
        return round(lat[lo] if lo == hi else lat[lo] + (lat[hi] - lat[lo]) * (pos - lo), 3)
    return {
        "k": k, "cases": len(rows),
        "precision": round(sum(r["precision"] for r in rows) / n, 4),
        "recall": round(sum(r["recall"] for r in rows) / n, 4),
        "mrr": round(sum(r["mrr"] for r in rows) / n, 4),
        "ndcg": round(sum(r["ndcg"] for r in rows) / n, 4),
        "stale_leakage": sum(r["stale_leak"] for r in rows),
        "future_leakage": sum(r["future_leak"] for r in rows),
        "stale_leakage_rate": round(
            sum(r["stale_leak"] for r in rows) / max(1, sum(len(r["returned"]) for r in rows)), 4),
        "cross_project_leakage": sum(r["cross_project_leak"] for r in rows),
        "cross_project_leakage_rate": round(
            sum(r["cross_project_leak"] for r in rows) / max(1, sum(len(r["returned"]) for r in rows)), 4),
        "future_leakage_rate": round(
            sum(r["future_leak"] for r in rows) / max(1, sum(len(r["returned"]) for r in rows)), 4),
        "temporal_validity_accuracy": round(
            1.0 - (sum(r["stale_leak"] + r["future_leak"] for r in rows)
                   / max(1, sum(len(r["returned"]) for r in rows))), 4),
        "conflict_preservation_rate": round(
            sum(1 for r in rows if r["conflict_preserved"] is True)
            / max(1, sum(1 for r in rows if r["conflict_preserved"] is not None)), 4),
        "context_assembly_correctness": round(
            sum(1 for r in rows if r["context_ok"]) / n, 4),
        "empty_ok": (all(r["empty_ok"] for r in empty_rows) if empty_rows else None),
        "latency_ms": {"p50": pct(.5), "p95": pct(.95), "p99": pct(.99)},
        "rows": rows,
    }
