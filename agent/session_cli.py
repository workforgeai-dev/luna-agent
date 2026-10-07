"""Subcomando `ai session`: ciclo de vida de uma Mission (§15).

  ai session begin 'objective=...;tools=a,b;ttl=1h;data=...;id=...'   abrir missão
  ai session status                                                   missão activa
  ai session verify [<id>]                                            validar assinatura/expiry
  ai session end                                                      fechar a missão activa

A missão é um overlay que SÓ estreita a autonomia (INV-3): declara um objectivo
e, opcionalmente, uma allow-list de tools por nome. Enquanto activa, o runtime
exige acto humano para qualquer tool fora da allow-list ou depois de expirar.
Kill-switch: AI_MISSIONS=0 no ambiente desliga a verificação sem apagar nada.

Isto NÃO autoriza nada. O que concede acesso continua a ser `--authorize`
(AuthorizationScope) e o que limita recursos é `--budget`. A missão só amarra
um objectivo e aperta a allow-list por cima da policy e do scope.
"""
from __future__ import annotations

import argparse
import sys
import time

from . import missions
from .config import AgentConfig

_TTY = sys.stdout.isatty()
def _c(code, s): return f"\033[{code}m{s}\033[0m" if _TTY else s
BOLD = lambda s: _c("1", s); DIM = lambda s: _c("2", s)
GRN = lambda s: _c("32", s); RED = lambda s: _c("31", s); YEL = lambda s: _c("33", s)


def _show(mission, config) -> None:
    f = mission.audit_fields()
    remaining = mission.expires_at - time.time()
    exp = (GRN(f"expira em {int(remaining)}s") if remaining > 0
           else RED(f"EXPIRADA há {int(-remaining)}s"))
    tools = ", ".join(f["allowed_tools"]) if f["allowed_tools"] else DIM("(sem restrição por nome)")
    print(f"  {BOLD('missão')}     {f['mission_id']}")
    print(f"  objectivo  {f['objective']}")
    print(f"  tools      {tools}")
    if f["data_scope"]:
        print(f"  data_scope {f['data_scope']}")
    if f["parent_mission"]:
        print(f"  pai        {f['parent_mission']}")
    print(f"  fingerprint {f['fingerprint']}  {exp}")


def _begin(args, config) -> int:
    parent = None
    if args.parent:
        parent = missions.load(args.parent, config)
        if parent is None:
            print(RED(f"missão pai não encontrada: {args.parent}"), file=sys.stderr)
            return 2
        ok, why = parent.verify(missions.scope_key(config))
        if not ok:
            print(RED(f"missão pai com assinatura inválida: {why}"), file=sys.stderr)
            return 2
    try:
        mission = missions.build_from_cli(args.spec, config=config, parent=parent)
    except missions.MissionError as e:
        print(RED(f"spec de missão inválida: {e}"), file=sys.stderr)
        return 2
    missions.save(mission, config)
    missions.set_active(mission.mission_id, config)
    print(GRN("missão aberta e activa:"))
    _show(mission, config)
    if not missions.missions_enabled():
        print(YEL("  aviso: AI_MISSIONS=0 no ambiente — o gate de missão está DESLIGADO"))
    return 0


def _status(args, config) -> int:
    mid = missions.active_id(config)
    if not mid:
        print(DIM("sem missão activa"))
        return 0
    mission = missions.load_active(config)
    if mission is None:
        if not missions.missions_enabled():
            print(YEL(f"missão activa {mid}, mas AI_MISSIONS=0 (gate desligado)"))
        else:
            print(RED(f"missão activa {mid} com assinatura inválida — tratada como ausente"))
        return 1
    print(GRN("missão activa:"))
    _show(mission, config)
    return 0


def _verify(args, config) -> int:
    mid = args.mission_id or missions.active_id(config)
    if not mid:
        print(DIM("nada para verificar (sem missão activa e sem id)"))
        return 1
    mission = missions.load(mid, config)
    if mission is None:
        print(RED(f"missão não encontrada: {mid}"), file=sys.stderr)
        return 2
    ok, why = mission.verify(missions.scope_key(config))
    if not ok:
        print(RED(f"assinatura INVÁLIDA: {why}"), file=sys.stderr)
        return 2
    expired = mission.is_expired()
    _show(mission, config)
    if expired:
        print(RED("assinatura válida, mas EXPIRADA"))
        return 1
    print(GRN("assinatura válida e dentro do prazo"))
    return 0


def _end(args, config) -> int:
    mid = missions.active_id(config)
    if not mid:
        print(DIM("sem missão activa para fechar"))
        return 0
    missions.clear_active(config)
    print(GRN(f"missão fechada: {mid}  (o registo assinado fica em disco para auditoria)"))
    return 0


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    ap = argparse.ArgumentParser(prog="ai session", description="Ciclo de vida de uma Mission (§15).")
    sub = ap.add_subparsers(dest="cmd", required=True)

    b = sub.add_parser("begin", help="abrir uma missão e torná-la activa")
    b.add_argument("spec", help="'objective=...;tools=a,b;ttl=1h;data=...;id=...'")
    b.add_argument("--parent", default=None, help="id de uma missão pai (derivação monotónica)")
    b.set_defaults(fn=_begin)

    s = sub.add_parser("status", help="mostrar a missão activa")
    s.set_defaults(fn=_status)

    v = sub.add_parser("verify", help="validar assinatura e prazo de uma missão")
    v.add_argument("mission_id", nargs="?", default=None, help="id (default: a activa)")
    v.set_defaults(fn=_verify)

    e = sub.add_parser("end", help="fechar a missão activa")
    e.set_defaults(fn=_end)

    args = ap.parse_args(argv)
    config = AgentConfig()
    return args.fn(args, config)
