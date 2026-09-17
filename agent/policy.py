"""Motor de permissões. Decide ALLOW/CONFIRM/DENY para cada chamada de tool,
em função do risco efetivo e do nível de autonomia. Preserva o modelo do fase4b
(decisão por side-effects; nunca root/destrutivo/externo sem confirmação).

Princípio (autonomia STANDARD, default):
  - encadeia READ_ONLY
  - corre SAFE_WRITE local (não destrutivo)
  - PARA e confirma antes de: externo, destrutivo, privilegiado, apagar,
    instalar/remover software, mexer em firewall/rede, credenciais/secrets.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from .contracts import Autonomy, Decision, RiskLevel
from .tools import ToolSpec, effective_risk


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

    def _modifies_existing(self, spec: ToolSpec, args: dict, wd: Optional[Path]) -> bool:
        """Sobrescrever um ficheiro EXISTENTE destrói o conteúdo anterior -> é uma
        alteração relevante que pede confirmação (ao contrário de criar um novo)."""
        if spec.name != "write_file" or not wd:
            return False
        try:
            target = (wd / args.get("path", "")).resolve()
            return target.is_file()
        except OSError:
            return False

    def decide(self, spec: ToolSpec, args: dict, autonomy: Autonomy,
               wd: Optional[Path] = None) -> PolicyResult:
        risk = effective_risk(spec, args)
        modifies_existing = self._modifies_existing(spec, args, wd)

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
            if modifies_existing:
                return PolicyResult(Decision.CONFIRM, risk,
                                    "modifica um ficheiro existente (sobrescreve): confirma")
            return PolicyResult(Decision.ALLOW, risk, "escrita local não destrutiva (ficheiro novo)")
        if risk in _CONFIRM_STANDARD:
            return PolicyResult(Decision.CONFIRM, risk,
                                f"{risk.value}: exige confirmação explícita")
        # fallback fail-closed
        return PolicyResult(Decision.CONFIRM, risk, "risco desconhecido: confirma por segurança")
