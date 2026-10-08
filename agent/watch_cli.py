"""Subcomando `ai watch`: superfície de controlo da proactividade (M24).

  ai watch list                               estado de todos os watches
  ai watch show <id>                          definição + contadores + porquê
  ai watch add <id> --type T --action A ...   criar (OBSERVE por omissão)
  ai watch test <id>                          dry-run: observa, valida, NÃO age
  ai watch tick [--watch id]                  uma passagem de avaliação
  ai watch pause <id> | --all                 suspender (reversível)
  ai watch resume <id> | --all
  ai watch enable <id> | disable <id>
  ai watch authority <id> <OBSERVE|PREPARE|CONFIRM|AUTO>
  ai watch why [<id>]                         histórico estruturado de disparos
  ai watch rm <id>

Não há `ai watch start`/`daemon`: o subsistema não corre sozinho. `tick` é uma
passagem e termina — quem quiser periodicidade instala um systemd user timer
(ver docs/LUNA-PROACTIVE-INTELLIGENCE.md) e pode pará-lo quando quiser.

Elevar authority é SEMPRE um comando explícito do operador. Nenhum caminho
automático (modelo, memória, skill, outcome learning) lhe chega.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import watch as W
from .config import AgentConfig
from .context import default_project_id
from .knowledge import Scope

_TTY = sys.stdout.isatty()
def _c(code, s): return f"\033[{code}m{s}\033[0m" if _TTY else s
BOLD = lambda s: _c("1", s); DIM = lambda s: _c("2", s)
GRN = lambda s: _c("32", s); RED = lambda s: _c("31", s); YEL = lambda s: _c("33", s)
CYN = lambda s: _c("36", s)

_STCOL = {"HEALTHY": GRN, "DEGRADED": YEL, "PAUSED": DIM, "FAILED": RED}
_AUTHCOL = {"OBSERVE": DIM, "PREPARE": CYN, "CONFIRM": YEL, "AUTO": RED}


def _state(w: W.Watch) -> str:
    st = "PAUSED" if w.state == "PAUSED" else ("OFF" if not w.enabled else w.state)
    return _STCOL.get(st, lambda s: s)(st)


def _cmd_list(cfg, args) -> int:
    st = W.store_for(cfg)
    ws = st.list()
    if st.paused_all():
        print(YEL("⏸  proactividade GLOBALMENTE em pausa (ai watch resume --all)"))
    if not cfg.proactive_enabled:
        print(RED("⛔ AI_PROACTIVE=0 — subsistema desligado por ambiente"))
    if not ws:
        print(DIM("sem watches definidos — o subsistema proactivo está inerte"))
        return 0
    print(BOLD(f"{'ID':<18} {'TIPO':<14} {'AUTHORITY':<9} {'ESTADO':<9} "
               f"{'DISPAROS':<9} {'ÚTEIS':<6} ALVO"))
    for w in ws:
        auth = _AUTHCOL.get(w.authority, lambda s: s)(w.authority)
        alvo = w.target or f"(projecto {w.project})"
        print(f"{w.watch_id:<18} {w.type:<14} {auth:<18} {_state(w):<18} "
              f"{w.trigger_count:<9} {w.useful_count:<6} {alvo}")
    return 0


def _cmd_show(cfg, args) -> int:
    w = W.store_for(cfg).get(args.watch_id)
    if w is None:
        print(RED(f"watch desconhecido: {args.watch_id}"), file=sys.stderr)
        return 2
    d = w.to_dict()
    print(BOLD(f"WATCH {w.watch_id}") + DIM(f"  ({W.ACTION_TEMPLATES[w.action]['describe']})"))
    for k in ("type", "target", "condition", "action", "authority", "scope", "project",
              "root", "state", "enabled", "interval_s", "cooldown_s", "max_triggers",
              "budget"):
        print(f"  {k:<16} {d[k]}")
    print(DIM("  --- observação ---"))
    for k in ("last_checked", "last_triggered", "last_signature", "pending_reads",
              "consecutive_errors", "last_error"):
        print(f"  {k:<16} {d[k]}")
    print(DIM("  --- contabilidade ---"))
    tot = w.trigger_count or 1
    print(f"  {'disparos':<16} {w.trigger_count}")
    print(f"  {'úteis':<16} {w.useful_count} ({100 * w.useful_count // tot}% dos disparos)")
    print(f"  {'desnecessários':<16} {w.unnecessary_count}")
    print(f"  {'suprimidos':<16} {w.suppressed_count} "
          f"(auto-disparo: {w.self_suppressed_count})")
    print(f"  {'tasks criadas':<16} {len(w.task_ids)}" +
          (DIM(f"  últimas: {', '.join(w.task_ids[-3:])}") if w.task_ids else ""))
    print(f"  {'autonomia':<16} {w.autonomy_for_task()} "
          + DIM("(nunca 'autonomous': um watch não concede autoridade total)"))
    return 0


def _cmd_add(cfg, args) -> int:
    root = Path(args.root).expanduser().resolve() if args.root else Path.cwd().resolve()
    project = args.project or default_project_id(root)
    w = W.Watch(
        watch_id=args.watch_id, type=args.type, action=args.action,
        project=project, root=str(root), scope=args.scope, target=args.target or "",
        condition=args.condition or "", authority=args.authority,
        interval_s=float(args.interval), cooldown_s=float(args.cooldown),
        max_triggers=int(args.max_triggers), budget=args.budget or "",
        note=args.note or "")
    try:
        W.validate_watch(w)
    except W.WatchError as e:
        print(RED(f"configuração recusada: {e}"), file=sys.stderr)
        return 2
    st = W.store_for(cfg)
    if st.get(w.watch_id) is not None:
        print(RED(f"já existe um watch com id {w.watch_id!r}"), file=sys.stderr)
        return 2
    # baseline inicial: observa AGORA e adopta o estado actual como referência,
    # para que a criação do watch não dispare imediatamente por "tudo é novo".
    obs = W.observe(w, cfg)
    if obs.signature:
        w.last_signature = obs.signature
    if obs.error:
        print(YEL(f"aviso: {obs.error}"))
    st.put(w)
    print(GRN(f"watch {w.watch_id} criado") + DIM(f"  authority={w.authority} "
          f"scope={w.scope} projecto={w.project}"))
    if w.authority == "OBSERVE":
        print(DIM("  OBSERVE: regista eventos, não cria tasks. Elevar com "
                  f"`ai watch authority {w.watch_id} PREPARE`."))
    print(DIM(f"  baseline: {obs.detail or '(sem estado inicial)'}"))
    return 0


def _print_eval(ev: dict, *, prefix="") -> None:
    o = ev["observed"]
    mark = GRN("DISPARA") if ev["fired"] else DIM("não dispara")
    print(f"{prefix}{BOLD(ev['watch_id'])}  {mark}")
    print(f"{prefix}  observado   {o['detail'] or '(nada)'}"
          + (RED(f"  erro: {o['error']}") if o["error"] else ""))
    print(f"{prefix}  evidência   {o['evidence_type']}  assinatura {o['signature'][:16] or '-'}")
    if ev["suppressed"]:
        print(f"{prefix}  " + YEL(f"suprimido   {ev['suppressed']}"))
    if ev["fired"]:
        print(f"{prefix}  authority   {ev['authority']}  ->  autonomia {ev['autonomy'] or '(nenhuma)'}")
        if ev["request"]:
            print(f"{prefix}  task        {ev['request'][:150]}")
        else:
            print(f"{prefix}  task        " + DIM("(OBSERVE: nenhuma task é criada)"))
        if ev["task_id"]:
            print(f"{prefix}  criada      {ev['task_id']}")


def _cmd_test(cfg, args) -> int:
    st = W.store_for(cfg)
    w = st.get(args.watch_id)
    if w is None:
        print(RED(f"watch desconhecido: {args.watch_id}"), file=sys.stderr)
        return 2
    print(DIM("dry-run: observa e valida a condição; nunca cria task nem escreve estado\n"))
    ev = W.evaluate(w, cfg, store=st)
    d = ev.to_dict()
    _print_eval(d)
    if ev.fired and w.authority != "OBSERVE":
        print(DIM("\n  a task passaria pelo runtime normal: routing -> Executive -> "
                  "Adaptive Planner -> PolicyEngine -> Execution Controller -> validação"))
    return 0


def _cmd_tick(cfg, args) -> int:
    res = W.tick(cfg, only=args.watch or "", dry_run=bool(args.dry_run))
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=1))
        return 0
    if res.get("halted"):
        print(YEL(f"tick interrompido: {res['halted']}"))
        return 0
    print(BOLD(f"tick: {res['checked']} avaliado(s) · {res['fired']} disparo(s) · "
               f"{res['created']} task(s) · {res['suppressed']} suprimido(s)")
          + (DIM("  [dry-run]") if res["dry_run"] else ""))
    for ev in res["evaluations"]:
        if ev["fired"] or ev["suppressed"] not in ("condição não satisfeita", ""):
            _print_eval(ev, prefix="  ")
    if res.get("rate_limited"):
        print(YEL(f"  limitado por tecto: {', '.join(res['rate_limited'])}"))
    return 0


def _set_flags(cfg, watch_id, *, enabled=None, state=None) -> int:
    st = W.store_for(cfg)
    w = st.get(watch_id)
    if w is None:
        print(RED(f"watch desconhecido: {watch_id}"), file=sys.stderr)
        return 2
    if enabled is not None:
        w.enabled = enabled
    if state is not None:
        w.state = state
        if state == "HEALTHY":
            w.consecutive_errors, w.last_error = 0, ""
    st.put(w)
    print(GRN(f"{watch_id}: enabled={w.enabled} state={w.state}"))
    return 0


def _cmd_pause(cfg, args) -> int:
    if args.all:
        W.store_for(cfg).set_paused_all(True)
        print(GRN("proactividade em pausa — nenhum watch dispara até `ai watch resume --all`"))
        return 0
    return _set_flags(cfg, args.watch_id, state="PAUSED")


def _cmd_resume(cfg, args) -> int:
    if args.all:
        W.store_for(cfg).set_paused_all(False)
        print(GRN("proactividade retomada"))
        return 0
    return _set_flags(cfg, args.watch_id, state="HEALTHY")


def _cmd_authority(cfg, args) -> int:
    st = W.store_for(cfg)
    w = st.get(args.watch_id)
    if w is None:
        print(RED(f"watch desconhecido: {args.watch_id}"), file=sys.stderr)
        return 2
    before, w.authority = w.authority, args.authority
    # a acção tem de continuar coerente com a authority (report <-> OBSERVE)
    try:
        W.validate_watch(w)
    except W.WatchError as e:
        print(RED(f"recusado: {e}"), file=sys.stderr)
        print(DIM(f"  sugestão: `ai watch add` um watch novo com a acção adequada, "
                  f"ou mantenha authority {before}"), file=sys.stderr)
        return 2
    st.put(w)
    print(GRN(f"{w.watch_id}: authority {before} -> {w.authority}")
          + DIM(f"  (autonomia das tasks: {w.autonomy_for_task()})"))
    return 0


def _cmd_why(cfg, args) -> int:
    rows = W.history(cfg, watch_id=args.watch_id or "", limit=args.limit)
    if not rows:
        print(DIM("sem histórico de watches"))
        return 0
    for r in rows:
        ts = r.get("ts", 0)
        import time as _t
        when = _t.strftime("%Y-%m-%d %H:%M:%S", _t.localtime(ts))
        ev = r.get("event", "")
        col = {"watch.fired": GRN, "watch.suppressed": DIM,
               "watch.error": RED, "watch.rate_limited": YEL}.get(ev, lambda s: s)
        print(f"{DIM(when)} {col(ev):<28} {r.get('watch_id', '')}")
        for k, v in r.items():
            if k in ("ts", "event", "watch_id"):
                continue
            print(f"    {k:<14} {v}")
    return 0


def _cmd_rm(cfg, args) -> int:
    if W.store_for(cfg).remove(args.watch_id):
        print(GRN(f"watch {args.watch_id} removido")
              + DIM("  (as tasks que criou continuam no histórico)"))
        return 0
    print(RED(f"watch desconhecido: {args.watch_id}"), file=sys.stderr)
    return 2


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="ai watch",
                                 description="proactividade explícita: observar condições e "
                                             "criar trabalho dentro de limites definidos antes.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list", help="estado de todos os watches")

    p = sub.add_parser("show", help="definição, contadores e proveniência")
    p.add_argument("watch_id")

    p = sub.add_parser("add", help="criar um watch (OBSERVE por omissão)")
    p.add_argument("watch_id")
    p.add_argument("--type", required=True, choices=W.WATCH_TYPES)
    p.add_argument("--action", required=True, choices=sorted(W.ACTION_TEMPLATES))
    p.add_argument("--target", default="", help="FILE: caminho no projecto · WORLD: id de serviço")
    p.add_argument("--condition", default="", help="WORLD: OK|WARN|FAIL|CHANGED")
    p.add_argument("--authority", default=W.DEFAULT_AUTHORITY, choices=W.AUTHORITY)
    p.add_argument("--scope", default=Scope.PROJECT, choices=list(Scope.ALL))
    p.add_argument("--project", default="")
    p.add_argument("--root", default="", help="raiz de confinamento (omissão: cwd)")
    p.add_argument("--interval", default="3600", help="segundos entre leituras (SCHEDULE: período)")
    p.add_argument("--cooldown", default="3600", help="segundos mínimos entre disparos")
    p.add_argument("--max-triggers", dest="max_triggers", default="0",
                   help="tecto total de disparos deste watch (0 = sem tecto próprio)")
    p.add_argument("--budget", default="", metavar="SPEC",
                   help="budget de cada task disparada, mesma sintaxe de `ai --budget` "
                        "(esgotado -> INCOMPLETE; nunca autoriza ações)")
    p.add_argument("--note", default="")

    p = sub.add_parser("test", help="dry-run: mostra condição, disparo, task e autoridade")
    p.add_argument("watch_id")

    p = sub.add_parser("tick", help="uma passagem de avaliação (não é um daemon)")
    p.add_argument("--watch", default="", help="avaliar só este watch")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("pause", help="suspender um watch, ou tudo com --all")
    p.add_argument("watch_id", nargs="?", default="")
    p.add_argument("--all", action="store_true")

    p = sub.add_parser("resume", help="retomar um watch, ou tudo com --all")
    p.add_argument("watch_id", nargs="?", default="")
    p.add_argument("--all", action="store_true")

    p = sub.add_parser("enable", help="reactivar um watch desactivado")
    p.add_argument("watch_id")
    p = sub.add_parser("disable", help="desactivar (mantém a definição e o histórico)")
    p.add_argument("watch_id")

    p = sub.add_parser("authority", help="mudar o modo de autoridade (só por comando explícito)")
    p.add_argument("watch_id")
    p.add_argument("authority", choices=W.AUTHORITY)

    p = sub.add_parser("why", help="histórico estruturado: o que disparou e porquê")
    p.add_argument("watch_id", nargs="?", default="")
    p.add_argument("--limit", type=int, default=20)

    p = sub.add_parser("rm", help="remover a definição")
    p.add_argument("watch_id")

    args = ap.parse_args(argv)
    cfg = AgentConfig().ensure()
    if args.cmd in ("pause", "resume") and not args.all and not args.watch_id:
        print(RED("indique um watch_id ou --all"), file=sys.stderr)
        return 2
    handlers = {
        "list": _cmd_list, "show": _cmd_show, "add": _cmd_add, "test": _cmd_test,
        "tick": _cmd_tick, "pause": _cmd_pause, "resume": _cmd_resume,
        "authority": _cmd_authority, "why": _cmd_why, "rm": _cmd_rm,
        "enable": lambda c, a: _set_flags(c, a.watch_id, enabled=True),
        "disable": lambda c, a: _set_flags(c, a.watch_id, enabled=False),
    }
    return handlers[args.cmd](cfg, args)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
