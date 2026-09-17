"""Delegação a subagentes (Fase F). Infra de delegação que encaminha uma sub-tarefa
para as superfícies REAIS já existentes (não reimplementa agentes):
  coding  -> `code` (OpenCode)
  security-> `osint` (aichat, scope-gated)
  chat    -> `ai chat`
Honesto para o MVP: define o contrato + routing; a execução síncrona dentro do
loop autónomo fica para a fase de subagentes (as superfícies são interativas).
"""
from __future__ import annotations

import re

# routing determinístico por keywords (reutiliza a filosofia do ai_classify)
_ROUTES = [
    ("security", re.compile(r'recon|osint|pentest|vulnerab|cve|exploit|scan|nmap|subdomin', re.I)),
    ("coding", re.compile(r'\bcode\b|codigo|refactor|debug|bug|commit|git|test|compile|build', re.I)),
]


class SubAgentRouter:
    SURFACES = {
        "coding": "code",
        "security": "osint",
        "chat": "ai chat",
    }

    def route(self, subtask: str) -> str:
        for name, rx in _ROUTES:
            if rx.search(subtask):
                return name
        return "chat"

    def delegate(self, subtask: str) -> dict:
        target = self.route(subtask)
        surface = self.SURFACES[target]
        # Interface presente; as superfícies (code/osint) são interativas, por isso
        # a delegação síncrona dentro do loop autónomo fica para a fase dedicada.
        return {"delegated_to": target, "surface": surface, "executed": False,
                "note": f"sub-tarefa encaminhada para `{surface}` (execução síncrona por ligar)"}
