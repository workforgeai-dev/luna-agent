"""Subcomando `ai research`: objectivos de investigação contínua (M25).

  ai research list [--project P]        objectivos, estado, próxima revalidação
  ai research show <id>                 pergunta, fontes, claims, conflitos
  ai research add <id> --question "..." criar um objectivo (MANUAL por omissão)
  ai research run <id> [--dry-run]      correr um ciclo AGORA
  ai research due [--json]              o que está a pedir revalidação
  ai research sources <id>              fontes vistas e grupos de independência
  ai research why [<id>]                histórico estruturado de ciclos
  ai research rm <id>

Não há `ai research crawl`. Não existe caminho que vá à rede por iniciativa
própria: os provedores são injectados e o provedor web é um slot vazio por
omissão — sem nada registado, a investigação corre em LOCAL_ONLY e diz que o
estado actual do mundo externo não foi consultado.

A pergunta é sempre do operador. Nenhuma fonte observada a redefine.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from . import research as R
from .config import AgentConfig
from .context import default_project_id
from .knowledge import Scope

_TTY = sys.stdout.isatty()
def _c(code, s): return f"\033[{code}m{s}\033[0m" if _TTY else s
BOLD = lambda s: _c("1", s); DIM = lambda s: _c("2", s)
GRN = lambda s: _c("32", s); RED = lambda s: _c("31", s); YEL = lambda s: _c("33", s)
CYN = lambda s: _c("36", s)

_STCOL = {"COMPLETE": GRN, "PARTIAL": YEL, "CONFLICTED": RED, "INITIAL": DIM}
_CLAIMCOL = {"FACT": GRN, "EVIDENCE_SUPPORTED": GRN, "CONFLICTING": RED,
             "INFERENCE": YEL, "ASSUMPTION": YEL, "UNCERTAIN": YEL, "UNKNOWN": DIM}
_FRESHCOL = {"FRESH": GRN, "AGING": YEL, "STALE": RED, "UNKNOWN": DIM}


def _when(ts: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts)) if ts else "-"


def _cmd_list(cfg, args) -> int:
    objs = R.store_for(cfg).list(project=args.project or "")
    if not objs:
        print(DIM("sem objectivos de investigação — nada corre sozinho"))
        return 0
    print(BOLD(f"{'ID':<18}{'ESTADO':<12}{'MODO':<12}{'CADÊNCIA':<10}"
               f"{'CICLOS':>7}{'FONTES':>8}{'CONFL':>7}  PRÓXIMA"))
    now = time.time()
    for o in objs:
        col = _STCOL.get(o.status, lambda s: s)
        due = R.due_at(o, now=now)
        nxt = "manual" if o.cadence == "MANUAL" else (
            YEL("devida") if due and now >= due else _when(due))
        print(f"{o.research_id:<18}{col(f'{o.status:<12}')}{o.mode:<12}{o.cadence:<10}"
              f"{o.cycles:>7}{len(o.sources):>8}{len(o.conflicts):>7}  {nxt}")
        print(DIM(f"  {o.question[:100]}"))
    return 0


def _cmd_show(cfg, args) -> int:
    o = R.store_for(cfg).get(args.research_id)
    if o is None:
        print(RED(f"objectivo desconhecido: {args.research_id}"), file=sys.stderr)
        return 2
    print(BOLD(f"INVESTIGAÇÃO {o.research_id}"))
    print(f"  pergunta       {o.question}")
    for label, val in (("projecto", o.project), ("scope", o.scope), ("cadência", o.cadence),
                       ("modo", o.mode), ("estado", o.status),
                       ("paragem", o.stop_reason or "-")):
        print(f"  {label:<14} {val}")
    print(f"  {'confirmado':<14} " + (GRN("RESEARCH_CONFIRMED") if o.confirmed else
          YEL("RESEARCH_COMPLETED (sem confirmação)") if o.cycles else DIM("-")))
    print(f"  {'ciclos':<14} {o.cycles}  (rondas {o.rounds_total})")
    print(f"  {'último':<14} {_when(o.last_researched)}")
    print(f"  {'próximo':<14} {_when(R.due_at(o))}" if o.cadence != "MANUAL"
          else f"  {'próximo':<14} manual")
    clusters = R.independence_clusters(o.source_objects())
    print(f"  {'fontes':<14} {len(o.sources)} em {len(clusters)} grupo(s) independente(s)"
          + (DIM(f"  ({len(o.sources) - len(clusters)} derivada(s))")
             if len(o.sources) > len(clusters) else ""))
    rep = o.last_report or {}
    if rep.get("claims"):
        print(BOLD("\n  AFIRMAÇÕES"))
        for c in rep["claims"]:
            sc = _CLAIMCOL.get(c["status"], lambda s: s)
            fc = _FRESHCOL.get(c["freshness"], lambda s: s)
            print(f"    {sc(c['status']):<28} {fc(c['freshness']):<20} "
                  f"{c['evidence']} evid.  {c['subject']} = {c['value']}")
    if o.conflicts:
        print(BOLD("\n  CONFLITOS POR RESOLVER"))
        for k in o.conflicts:
            print(RED(f"    {k['subject']}: {k['a']['value']!r} vs {k['b']['value']!r}"))
            if k.get("hint"):
                print(DIM(f"      {k['hint']}"))
    if rep.get("differential"):
        print(BOLD("\n  DIFERENCIAL DO ÚLTIMO CICLO"))
        for kind, keys in rep["differential"].items():
            print(f"    {kind:<14} {len(keys)}")
    if rep.get("promotions"):
        print(BOLD("\n  ACTUALIZAÇÃO DE CONHECIMENTO"))
        for p in rep["promotions"]:
            print(f"    {p['decision']:<12} {p.get('reason', '')[:70]}")
    if rep.get("notes"):
        print(BOLD("\n  NOTAS"))
        for n in rep["notes"]:
            print(YEL(f"    {n}"))
    return 0


def _cmd_add(cfg, args) -> int:
    root = Path(args.root).expanduser().resolve() if args.root else Path.cwd().resolve()
    o = R.ResearchObjective(
        research_id=args.research_id, question=args.question,
        project=args.project or default_project_id(root), scope=args.scope,
        cadence=args.cadence, created_at=time.time(), note=args.note or "",
        budget=R.Budget(max_sources=int(args.max_sources), max_rounds=int(args.max_rounds),
                        max_llm_calls=int(args.max_llm_calls),
                        max_seconds=float(args.max_seconds)).to_dict())
    try:
        R.validate_objective(o)
    except R.ResearchError as e:
        print(RED(f"objectivo recusado: {e}"), file=sys.stderr)
        return 2
    st = R.store_for(cfg)
    if st.get(o.research_id) is not None:
        print(RED(f"já existe um objectivo com id {o.research_id!r}"), file=sys.stderr)
        return 2
    o.next_due = R.due_at(o)
    st.put(o)
    print(GRN(f"objectivo {o.research_id} criado")
          + DIM(f"  scope={o.scope} projecto={o.project} cadência={o.cadence}"))
    print(DIM(f"  correr agora: `ai research run {o.research_id}`"))
    if o.cadence != "MANUAL":
        print(DIM(f"  revalidação automática exige um watch explícito: "
                  f"`ai watch add <id> --type RESEARCH --action refresh_research "
                  f"--target {o.research_id}`"))
    return 0


def _cmd_run(cfg, args) -> int:
    st = R.store_for(cfg)
    o = st.get(args.research_id)
    if o is None:
        print(RED(f"objectivo desconhecido: {args.research_id}"), file=sys.stderr)
        return 2
    providers = R.build_providers(cfg, project_id=o.project)
    mode = R.plan_mode(providers)
    if args.dry_run:
        print(BOLD(f"dry-run {o.research_id}"))
        print(f"  modo            {mode}")
        print(f"  provedores      " + (", ".join(getattr(p, 'name', '?') for p in providers)
                                       or DIM("nenhum")))
        print(f"  orçamento       {json.dumps(o.budget)}")
        print(f"  pergunta        {o.question}")
        print(DIM("  nada foi recolhido, nenhum claim foi criado, nada foi promovido"))
        return 0
    from .taskmanager import TaskManager
    tm = TaskManager(cfg)
    task = tm.create(R.research_request(o), working_directory=str(Path.cwd()),
                     project=o.project, context={"surface": "ai",
                                                 "research": {"research_id": o.research_id}})
    # H: o ciclo é longo; sem o .run.lock um cancel/--resume concorrente era
    # apagado pelo save final (cópia em memória de antes do ciclo).
    with tm._exclusive(task.id):
        rep = R.run_cycle(o, cfg, task=task, providers=providers, store=st)
        if not args.no_promote:
            R.knowledge_update(task, o, rep, config=cfg, store=st)
        tm.store.save(task)
    col = _STCOL.get(rep.status, lambda s: s)
    print(f"{col(rep.status)}  paragem={rep.stop_reason}  "
          + (GRN("CONFIRMADO") if rep.confirmed else YEL("não confirmado")))
    print(f"  fontes {rep.sources_seen} ({rep.sources_new} novas) em {rep.clusters} "
          f"grupo(s) independente(s); {rep.derivative_sources} derivada(s)")
    print(f"  claims {len(rep.claims)}  conflitos {len(rep.unresolved)}  "
          f"rondas {rep.spend.get('rounds')}  llm {rep.spend.get('llm_calls')}")
    for n in rep.notes:
        print(YEL(f"  {n}"))
    for e in rep.provider_errors:
        print(RED(f"  provedor falhou: {e}"))
    print(DIM(f"  task {task.id} · `ai research show {o.research_id}` para o detalhe"))
    return 0


def _cmd_due(cfg, args) -> int:
    now = time.time()
    due = [o for o in R.store_for(cfg).list(project=args.project or "") if R.is_due(o, now=now)]
    if args.json:
        print(json.dumps([{"research_id": o.research_id, "question": o.question,
                           "cadence": o.cadence, "cycles": o.cycles} for o in due],
                         ensure_ascii=False, indent=1))
        return 0
    if not due:
        print(DIM("nada a revalidar"))
        return 0
    for o in due:
        print(f"{YEL('devida'):<16}{o.research_id:<18}{o.cadence:<10}{o.question[:60]}")
    return 0


def _cmd_sources(cfg, args) -> int:
    o = R.store_for(cfg).get(args.research_id)
    if o is None:
        print(RED(f"objectivo desconhecido: {args.research_id}"), file=sys.stderr)
        return 2
    srcs = {s.source_id: s for s in o.source_objects()}
    if not srcs:
        print(DIM("nenhuma fonte recolhida ainda"))
        return 0
    clusters = R.independence_clusters(list(srcs.values()))
    print(BOLD(f"{len(srcs)} fonte(s) em {len(clusters)} grupo(s) de independência"))
    for cid, members in sorted(clusters.items()):
        rep = srcs[cid]
        print(GRN(f"\n  grupo {cid[:8]}  ({len(members)} fonte(s))"))
        print(f"    {BOLD('original')}  {rep.primacy:<20} {rep.publisher}")
        print(f"      {rep.canonical[:110]}")
        print(DIM(f"      publicado {_when(rep.published_at or 0)} · "
                  f"recolhido {_when(rep.retrieved_at)} · tipo {rep.type}"))
        for sid in members:
            if sid == cid:
                continue
            d = srcs[sid]
            print(DIM(f"    derivada  {d.publisher:<24} {d.canonical[:80]}"))
    print(DIM(f"\n  corroboração independente = {len(clusters)}, não {len(srcs)}"))
    return 0


def _cmd_why(cfg, args) -> int:
    rows = R.history(cfg, research_id=args.research_id or "", limit=args.limit)
    if not rows:
        print(DIM("sem histórico de investigação"))
        return 0
    for r in rows:
        print(f"{_when(r.get('ts', 0))} {BOLD(r.get('event', ''))}  {r.get('research_id', '')}")
        for k, v in r.items():
            if k in ("ts", "event", "research_id"):
                continue
            print(f"    {k:<14} {v}")
    return 0


def _cmd_rm(cfg, args) -> int:
    if R.store_for(cfg).remove(args.research_id):
        print(GRN(f"objectivo {args.research_id} removido")
              + DIM("  (o conhecimento já promovido fica na memória; use `ai memory`)"))
        return 0
    print(RED(f"objectivo desconhecido: {args.research_id}"), file=sys.stderr)
    return 2


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(
        prog="ai research",
        description="investigação contínua governada: pergunta -> fonte -> evidência -> "
                    "claim -> verificação -> conhecimento.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("list", help="objectivos e estado")
    p.add_argument("--project", default="")

    p = sub.add_parser("show", help="detalhe de um objectivo")
    p.add_argument("research_id")

    p = sub.add_parser("add", help="criar um objectivo (cadência MANUAL por omissão)")
    p.add_argument("research_id")
    p.add_argument("--question", required=True)
    p.add_argument("--project", default="")
    p.add_argument("--root", default="", help="raiz do projecto (omissão: cwd)")
    p.add_argument("--scope", default=Scope.PROJECT, choices=[Scope.PROJECT, Scope.PRIVATE])
    p.add_argument("--cadence", default="MANUAL", choices=list(R.CADENCE))
    p.add_argument("--max-sources", dest="max_sources", default="25")
    p.add_argument("--max-rounds", dest="max_rounds", default="4")
    p.add_argument("--max-llm-calls", dest="max_llm_calls", default="6")
    p.add_argument("--max-seconds", dest="max_seconds", default="120")
    p.add_argument("--note", default="")

    p = sub.add_parser("run", help="correr um ciclo de investigação agora")
    p.add_argument("research_id")
    p.add_argument("--dry-run", action="store_true",
                   help="mostra modo, provedores e orçamento; não recolhe nada")
    p.add_argument("--no-promote", action="store_true",
                   help="não propõe nada à memória governada")

    p = sub.add_parser("due", help="objectivos que pedem revalidação")
    p.add_argument("--project", default="")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("sources", help="fontes vistas e grupos de independência")
    p.add_argument("research_id")

    p = sub.add_parser("why", help="histórico estruturado de ciclos")
    p.add_argument("research_id", nargs="?", default="")
    p.add_argument("--limit", type=int, default=20)

    p = sub.add_parser("rm", help="remover o objectivo")
    p.add_argument("research_id")

    args = ap.parse_args(argv)
    cfg = AgentConfig().ensure()
    handlers = {"list": _cmd_list, "show": _cmd_show, "add": _cmd_add, "run": _cmd_run,
                "due": _cmd_due, "sources": _cmd_sources, "why": _cmd_why, "rm": _cmd_rm}
    return handlers[args.cmd](cfg, args)
