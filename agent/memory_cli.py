"""Subcomando `ai memory`: memória persistente por projeto (colecção `ai_memory`).
  ai memory list      [--project P] [--type T] [--status S]
  ai memory search    [--project P] <query>
  ai memory add       [--project P] [--type T] [--confidence C] [--scope S]
                      [--valid-from T] [--valid-until T] <conteúdo>
  ai memory supersede [--project P] <id> <novo conteúdo>
  ai memory inspect   [--project P] <id>
  ai memory revalidate[--project P] <id> --source S [--observed-at T]
  ai memory forget    [--project P] <id>       (deixa tombstone sem conteúdo)
  ai memory invalidate[--project P] <id>
  ai memory purge     [--project P] [--yes]
  ai memory audit     [--project P]
  ai memory consolidate [--project P] [--dry-run]
  ai memory health

Comandos mutantes passam por confirmação quando destrutivos. Segredos são rejeitados.
`audit`/`consolidate`: M14 — consolidação determinística (dedup/conflito por
confiança/expiração), invocação SEMPRE explícita, nunca em background."""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from .config import AgentConfig
from .context import default_project_id
from .knowledge import KnowledgeUnavailable, Scope
from .memory import (CONFIDENCE, SecretRejected, TOMBSTONED, TYPES,
                     build_memory_store, freshness as _freshness)

_TTY = sys.stdout.isatty()
def _c(code, s): return f"\033[{code}m{s}\033[0m" if _TTY else s
BOLD = lambda s: _c("1", s); DIM = lambda s: _c("2", s)
GRN = lambda s: _c("32", s); RED = lambda s: _c("31", s); YEL = lambda s: _c("33", s)


def _project(explicit) -> str:
    return explicit if explicit else default_project_id(Path.cwd())


def _store(cfg):
    st = build_memory_store(cfg)
    if st is None:
        print(RED("memória desativada (AI_MEMORY=0)"), file=sys.stderr)
        raise SystemExit(2)
    return st


def _row(pl: dict) -> str:
    mark = {"ACTIVE": GRN("●"), "SUPERSEDED": DIM("○"), "INVALIDATED": RED("✗"),
           "EXPIRED": YEL("⏱"), TOMBSTONED: DIM("⌫")}.get(pl.get("status"), " ")
    return (f"{mark} {DIM(pl.get('mem_id','')[:12]):12} {BOLD(pl.get('type','')):13} "
            f"{DIM(pl.get('confidence','')):13} {pl.get('content','')[:70]}")


def main(argv) -> int:
    try:
        return _dispatch(argv)
    except KnowledgeUnavailable as e:
        print(RED(f"memória indisponível (túnel/Qdrant fechado?): {e}"), file=sys.stderr)
        return 1


def _dispatch(argv) -> int:
    cfg = AgentConfig()
    ap = argparse.ArgumentParser(prog="ai memory", add_help=True)
    ap.add_argument("--project", default=None)
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("list"); p.add_argument("--type"); p.add_argument("--status", default="ACTIVE")
    p = sub.add_parser("search"); p.add_argument("query", nargs="+")
    p = sub.add_parser("add"); p.add_argument("content", nargs="+")
    p.add_argument("--type", choices=TYPES); p.add_argument("--confidence", choices=CONFIDENCE, default="USER_STATED")
    p.add_argument("--scope", choices=(Scope.PROJECT, Scope.PRIVATE, Scope.GLOBAL), default=Scope.PROJECT)
    p.add_argument("--tags", default="")
    p.add_argument("--valid-from", type=float, default=None)
    p.add_argument("--valid-until", type=float, default=None)
    p = sub.add_parser("supersede"); p.add_argument("mem_id"); p.add_argument("content", nargs="+")
    p = sub.add_parser("inspect"); p.add_argument("mem_id")
    p = sub.add_parser("revalidate"); p.add_argument("mem_id")
    p.add_argument("--source", required=True)
    p.add_argument("--observed-at", type=float, default=None)
    p = sub.add_parser("forget"); p.add_argument("mem_id")
    p = sub.add_parser("invalidate"); p.add_argument("mem_id")
    p = sub.add_parser("purge"); p.add_argument("--yes", action="store_true")
    sub.add_parser("audit")
    p = sub.add_parser("consolidate"); p.add_argument("--dry-run", action="store_true")
    sub.add_parser("health")

    args = ap.parse_args(argv)
    if not args.cmd:
        ap.print_help(); return 2
    pid = _project(args.project)

    if args.cmd == "health":
        st = _store(cfg); h = st.health()
        ok = h.get("available")
        print((GRN("● memória disponível") if ok else RED("● memória indisponível")) +
              DIM(f"  colecção={h.get('collection','ai_memory')} pontos={h.get('points','?')}"
                  if ok else f"  {h.get('error','')}"))
        return 0 if ok else 1

    st = _store(cfg)
    if args.cmd == "list":
        rows = st.list(pid, type=args.type, status=(args.status or None))
        if not rows:
            print(DIM(f"(sem memórias em {pid})")); return 0
        for pl in rows:
            print(_row(pl))
        print(DIM(f"\n{len(rows)} memórias · projeto={pid}"))
        return 0
    if args.cmd == "search":
        chunks = st.search(" ".join(args.query), project_id=pid)
        if not chunks:
            print(DIM("(sem resultados)")); return 0
        for c in chunks:
            print(f"  {GRN(f'{c.score:.3f}')}  {BOLD(c.content_type):12} {c.text[:80]}")
            print(DIM(f"        {c.provenance()}"))
        return 0
    if args.cmd == "add":
        try:
            item = st.add(" ".join(args.content), project_id=pid, type=args.type,
                          confidence=args.confidence, scope=args.scope,
                          tags=[t for t in args.tags.split(",") if t],
                          valid_from=args.valid_from, valid_until=args.valid_until)
        except SecretRejected as e:
            print(RED(f"recusado: {e}"), file=sys.stderr); return 1
        print(GRN("guardado ") + f"{item.id}  {DIM(item.type)}  projeto={pid}")
        return 0
    if args.cmd == "supersede":
        item = st.supersede(args.mem_id, " ".join(args.content), project_id=pid)
        print(GRN("substituído ") + f"{args.mem_id} -> {item.id}  (histórico preservado)")
        return 0
    if args.cmd == "inspect":
        pl = st.inspect(args.mem_id, project_id=pid)
        if not pl:
            print(RED(f"memória {args.mem_id} não encontrada em {pid}"), file=sys.stderr); return 1
        for k in ("mem_id", "type", "confidence", "status", "scope", "source", "supersedes",
                  "created_at", "updated_at", "expires_at", "valid_from", "valid_until",
                  "last_verified_at", "content_hash", "verification", "content"):
            print(f"  {k:16}: {pl.get(k)}")
        return 0
    if args.cmd == "revalidate":
        from .memory import MemoryError_
        try:
            pl = st.revalidate(args.mem_id, project_id=pid, evidence={
                "source": args.source,
                "observed_at": args.observed_at if args.observed_at is not None else time.time(),
                "verifier": "cli",
            })
        except MemoryError_ as e:
            print(RED(f"revalidação recusada: {e}"), file=sys.stderr); return 1
        if pl is None:
            print(RED(f"memória {args.mem_id} não encontrada em {pid}"), file=sys.stderr); return 1
        print(GRN("revalidada ") + f"{args.mem_id}  last_verified_at={pl.get('last_verified_at')}")
        return 0
    if args.cmd == "forget":
        ok = st.forget(args.mem_id, project_id=pid)
        if ok:
            t = st.get_tombstone(args.mem_id, project_id=pid) or {}
            print(GRN("esquecido") + DIM(f"  tombstone={t.get('mem_id','')} hash={t.get('content_hash','')[:12]}…"))
        else:
            print(RED("não encontrado"))
        return 0 if ok else 1
    if args.cmd == "invalidate":
        ok = st.invalidate(args.mem_id, project_id=pid)
        print(GRN("invalidado (histórico mantido)") if ok else RED("não encontrado")); return 0 if ok else 1
    if args.cmd == "purge":
        if not args.yes:
            r = input(YEL(f"apagar TODAS as memórias de {pid}? [s/N] "))
            if r.strip().lower() not in ("s", "sim", "y", "yes"):
                print(DIM("cancelado")); return 0
        n = st.purge(pid)
        print(GRN(f"purga: {n} memórias removidas de {pid}")); return 0
    if args.cmd == "audit":
        rows = st.list(pid, status=None, limit=1000)
        by_status, by_type, fresh_count = {}, {}, {"FRESH": 0, "AGING": 0, "STALE": 0}
        for pl in rows:
            by_status[pl.get("status", "?")] = by_status.get(pl.get("status", "?"), 0) + 1
            by_type[pl.get("type", "?")] = by_type.get(pl.get("type", "?"), 0) + 1
            fresh_count[_freshness(pl)] = fresh_count.get(_freshness(pl), 0) + 1
        print(BOLD(f"auditoria de memória · projeto={pid} · {len(rows)} itens"))
        print(DIM("  por estado: ") + ", ".join(f"{k}={v}" for k, v in sorted(by_status.items())))
        print(DIM("  por tipo:   ") + ", ".join(f"{k}={v}" for k, v in sorted(by_type.items())))
        print(DIM("  freshness:  ") + ", ".join(f"{k}={v}" for k, v in fresh_count.items()))
        return 0
    if args.cmd == "consolidate":
        from .memory_governance import consolidate
        summary = consolidate(st, pid, dry_run=args.dry_run)
        label = DIM("(dry-run, nada escrito) ") if args.dry_run else ""
        print(BOLD(f"consolidação {label}· projeto={pid}"))
        print(f"  expirados: {summary['expired']}  duplicados_invalidados: {summary['duplicates_invalidated']}  "
              f"conflitos_resolvidos: {summary['conflicts_resolved']}  "
              f"conflitos_por_resolver: {summary['conflicts_unresolved']}")
        for d in summary["details"]:
            print(DIM(f"    {d}"))
        return 0
    return 2
