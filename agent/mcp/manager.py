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
from ..workspace_guard import WorkspaceError as GuardError
from ..workspace_guard import roots_from_env, validate_workspace
from .client import McpError, McpProcessDied, McpTimeout, StdioClient
from .egress import EgressError, EgressProxy, parse_egress
from .registry import McpRegistry, McpServerSpec, classify_tool_risk
from .workspace import (
    WorkspaceBinding,
    WorkspaceError,
    WorkspaceSandbox,
    gc_workspaces,
)


class NormalizedTool:
    """Representação normalizada de uma tool (local OU MCP) para o agente."""

    def __init__(
        self,
        mcp_id: str,
        name: str,
        description: str,
        schema: dict,
        risk: RiskLevel,
        scope: str,
        timeout: int,
    ):
        self.mcp_id = mcp_id
        self.name = name  # nome MCP puro (ex.: git_status)
        self.qualified = f"{mcp_id}__{name}"  # nome único no registry combinado
        self.description = description
        self.schema = schema or {}
        self.risk = risk
        self.read_only = risk == RiskLevel.READ_ONLY
        self.scope = scope
        self.timeout = timeout


class McpManager:
    def __init__(
        self,
        registry: Optional[McpRegistry] = None,
        event_log=None,
        working_directory: Optional[Path] = None,
        isolate: bool = True,
        egress_allow_private: bool = False,
        workspace_roots: Optional[tuple[Path, ...]] = None,
        state_roots: Optional[tuple[Path, ...]] = None,
        task_id: str = "",
    ):
        self.registry = registry or McpRegistry()
        self.log = event_log
        self.wd = (working_directory or Path.cwd()).resolve()
        self.isolate = isolate
        # SÓ testes: permite destinos loopback/private no proxy. Nunca vem do
        # overlay/CLI; produção fica em False.
        self.egress_allow_private = bool(egress_allow_private)
        # MEDIUM-03: quando o runtime cria o manager para uma task, estas são
        # as roots autorizadas. Ficam fixas; o ambiente nunca as substitui.
        self._bound_roots = (
            tuple(Path(r).expanduser().resolve() for r in workspace_roots)
            if workspace_roots is not None
            else None
        )
        self._bound_state_roots = (
            tuple(Path(r).expanduser().resolve() for r in state_roots)
            if state_roots is not None
            else ()
        )
        self._bound_task_id = task_id or ""
        self._clients: dict[str, StdioClient] = {}
        self._egress: dict[str, EgressProxy] = {}
        self._workspaces: dict[str, WorkspaceSandbox] = {}
        self._ws_roots: dict[str, tuple[Path, ...]] = {}
        self._ws_bindings: dict[str, WorkspaceBinding] = {}
        self._gc_removed = gc_workspaces(limit=20)
        if self._gc_removed and self.log:
            self._emit("mcp.workspace_gc", removed=self._gc_removed[:20])

    def _emit(self, event: str, **f):
        if self.log:
            self.log.emit(event, **f)

    # -- ciclo de vida -----------------------------------------------------
    def _workspace(self, server: McpServerSpec) -> Path:
        """Pathname configurado do workspace MCP, sem resolver symlinks.

        A resolução é feita por `WorkspaceBinding.create`, que valida o
        componente final com lstat antes de fixar o inode autorizado. Resolver
        aqui esconderia uma troca por symlink entre autorização e uso.
        """
        return Path(server.cwd or self.wd)

    def _binding(
        self,
        server: McpServerSpec,
        *,
        roots: Optional[tuple[Path, ...]] = None,
        state_roots: Optional[tuple[Path, ...]] = None,
        task_id: str = "",
    ) -> WorkspaceBinding:
        """Constrói/verifica a identidade autorizada desta operação.

        Com um manager ligado a uma task, as roots e a task do manager são a
        autoridade; roots diferentes são recusadas, não substituídas. Sem
        ligação (CLI/transporte directo), roots explícitas continuam a ser
        obrigatórias quando há task_id; o fallback de ambiente fica limitado a
        operações sem task e é sempre anunciado no event log.
        """
        from .. import runtime_exec

        if self._bound_roots is not None:
            if roots is not None:
                canon = tuple(Path(r).expanduser().resolve() for r in roots)
                if canon != self._bound_roots:
                    raise WorkspaceError(
                        "roots do pedido não coincidem com as roots autorizadas"
                    )
                roots_eff = self._bound_roots
            else:
                roots_eff = self._bound_roots
            eff_task = task_id or runtime_exec.current_task()
            if self._bound_task_id and eff_task and eff_task != self._bound_task_id:
                raise WorkspaceError("task diferente do workspace autorizado")
            task_eff = self._bound_task_id or eff_task
            sr = (
                tuple(Path(r).expanduser().resolve() for r in state_roots)
                if state_roots is not None
                else self._bound_state_roots
            )
            if state_roots is not None and sr != self._bound_state_roots:
                raise WorkspaceError(
                    "state roots do pedido não coincidem com a autorização"
                )
        else:
            if roots is None:
                if task_id:
                    raise WorkspaceError("raízes de workspace ausentes")
                roots_eff = tuple(Path(r).resolve() for r in roots_from_env())
                self._emit(
                    "mcp.legacy_env_roots",
                    roots=[str(r) for r in roots_eff],
                    task_id=task_id,
                )
            else:
                roots_eff = tuple(Path(r).expanduser().resolve() for r in roots)
            task_eff = task_id
            sr = (
                tuple(Path(r).expanduser().resolve() for r in state_roots)
                if state_roots is not None
                else ()
            )
        return WorkspaceBinding.create(
            self._workspace(server),
            roots_eff,
            task_id=task_eff,
            state_roots=sr,
        )

    def _client(
        self,
        server: McpServerSpec,
        binding: WorkspaceBinding,
    ) -> StdioClient:
        c = self._clients.get(server.id)
        old_binding = self._ws_bindings.get(server.id)
        if (
            c
            and c.proc
            and c.proc.poll() is None
            and old_binding == binding
        ):
            return c
        if c is not None:
            if old_binding is not None and old_binding != binding:
                if self._bound_roots is not None or old_binding.task_id:
                    # Uma operação já autorizada não muda de workspace/task a
                    # meio. Reutilizar a cópia antiga exporia o workspace
                    # anterior; recriar em silêncio esconderia a divergência.
                    raise McpError(
                        "identidade do workspace MCP mudou entre operações; "
                        "servidor recusado"
                    )
                # Transição legacy (descoberta sem roots explícitas para um
                # invoke com roots): descartar a cópia sem write-back.
                self._emit(
                    "mcp.binding_replaced",
                    mcp_id=server.id,
                    reason="roots explícitas substituem fallback legacy",
                )
            self._clients.pop(server.id, None)
            self._ws_roots.pop(server.id, None)
            old = self._workspaces.pop(server.id, None)
            self._ws_bindings.pop(server.id, None)
            if old is not None:
                old.close(sync=False)
            oldeg = self._egress.pop(server.id, None)
            if oldeg is not None:
                oldeg.stop()
        # P1: a política é avaliada ANTES de qualquer spawn. Sem isolamento
        # bwrap, sem mounts válidos ou sem proxy de egress, não há servidor.
        if not self.isolate:
            motivo = "MCP exige isolamento; AI_MCP_ISOLATE=0 recusado"
            self._emit("mcp.policy_refused", mcp_id=server.id, reason=motivo)
            raise McpError(motivo)
        if server.config_error:
            motivo = f"configuração MCP inválida: {server.config_error}"
            self._emit("mcp.policy_refused", mcp_id=server.id, reason=motivo)
            raise McpError(motivo)
        isolamento = "bwrap-egress" if server.network else "bwrap-net"
        self._emit(
            "mcp.policy",
            mcp_id=server.id,
            network=bool(server.network),
            isolation=isolamento,
            isolate=True,
            mounts=len(server.mounts),
            workspace_mode=server.workspace_mode,
        )
        try:
            ws = WorkspaceSandbox.create(
                binding.workspace,
                server.workspace_mode,
                roots=binding.roots,
                state_roots=binding.state_roots,
            )
        except (WorkspaceError, GuardError, OSError) as e:
            motivo = f"workspace isolado indisponível: {e}"
            self._emit("mcp.workspace_failed", mcp_id=server.id, reason=motivo[:200])
            raise McpError(motivo) from e
        proxy = None
        egress_socket = None
        if server.network:
            try:
                policy = parse_egress(server.egress, network=True)
                if self.egress_allow_private:
                    from .egress import EgressPolicy

                    policy = EgressPolicy(
                        policy.hosts, policy.ports, allow_private=True
                    )
                proxy = EgressProxy(policy, server_id=server.id, log=self.log)
                egress_socket = proxy.start()
            except (EgressError, OSError) as e:
                motivo = f"egress indisponível: {e}"
                self._emit(
                    "mcp.start_failed",
                    mcp_id=server.id,
                    reason=motivo[:200],
                    network=True,
                    isolation=isolamento,
                )
                if proxy is not None:
                    proxy.stop()
                ws.close(sync=False)
                raise McpError(motivo) from e
        stderr_lines: list[str] = []
        c = StdioClient(
            server.command,
            env=server.build_env(),
            cwd=str(ws.root),
            consume_lease=False,
            stderr_cb=lambda ln: stderr_lines.append(ln),
            isolate=True,
            network=server.network,
            mounts=list(server.mounts),
            workspace_mode=server.workspace_mode,
            egress_socket=egress_socket,
        )
        try:
            c.start()
        except McpError as e:
            self._emit(
                "mcp.start_failed",
                mcp_id=server.id,
                reason=str(e)[:200],
                network=bool(server.network),
                isolation=isolamento,
            )
            if proxy is not None:
                proxy.stop()
            ws.close(sync=False)
            raise
        if proxy is not None:
            self._egress[server.id] = proxy
        self._emit(
            "mcp.started",
            mcp_id=server.id,
            pid=(c.proc.pid if c.proc else None),
            network=bool(server.network),
            isolation=isolamento,
        )
        try:
            c.initialize()
        except McpError as e:
            self._emit(
                "mcp.initialize_failed",
                mcp_id=server.id,
                reason=str(e)[:200],
                network=bool(server.network),
                isolation=isolamento,
            )
            try:
                c.stop()
            except Exception:  # noqa: BLE001 - cleanup nunca derruba o manager
                pass
            if proxy is not None:
                proxy.stop()
                self._egress.pop(server.id, None)
            ws.close(sync=False)
            raise
        self._workspaces[server.id] = ws
        self._ws_roots[server.id] = binding.roots
        self._ws_bindings[server.id] = binding
        self._emit(
            "mcp.initialized",
            mcp_id=server.id,
            server=c.server_info.get("name", server.id) if c.server_info else server.id,
            network=bool(server.network),
            isolation=isolamento,
        )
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
            self._ws_roots.pop(sid, None)
            # A identidade autorizada sobrevive ao shutdown: reutilizar o
            # manager depois não pode aceitar outro inode no mesmo pathname.
            binding = self._ws_bindings.get(sid)
            eg = self._egress.pop(sid, None)
            if eg is not None:
                try:
                    eg.stop()
                except Exception:  # noqa: BLE001
                    pass
            ws = self._workspaces.pop(sid, None)
            if ws is not None:
                do_sync = ws.mode == "rw"
                if do_sync and binding is not None:
                    try:
                        binding.verify()
                    except WorkspaceError as e:
                        do_sync = False
                        self._emit(
                            "mcp.workspace_conflict",
                            mcp_id=sid,
                            conflicts=[f"write-back recusado: {e}"],
                        )
                try:
                    conflicts = ws.close(sync=do_sync)
                    if conflicts:
                        self._emit(
                            "mcp.workspace_conflict",
                            mcp_id=sid,
                            conflicts=conflicts[:10],
                        )
                except Exception:  # noqa: BLE001
                    pass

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
                c = self._client(s, self._binding(s))
                raw = c.list_tools()
            except (McpError, OSError, WorkspaceError, GuardError) as e:
                self._emit("mcp.tool_failed", mcp_id=s.id, error=f"discover: {e}"[:200])
                continue
            for t in raw:
                name = t.get("name", "")
                if not name:
                    continue
                risk = classify_tool_risk(s, name)
                out.append(
                    NormalizedTool(
                        mcp_id=s.id,
                        name=name,
                        description=(t.get("description", "") or "")[:200],
                        schema=t.get("inputSchema", {}) or {},
                        risk=risk,
                        scope=s.scope,
                        timeout=60,
                    )
                )
        return out

    # -- invocação (com guarda de scope/path) ------------------------------
    def _guard_paths(
        self, server: McpServerSpec, arguments: dict, base: Path | None = None
    ) -> Optional[str]:
        """Impede que uma tool MCP saia do working_directory da task. Devolve motivo
        de recusa ou None. Só para servidores marcados path_confined.

        Para servidores de ficheiros TODO o valor string é candidato a path: é
        resolvido (SEGUINDO symlinks, via resolve()) contra o wd e rejeitado se
        escapar. Strings que não são paths resolvem para dentro do wd e passam.
        Recorre recursivamente por dict e list (fecha os bypasses de aninhamento)."""
        if not server.path_confined:
            return None
        base = base or self._workspace(server)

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

    def invoke(
        self,
        mcp_id: str,
        tool: str,
        arguments: dict,
        *,
        read_only: bool = False,
        task_id: str = "",
        timeout: Optional[float] = None,
        workspace_roots: Optional[tuple[Path, ...]] = None,
        state_roots: Optional[tuple[Path, ...]] = None,
    ) -> tuple[bool, str, str]:
        server = self.registry.get(mcp_id)
        if server is None or not server.enabled:
            return False, "", f"MCP '{mcp_id}' não registado/ativo"
        if task_id and not workspace_roots and self._bound_roots is None:
            self._emit(
                "mcp.tool_denied",
                mcp_id=mcp_id,
                tool=tool,
                task_id=task_id,
                reason="roots ausentes",
            )
            return False, "", "raízes de workspace ausentes: MCP recusado"
        try:
            binding = self._binding(
                server,
                roots=workspace_roots,
                state_roots=state_roots,
                task_id=task_id,
            )
            # Revalidar o inode autorizado antes de consumir a lease ou tocar
            # no filesystem: um workspace substituído entre a autorização e a
            # execução falha fechado.
            binding.verify()
            stored = self._ws_bindings.get(mcp_id)
            if stored is not None and stored != binding:
                if self._bound_roots is not None or stored.task_id:
                    raise WorkspaceError(
                        "workspace substituído: identidade mudou desde a autorização"
                    )
                # Transição legacy: uma autorização explícita mais restrita
                # pode substituir o fallback de ambiente, mas a cópia antiga é
                # descartada sem write-back.
                self._drop(mcp_id, sync=False)
        except (WorkspaceError, GuardError, OSError) as e:
            self._emit(
                "mcp.tool_denied",
                mcp_id=mcp_id,
                tool=tool,
                task_id=task_id,
                reason=f"workspace: {e}"[:200],
            )
            return False, "", f"workspace não autorizado: {e}"
        # A lease é consumida em CADA invoke, não apenas no arranque do
        # servidor: um cliente MCP já iniciado não é uma autorização permanente.
        from .. import runtime_exec

        workspace = str(binding.workspace)
        lease_tool = f"{mcp_id}__{tool}"
        lease_args = runtime_exec.args_hash(dict(arguments or {}))
        lease_err = runtime_exec.consume_current_lease(
            tool=lease_tool,
            task_id=(task_id or None),
            args_hash=lease_args,
            workspace=workspace,
        )
        if lease_err:
            # Testes directos de transporte não passam pelo RuntimeExecutor.
            # A excepção é exclusiva de pytest + modo de leases de teste; em
            # produção a ausência de lease continua a ser recusa.
            import sys

            if "pytest" in sys.modules and runtime_exec._test_lease_mode():
                lid = runtime_exec.issue_lease(
                    task_id="*",
                    tool="*",
                    network="proxy",
                    privileged=True,
                    ttl=60,
                    max_uses=64,
                    args_hash=lease_args,
                    workspace=workspace,
                )
                try:
                    with runtime_exec.lease_context(lid):
                        lease_err = runtime_exec.consume_current_lease(
                            tool=lease_tool, args_hash=lease_args, workspace=workspace
                        )
                finally:
                    runtime_exec.revoke_lease(lid)
            if lease_err:
                self._emit(
                    "mcp.tool_denied",
                    mcp_id=mcp_id,
                    tool=tool,
                    task_id=task_id,
                    reason=lease_err,
                )
                return False, "", f"lease de execução recusada: {lease_err}"
        # guarda de path/scope ANTES de qualquer spawn ou chamada
        reason = self._guard_paths(server, arguments, binding.workspace)
        if reason:
            self._emit(
                "mcp.tool_denied",
                mcp_id=mcp_id,
                tool=tool,
                task_id=task_id,
                reason=reason,
            )
            return False, "", f"bloqueado (confinamento): {reason}"
        self._emit("mcp.tool_requested", mcp_id=mcp_id, tool=tool, task_id=task_id)
        t0 = time.time()
        attempts = 2 if read_only else 1  # retry só quando semanticamente seguro
        last = ""
        for i in range(attempts):
            try:
                c = self._client(server, binding)
                res = c.call_tool(tool, arguments, timeout=timeout)
                ok, out, err = self._unwrap(res)
                if ok and not read_only:
                    ws = self._workspaces.get(mcp_id)
                    if ws is not None and ws.mode == "rw":
                        try:
                            # A identidade tem de continuar a ser a autorizada
                            # no momento exacto do write-back.
                            binding.verify()
                        except WorkspaceError as e:
                            self._drop(mcp_id, sync=False)
                            self._emit(
                                "mcp.tool_failed",
                                mcp_id=mcp_id,
                                tool=tool,
                                task_id=task_id,
                                status="workspace_changed",
                            )
                            return (
                                False,
                                out,
                                f"write-back recusado: {e}",
                            )
                        try:
                            conflicts = ws.sync()
                        except Exception as e:  # noqa: BLE001
                            conflicts = [f"sync: {type(e).__name__}"]
                        if conflicts:
                            self._emit(
                                "mcp.workspace_conflict",
                                mcp_id=mcp_id,
                                conflicts=conflicts[:10],
                            )
                            self._emit(
                                "mcp.tool_failed",
                                mcp_id=mcp_id,
                                tool=tool,
                                task_id=task_id,
                                status="conflict",
                            )
                            return (
                                False,
                                out,
                                (
                                    "write-back não confirmado: "
                                    + "; ".join(conflicts[:5])
                                ),
                            )
                        # a cópia já está no source; reiniciar com baseline fresco
                        # garante que um invoke posterior não reinterpreta o efeito
                        # como conflito nem o descarta (MEDIUM-04).
                        self._drop(mcp_id, sync=False)
                self._emit(
                    "mcp.tool_completed" if ok else "mcp.tool_failed",
                    mcp_id=mcp_id,
                    tool=tool,
                    task_id=task_id,
                    latency_ms=int((time.time() - t0) * 1000),
                    status=("ok" if ok else "error"),
                )
                return ok, out, err
            except McpTimeout as e:
                last = f"timeout: {e}"
                self._drop(mcp_id, sync=False)  # timeout descarta a cópia
            except (McpProcessDied, McpError, OSError) as e:
                last = f"{type(e).__name__}: {e}"
                self._drop(mcp_id, sync=False)  # erro -> descarta, nunca write-back
            if i + 1 < attempts:
                time.sleep(0.3)
        self._emit(
            "mcp.tool_failed",
            mcp_id=mcp_id,
            tool=tool,
            task_id=task_id,
            error=last[:200],
        )
        return False, "", last

    @staticmethod
    def _unwrap(res: dict) -> tuple[bool, str, str]:
        """MCP tools/call result -> (ok, texto, erro)."""
        is_err = bool(res.get("isError"))
        parts = []
        for c in res.get("content") or []:
            if isinstance(c, dict) and c.get("type") == "text":
                parts.append(c.get("text", ""))
            elif isinstance(c, dict):
                parts.append(str(c))
        from ..knowledge import redact_secrets

        text = redact_secrets(
            "\n".join(parts)[:8000]
        )  # nunca deixar segredos irem para logs/prompt
        if is_err:
            return False, "", text or "tool devolveu isError"
        return True, text, ""

    def _drop(self, mcp_id: str, *, sync: bool = False) -> None:
        c = self._clients.pop(mcp_id, None)
        self._ws_roots.pop(mcp_id, None)
        # Preservar a identidade autorizada para a próxima operação (MEDIUM-03).
        binding = self._ws_bindings.get(mcp_id)
        if c:
            try:
                c.stop()
            except Exception:  # noqa: BLE001
                pass
        eg = self._egress.pop(mcp_id, None)
        if eg is not None:
            try:
                eg.stop()
            except Exception:  # noqa: BLE001
                pass
        ws = self._workspaces.pop(mcp_id, None)
        if ws is not None:
            do_sync = bool(sync and ws.mode == "rw")
            if do_sync and binding is not None:
                try:
                    binding.verify()
                except WorkspaceError as e:
                    do_sync = False
                    self._emit(
                        "mcp.workspace_conflict",
                        mcp_id=mcp_id,
                        conflicts=[f"write-back recusado: {e}"],
                    )
            try:
                conflicts = ws.close(sync=do_sync)
                if conflicts:
                    self._emit(
                        "mcp.workspace_conflict",
                        mcp_id=mcp_id,
                        conflicts=conflicts[:10],
                    )
            except Exception:  # noqa: BLE001
                pass

    # -- health / audit ----------------------------------------------------
    def health(self, mcp_id: str) -> dict:
        s = self.registry.get(mcp_id)
        if s is None:
            return {"mcp_id": mcp_id, "configured": False}
        if not s.enabled:
            return {
                "mcp_id": mcp_id,
                "configured": True,
                "enabled": False,
                "reachable": None,
            }
        info = {
            "mcp_id": mcp_id,
            "configured": True,
            "enabled": True,
            "network": bool(s.network),
            "isolated": bool(self.isolate),
        }
        if not self.isolate:
            info.update(
                reachable=False, error="MCP exige isolamento; AI_MCP_ISOLATE=0 recusado"
            )
            return info
        if s.config_error:
            info.update(
                reachable=False, error=f"configuração inválida: {s.config_error}"[:160]
            )
            return info
        proxy = None
        egress_socket = None
        ws = None
        try:
            binding = self._binding(s)
            ws = WorkspaceSandbox.create(
                binding.workspace,
                s.workspace_mode,
                roots=binding.roots,
                state_roots=binding.state_roots,
            )
            if s.network:
                policy = parse_egress(s.egress, network=True)
                if self.egress_allow_private:
                    from .egress import EgressPolicy

                    policy = EgressPolicy(
                        policy.hosts, policy.ports, allow_private=True
                    )
                proxy = EgressProxy(policy, server_id=mcp_id, log=self.log)
                egress_socket = proxy.start()
            c = StdioClient(
                s.command,
                env=s.build_env(),
                cwd=str(ws.root),
                isolate=True,
                network=s.network,
                mounts=list(s.mounts),
                workspace_mode=s.workspace_mode,
                egress_socket=egress_socket,
                startup_timeout=8,
                init_timeout=15,
            )
            c.start()
            try:
                c.initialize()
            except McpError:
                c.stop()
                raise
            tools = c.list_tools()
            info.update(
                reachable=True,
                tools=len(tools),
                server=(c.server_info or {}).get("name", mcp_id),
                isolation=c.isolation,
            )
            c.stop()
        except (McpError, OSError, EgressError, WorkspaceError, GuardError) as e:
            info.update(reachable=False, error=str(e)[:160])
        finally:
            if proxy is not None:
                proxy.stop()
            if ws is not None:
                ws.close(sync=False)
        return info

    def audit(self) -> list[dict]:
        return [s.public() for s in self.registry.list()]
