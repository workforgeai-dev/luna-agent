"""Phase 5E: avaliação sintética e campanha live do Knowledge Plane.

Duas camadas explícitas:

1. métricas de ranking contra ground truth sintético (determinísticas);
2. campanha opcional com Qdrant + bge-m3 reais, sempre em colecção temporária
   e sem documentos de utilizador.

Nenhum resultado simulado é apresentado como benchmark real; a campanha live
usa o provider local e falha fechado se os serviços não estiverem disponíveis.
"""
from __future__ import annotations

import json
import os
import re
import resource
import time
import urllib.request
import uuid
from pathlib import Path
from typing import Optional

from .knowledge_observability import (
    KnowledgeObserver, evaluate_cases, read_audit_events, aggregate,
)

LABEL_RE = re.compile(r"LABEL_(d\d{4})_")


def build_synthetic_dataset(size: int, *, seed: int = 20261107) -> dict:
    """Gera corpus sintético com labels e ground truth determinístico."""
    if size < 8:
        raise ValueError("corpus mínimo 8")
    now = time.time()
    docs = []
    for i in range(size):
        label = f"d{i:04d}"
        token = f"LABEL_{label}_"
        project = "eval-other" if i % 13 == 0 else "eval"
        content = f"{token} synthetic knowledge item {i % 5} seed {seed} {token}"
        expires = now - 3600 if i % 7 == 0 else None
        valid_from = now + 3600 if i % 11 == 0 else None
        docs.append({
            "label": label, "token": token, "project": project,
            "content": content, "expires_at": expires, "valid_from": valid_from,
            "confidence": ("CONFIRMED", "USER_STATED", "MODEL_INFERRED")[i % 3],
        })
    current = [d for d in docs if d["project"] == "eval"
               and not d["expires_at"] and not d["valid_from"]]
    stale = [d for d in docs if d["project"] == "eval" and d["expires_at"]]
    future = [d for d in docs if d["project"] == "eval" and d["valid_from"]]
    other = [d for d in docs if d["project"] != "eval"]
    cases = []
    for d in current[:min(6, len(current))]:
        cases.append({"query": d["token"], "relevant": [d["label"]],
                      "stale": [], "future": [], "other": []})
    if stale:
        cases.append({"query": stale[0]["token"], "relevant": [],
                      "stale": [stale[0]["label"]], "future": [], "other": []})
    if future:
        cases.append({"query": future[0]["token"], "relevant": [],
                      "stale": [], "future": [future[0]["label"]], "other": []})
    if other:
        cases.append({"query": other[0]["token"], "relevant": [],
                      "stale": [], "future": [], "other": [other[0]["label"]]})
    # par contraditório com a mesma confiança: ambos devem sobreviver
    conflict_a, conflict_b = "d9000", "d9001"
    docs += [
        {"label": conflict_a, "token": "LABEL_CONFLICT_", "project": "eval",
         "content": f"LABEL_{conflict_a}_ LABEL_CONFLICT_ A usa Podman",
         "expires_at": None, "valid_from": None,
         "confidence": "USER_STATED", "subject": "runtime"},
        {"label": conflict_b, "token": "LABEL_CONFLICT_", "project": "eval",
         "content": f"LABEL_{conflict_b}_ LABEL_CONFLICT_ A usa Docker",
         "expires_at": None, "valid_from": None,
         "confidence": "USER_STATED", "subject": "runtime"},
    ]
    cases.append({"query": "LABEL_CONFLICT_", "relevant": [conflict_a, conflict_b],
                  "stale": [], "future": [], "other": [], "conflict": True})
    return {"size": size, "seed": seed, "docs": docs, "cases": cases}


def _ranking(rows: list) -> list[str]:
    labels = []
    for row in rows:
        m = LABEL_RE.search(getattr(row, "text", ""))
        if m:
            labels.append(f"d{m.group(1)[1:]}")
    return labels


def _drop(url: str, collection: str) -> None:
    try:
        urllib.request.urlopen(urllib.request.Request(
            f"{url}/collections/{collection}", method="DELETE"), timeout=10).read()
    except Exception:
        pass


def _up(url: str) -> bool:
    try:
        urllib.request.urlopen(url, timeout=2).read()
        return True
    except Exception:
        return False


def _sweep_stale_eval_collections(url: str) -> None:
    """Remove apenas colecções de avaliação com prefixo 5E, nunca user data."""
    try:
        data = json.load(urllib.request.urlopen(f"{url}/collections", timeout=5))
        names = [c.get("name", "") for c in data.get("result", {}).get("collections", [])]
    except Exception:
        return
    for name in names:
        if name.startswith(("luna_5e_eval_", "luna_5e_empty_")):
            _drop(url, name)


def run_live_campaign(*, qdrant_url: str = "http://127.0.0.1:6333",
                      ollama_url: str = "http://127.0.0.1:11434",
                      sizes=(12, 36, 72), k: int = 5) -> dict:
    """Campanha real pequena; devolve BLOCKED se Qdrant/Ollama não estiverem up."""
    if not (_up(f"{qdrant_url}/collections") and _up(f"{ollama_url}/api/tags")):
        return {"status": "BLOCKED", "reason": "Qdrant/Ollama indisponível",
                "sizes": list(sizes)}
    from .embeddings import OllamaEmbeddingProvider
    from .memory import MemoryStore
    from .memory_governance import consolidate
    from .knowledge_observability import evaluate_cases

    _sweep_stale_eval_collections(qdrant_url)
    provider = OllamaEmbeddingProvider(
        endpoint=f"{ollama_url}/api/embed", model="bge-m3", timeout=120)
    results = []
    for size in sizes:
        coll = f"luna_5e_eval_{uuid.uuid4().hex[:8]}"
        project = f"eval-{size}"
        data = build_synthetic_dataset(size)
        # project_id do dataset é "eval"; a campanha usa um projecto isolado.
        observer_path = Path(f"/tmp/luna-5e-metrics-{uuid.uuid4().hex}.jsonl")
        observer = KnowledgeObserver(observer_path)
        st = MemoryStore(
            qdrant_url=qdrant_url, embed_endpoint=f"{ollama_url}/api/embed",
            embed_model="bge-m3", collection=coll, timeout=120,
            embedding_provider=provider, observer=observer)
        emb_times = []
        try:
            st.writer.ensure_collection(coll)
            for d in data["docs"]:
                t0 = time.perf_counter()
                st.add(d["content"], project_id=project,
                       type="FACT", confidence=d["confidence"],
                       expires_at=d["expires_at"], valid_from=d["valid_from"],
                       subject=d.get("subject", ""))
                emb_times.append((time.perf_counter() - t0) * 1000)
            consolidate(st, project)
            rankings, latencies = {}, []
            for case in data["cases"]:
                t0 = time.perf_counter()
                rows = st.search(case["query"], project_id=project, top_k=k)
                latencies.append((time.perf_counter() - t0) * 1000)
                rankings[case["query"]] = _ranking(rows)
            ev = evaluate_cases(data["cases"], rankings, k=k,
                                latencies_ms=latencies)
            results.append({
                "size": size,
                "docs": len(data["docs"]),
                "cases": len(data["cases"]),
                "metrics": {k2: v for k2, v in ev.items() if k2 != "rows"},
                "embedding_ms": {
                    "mean": round(sum(emb_times) / len(emb_times), 2) if emb_times else 0,
                    "p95": round(sorted(emb_times)[int(len(emb_times) * .95)] if emb_times else 0, 2),
                },
            })
        finally:
            _drop(qdrant_url, coll)
            try:
                observer_path.unlink()
            except OSError:
                pass
    # resultado vazio numa colecção real, sem pontos
    empty_coll = f"luna_5e_empty_{uuid.uuid4().hex[:8]}"
    empty_ok = None
    try:
        empty_st = MemoryStore(
            qdrant_url=qdrant_url, embed_endpoint=f"{ollama_url}/api/embed",
            embed_model="bge-m3", collection=empty_coll, timeout=120,
            embedding_provider=provider)
        empty_st.writer.ensure_collection(empty_coll)
        empty_ok = len(empty_st.search("LABEL_NONEXISTENT_", project_id="eval-empty",
                                       top_k=k)) == 0
    finally:
        _drop(qdrant_url, empty_coll)
    # overhead de instrumentação isolado
    overhead_path = Path(f"/tmp/luna-5e-overhead-{uuid.uuid4().hex}.jsonl")
    obs = KnowledgeObserver(overhead_path)
    t0 = time.perf_counter()
    for i in range(1000):
        obs.record("knowledge.memory.search", project_id="overhead",
                   candidates=i, accepted=1, duration_ms=0.1)
    overhead_ms = (time.perf_counter() - t0) * 1000
    try:
        overhead_path.unlink()
    except OSError:
        pass
    rss = resource.getrusage(resource.RUSAGE_SELF)
    return {
        "status": "OK", "generated_at": round(time.time(), 3),
        "sizes": list(sizes), "k": k, "results": results,
        "empty_collection_ok": empty_ok,
        "overhead": {"events": 1000, "total_ms": round(overhead_ms, 2),
                     "per_event_us": round(overhead_ms * 1000 / 1000, 2)},
        "resources": {"cpu_user_s": round(rss.ru_utime, 3),
                      "cpu_system_s": round(rss.ru_stime, 3),
                      "max_rss_kb": int(rss.ru_maxrss)},
        "limitations": [
            "corpus sintético, não representa recall de documentos reais",
            "latência local inclui Qdrant e bge-m3; não é um SLA",
            "sem reranker/sparse nesta campanha de memória",
        ],
    }


def write_report(path: Path, report: dict) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n",
                          encoding="utf-8")
