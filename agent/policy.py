"""Motor de permissões. Decide ALLOW/CONFIRM/DENY para cada chamada de tool,
em função do risco efetivo e do nível de autonomia. Preserva o modelo do fase4b
(decisão por side-effects; nunca root/destrutivo/externo sem confirmação).

Princípio (autonomia STANDARD, default):
  - encadeia READ_ONLY
  - corre SAFE_WRITE local (ler/editar/criar dentro do projeto) sem parar
  - PARA e confirma antes de: externo, destrutivo, privilegiado, apagar,
    instalar/remover software, mexer em firewall/rede, credenciais/secrets.

Friction minimization (missão AI Workstation): dentro do workspace autorizado
pela task, EDITAR um ficheiro existente NÃO pede confirmação — a task já
estabeleceu a autorização ("corrige este projecto" autoriza escrever nele).
A barreira real de confinamento é: escrever FORA do workspace é CONFIRM
(project-escape guard). Confirmação contínua de operação por operação dentro
do projeto é fricção artificial e foi removida.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from .contracts import Autonomy, Decision, RiskLevel
from .routing import is_informational
from .tools import _WRITE_COMMAND, _WRITE_REDIRECT, ToolSpec, effective_risk


@dataclass
class PolicyResult:
    decision: Decision
    risk: RiskLevel
    reason: str


# risco -> exige confirmação em autonomia STANDARD
_CONFIRM_STANDARD = {RiskLevel.PRIVILEGED, RiskLevel.DESTRUCTIVE, RiskLevel.EXTERNAL}


class PolicyEngine:
    def __init__(self, allow_external: bool = False):
        self.allow_external = allow_external

    def _task_created(self, spec: ToolSpec, args: dict, wd: Optional[Path],
                      task=None) -> bool:
        """True se o alvo do delete foi CRIADO por write_file nesta mesma task
        (ficheiro de trabalho da task: reorganizar/apagar é operação normal,
        não destruição de dados do utilizador)."""
        if spec.name != "delete" or task is None or not wd:
            return False
        try:
            raw = str(args.get("path", ""))
            base = wd.resolve()
            p = (base / raw).resolve() if not raw.startswith("/") else Path(raw).resolve()
            escritos = set()
            for s in task.steps:
                if s.tool == "write_file" and s.ok:
                    w = str(s.args.get("path", ""))
                    escritos.add((base / w).resolve() if not w.startswith("/") else Path(w).resolve())
            if not p.is_dir():
                return p in escritos
            # pasta: só se estiver dentro do workspace (nunca o próprio) e TODOS
            # os ficheiros nela tiverem sido escritos por esta task. Antes bastava
            # a task ter escrito um ficheiro qualquer: `delete(".")` passava.
            if base not in p.parents:
                return False
            ficheiros = [f.resolve() for f in p.rglob("*") if not f.is_dir() or f.is_symlink()]
            return bool(ficheiros) and all(f in escritos for f in ficheiros)
        except OSError:
            return False

    def _outside_workspace(self, spec: ToolSpec, args: dict, wd: Optional[Path]) -> bool:
        """Escrita para FORA do working_directory da task. A task autorizou trabalho
        DENTRO do projeto; fora dele a alteração deixa de estar coberta pela
        autorização da task -> confirma. Symlinks resolvidos; caminho inexistente
        (ficheiro novo) é resolvido via parent."""
        if spec.name != "write_file" or not wd:
            return False
        try:
            base = wd.resolve()
            raw = str(args.get("path", ""))
            p = (base / raw).resolve() if not raw.startswith("/") else Path(raw).resolve()
            target = p if p.exists() else p.parent
            return base != target and base not in target.parents
        except OSError:
            return False

    def _informational_overwrite(self, spec: ToolSpec, args: dict, wd: Optional[Path],
                                 task=None) -> bool:
        """write_file que sobrescreve um ficheiro pré-existente numa task cujo
        pedido é só informativo. Smoke real 2026-09-24: `ai --cap security
        "explica o que é SHA-256"` em ~/ai fez o planner sobrescrever
        .claude/NOTAS.md (715 linhas -> 1). Uma pergunta não autoriza editar o
        projecto; ficheiro já escrito por esta task não conta como pré-existente.
        `run` com escrita explícita (redirect/tee/cp/mv/sed -i...) confirma sempre:
        o alvo não é resolúvel de forma fiável a partir do comando."""
        if spec.name not in ("write_file", "run") or task is None or not wd:
            return False
        if not is_informational(getattr(task, "request", "")):
            return False
        if spec.name == "run":
            cmd = str(args.get("command", "")).replace("'", "").replace('"', "")
            return bool(_WRITE_REDIRECT.search(cmd) or _WRITE_COMMAND.search(cmd))
        try:
            base = wd.resolve()

            def _abs(raw: str) -> Path:
                return (base / raw).resolve() if not raw.startswith("/") else Path(raw).resolve()

            p = _abs(str(args.get("path", "")))
            if not p.is_file():
                return False
            return not any(s.tool == "write_file" and s.ok
                           and _abs(str(s.args.get("path", ""))) == p for s in task.steps)
        except OSError:
            return False

    def decide(self, spec: ToolSpec, args: dict, autonomy: Autonomy,
               wd: Optional[Path] = None, task=None) -> PolicyResult:
        risk = effective_risk(spec, args, wd)
        outside = self._outside_workspace(spec, args, wd)

        # AUTONOMOUS (opt-in explícito): corre tudo, sem parar.
        if autonomy == Autonomy.AUTONOMOUS:
            return PolicyResult(Decision.ALLOW, risk, "autonomia total (opt-in)")

        # CAUTIOUS: só READ_ONLY corre sozinho; tudo com efeito confirma.
        if autonomy == Autonomy.CAUTIOUS:
            if risk == RiskLevel.READ_ONLY:
                return PolicyResult(Decision.ALLOW, risk, "read-only")
            return PolicyResult(Decision.CONFIRM, risk, f"autonomia cautelosa: {risk.value} exige confirmação")

        # STANDARD (default)
        if risk == RiskLevel.READ_ONLY:
            return PolicyResult(Decision.ALLOW, risk, "read-only")
        if risk == RiskLevel.SAFE_WRITE:
            if outside:
                return PolicyResult(Decision.CONFIRM, risk,
                                    "escreve fora do workspace do projeto: confirma")
            if self._informational_overwrite(spec, args, wd, task):
                return PolicyResult(Decision.CONFIRM, risk,
                                    "pedido informativo não autoriza sobrescrever ficheiro existente")
            return PolicyResult(Decision.ALLOW, risk,
                                "escrita local não destrutiva (dentro do workspace)")
        if risk in _CONFIRM_STANDARD:
            # fricção zero para ficheiros de trabalho criados pela PRÓPRIA task
            if risk == RiskLevel.DESTRUCTIVE and self._task_created(spec, args, wd, task):
                return PolicyResult(Decision.ALLOW, risk,
                                    "apaga ficheiro criado por esta task (operação normal)")
            return PolicyResult(Decision.CONFIRM, risk,
                                f"{risk.value}: exige confirmação explícita")
        # fallback fail-closed
        return PolicyResult(Decision.CONFIRM, risk, "risco desconhecido: confirma por segurança")
