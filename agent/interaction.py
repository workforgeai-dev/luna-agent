"""L2 — INTERACTION MODES. Como o utilizador quer interagir com o LUNA:

    AUTONOMOUS     menos interacção voluntária (sem briefing/pergunta X1 opcional)
    COLLABORATIVE  plano real e passos com efeito anunciados antes de correr
    EXPLANATORY    plano real, cada passo, e explicação do estado no fim

Interaction mode changes presentation and interaction policy within existing
authority. It never grants authority. NÃO é `--autonomy` (essa é da policy) nem
`--yes`. O modo só chega à apresentação da CLI (agent/cli.py): nunca entra na
Task, no runtime, no planner, na PolicyEngine, no Broker, no ToolSpec, na
verificação ou na completion (há teste estrutural). Sem LLM.

Selecção determinística, por precedência:
    --interaction  >  AI_INTERACTION (sessão, ex. `ia --interaction`)
    >  preferência L1 explícita ("modo de interação: explicativo")  >  nenhum
Sem modo, o comportamento é exactamente o anterior."""
from __future__ import annotations

import re

AUTONOMOUS, COLLABORATIVE, EXPLANATORY = "AUTONOMOUS", "COLLABORATIVE", "EXPLANATORY"
MODES = (AUTONOMOUS, COLLABORATIVE, EXPLANATORY)

_ALIASES = {
    "autonomous": AUTONOMOUS, "autonomo": AUTONOMOUS, "autónomo": AUTONOMOUS,
    "collaborative": COLLABORATIVE, "colaborativo": COLLABORATIVE,
    "explanatory": EXPLANATORY, "explicativo": EXPLANATORY,
}
# uma preferência só conta se o disser explicitamente; "prefiro explicações"
# não muda o modo (sem inferência)
_PREF = re.compile(r"^\s*(?:modo de intera[cç][aã]o|interaction[ _-]?mode)\s*[:=]\s*(\S+)",
                   re.IGNORECASE)


def parse(value) -> str:
    """Nome de modo (PT ou EN, qualquer caixa) -> MODE; "" se não for um modo."""
    return _ALIASES.get(str(value or "").strip().lower(), "")


def from_preference(content: str) -> str:
    m = _PREF.match(content or "")
    return parse(m.group(1).strip(".,;")) if m else ""


def resolve(flag: str = "", env: str = "", preference=None) -> tuple[str, str]:
    """(modo, origem). `preference` é um callable só chamado se nada explícito
    houver; falhas dele não derrubam nada (sem modo)."""
    if parse(flag):
        return parse(flag), "sessão"
    if parse(env):
        return parse(env), "sessão"
    if preference is not None:
        try:
            mode = parse(preference())
        except Exception:  # noqa: BLE001 - contexto nunca bloqueia a CLI
            mode = ""
        if mode:
            return mode, "preferência"
    return "", ""
