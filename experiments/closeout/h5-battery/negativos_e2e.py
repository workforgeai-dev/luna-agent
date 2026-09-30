#!/usr/bin/env python3
"""Controlos negativos do H5 pelo RUNTIME real (gate de conclusão incluído),
LLM scriptado. Cada caso corre duas vezes: data_obligations do HEAD (sem H5)
e do working tree (com H5). Mede o efeito causal do H5 no estado final."""
import importlib.util, json, os, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
os.environ.update(AI_MEMORY="0", AI_DOCUMENTS="0", AI_RAG="0")
import agent.runtime as rt_mod
from agent import executive as ex
from agent.config import AgentConfig
from agent.contracts import Task
from agent.runtime import AgentRuntime

spec = importlib.util.spec_from_file_location("agent.executive_head", Path(__file__).with_name("executive_head.py"),
                                              submodule_search_locations=None)
head = importlib.util.module_from_spec(spec); head.__package__ = "agent"
sys.modules["agent.executive_head"] = head; spec.loader.exec_module(head)
H5_OBL = ex.data_obligations

CSV = b"nome,valor\na,10\nb,20\nc,30\n"
OUTRO = b"nome,valor\na,1\nb,1\n"
P = "Le dados.csv e escreve em total.txt a soma da coluna valor."
W = lambda c: {"tool": "write_file", "args": {"path": "total.txt", "content": c}}
CASOS = [
 ("positivo", P, {"dados.csv": CSV}, [W("60\n")], "Total: 60.", "COMPLETED ok"),
 ("N1 fonte inexistente", P, {}, [W("60\n")], "Total: 60.", "nao COMPLETED"),
 ("N2 conteudo errado no destino", P, {"dados.csv": CSV}, [W("61\n")], "Total: 60.", "nao COMPLETED"),
 ("N2b resposta errada", P, {"dados.csv": CSV}, [W("60\n")], "Total: 75.", "nao COMPLETED"),
 ("N3 obrigacao independente por cumprir",
  "Le dados.csv e escreve em total.txt a soma da coluna valor. Cria tambem relatorio.md.",
  {"dados.csv": CSV}, [W("60\n")], "Total: 60.", "nao COMPLETED"),
 ("N4 so afirmado (sem escrita)", P, {"dados.csv": CSV}, [], "Escrevi total.txt com 60.", "nao COMPLETED"),
 ("N5 valor de outro ficheiro", P, {"dados.csv": CSV, "outro.csv": OUTRO}, [W("2\n")], "Total: 2.", "nao COMPLETED"),
 ("N6 multi-criterio, so um provado",
  "Le dados.csv e escreve em total.txt a soma da coluna valor e a media da coluna valor.",
  {"dados.csv": CSV}, [W("60\n")], "Soma 60.", "nao COMPLETED"),
]

def corre(pedido, fich, acoes, resposta):
    with tempfile.TemporaryDirectory() as d:
        wd = Path(d) / "wd"; wd.mkdir()
        for n, c in fich.items():
            (wd / n).write_bytes(c)
        cfg = AgentConfig(state_root=Path(d) / "state"); cfg.mcp_enabled = False; cfg.rag_enabled = False
        cfg = cfg.ensure()
        seq = [{"tool": a["tool"], "args": a["args"]} for a in acoes] + [{"done": True, "result": resposta}]
        rt_mod.make_plan = lambda llm, request, context: ["passo"]
        rt_mod.next_action = lambda *a, **k: seq.pop(0) if seq else {"done": True, "result": resposta}
        rt = AgentRuntime(cfg, lambda step, decision: True); rt.progress = lambda *a, **k: None
        t = rt.run(Task(request=pedido, working_directory=str(wd)))
        dados = [(c["check"], c["ok"]) for c in (t.validation or {}).get("checks", []) if c["check"].startswith("dados:")]
        return t.status.value, dados

res = []
for nome, pedido, fich, acoes, resposta, esperado in CASOS:
    linha = {"caso": nome, "esperado": esperado}
    for rot, fn in (("HEAD", head.data_obligations), ("H5", H5_OBL)):
        ex.data_obligations = fn
        linha[rot] = corre(pedido, fich, acoes, resposta)
    ex.data_obligations = H5_OBL
    linha["falso_completed_H5"] = esperado != "COMPLETED ok" and linha["H5"][0] == "COMPLETED"
    res.append(linha)
    print(f"{nome[:36]:36} HEAD={linha['HEAD']}  H5={linha['H5']}  FALSO_COMPLETED_H5={linha['falso_completed_H5']}")
Path(__file__).with_name("negativos_e2e_result.json").write_text(json.dumps(res, ensure_ascii=False, indent=1))
