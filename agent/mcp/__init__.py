"""Camada MCP do `ai agent`: transporte stdio real + registry central + tools
normalizadas + integração com o PolicyEngine existente.

Conceitos separados (não um ficheiro gigante):
  client.py       -> transporte stdio JSON-RPC (processo, framing, timeouts)
  registry.py     -> fonte única de verdade (descoberta + overlay ai, risco, env)
  manager.py      -> ciclo de vida, descoberta de tools, invoke com guarda de path
  toolprovider.py -> adapta tools MCP a ToolSpec (interface comum com local tools)
"""
from .client import McpError, McpProcessDied, McpTimeout, StdioClient
from .manager import McpManager, NormalizedTool
from .registry import (McpRegistry, McpServerSpec, classify_tool_risk,
                       EXTERNAL_CAPABLE, PRIVILEGED, PROJECT_SCOPED, SENSITIVE, TRUSTED_LOCAL)
from .toolprovider import build_combined_registry, mcp_tool_to_spec

__all__ = ["StdioClient", "McpError", "McpTimeout", "McpProcessDied",
           "McpManager", "NormalizedTool", "McpRegistry", "McpServerSpec",
           "classify_tool_risk", "build_combined_registry", "mcp_tool_to_spec",
           "TRUSTED_LOCAL", "PROJECT_SCOPED", "SENSITIVE", "PRIVILEGED", "EXTERNAL_CAPABLE"]
