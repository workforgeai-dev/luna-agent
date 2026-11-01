"""Subcomando `ai mcp`: gestão e inspeção dos MCPs. Terminal-first, compacto.
  ai mcp list                 servidores registados + estado
  ai mcp inspect <name>       metadata, scope, risk_profile, command
  ai mcp health [<name>]      arranca e confirma estado real (reachable + nº tools)
  ai mcp tools <name>         tools normalizadas com risco
  ai mcp audit                dump auditável (JSON)
"""
from __future__ import annotations

import json
import sys

from .config import AgentConfig
from .mcp import McpManager, McpRegistry
from .mcp.registry import classify_tool_risk

_TTY = sys.stdout.isatty()
def _c(code, s): return f"\033[{code}m{s}\033[0m" if _TTY else s
BOLD = lambda s: _c("1", s); DIM = lambda s: _c("2", s)
GRN = lambda s: _c("32", s); RED = lambda s: _c("31", s); YEL = lambda s: _c("33", s)

_RISKCOL = {"READ_ONLY": GRN, "SAFE_WRITE": lambda s: s, "PRIVILEGED": YEL,
            "DESTRUCTIVE": RED, "EXTERNAL": RED}


def _registry(cfg: AgentConfig) -> McpRegistry:
    from pathlib import Path
    return McpRegistry(Path(cfg.mcp_registry_path))


def cmd_list(cfg) -> int:
    reg = _registry(cfg)
    servers = reg.list()
    if not servers:
        print(DIM("nenhum MCP registado"))
        return 0
    for s in servers:
        mark = GRN("● on ") if s.enabled else DIM("○ off")
        print(f"{mark} {BOLD(s.id):22} {DIM(s.risk_profile):16} scope={s.scope:8} "
              f"{DIM(s.owner)}")
    print(DIM(f"\n{len(reg.enabled())}/{len(servers)} ativos para o agente"))
    return 0


def cmd_inspect(cfg, name) -> int:
    s = _registry(cfg).get(name)
    if not s:
        print(RED(f"MCP '{name}' não encontrado"), file=sys.stderr); return 1
    print(BOLD(f"MCP {s.id}"))
    print(f"  descrição : {s.description}")
    print(f"  owner     : {s.owner}   fonte: {DIM(s.source)}")
    print(f"  transport : {s.transport}")
    print(f"  scope     : {s.scope}")
    print(f"  risk      : {s.risk_profile}")
    print(f"  enabled   : {GRN('sim') if s.enabled else RED('não')}   path_confined: {s.path_confined}")
    print(f"  rede      : {YEL('AUTORIZADA (proxy/allowlist)') if s.network else GRN('negada (netns)')}")
    print(f"  workspace : {s.workspace_mode}   mounts explícitos: {len(s.mounts)}")
    if s.network:
        print(f"  egress    : hosts={s.egress.get('hosts', [])} ports={s.egress.get('ports', [])}")
    if s.config_error:
        print(f"  config    : {RED(s.config_error)}")
    print(f"  command   : {DIM(' '.join(s.command))}")
    print(f"  env(names): {', '.join(s.env_names) or '—'}")
    if s.tool_overrides:
        print("  overrides :")
        for t, ov in s.tool_overrides.items():
            print(f"    {t}: {ov.get('risk_level','')}")
    return 0


def cmd_health(cfg, name) -> int:
    reg = _registry(cfg)
    targets = [reg.get(name)] if name else reg.list()
    if name and targets[0] is None:
        print(RED(f"MCP '{name}' não encontrado"), file=sys.stderr); return 1
    mgr = McpManager(registry=reg)
    rc = 0
    for s in targets:
        if not s.enabled:
            print(f"{DIM('○')} {s.id:20} {DIM('desativado')}")
            continue
        h = mgr.health(s.id)
        if h.get("reachable"):
            print(f"{GRN('●')} {s.id:20} {GRN('healthy')}  tools={h.get('tools','?')}  "
                  f"{DIM(h.get('server',''))}")
        else:
            rc = 1
            print(f"{RED('●')} {s.id:20} {RED('unreachable')}  {DIM(h.get('error',''))}")
    return rc


def cmd_tools(cfg, name) -> int:
    reg = _registry(cfg)
    s = reg.get(name)
    if not s:
        print(RED(f"MCP '{name}' não encontrado"), file=sys.stderr); return 1
    if not s.enabled:
        print(YEL(f"'{name}' está desativado; ativa no registry para o agente o usar."))
    mgr = McpManager(registry=reg)
    try:
        c = mgr._client(s)  # arranca+initialize
        raw = c.list_tools()
    except Exception as e:  # noqa: BLE001
        print(RED(f"não consegui listar tools de '{name}': {e}"), file=sys.stderr)
        mgr.shutdown_all(); return 1
    for t in raw:
        risk = classify_tool_risk(s, t.get("name", "")).value
        col = _RISKCOL.get(risk, lambda x: x)
        print(f"  {col(risk):22} {BOLD(t.get('name',''))}  {DIM((t.get('description','') or '')[:60])}")
    print(DIM(f"\n{len(raw)} tools em {name}"))
    mgr.shutdown_all()
    return 0


def cmd_audit(cfg) -> int:
    print(json.dumps(McpManager(registry=_registry(cfg)).audit(), ensure_ascii=False, indent=2))
    return 0


def main(argv) -> int:
    cfg = AgentConfig()
    if not argv:
        print("uso: ai mcp [list | inspect <name> | health [<name>] | tools <name> | audit]")
        return 2
    sub, rest = argv[0], argv[1:]
    if sub == "list":
        return cmd_list(cfg)
    if sub == "inspect":
        return cmd_inspect(cfg, rest[0]) if rest else (print(RED("falta <name>")) or 2)
    if sub == "health":
        return cmd_health(cfg, rest[0] if rest else None)
    if sub == "tools":
        return cmd_tools(cfg, rest[0]) if rest else (print(RED("falta <name>")) or 2)
    if sub == "audit":
        return cmd_audit(cfg)
    print(RED(f"subcomando mcp desconhecido: {sub}"), file=sys.stderr)
    return 2
