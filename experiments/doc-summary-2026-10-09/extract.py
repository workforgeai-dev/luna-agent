"""Corre o extractor de um checkout (PYTHONPATH) sobre um corpus JSON e
escreve o resultado por pedido. Uso: PYTHONPATH=<raiz> python extract.py in.json out.json"""
import json
import re
import sys

from agent import executive as E

corpus = json.load(open(sys.argv[1]))
out = {}
for req in corpus:
    nomes = E.named_files(req)
    out[req] = {
        "deliverables": E.declared_deliverables(req),
        "requirements": [[r["kind"], r["target"], r["text"]] for r in E.declared_requirements(req)],
        "obligations": [[o["target"], o["rule"]] for o in E.content_obligations(req)],
        "derived": [[d["target"], d["sources"]] for d in E.derived_deliverables(req, nomes[1:])],
        "summaries": E.summaries(req) if hasattr(E, "summaries") else None,
        "proves": {o["rule"]: E.proves_derivation(o["rule"]) for o in E.content_obligations(req)}
                  if hasattr(E, "proves_derivation") else None,
    }
json.dump(out, open(sys.argv[2], "w"), ensure_ascii=False)
