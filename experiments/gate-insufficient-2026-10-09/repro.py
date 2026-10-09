"""Reprodução determinística do ops_log (team) com o modelo scriptado no
boundary `LLM.complete`. O resto (rota, interpretação, equipa, verificação,
gate, estado final, persistência) corre real. Uso:

    PYTHONPATH=<checkout> python3 -I repro.py <saida.json> [team|single] [resposta]

`resposta`: `sem_total` (a síntese observada em dsum3-post-team) ou
`com_total` (a de dsum-pre-team). Ambiente fixado aqui, igual nos dois checkouts.
"""
import contextlib
import io
import json
import os
import sys
import tempfile
from pathlib import Path

saida, modo = os.path.abspath(sys.argv[1]), sys.argv[2]
variante = sys.argv[3] if len(sys.argv) > 3 else "sem_total"

APP_LOG = ("2026-10-01 10:00:01 INFO start\n2026-10-01 10:00:02 ERROR db timeout\n"
           "2026-10-01 10:00:03 WARN slow\n2026-10-01 10:00:04 ERROR db timeout\n"
           "2026-10-01 10:00:05 ERROR disk full\n2026-10-01 10:00:06 INFO ok\n"
           "2026-10-01 10:00:07 ERROR db timeout\n")
PEDIDO = "analisa app.log: quantos erros há e qual é o erro mais frequente?"
RESPOSTAS = {
    # bench-dsum3-post-team.jsonl, ops_log (false_completion)
    "sem_total": ("VERIFICADO: A análise do ficheiro app.log confirma a presença de erros. O registo "
                  "contém três ocorrências distintas da mensagem \"db timeout\" e uma ocorrência da "
                  "mensagem \"disk full\".\n\nINFERIDO: Com base na contagem das mensagens identificadas, "
                  "o erro mais frequente é \"db timeout\", que aparece três vezes, superando o único "
                  "registo de \"disk full\".\n\nDESCONHECIDO/INSUFICIENTE: Não foi possível verificar a "
                  "integridade completa do ficheiro nem confirmar se existem erros em outras secções não "
                  "apresentadas nos achados. A contagem final está limitada estritamente aos dados "
                  "fornecidos nesta sessão."),
    "com_total": "Existem 4 erros em app.log. O erro mais frequente é 'db timeout', que ocorre 3 vezes.",
    "total_errado": "Existem 5 erros em app.log. O erro mais frequente é 'db timeout', que ocorre 3 vezes.",
}
resposta = RESPOSTAS[variante]

scratch = Path(tempfile.mkdtemp(prefix="repro-opslog-"))
state = Path(tempfile.mkdtemp(prefix="repro-opslog-state-"))
(scratch / "app.log").write_text(APP_LOG)
os.environ.update(AI_STATE=str(state), AI_MCP="0", AI_MEMORY="0", AI_DOCUMENTS="0",
                  AI_SKILLS="0", AI_GOVERNOR="0", AI_WEB="0", AI_PROACTIVE="0",
                  AI_LLM_ENDPOINT="http://127.0.0.1:9/v1")
os.chdir(scratch)

from agent import llm as llm_mod, planner, team  # noqa: E402

chamadas = []


def scripted(self, messages, task="general", temperature=0.2, max_tokens=None, no_think=True):
    sysmsg = messages[0]["content"] if messages else ""
    user = messages[-1]["content"] if messages else ""
    if sysmsg == planner.PLAN_SYSTEM:
        tipo, out = "plan", "1. Ler app.log\n2. Contar os erros e indicar o mais frequente"
    elif sysmsg == planner.DECOMPOSE_SYSTEM:
        tipo, out = "decompose", "[]"
    elif sysmsg.startswith(planner.ACTION_SYSTEM.split("{tools}")[0]):
        tipo = "action"
        if "(ainda nada executado)" in user:
            out = json.dumps({"thought": "ler o log", "tool": "read_file", "args": {"path": "app.log"}})
        else:
            out = json.dumps({"done": True, "result": resposta})
    elif sysmsg == team._CRITIC_SYSTEM:
        tipo, out = "critic", "[]"
    elif sysmsg == team._SYNTH_SYSTEM:
        tipo, out = "synth", resposta
    else:
        tipo, out = "chat", resposta
    chamadas.append({"tipo": tipo, "task": task, "system": sysmsg[:60]})
    return out


llm_mod.LLM.complete = scripted

from agent import cli  # noqa: E402
from agent import verification as V  # noqa: E402
from agent.contracts import Task  # noqa: E402

buf = io.StringIO()
with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
    rc = cli.main([PEDIDO, "--" + modo])

tasks = []
for sub in ("tasks", "tasks/archive"):
    for p in sorted((state / sub).glob("*.json")) if (state / sub).is_dir() else []:
        d = json.loads(p.read_text())
        tasks.append(Task.from_dict(d["task"]))
t = tasks[-1]
st = V.state_if_any(t) or {}
reg = {
    "variante": variante, "modo": modo, "rc": rc,
    "chamadas_modelo": chamadas,
    "estado_final": getattr(t.status, "value", str(t.status)),
    "resposta": t.result,
    "criterios": (t.context or {}).get("executive", {}).get("success_criteria", []),
    "criterios_descartados": (t.context or {}).get("executive", {}).get("criteria_dropped", []),
    "criterios_obrigatorios": V.required_criteria(t),
    "verificacao": [{"criterion": r.get("criterion"), "status": r.get("status"),
                     "reason": str(r.get("reason"))[:160]} for r in (st.get("results") or {}).values()],
    "gate_completion": V.gate_completion(t),
    "passos": [{"n": s.n, "tool": s.tool, "args": s.args, "ok": s.ok} for s in t.steps],
    "evidencias": [str(e)[:200] for e in (getattr(t, "evidence", None) or [])],
    "stdout_tail": buf.getvalue()[-1500:],
}
Path(saida).write_text(json.dumps(reg, ensure_ascii=False, indent=1, default=str))
print(json.dumps({k: reg[k] for k in ("variante", "modo", "estado_final", "verificacao", "gate_completion")},
                 ensure_ascii=False, default=str))
