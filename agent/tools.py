"""Camada uniforme de ferramentas. Cada tool declara risco, se é read-only, se
exige confirmação, timeout e schema. Confinadas ao working_directory do projeto
(padrão FilesystemPolicy do fase4b). stdlib-only.
"""
from __future__ import annotations

import os
import re
import shlex
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from .contracts import RiskLevel


class ToolError(Exception):
    pass


@dataclass
class ToolSpec:
    name: str
    description: str
    risk_level: RiskLevel
    read_only: bool
    requires_confirmation: bool
    run: Callable[[dict, "ToolContext"], tuple[bool, str, str]]
    timeout: int = 120
    input_schema: dict[str, str] = field(default_factory=dict)
    mcp_id: str = ""          # "" = tool local; senão o id do servidor MCP de origem
    scope: str = ""           # GLOBAL | PROJECT | PRIVATE (só relevante para MCP tools)

    def to_dict(self) -> dict:
        return {"name": self.name, "description": self.description,
                "risk_level": self.risk_level.value, "read_only": self.read_only,
                "requires_confirmation": self.requires_confirmation,
                "input_schema": self.input_schema, "mcp_id": self.mcp_id, "scope": self.scope}


@dataclass
class ToolContext:
    working_directory: Path
    timeout: int = 120

    def resolve(self, path: str) -> Path:
        """Resolve um caminho DENTRO do working_directory. Rejeita fuga (../, symlink)."""
        base = self.working_directory.resolve()
        p = (base / path).resolve() if not os.path.isabs(path) else Path(path).resolve()
        if base != p and base not in p.parents:
            raise ToolError(f"caminho fora do projeto: {path}")
        return p


# ---------------------------------------------------------------------------
# Classificação de risco de um comando shell arbitrário
# ---------------------------------------------------------------------------
_DESTRUCTIVE = re.compile(
    r'\b(rm|rmdir|shred|dd|mkfs\S*|fdisk|wipefs|unlink|truncate|shutil\.rmtree|shutil\.unlink)\b'
    r'|\bmv\s+[^;|&]*?\s/(?:etc|usr|bin|sbin|boot|lib|lib64|var|opt|root|srv|home)\b'  # mv sobre path de sistema
    r'|-delete\b|--delete\b'                          # find -delete / rsync --delete
    r'|-exec\s+\S*\b(rm|shred|dd|mv|unlink)\b'         # find -exec rm ...
    r'|git\s+clean\b|git\s+reset\s+--hard|git\s+checkout\s+--\s'
    r'|>\s*/'                                          # redirect a sobrescrever path absoluto
    r'|os\.remove|os\.unlink|\.unlink\(',               # apagar via python -c
    re.I)
_PRIVILEGED = re.compile(r'\b(sudo|doas|su |pkexec|systemctl\s+(?:start|stop|restart|try-restart|reload|enable|disable|mask|unmask|kill|reset-failed|set-default|isolate)|service\s+\S+\s+(?:start|stop|restart)|pacman|yay|paru|apt|apt-get|dnf|podman|docker|mount|umount|chown|chmod|useradd|usermod|passwd|modprobe|iptables|nft|nftables|ufw|firewall-cmd|ip\s+link\s+set|ip\s+route\s+(?:add|del|change)|wg|parted|blkid|swapon|swapoff|sysctl|crontab|kill|killall|pkill)\b', re.I)
_EXTERNAL = re.compile(r'\b(curl|wget|scp|sftp|rsync|nc|ncat|netcat|ssh|telnet|git\s+push|npm\s+publish|pip\s+install|pip3\s+install|cargo\s+publish|uv\s+publish|ollama\s+pull|helm\s+install)\b', re.I)
# intérpretes/avaliação arbitrária: qualquer "python <ficheiro>"/"bash <ficheiro>"/
# "eval"/"bash -c" executa código arbitrário sem classificação estática fiável ->
# risco dinâmico não-fiável -> PRIVILEGED (confirmação). Inclui heredocs (shell
# interpreta o corpo). NB: py_compile/mypy/ruff ficam READ_ONLY (auditam, não executam).
_INTERPRETER = re.compile(
    r'(?:^|[;&|]\s*|`\s*)'
    r'(?:python3?(?!\s+-m\s+py_compile)|pypy3?|node|deno|bun|perl|ruby|php|bash|sh|zsh|fish|dash|ksh)\b'
    r'|\beval\b'
    r'|(?:bash|sh|zsh|python3?)\s+-[a-zA-Z]*c\b'
    r'|\b(source|\.)\s+\S+'
    r'|<<-?\s*\w+'
    r'|\$\('                                      # command substitution $(...)
    r'|`[^`]+`'                                   # command substitution `...`
    r'|<\(',                                      # process substitution <(...)
    re.I)
_READONLY = re.compile(r'^\s*(ls|cat|head|tail|grep|rg|find|fd|wc|stat|file|pwd|echo|which|type|tree|git\s+(status|log|diff|show|branch)|python3?\s+-m\s+py_compile|ruff\s+check|mypy|sed\s+-n|awk|du|df|free|ps|id|whoami|hostname|uname|uptime|lscpu|lsblk|ip\s+(addr|a|link|route)\s*$|ss\s+-|journalctl(?!\s+--rotate)|systemctl\s+(status|list-units|list-unit-files|is-active|is-enabled|show)\b)\b')


def classify_command(cmd: str) -> RiskLevel:
    """Resolução por RANK: um comando que toque vários vectores fica classificado
    pelo mais grave (ex.: 'wget http://x/p | sh' -> EXTERNAL, não PRIVILEGED).
    Empate DESTRUCTIVE/EXTERNAL -> DESTRUCTIVE (verificado primeiro).
    Anti-ofuscação: as aspas são removidas para a análise (em bash, r''m == rm);
    falso-positivos possíveis (ex.: mensagem de commit com a palavra "rm") pedem
    confirmação — fail-safe aceitável."""
    probe = (cmd or "").replace("'", "").replace('"', "")
    levels = []
    if _DESTRUCTIVE.search(probe):
        levels.append(RiskLevel.DESTRUCTIVE)
    if _EXTERNAL.search(probe):
        levels.append(RiskLevel.EXTERNAL)
    if _INTERPRETER.search(probe):
        levels.append(RiskLevel.PRIVILEGED)
    if _PRIVILEGED.search(probe):
        levels.append(RiskLevel.PRIVILEGED)
    if not levels:
        if _READONLY.match(cmd.strip()):
            return RiskLevel.READ_ONLY
        return RiskLevel.SAFE_WRITE
    return max(levels, key=lambda r: r.rank)


# ---------------------------------------------------------------------------
# Implementações
# ---------------------------------------------------------------------------
def _read_file(args: dict, ctx: ToolContext) -> tuple[bool, str, str]:
    p = ctx.resolve(args["path"])
    if not p.is_file():
        return False, "", f"não é ficheiro: {p}"
    try:
        text = p.read_text(errors="replace")
    except OSError as e:
        return False, "", str(e)
    limit = int(args.get("max_bytes", 20000))
    return True, text[:limit], ""


def _list_dir(args: dict, ctx: ToolContext) -> tuple[bool, str, str]:
    p = ctx.resolve(args.get("path", "."))
    if not p.is_dir():
        return False, "", f"não é diretório: {p}"
    entries = []
    for e in sorted(p.iterdir()):
        entries.append(("d " if e.is_dir() else "f ") + e.name)
    return True, "\n".join(entries), ""


def _grep(args: dict, ctx: ToolContext) -> tuple[bool, str, str]:
    pattern = args["pattern"]
    where = ctx.resolve(args.get("path", "."))
    cmd = ["grep", "-rIn", "--", pattern, str(where)]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=ctx.timeout)
    except subprocess.TimeoutExpired:
        return False, "", "grep timeout"
    out = "\n".join(r.stdout.splitlines()[:200])
    return True, out or "(sem correspondências)", ""


def _find_files(args: dict, ctx: ToolContext) -> tuple[bool, str, str]:
    where = ctx.resolve(args.get("path", "."))
    name = args.get("name", "*")
    try:
        r = subprocess.run(["find", str(where), "-name", name, "-type", "f"],
                           capture_output=True, text=True, timeout=ctx.timeout)
    except subprocess.TimeoutExpired:
        return False, "", "find timeout"
    return True, "\n".join(r.stdout.splitlines()[:200]), ""


def _run(args: dict, ctx: ToolContext) -> tuple[bool, str, str]:
    cmd = args["command"]
    try:
        r = subprocess.run(cmd, shell=True, cwd=str(ctx.working_directory),
                           capture_output=True, text=True, timeout=ctx.timeout)
    except subprocess.TimeoutExpired:
        return False, "", f"timeout ({ctx.timeout}s)"
    out = (r.stdout or "")[-8000:]
    err = (r.stderr or "")[-4000:]
    return r.returncode == 0, out, err if r.returncode != 0 else ""


def _write_file(args: dict, ctx: ToolContext) -> tuple[bool, str, str]:
    p = ctx.resolve(args["path"])
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        p.write_text(args["content"])
    except OSError as e:
        return False, "", str(e)
    return True, f"escrito {p} ({len(args['content'])} bytes)", ""


def _delete(args: dict, ctx: ToolContext) -> tuple[bool, str, str]:
    p = ctx.resolve(args["path"])
    import shutil
    try:
        if p.is_dir():
            shutil.rmtree(p)
        elif p.exists():
            p.unlink()
        else:
            return False, "", f"não existe: {p}"
    except OSError as e:
        return False, "", str(e)
    return True, f"apagado {p}", ""


# ---------------------------------------------------------------------------
# Registo
# ---------------------------------------------------------------------------
def build_registry() -> dict[str, ToolSpec]:
    specs = [
        ToolSpec("read_file", "Lê um ficheiro de texto do projeto.", RiskLevel.READ_ONLY,
                 True, False, _read_file, input_schema={"path": "str"}),
        ToolSpec("list_dir", "Lista o conteúdo de um diretório.", RiskLevel.READ_ONLY,
                 True, False, _list_dir, input_schema={"path": "str?"}),
        ToolSpec("grep", "Procura um padrão recursivamente no projeto.", RiskLevel.READ_ONLY,
                 True, False, _grep, input_schema={"pattern": "str", "path": "str?"}),
        ToolSpec("find_files", "Encontra ficheiros por nome.", RiskLevel.READ_ONLY,
                 True, False, _find_files, input_schema={"name": "str", "path": "str?"}),
        ToolSpec("run", "Corre um comando shell no projeto. O risco é classificado "
                        "dinamicamente pelo comando (rm/dd->DESTRUCTIVE, sudo->PRIVILEGED, "
                        "curl/push->EXTERNAL, ls/cat->READ_ONLY, resto->SAFE_WRITE).",
                 RiskLevel.SAFE_WRITE, False, False, _run, input_schema={"command": "str"}),
        ToolSpec("write_file", "Escreve/cria um ficheiro no projeto.", RiskLevel.SAFE_WRITE,
                 False, True, _write_file, input_schema={"path": "str", "content": "str"}),
        ToolSpec("delete", "Apaga um ficheiro ou diretório (irreversível).", RiskLevel.DESTRUCTIVE,
                 False, True, _delete, input_schema={"path": "str"}),
    ]
    return {s.name: s for s in specs}


def effective_risk(spec: ToolSpec, args: dict) -> RiskLevel:
    """Risco efetivo: para `run`, classifica o comando; senão o risco declarado."""
    if spec.name == "run":
        return classify_command(str(args.get("command", "")))
    return spec.risk_level
