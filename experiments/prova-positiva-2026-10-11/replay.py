"""Reproduz as respostas REAIS dos benches históricos (opevo-2026-10-06) pelos
verificadores do file_qa. Determinístico, sem modelo: mede falsos VERIFIED e
falsos FAILED contra o `real_ok` do bench (oráculo da época)."""
import collections
import glob
import json
import os
import sys

sys.path.insert(0, os.path.expanduser("~/ai"))
from agent.file_qa import file_qa_obligations, file_qa_result  # noqa: E402

FIX = {"compara_txt": ("compara a.txt e b.txt e diz-me que linhas são diferentes",
                       ("um\ndois\ntres\n", "um\nDOIS\ntres\n")),
       "en_todo": ("find all TODO comments in the src folder",
                   [("src/a.py", "# TODO: fix a\nx=1\n"), ("src/b.py", "y=2  # TODO tidy\n"),
                    ("src/c.py", "z=3\n")])}
res = collections.defaultdict(collections.Counter)
for f in sorted(glob.glob(os.path.expanduser("~/ai/experiments/opevo-2026-10-06/evidence/*.jsonl"))):
    for linha in open(f):
        d = json.loads(linha)
        if d["case"] not in FIX:
            continue
        pedido, fonte = FIX[d["case"]]
        # só a resposta final; o stdout antigo mistura a transcrição do CLI
        resp = d.get("response_text")
        if resp is None:
            res[d["case"]]["sem response_text"] += 1
            continue
        v, det = file_qa_result(file_qa_obligations(pedido)[0], fonte, resp)
        res[d["case"]][f"veredicto={v} real_ok={d.get('real_ok')}"] += 1
        if v != d.get("real_ok"):
            print("DIVERGE", d["case"], v, d.get("real_ok"), det, "\n", resp[:600], "\n")
for k, v in res.items():
    print(k, dict(v))
