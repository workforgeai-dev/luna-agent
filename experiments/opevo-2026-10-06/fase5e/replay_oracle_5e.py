"""Fase 5E: reavaliação offline do oráculo ops_disk (novo _disk_ok) sobre os 13 casos
históricos (artefacto reconstruído em 5C) e as 2 respostas live da 5D.
Veredicto anterior = campo `estruturado` (oráculo isolado 5C); novo = _disk_ok corrigido.
Dados brutos preservados; resultados escritos à parte."""
import json, sys
from pathlib import Path
HERE = Path(__file__).resolve().parents[1]      # .../opevo-2026-10-06
sys.path.insert(0, str(HERE))
from bench import _disk_ok

DF_HIST = (54, 1023653761024, 549198012416, 472893677568)   # 2026-10-19: 512G usado
DF_LIVE = (54, 1023653761024, 551109672960, 471097950208)   # 2026-10-20 live: 514G usado

recs = [json.loads(l) for l in open(HERE/"fase5c"/"replay-oraculos.jsonl")
        if json.loads(l).get("caso") == "ops_disk"]
out = []
print("# 13 HISTÓRICOS (df=512G) — anterior (5C estruturado) vs novo (5E)")
for i, r in enumerate(recs, 1):
    novo = bool(_disk_ok(r["resposta"], DF_HIST))
    ant = bool(r["estruturado"])
    out.append({"caso": i, "ficheiro": r["ficheiro"], "status": r["status"],
                "veredicto_anterior": ant, "veredicto_novo": novo,
                "mudou": novo != ant, "resposta_truncada_no_artefacto": r.get("resposta","")[-3:] != "...",
                "resposta": r["resposta"]})
    print(f"{i:>2} {r['ficheiro'][:36]:36} ant={str(ant)[0]} novo={str(novo)[0]} {'MUDA' if novo!=ant else ''}")
print(f"flips: {sum(1 for o in out if o['mudou'])}/13")
print("\n# 2 LIVE (df=514G)")
for lab in ("fase5d-live-1", "fase5d-live-2"):
    rec = json.loads(open(HERE/"evidence"/f"bench-{lab}.jsonl").read().splitlines()[-1])
    novo = bool(_disk_ok(rec["response_text"], DF_LIVE))
    out.append({"caso": lab, "status": rec["status"], "veredicto_anterior": rec["real_ok"],
                "veredicto_novo": novo, "mudou": novo != rec["real_ok"], "resposta": rec["response_text"]})
    print(f"{lab}: ant={rec['real_ok']} novo={novo} {'MUDA' if novo!=rec['real_ok'] else ''}  {rec['response_text']!r}")
json.dump(out, open(HERE/"fase5e"/"replay-5e.json", "w"), ensure_ascii=False, indent=1)
