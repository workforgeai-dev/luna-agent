"""Registry central de MCPs — fonte ÚNICA de verdade para o `ai agent`.

Reutiliza (não duplica) os MCPs já configurados no OpenCode e no Claude Desktop:
o *como arrancar* (command/args/env) vem do config de origem; o `ai` só sobrepõe
metadata própria (enabled-para-o-agente, scope, risk_profile, overrides por tool)
num overlay em `~/ai/mcp/registry.json`.

Regras de segurança:
  - MCP descoberto NÃO é exposto ao agente por omissão (enabled=False); opt-in no overlay.
  - Env por ALLOWLIST: nunca se passa `os.environ` inteiro ao processo MCP.
  - Segredos NUNCA são guardados no registry (só nomes de variáveis).
stdlib-only.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from ..contracts import RiskLevel

from .egress import EgressError, parse_egress
from .sandbox import SandboxError, parse_mounts

# ---------------------------------------------------------------------------
# Perfis de risco de SERVIDOR (o servidor inteiro), distinto do risco por-tool
# ---------------------------------------------------------------------------
TRUSTED_LOCAL = "TRUSTED_LOCAL"        # local, sem rede, baixo impacto (echo, git-status)
PROJECT_SCOPED = "PROJECT_SCOPED"      # opera em ficheiros do projeto (filesystem, git)
SENSITIVE = "SENSITIVE"                # acesso amplo/edição de código (serena, fs-home)
PRIVILEGED = "PRIVILEGED"              # root/serviços de sistema
EXTERNAL_CAPABLE = "EXTERNAL_CAPABLE"  # toca na Internet (fetch, playwright)

# base mínima de ambiente a passar ao processo MCP (nunca o env inteiro)
_ENV_BASE = ("PATH", "HOME", "LANG", "LC_ALL", "LC_CTYPE", "TERM", "TMPDIR", "USER")

_ENV_INTERP = re.compile(r"\{env:([A-Z_][A-Z0-9_]*)\}")


def interpolate(value: str) -> str:
    """Resolve `{env:VAR}` e `~` num argumento de command (paths, não segredos)."""
    def sub(m):
        return os.environ.get(m.group(1), "")
    return os.path.expanduser(_ENV_INTERP.sub(sub, value))


# ---------------------------------------------------------------------------
# Especificação de um servidor MCP (metadata; sem segredos)
# ---------------------------------------------------------------------------
@dataclass
class McpServerSpec:
    id: str
    command: list[str]                       # argv já interpolado (sem shell)
    description: str = ""
    cwd: Optional[str] = None
    env_names: list[str] = field(default_factory=list)   # nomes a herdar de os.environ
    env_static: dict[str, str] = field(default_factory=dict)  # valores não-secretos do config
    transport: str = "stdio"
    scope: str = "PROJECT"                    # GLOBAL | PROJECT | PRIVATE
    risk_profile: str = SENSITIVE             # default conservador
    enabled: bool = False                     # para o AGENTE (opt-in)
    path_confined: bool = False               # tools de path devem ser confinadas ao wd da task
    # P0-B.1: rede do SERVIDOR. Default False = o processo MCP corre num netns
    # sem rede (loopback em baixo). Só o overlay do operador (`ai/mcp/registry.json`)
    # pode pôr True; configs descobertas (OpenCode/Claude) nunca o fazem. A
    # autorização é por servidor e não é inferida de tools/argumentos.
    network: bool = False
    # P1-A: mounts explícitos {source,dest,mode}; a root é mínima e o resto
    # não existe dentro do sandbox.
    mounts: list = field(default_factory=list)
    workspace_mode: str = "rw"               # ro | rw
    # P1-B: allowlist de egress por servidor {hosts:[...], ports:[...]}.
    egress: dict = field(default_factory=dict)
    # configuração inválida/ambígua: o servidor NÃO arranca (fail-closed)
    config_error: str = ""
    owner: str = "unknown"                    # opencode | claude | ai
    source: str = ""
    tool_overrides: dict = field(default_factory=dict)    # tool -> {risk_level} (única chave lida por classify_tool_risk())

    def public(self) -> dict:
        return {"id": self.id, "description": self.description, "command": self.command[0] if self.command else "",
                "argc": len(self.command), "transport": self.transport, "scope": self.scope,
                "risk_profile": self.risk_profile, "enabled": self.enabled, "owner": self.owner,
                "source": self.source, "env_names": list(self.env_names),
                "network": self.network, "config_error": self.config_error,
                "mounts": list(self.mounts), "workspace_mode": self.workspace_mode,
                "egress": dict(self.egress)}

    def build_env(self) -> dict:
        """ALLOWLIST verdadeira (não blocklist heurístico):
          - base mínima de sistema;
          - `env_names`: herdadas de os.environ VERBATIM — o servidor DECLAROU a
            necessidade (é a "necessidade explícita"); não se filtra por heurística
            de segredo, senão partia servidores que precisam legitimamente de tokens;
          - `env_static`: só é preenchido pelo overlay ai (confiável). NÃO se copiam
            valores literais de configs descobertos (evita propagar segredos deles).
        `os.environ` inteiro NUNCA é passado."""
        env = {k: os.environ[k] for k in _ENV_BASE if k in os.environ}
        for name in self.env_names:
            if name in os.environ:
                env[name] = os.environ[name]
        env.update({k: str(v) for k, v in self.env_static.items()})
        return env


# ---------------------------------------------------------------------------
# Classificação de risco por TOOL (o que realmente importa para a policy)
# ---------------------------------------------------------------------------
_RX_EXTERNAL = re.compile(r"push|publish|fetch|http|request|download|upload|navigate|goto|post|submit|send|remote|clone|pull", re.I)
_RX_DESTRUCTIVE = re.compile(r"delete|remove|rm\b|unlink|drop|destroy|reset.?hard|clean|truncate|wipe|force.?push|rebase|overwrite", re.I)
_RX_PRIVILEGED = re.compile(r"sudo|install|uninstall|systemctl|service|chmod|chown|mount|firewall|iptables|nft", re.I)
_RX_WRITE = re.compile(r"write|create|edit|update|commit|branch|add|move|rename|mkdir|set_|save|apply|patch|insert|replace", re.I)
_RX_READ = re.compile(r"read|list|get|status|log|diff|show|search|find|inspect|describe|stat|cat|view|query|tree|blame", re.I)


def classify_tool_risk(server: McpServerSpec, tool_name: str) -> RiskLevel:
    """Risco EFETIVO de uma tool MCP. Overrides do registry prevalecem. Considera
    side-effect local E externo em separado: um servidor EXTERNAL_CAPABLE torna
    EXTERNAL qualquer tool de rede, mesmo que 'só leia'."""
    ov = server.tool_overrides.get(tool_name)
    if ov and ov.get("risk_level"):
        return RiskLevel(ov["risk_level"])
    n = tool_name
    if _RX_PRIVILEGED.search(n):
        return RiskLevel.PRIVILEGED
    if _RX_DESTRUCTIVE.search(n):
        return RiskLevel.DESTRUCTIVE
    if _RX_EXTERNAL.search(n):
        return RiskLevel.EXTERNAL
    if server.risk_profile == EXTERNAL_CAPABLE:
        # tudo neste servidor pode tocar na Internet -> trata como EXTERNAL por omissão
        return RiskLevel.EXTERNAL
    if _RX_WRITE.search(n):
        return RiskLevel.SAFE_WRITE
    if _RX_READ.search(n):
        return RiskLevel.READ_ONLY
    return RiskLevel.SAFE_WRITE   # desconhecido com efeito -> não read-only (fail-safe)


# ---------------------------------------------------------------------------
# Descoberta (reutiliza configs existentes) + overlay do ai
# ---------------------------------------------------------------------------
def _discover_opencode() -> list[McpServerSpec]:
    cfg = Path.home() / ".config" / "opencode" / "opencode.json"
    out: list[McpServerSpec] = []
    if not cfg.is_file():
        return out
    try:
        data = json.loads(cfg.read_text())
    except (json.JSONDecodeError, OSError):
        return out
    for name, spec in (data.get("mcp") or {}).items():
        if spec.get("type") not in (None, "local"):
            continue   # só stdio local nesta fase
        cmd = [interpolate(str(c)) for c in (spec.get("command") or [])]
        if not cmd:
            continue
        # NÃO copiar valores literais do config descoberto (podem conter segredos);
        # capturam-se só os NOMES, herdados de os.environ se existirem.
        env_names = list((spec.get("environment") or {}).keys())
        out.append(McpServerSpec(id=name, command=cmd, env_names=env_names,
                                 owner="opencode", source=str(cfg),
                                 description=f"(descoberto no OpenCode) {name}"))
    return out


def _discover_claude() -> list[McpServerSpec]:
    cfg = Path.home() / ".claude.json"
    out: list[McpServerSpec] = []
    if not cfg.is_file():
        return out
    try:
        data = json.loads(cfg.read_text())
    except (json.JSONDecodeError, OSError):
        return out
    seen = set()
    sources = list((data.get("projects") or {}).values()) + [data]
    for cfg_obj in sources:
        for name, spec in (cfg_obj.get("mcpServers") or {}).items():
            if name in seen or spec.get("type") not in (None, "stdio", "local"):
                continue
            seen.add(name)
            command = interpolate(str(spec.get("command", "")))
            if not command:
                continue
            argv = [command] + [interpolate(str(a)) for a in (spec.get("args") or [])]
            out.append(McpServerSpec(id=name, command=argv,
                                     env_names=list((spec.get("env") or {}).keys()),
                                     owner="claude", source=str(cfg),
                                     description=f"(descoberto no Claude) {name}"))
    return out


class McpRegistry:
    """Vista unificada: descoberta + overlay ai. Overlay é autoritativo para
    enabled/scope/risk_profile/overrides; a descoberta é autoritativa para command."""

    def __init__(self, overlay_path: Optional[Path] = None):
        self.overlay_path = overlay_path or (Path.home() / "ai" / "mcp" / "registry.json")
        self._servers: dict[str, McpServerSpec] = {}
        self.load()

    def load(self) -> None:
        servers: dict[str, McpServerSpec] = {}
        for s in _discover_opencode() + _discover_claude():
            servers.setdefault(s.id, s)
        overlay = {}
        if self.overlay_path.is_file():
            try:
                overlay = json.loads(self.overlay_path.read_text())
            except (json.JSONDecodeError, OSError):
                overlay = {}
        raw_servers = overlay.get("servers") or {}
        if not isinstance(raw_servers, dict):
            raw_servers = {}
        for sid, meta in raw_servers.items():
            if not isinstance(meta, dict):
                # entrada malformada não derruba o registry: não há servidor
                # válido a construir; a ausência é fail-closed.
                continue
            base = servers.get(sid)
            if base is None:
                # servidor definido só no ai (ex.: echo de teste)
                cmd = [interpolate(str(c)) for c in (meta.get("command") or [])]
                if not cmd:
                    continue
                base = McpServerSpec(id=sid, command=cmd, owner="ai", source=str(self.overlay_path))
                servers[sid] = base
            # overlay autoritativo para metadata do agente
            for f in ("scope", "risk_profile", "description", "cwd"):
                if meta.get(f) is not None:
                    setattr(base, f, meta[f])
            def _erro(msg: str) -> None:
                base.network = False
                base.config_error = ((base.config_error + "; ") if base.config_error else "") + msg

            if "enabled" in meta:
                if isinstance(meta["enabled"], bool):
                    base.enabled = meta["enabled"]
                else:
                    base.enabled = False
                    _erro("enabled deve ser booleano")
            if "path_confined" in meta:
                if isinstance(meta["path_confined"], bool):
                    base.path_confined = meta["path_confined"]
                else:
                    base.path_confined = False
                    _erro("path_confined deve ser booleano")
            # P0-B.1: rede é opt-in ESTRITO por servidor. Qualquer valor que não
            # seja o booleano JSON true/false é configuração inválida -> recusa;
            # nunca se interpreta "true"/1/"yes" como autorização.
            if "network" in meta:
                if isinstance(meta["network"], bool):
                    base.network = meta["network"]
                else:
                    _erro("network deve ser booleano (true/false)")
            if base.network and base.risk_profile == TRUSTED_LOCAL:
                _erro("risk_profile TRUSTED_LOCAL é incompatível com network=true")
            if "workspace_mode" in meta:
                if meta["workspace_mode"] in ("ro", "rw"):
                    base.workspace_mode = meta["workspace_mode"]
                else:
                    _erro("workspace_mode deve ser ro ou rw")
            try:
                parse_mounts(meta.get("mounts"))
                base.mounts = list(meta.get("mounts") or [])
            except (SandboxError, ValueError) as e:
                _erro(f"mounts inválidos: {e}")
            raw_eg = meta.get("egress") or {}
            try:
                parse_egress(raw_eg, network=base.network)
                base.egress = dict(raw_eg) if isinstance(raw_eg, dict) else {}
            except (EgressError, ValueError) as e:
                _erro(f"egress inválido: {e}")
            if meta.get("env_names"):
                if isinstance(meta["env_names"], list) and all(isinstance(x, str) for x in meta["env_names"]):
                    base.env_names = list(meta["env_names"])
                else:
                    _erro("env_names deve ser uma lista de strings")
            if meta.get("tool_overrides"):
                if isinstance(meta["tool_overrides"], dict):
                    base.tool_overrides = dict(meta["tool_overrides"])
                else:
                    _erro("tool_overrides deve ser um objecto")
            if meta.get("command") and base.owner == "ai":
                base.command = [interpolate(str(c)) for c in meta["command"]]
        self._servers = servers

    def list(self) -> list[McpServerSpec]:
        return sorted(self._servers.values(), key=lambda s: s.id)

    def enabled(self) -> list[McpServerSpec]:
        return [s for s in self.list() if s.enabled]

    def get(self, sid: str) -> Optional[McpServerSpec]:
        return self._servers.get(sid)
