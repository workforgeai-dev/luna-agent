"""CLI do `ai agent` (Fase J). Output enxuto por omissão; --verbose para diagnóstico.
Confirmação interativa antes de ações que a policy marca CONFIRM.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .config import AgentConfig
from .contracts import Autonomy, Step, Task, TaskState
from .policy import PolicyResult
from .taskmanager import TaskManager

# cores (só se TTY)
_TTY = sys.stdout.isatty()
def _c(code, s):
    return f"\033[{code}m{s}\033[0m" if _TTY else s
DIM = lambda s: _c("2", s)
BOLD = lambda s: _c("1", s)
RED = lambda s: _c("31", s)
GRN = lambda s: _c("32", s)
YEL = lambda s: _c("33", s)


def _make_confirm(assume_yes: bool):
    def confirm(step: Step, decision: PolicyResult) -> bool:
        print()
        print(YEL("Confirmação necessária:"))
        print(f"  [{decision.risk.value}] {step.tool}({_fmt_args(step.args)})")
        print(f"  {DIM(decision.reason)}")
        if assume_yes:
            print(f"  {DIM('--yes: aprovado automaticamente')}")
            return True
        if not sys.stdin.isatty():
            print(f"  {RED('sem TTY: recusado por segurança')}")
            return False
        try:
            ans = input("  Aprovar? [s/N] ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return False
        return ans in ("s", "sim", "y", "yes")
    return confirm


def _fmt_args(args: dict) -> str:
    parts = []
    for k, v in args.items():
        sv = str(v)
        if len(sv) > 60:
            sv = sv[:57] + "..."
        parts.append(f"{k}={sv}")
    return ", ".join(parts)


def _make_progress(verbose: bool):
    def progress(event: str, **f):
        if event == "planning":
            print(DIM("A planear..."))
        elif event == "planned":
            print(BOLD("Plano:"))
            for i, s in enumerate(f.get("plan", []), 1):
                print(f"  {i}. {s}")
            print()
        elif event == "rag":
            if verbose:
                m = f.get("meta", {})
                def _s(name, d):
                    if d.get("error"):
                        return f"{name}✗({d['error'][:24]})"
                    return f"{name}={d.get('n', 0)}·{d.get('latency_ms', 0)}ms"
                print(DIM(f"  CONTEXTO projeto={m.get('project_id')} · "
                          f"{_s('mem', m.get('memory', {}))} · {_s('docs', m.get('documents', {}))} · "
                          f"{_s('rag', m.get('rag', {}))} · sel={m.get('n_selected', 0)}"))
                print(DIM(f"  MODEL {f.get('model','')}"))
        elif event == "step":
            if verbose:
                print(DIM(f"  · passo {f['n']} {f['tool']} [{f['risk']}/{f['decision']}] {f.get('thought','')}"))
        elif event == "result":
            mark = GRN("✓") if f.get("ok") else RED("✗")
            print(f"  {mark} passo {f['n']}: {DIM(f.get('summary',''))}")
        elif event == "validating":
            print(DIM("A validar..."))
    return progress


def _render_final(task: Task):
    print()
    status = task.status.value
    col = GRN if status == "COMPLETED" else RED
    print(col(f"● {status}") + DIM(f"  (task {task.id})"))
    if task.result:
        print(task.result)
    if task.artifacts:
        from .knowledge import redact_secrets
        print(BOLD("\nArtefactos:"))
        for a in task.artifacts:
            print(f"  {redact_secrets(a)}")
    if task.validation:
        v = task.validation["verdict"]
        vc = {"PASS": GRN, "FAIL": RED, "PARTIAL": YEL}.get(v, DIM)
        print(BOLD("\nValidação: ") + vc(v))
        for c in task.validation.get("checks", []):
            m = GRN("✓") if c["ok"] else RED("✗")
            print(f"  {m} {c['check']}")
        for lim in task.validation.get("limitations", []):
            print(DIM(f"  ! {lim}"))
    if task.errors:
        print(RED("\nErros:"))
        for e in task.errors[:5]:
            print(f"  {e}")


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "mcp":
        from . import mcp_cli
        return mcp_cli.main(argv[1:])
    if argv and argv[0] == "memory":
        from . import memory_cli
        return memory_cli.main(argv[1:])
    if argv and argv[0] == "documents":
        from . import documents_cli
        return documents_cli.main(argv[1:])
    if argv and argv[0] == "task":
        from . import task_cli
        return task_cli.main(argv[1:])

    ap = argparse.ArgumentParser(prog="ai agent", description="Agente autónomo local (backend da plataforma).")
    ap.add_argument("request", nargs="*", help="a tarefa em linguagem natural")
    ap.add_argument("--resume", metavar="TASK_ID", help="retomar uma task interrompida")
    ap.add_argument("--list", action="store_true", help="listar tasks")
    ap.add_argument("--cwd", default=None, help="diretório de trabalho (default: atual)")
    ap.add_argument("--autonomy", choices=["standard", "cautious", "autonomous"], default="standard")
    ap.add_argument("--project", default=None, help="id do projeto (default: nome do diretório)")
    ap.add_argument("--no-rag", action="store_true", help="não consultar o conhecimento central")
    ap.add_argument("--yes", action="store_true", help="aprovar automaticamente (perigoso)")
    ap.add_argument("--verbose", "-v", action="store_true")
    args = ap.parse_args(argv)

    config = AgentConfig()
    if args.no_rag:
        config.rag_enabled = False
    config = config.ensure()
    tm = TaskManager(config)
    confirm = _make_confirm(args.yes)
    progress = _make_progress(args.verbose)

    if args.list:
        for t in tm.list():
            print(f"{t.id}  {t.status.value:22} {t.request[:60]}")
        return 0

    if args.resume:
        task = tm.resume(args.resume, confirm, progress)
        if not task:
            print(RED(f"task {args.resume} não encontrada"), file=sys.stderr)
            return 1
        print(BOLD(f"TASK {task.id}") + DIM(" (resume)"))
        _render_final(task)
        return 0 if task.status == TaskState.COMPLETED else 1

    request = " ".join(args.request).strip()
    if not request:
        ap.print_help()
        return 2

    wd = Path(args.cwd).expanduser().resolve() if args.cwd else Path.cwd()
    task = tm.create(request, working_directory=str(wd), project=args.project,
                     autonomy=Autonomy(args.autonomy), mode="agent")
    print(BOLD(f"TASK {task.id}"))
    task = tm.run(task, confirm, progress)
    _render_final(task)
    return 0 if task.status == TaskState.COMPLETED else 1


if __name__ == "__main__":
    raise SystemExit(main())
