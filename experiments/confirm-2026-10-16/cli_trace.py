"""Só experiência (2026-10-16): `agent.cli` com cada chamada ao LLM gravada em
$AI_STATE/prompts.jsonl (mensagens enviadas e resposta). Não muda decisões:
o embrulho devolve a resposta original, e a Policy corre igual."""
import json
import os
import sys
import time

from agent import llm as _llm

_orig = _llm.LLM.complete


def _complete(self, messages, task="general", **kw):
    out = _orig(self, messages, task=task, **kw)
    with open(os.path.join(os.environ["AI_STATE"], "prompts.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps({"t": time.time(), "task": task, "messages": messages, "out": out},
                           ensure_ascii=False, default=str) + "\n")
    return out


_llm.LLM.complete = _complete
from agent.cli import main  # noqa: E402

raise SystemExit(main(sys.argv[1:]))
