"""LUNA EXECUTIVE — Context Compiler (missão M10 Fases 5/6/7/8).

Evolui `ContextProvider.gather()` (agent/context.py) — NÃO o substitui.
`gather()` já faz precedência (ficheiros>memória>documentos>RAG), dedup,
orçamento por fonte e fencing anti-prompt-injection; este módulo só ORGANIZA
o que `gather()` já recolheu em tiers (HOT/WARM/COLD), aplica um orçamento
GLOBAL consciente do modelo, e regista proveniência uniforme — nunca
recalcula RAG/memória/documentos.

TOOLS/POLICY/MODEL CAPABILITIES ficam de fora deste módulo (Broker/
PolicyEngine/registry já resolvem isso; incluí-los aqui seria duplicar).

Objectivo (Fase 5): máximo de informação relevante, mínimo de ruído — nunca
injecção indiscriminada de toda a conversa/projecto/RAG/memória.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# heurística stdlib-only (sem tokenizer real): ~4 chars/token em PT/EN.
CHARS_PER_TOKEN_ESTIMATE = 4

TIERS = ("HOT", "WARM", "COLD")


def estimate_tokens(text: str) -> int:
    return (len(text) + CHARS_PER_TOKEN_ESTIMATE - 1) // CHARS_PER_TOKEN_ESTIMATE if text else 0


@dataclass
class ContextBlock:
    tier: str
    source: str          # proveniência curta: task:executive-state | memory:<id> | rag:<id> | file:<path>
    text: str

    def to_dict(self) -> dict:
        return {"tier": self.tier, "source": self.source, "text": self.text}


@dataclass
class CompiledContext:
    blocks: list[ContextBlock] = field(default_factory=list)
    dropped: list[str] = field(default_factory=list)   # proveniência do que NÃO coube (nunca silencioso)
    est_tokens: int = 0
    budget_tokens: int = 0

    def text(self) -> str:
        return "\n\n".join(b.text for b in self.blocks if b.text)

    def to_dict(self) -> dict[str, Any]:
        return {"blocks": [b.to_dict() for b in self.blocks], "dropped": self.dropped,
                "est_tokens": self.est_tokens, "budget_tokens": self.budget_tokens}


def _provenance_tag(src: dict) -> str:
    collection = src.get("collection") or "rag"
    ident = src.get("chunk_id") or src.get("source_path") or src.get("source") or "?"
    return f"{collection}:{ident}"


# missão M12 Fase 18: confiança de memória (agent/memory.py::MemoryItem.confidence,
# agora transportada por Chunk.provenance() — auditoria M12 confirmou que se
# perdia antes) ordena WARM por FORÇA da evidência, não por ordem de chegada.
# RAG/documentos nunca têm este campo (fica no fim, sem penalizar — não é
# "pior", é só "sem este sinal").
_CONFIDENCE_RANK = {"CONFIRMED": 0, "USER_STATED": 1, "INFERRED": 2, "MODEL_INFERRED": 3}


def _best_confidence_rank(sources: list) -> int:
    ranks = [_CONFIDENCE_RANK[s["confidence"]] for s in sources
            if isinstance(s, dict) and s.get("confidence") in _CONFIDENCE_RANK]
    return min(ranks) if ranks else len(_CONFIDENCE_RANK)


def _hot_block(executive_state: dict) -> ContextBlock:
    """HOT nunca é cortado (Fase 8): goal/success_criteria/open questions/
    next action — é o que sobrevive a qualquer corte de orçamento."""
    lines = [f"GOAL: {executive_state.get('goal', '')} "
             f"(confiança: {executive_state.get('goal_confidence', 'UNKNOWN')})"]
    for label, key in (("SUCCESS CRITERIA", "success_criteria"), ("OPEN QUESTIONS", "open_questions")):
        vals = executive_state.get(key) or []
        if vals:
            lines.append(f"{label}: " + "; ".join(vals))
    if executive_state.get("next_action"):
        lines.append(f"NEXT ACTION: {executive_state['next_action']}")
    return ContextBlock(tier="HOT", source="task:executive-state", text="\n".join(lines))


def compile_context(executive_state: dict, gathered: dict, *, budget_tokens: int) -> CompiledContext:
    """`gathered` = resultado de ContextProvider.gather() (com o campo
    `tiered` da Fase 6). Não recalcula RAG/memória — só organiza e orça."""
    compiled = CompiledContext(budget_tokens=budget_tokens)
    compiled.blocks.append(_hot_block(executive_state))

    warm, cold = [], []
    for entry in gathered.get("tiered", []):
        rank = _best_confidence_rank(entry.get("sources", []))
        tag = [k for k, v in _CONFIDENCE_RANK.items() if v == rank]
        source = f"{entry['label'].lower()}:{len(entry.get('sources', []))}-fontes"
        if tag:
            source += f":{tag[0].lower()}"
        block = ContextBlock(tier=entry["tier"], source=source,
                             text=f"### {entry['label']}\n{entry['text']}")
        (warm if entry["tier"] == "WARM" else cold).append((rank, block))

    # Fase 18: dentro do WARM, confiança mais forte primeiro — se o orçamento
    # apertar mesmo dentro do WARM (raro, mas possível com várias fontes),
    # é a evidência mais fraca que cai primeiro, nunca a mais confirmada.
    # COLD não tem este sinal (RAG não carrega confidence) — ordem estável.
    warm.sort(key=lambda pair: pair[0])
    warm_blocks = [b for _, b in warm]
    cold_blocks = [b for _, b in cold]

    used = estimate_tokens(compiled.blocks[0].text)
    # HOT nunca é candidato a corte (já está em compiled.blocks). WARM é
    # considerado ANTES de COLD — se o orçamento apertar, é o COLD (RAG
    # partilhado, menos específico) que fica de fora primeiro, nunca o WARM
    # (memória/documentos curados do próprio projecto) nem o HOT.
    for block in warm_blocks + cold_blocks:
        cost = estimate_tokens(block.text)
        if used + cost > budget_tokens:
            compiled.dropped.append(block.source)
            continue
        compiled.blocks.append(block)
        used += cost
    compiled.est_tokens = used
    return compiled
