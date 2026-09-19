"""Delegação a subagentes/capabilities (Fase F, revista na missão AI Workstation).

O OSINT deixa de ser superficie privilegiada: security/osint são CAPABILITIES do
runtime universal. O routing determinístico vive em routing.py (fonte única);
este módulo só mantém o contrato de delegação usado pelos testes e pela CLI.

Honesto para o MVP: define o contrato + routing; a execução síncrona dentro do
loop autónomo fica para a fase de subagentes (as superfícies são interativas).

COMPATIBILITY SCAFFOLDING (missão M9 Fase 1 Q10): `SubAgentRouter` nunca
executa nada (`.route()`/`.delegate()` só devolvem metadados de routing,
`"executed": False`) — o kernel de execução multi-agente REAL é
`agent/team.py::TeamCoordinator`. Este módulo fica retido por compatibilidade
com quem já o importa/testa, sem chamadas funcionais fora dos seus próprios
testes; não é o caminho de execução de nenhuma superfície.
"""
from __future__ import annotations

from .routing import route


class SubAgentRouter:
    """Router de delegação. Reutiliza o router da plataforma (não duplica sinais)."""

    SURFACES = {
        "SECURITY": "osint",
        "OSINT": "osint",
        "CODING": "code",
        "GENERAL": "ai chat",
    }

    def route(self, subtask: str) -> str:
        intent = route(subtask).intent
        if intent in ("SECURITY", "OSINT"):
            return "security"
        if intent == "CODING":
            return "coding"
        return "chat"

    def delegate(self, subtask: str) -> dict:
        target = self.route(subtask)
        surface = self.SURFACES.get({"security": "SECURITY", "coding": "CODING",
                                     "chat": "GENERAL"}[target], "ai chat")
        # Interface presente; as superfícies (code/osint) são interativas, por isso
        # a delegação síncrona dentro do loop autónomo fica para a fase dedicada.
        return {"delegated_to": target, "surface": surface, "executed": False,
                "note": f"sub-tarefa encaminhada para `{surface}` (execução síncrona por ligar)"}
