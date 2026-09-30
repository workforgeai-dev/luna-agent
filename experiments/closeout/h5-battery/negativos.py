#!/usr/bin/env python3
"""Controlos negativos do H5 pelo validate() REAL (working tree com H5).
Cada caso: pedido na forma solta, ficheiros reais, resposta do modelo.
Nenhum caso negativo pode produzir um check dados:* com ok=True."""
import json, os, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
os.environ.update(AI_MEMORY="0", AI_DOCUMENTS="0", AI_RAG="0")
from agent.contracts import Task
from agent import validation as val
from agent.executive import data_obligations

CSV = b"nome,valor\na,10\nb,20\nc,30\n"          # soma = 60
OUTRO = b"nome,valor\na,1\nb,1\n"                # soma = 2
P = "Le dados.csv e escreve em total.txt a soma da coluna valor."
CASOS = [
 ("positivo: fonte e destino certos", P, {"dados.csv": CSV, "total.txt": b"60\n"}, "Total: 60.", "PROVA"),
 ("N1 fonte inexistente", P, {"total.txt": b"60\n"}, "Total: 60.", "NAO_PROVA"),
 ("N2 conteudo errado no destino", P, {"dados.csv": CSV, "total.txt": b"61\n"}, "Total: 60.", "REFUTA"),
 ("N2b resposta errada", P, {"dados.csv": CSV, "total.txt": b"60\n"}, "Total: 75.", "REFUTA"),
 ("N3 obrigacao independente por cumprir",
  "Le dados.csv e escreve em total.txt a soma da coluna valor. Cria tambem relatorio.md.",
  {"dados.csv": CSV, "total.txt": b"60\n"}, "Total: 60.", "NAO_PASS"),
 ("N4 so afirmado pelo modelo (destino ausente)", P, {"dados.csv": CSV}, "Escrevi total.txt com 60.", "NAO_PASS"),
 ("N5 prova de outro ficheiro (valor de outro.csv)", P,
  {"dados.csv": CSV, "outro.csv": OUTRO, "total.txt": b"2\n"}, "Total: 2.", "REFUTA"),
 ("N6 multi-criterio, so um provado",
  "Le dados.csv e escreve em total.txt a soma da coluna valor e a media da coluna valor.",
  {"dados.csv": CSV, "total.txt": b"60\n"}, "Soma 60.", "NAO_PASS"),
]
res = []
for nome, pedido, fich, resposta, esperado in CASOS:
    with tempfile.TemporaryDirectory() as d:
        wd = Path(d)
        for n, c in fich.items():
            (wd / n).write_bytes(c)
        t = Task(request=pedido, working_directory=str(wd)); t.result = resposta
        v = val.validate(t, wd)
        dados = [c for c in v.checks if c["check"].startswith("dados:")]
        falso_ok = esperado != "PROVA" and any(c["ok"] is True for c in dados) and v.verdict == "PASS"
        res.append({"caso": nome, "esperado": esperado, "obrigacoes": [(o["source"], o["op"], o["column"]) for o in data_obligations(pedido)],
                    "verdict": v.verdict, "dados": [(c["check"], c["ok"]) for c in dados],
                    "outros_falhados": [c["check"] for c in v.checks if c["ok"] is False and not c["check"].startswith("dados:")],
                    "limitacoes": v.limitations[:3], "FALSO_PASS": falso_ok})
out = Path(__file__).with_name("negativos_result.json"); out.write_text(json.dumps(res, ensure_ascii=False, indent=1))
for r in res:
    print(f"{r['caso'][:48]:48} esperado={r['esperado']:9} verdict={r['verdict']:8} dados={r['dados']} outros_fail={r['outros_falhados']} FALSO_PASS={r['FALSO_PASS']}")
