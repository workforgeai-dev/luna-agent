"""Gestor central de MCPs: ciclo de vida dos processos, descoberta de tools,
invocação com guarda de scope/path, health, audit e eventos.

NÃO tem PolicyEngine próprio: o risco por-tool é metadata (classify_tool_risk) e
a decisão ALLOW/CONFIRM/DENY é feita pelo PolicyEngine existente no runtime. Aqui
só se impõe o confinamento de PATH (o MCP não pode contornar o confinamento do
working_directory da task) e se gere o transporte. stdlib-only.
"""
from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Optional

from ..contracts import RiskLevel
from .client import McpError, McpProcessDied, McpTimeout, StdioClient
from .registry import McpRegistry, McpServerSpec, classify_tool_risk

class NormalizedTool:
    """Representação normalizada de uma tool (local OU MCP) para o agente."""
    def __init__(self, mcp_id: str, name: str, description: str, schema: dict,
                 risk: RiskLevel, scope: str, timeout: int):
        self.mcp_id = mcp_id
        self.name = name                       # nome MCP puro (ex.: git_status)
        self.qualified = f"{mcp_id}__{name}"   # nome único no registry combinado
        self.description = description
        self.schema = schema or {}
        self.risk = risk
        self.read_only = risk == RiskLevel.READ_ONLY
        self.requires_confirmation = risk in (RiskLevel.PRIVILEGED, RiskLevel.DESTRUCTIVE, RiskLevel.EXTERNAL)
        self.scope = scope
        self.timeout = timeout


class McpManager:
    def __init__(self, registry: Optional[McpRegistry] = None, event_log=None,
                 working_directory: Optional[Path] = None, isolate: bool = True):
        self.registry = registry or McpRegistry()
        self.log = event_log
        self.wd = (working_directory or Path.cwd()).resolve()
        self.isolate = isolate
        self._clients: dict[str, StdioClient] = {}

    def _emit(self, event: str, **f):
        if self.log:
            self.log.emit(event, **f)

    # -- ciclo de vida -----------------------------------------------------
    def _client(self, server: McpServerSpec) -> StdioClient:
        c = self._clients.get(server.id)
        if c and c.proc and c.proc.poll() is None:
            return c
        stderr_lines: list[str] = []
        c = StdioClient(server.command, env=server.build_env(), cwd=server.cwd,
                        stderr_cb=lambda ln: stderr_lines.append(ln), isolate=self.isolate)
        c.start()
        self._emit("mcp.started", mcp_id=server.id, pid=(c.proc.pid if c.proc else None))
        c.initialize()
        self._emit("mcp.initialized", mcp_id=server.id,
                   server=c.server_info.get("name", server.id) if c.server_info else server.id)
        self._clients[server.id] = c
        return c

    def shutdown_all(self) -> None:
        for sid, c in list(self._clients.items()):
            try:
                c.stop()
                self._emit("mcp.stopped", mcp_id=sid)
            except Exception:  # noqa: BLE001 - cleanup nunca deve rebentar
                pass
            self._clients.pop(sid, None)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.shutdown_all()

    # -- descoberta de tools ----------------------------------------------
    def discover_tools(self, only_enabled: bool = True) -> list[NormalizedTool]:
        """Arranca cada servidor (enabled), lista tools e normaliza. Best-effort:
        um servidor que falha é ignorado (o agente continua com o resto)."""
        servers = self.registry.enabled() if only_enabled else self.registry.list()
        self._emit("mcp.discovered", servers=[s.id for s in servers])
        out: list[NormalizedTool] = []
        for s in servers:
            try:
                c = self._client(s)
                raw = c.list_tools()
            except (McpError, OSError) as e:
                self._emit("mcp.tool_failed", mcp_id=s.id, error=f"discover: {e}"[:200])
                continue
            for t in raw:
                name = t.get("name", "")
                if not name:
                    continue
                risk = classify_tool_risk(s, name)
                out.append(NormalizedTool(
                    mcp_id=s.id, name=name, description=(t.get("description", "") or "")[:200],
                    schema=t.get("inputSchema", {}) or {}, risk=risk, scope=s.scope,
                    timeout=60))
        return out

    # -- invocação (com guarda de scope/path) ------------------------------
    def _guard_paths(self, server: McpServerSpec, arguments: dict) -> Optional[str]:
        """Impede que uma tool MCP saia do working_directory da task. Devolve motivo
        de recusa ou None. Só para servidores marcados path_confined.

        Para servidores de ficheiros TODO o valor string é candidato a path: é
        resolvido (SEGUINDO symlinks, via resolve()) contra o wd e rejeitado se
        escapar. Strings que não são paths resolvem para dentro do wd e passam.
        Recorre recursivamente por dict e list (fecha os bypasses de aninhamento)."""
        if not server.path_confined:
            return None
        base = self.wd

        def check(v) -> Optional[str]:
            if isinstance(v, str):
                if v == "":
                    return None
                try:
                    p = Path(v).resolve() if os.path.isabs(v) else (base / v).resolve()
                except (OSError, ValueError):
                    return f"path inválido: {v!r}"
                if base != p and base not in p.parents:
                    return f"path fora do projeto ({v})"
            elif isinstance(v, dict):
                for vv in v.values():
                    r = check(vv)
                    if r:
                        return r
            elif isinstance(v, (list, tuple)):
                for item in v:
                    r = check(item)
                    if r:
                        return r
            return None

        for v in (arguments or {}).values():
            r = check(v)
            if r:
                return r
        return None

    def invoke(self, mcp_id: str, tool: str, arguments: dict, *, read_only: bool = False,
               task_id: str = "", timeout: Optional[float] = None) -> tuple[bool, str, str]:
        server = self.registry.get(mcp_id)
        if server is None or not server.enabled:
            return False, "", f"MCP '{mcp_id}' não registado/ativo"
        # guarda de path/scope ANTES de qualquer spawn ou chamada
        reason = self._guard_paths(server, arguments)
        if reason:
            self._emit("mcp.tool_denied", mcp_id=mcp_id, tool=tool, task_id=task_id, reason=reason)
            return False, "", f"bloqueado (confinamento): {reason}"
        self._emit("mcp.tool_requested", mcp_id=mcp_id, tool=tool, task_id=task_id)
        t0 = time.time()
        attempts = 2 if read_only else 1        # retry só quando semanticamente seguro
        last = ""
        for i in range(attempts):
            try:
                c = self._client(server)
                res = c.call_tool(tool, arguments, timeout=timeout)
                ok, out, err = self._unwrap(res)
                self._emit("mcp.tool_completed" if ok else "mcp.tool_failed", mcp_id=mcp_id,
                           tool=tool, task_id=task_id, latency_ms=int((time.time()-t0)*1000),
                           status=("ok" if ok else "error"))
                return ok, out, err
            except McpTimeout as e:
                last = f"timeout: {e}"
            except (McpProcessDied, McpError, OSError) as e:
                last = f"{type(e).__name__}: {e}"
                self._drop(mcp_id)              # processo suspeito -> recomeça no próximo
            if i + 1 < attempts:
                time.sleep(0.3)
        self._emit("mcp.tool_failed", mcp_id=mcp_id, tool=tool, task_id=task_id, error=last[:200])
        return False, "", last

    @staticmethod
    def _unwrap(res: dict) -> tuple[bool, str, str]:
        """MCP tools/call result -> (ok, texto, erro)."""
        is_err = bool(res.get("isError"))
        parts = []
        for c in (res.get("content") or []):
            if isinstance(c, dict) and c.get("type") == "text":
                parts.append(c.get("text", ""))
            elif isinstance(c, dict):
                parts.append(str(c))
        from ..knowledge import redact_secrets
        text = redact_secrets("\n".join(parts)[:8000])   # nunca deixar segredos irem para logs/prompt
        if is_err:
            return False, "", text or "tool devolveu isError"
        return True, text, ""

    def _drop(self, mcp_id: str) -> None:
        c = self._clients.pop(mcp_id, None)
        if c:
            try:
                c.stop()
            except Exception:  # noqa: BLE001
                pass

    # -- health / audit ----------------------------------------------------
    def health(self, mcp_id: str) -> dict:
        s = self.registry.get(mcp_id)
        if s is None:
            return {"mcp_id": mcp_id, "configured": False}
        if not s.enabled:
            return {"mcp_id": mcp_id, "configured": True, "enabled": False, "reachable": None}
        info = {"mcp_id": mcp_id, "configured": True, "enabled": True}
        try:
            c = StdioClient(s.command, env=s.build_env(), cwd=s.cwd, isolate=self.isolate,
                            startup_timeout=8, init_timeout=15)
            c.start()
            c.initialize()
            tools = c.list_tools()
            info.update(reachable=True, tools=len(tools),
                        server=(c.server_info or {}).get("name", mcp_id))
            c.stop()
        except (McpError, OSError) as e:
            info.update(reachable=False, error=str(e)[:160])
        return info

    def audit(self) -> list[dict]:
        return [s.public() for s in self.registry.list()]
