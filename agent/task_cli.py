"""Subcomando `ai task`: gestão de tasks como unidades de trabalho persistentes.
  ai task list [--project P] [--status S] [--all]
  ai task show <id>
  ai task create "<pedido>" [--project P] [--cwd D] [--autonomy A]
  ai task resume <id> [--yes]
  ai task pause <id>
  ai task cancel <id>
  ai task artifacts <id>
  ai task events <id> [-n N]
  ai task archive <id>
  ai task search "<query>"
Output compacto; sem despejar histórico completo.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .config import AgentConfig
from .checkpoint import CheckpointRejected
from .contracts import Autonomy, Step, TaskState
from .policy import PolicyResult
from .runtime import ConfirmationDeferred
from .taskmanager import TaskBusy, TaskManager

_TTY = sys.stdout.isatty()
def _c(code, s): return f"\033[{code}m{s}\033[0m" if _TTY else s
BOLD = lambda s: _c("1", s); DIM = lambda s: _c("2", s)
GRN = lambda s: _c("32", s); RED = lambda s: _c("31", s); YEL = lambda s: _c("33", s)

_STCOL = {"COMPLETED": GRN, "RUNNING": lambda s: s, "FAILED": RED, "CANCELLED": RED,
          "PAUSED": YEL, "WAITING_CONFIRMATION": YEL, "QUEUED": DIM, "VALIDATING": lambda s: s,
          "PLANNING": lambda s: s}


def _st(s: str) -> str:
    return _STCOL.get(s, lambda x: x)(s)


def _make_confirm(assume_yes: bool):
    """Interativo num TTY; sem TTY (e sem --yes) DIFERE (task fica WAITING_CONFIRMATION
    e sobrevive ao fecho da CLI) em vez de recusar cegamente."""
    def confirm(step: Step, decision: PolicyResult) -> bool:
        if assume_yes and not decision.human_only:
            return True
        if not sys.stdin.isatty():
            raise ConfirmationDeferred()
        print()
        print(YEL("Confirmação necessária:") + f" [{decision.risk.value}] {step.tool}")
        for k, v in (getattr(step, "_raw_args", None) or step.args or {}).items():
            print(f"  {k}={v}")
        print(f"  {DIM(decision.reason)}")
        try:
            return input("  Aprovar? [s/N] ").strip().lower() in ("s", "sim", "y", "yes")
        except (EOFError, KeyboardInterrupt):
            raise ConfirmationDeferred()
    return confirm


def _make_progress(verbose: bool):
    def progress(event: str, **f):
        if not verbose:
            if event == "planned":
                print(DIM(f"  plano: {len(f.get('plan', []))} passos"))
            elif event in ("paused", "cancelled"):
                print(YEL(f"  {event}"))
            return
        if event == "planning": print(DIM("A planear..."))
        elif event == "planned":
            for i, s in enumerate(f.get("plan", []), 1): print(f"  {i}. {s}")
        elif event == "step":
            print(DIM(f"  · passo {f['n']} {f['tool']} [{f['risk']}/{f['decision']}]"))
        elif event == "result":
            print(f"  {GRN('✓') if f.get('ok') else RED('✗')} passo {f['n']}")
        elif event in ("paused", "cancelled"): print(YEL(f"  {event}"))
    return progress


def _show(tm: TaskManager, task) -> None:
    print(BOLD(f"TASK {task.id}"))
    print(f"Title:     {task.title or DIM('(sem título)')}")
    print(f"Status:    {_st(task.status.value)}")
    print(f"Project:   {task.project}")
    print(f"Mode:      {task.mode}   Autonomy: {task.autonomy.value}")
    print(f"Model:     {task.model or DIM('—')}")
    done = len([s for s in task.steps if s.status.value == 'DONE'])
    print(f"Step:      {done}/{len(task.plan) or len(task.steps) or '?'}")
    arts = tm.artifact_store(task.project).by_task(task.id)
    print(f"Artifacts: {len(arts)}")
    if task.pending_confirmation:
        pc = task.pending_confirmation
        print(YEL(f"Pendente:  {pc.get('tool')} [{pc.get('risk')}] {DIM(pc.get('reason',''))}"))
    if task.result:
        print(DIM("Result:    ") + task.result[:200])
    if task.error_records:
        print(RED("Erros:"))
        for e in task.error_records[:5]:
            print(f"  [{e['kind']}] {e['message'][:120]}")


def main(argv) -> int:
    ap = argparse.ArgumentParser(prog="ai task", add_help=True)
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("list"); p.add_argument("--project"); p.add_argument("--status"); p.add_argument("--all", action="store_true")
    p = sub.add_parser("show"); p.add_argument("id")
    p = sub.add_parser("create"); p.add_argument("request", nargs="+"); p.add_argument("--project")
    p.add_argument("--cwd", default=None); p.add_argument("--autonomy", choices=["standard", "cautious", "autonomous"], default="standard")
    p = sub.add_parser("resume"); p.add_argument("id"); p.add_argument("--yes", action="store_true"); p.add_argument("-v", "--verbose", action="store_true")
    p = sub.add_parser("pause"); p.add_argument("id")
    p = sub.add_parser("cancel"); p.add_argument("id")
    p = sub.add_parser("artifacts"); p.add_argument("id")
    p = sub.add_parser("events"); p.add_argument("id"); p.add_argument("-n", type=int, default=20)
    p = sub.add_parser("archive"); p.add_argument("id")
    p = sub.add_parser("search"); p.add_argument("query", nargs="+")

    args = ap.parse_args(argv)
    if not args.cmd:
        ap.print_help(); return 2
    tm = TaskManager(AgentConfig())

    if args.cmd == "list":
        tasks = tm.list(project=args.project, status=args.status, include_archived=args.all)
        if not tasks:
            print(DIM("(sem tasks)")); return 0
        for t in tasks:
            done = len([s for s in t.steps if s.status.value == 'DONE'])
            print(f"  {DIM(t.id):14} {_st(t.status.value):20} {DIM(t.project[:18]):18} "
                  f"{done}p  {t.title[:48]}")
        print(DIM(f"\n{len(tasks)} tasks"))
        return 0
    if args.cmd == "show":
        t = tm.get(args.id)
        if not t: print(RED("task não encontrada"), file=sys.stderr); return 1
        _show(tm, t); return 0
    if args.cmd == "create":
        wd = args.cwd or str(Path.cwd())
        t = tm.create(" ".join(args.request), working_directory=wd, project=args.project,
                      autonomy=Autonomy(args.autonomy))
        print(GRN("criada ") + f"{BOLD(t.id)}  projeto={t.project}  status={t.status.value}")
        print(DIM(f"corre com: ai task resume {t.id}"))
        return 0
    if args.cmd == "resume":
        try:
            t = tm.resume(args.id, _make_confirm(args.yes), _make_progress(args.verbose))
        except (CheckpointRejected, TaskBusy) as e:
            print(RED(str(e)), file=sys.stderr)
            return 1
        if not t: print(RED("task não encontrada"), file=sys.stderr); return 1
        # M35: `!= FAILED` dava 0 a uma task INCOMPLETE — verificação que nunca
        # provou o objectivo a sair como sucesso num `ai task resume X && deploy`.
        # Mesma leitura de jobs.py: não-terminal é retomável, INCOMPLETE não é sucesso.
        _show(tm, t)
        return 0 if t.status in (TaskState.COMPLETED, TaskState.WAITING_CONFIRMATION,
                                 TaskState.PAUSED) else 1
    if args.cmd == "pause":
        t = tm.pause(args.id)
        if not t: print(RED("task não encontrada"), file=sys.stderr); return 1
        print(f"{_st(t.status.value)}  {DIM('(sinal de pausa registado; efetiva no próximo passo se estiver a correr)')}")
        return 0
    if args.cmd == "cancel":
        t = tm.cancel(args.id)
        if not t: print(RED("task não encontrada"), file=sys.stderr); return 1
        print(f"{_st(t.status.value)}  {DIM('(artefactos e logs preservados)')}")
        return 0
    if args.cmd == "artifacts":
        arts = tm.artifacts(args.id)
        if not arts: print(DIM("(sem artefactos)")); return 0
        for a in arts:
            print(f"  {DIM(a.id):26} {_st(a.status):12} {BOLD(a.type):12} v{a.version}  "
                  f"{a.name}  {DIM(f'{a.size}B')}")
        return 0
    if args.cmd == "events":
        evs = tm.events(args.id)
        for e in evs[-args.n:]:
            print(f"  {DIM(str(e.get('ts','')))} {e.get('event','')}")
        print(DIM(f"\n{len(evs)} eventos")); return 0
    if args.cmd == "archive":
        print(GRN("arquivada") if tm.archive(args.id) else RED("não encontrada (só tasks ativas)"))
        return 0
    if args.cmd == "search":
        res = tm.search(" ".join(args.query))
        for t in res:
            print(f"  {DIM(t.id):14} {_st(t.status.value):20} {t.title[:50]}")
        print(DIM(f"\n{len(res)} resultados")); return 0
    return 2
