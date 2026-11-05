"""Adapta tools MCP à MESMA representação das tools locais (ToolSpec), para que o
agent runtime e o PolicyEngine as tratem por uma interface comum. Não altera a API
das local tools. stdlib-only.
"""

from __future__ import annotations

from ..tools import ToolContext, ToolSpec
from .manager import McpManager, NormalizedTool


def _summarize_schema(schema: dict) -> dict[str, str]:
    props = (schema or {}).get("properties") or {}
    req = set((schema or {}).get("required") or [])
    return {k: ("str" if k in req else "str?") for k in props}


def mcp_tool_to_spec(manager: McpManager, t: NormalizedTool) -> ToolSpec:
    def run(args: dict, ctx: ToolContext):
        return manager.invoke(
            t.mcp_id,
            t.name,
            args or {},
            read_only=t.read_only,
            timeout=t.timeout,
            task_id=ctx.task_id,
            workspace_roots=(ctx.working_directory,),
            state_roots=tuple(ctx.state_roots),
        )

    return ToolSpec(
        name=t.qualified,
        description=f"[MCP {t.mcp_id}] {t.description}",
        risk_level=t.risk,
        read_only=t.read_only,
        run=run,
        timeout=t.timeout,
        input_schema=_summarize_schema(t.schema),
        mcp_id=t.mcp_id,
        scope=t.scope,
    )


def build_combined_registry(
    local_registry: dict[str, ToolSpec], manager: McpManager
) -> dict[str, ToolSpec]:
    """Local tools + tools MCP (best-effort). Se a descoberta MCP falhar, devolve
    só as locais — o agente NUNCA fica sem as ferramentas locais."""
    combined = dict(local_registry)
    try:
        for t in manager.discover_tools(only_enabled=True):
            combined[t.qualified] = mcp_tool_to_spec(manager, t)
    except Exception:  # noqa: BLE001 - MCP nunca derruba o registo local
        pass
    return combined
